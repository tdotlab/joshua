"""A game in a web page, played in headless Chromium and held still by its own clock.

Playwright's clock stands in for the page's time: between steps no animation frame,
timer or clock reading moves, and a step advances exactly the game time it asks for.
Playwright objects belong to the thread that made them, and the server answers calls on
several threads, so one worker thread owns the browser and every call goes through it.
See docs/BROWSER.md.
"""

import base64
import math
import os
import queue
import re
import struct
import sys
import threading
import time

from . import JoshuaError
from . import capture, config, proctree, timeline, watch
from .capture import Frame
from .gate import Gate
from .result import Result

SLICE_MS = 50             # input and look are applied between slices of at most this much game time
STARTUP_GAME_MS = 5000    # game time a page gets at most to draw its first frames
STARTUP_FRAMES = 3
STARTUP_SECONDS = 120     # real time allowed to load and start
NETWORK_WAIT_SECONDS = 10  # real time spent waiting, during start, for the page's requests to finish
STEP_SECONDS = 120        # real time a step may take, or STEP_SECONDS_PER_GAME_SECOND if more
STEP_SECONDS_PER_GAME_SECOND = 15
WATCH_SECONDS = 0.1      # how often the browser's memory is measured
CLOSE_SECONDS = 15
MAX_MESSAGES = 10
MAX_MESSAGE = 300
MAX_STATE = 4000
DIFF_MAX_WIDTH = 160
NOTCH_PIXELS = 100        # what one notch of a mouse wheel scrolls in Chromium on Windows

# Chromium's flags. GPU drawing where there is a GPU, software WebGL where there is none, no
# sound, and no address leaks around the request filter (DNS prefetching, WebRTC over UDP). The WebRTC
# flag stops only UDP; TURN over TCP still got out, so PAGE_SCRIPT also removes WebRTC from the page.
# The gate adds its own (see gate.py), so that whatever the filter misses still has nowhere to go.
ARGS = ["--enable-gpu", "--enable-unsafe-swiftshader", "--mute-audio", "--dns-prefetch-disable",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
NO_SANDBOX = "JOSHUA_BROWSER_NO_SANDBOX"

# Joshua's key names (timeline.KEYS) as Playwright's.
KEYS = {
    **{letter: f"Key{letter.upper()}" for letter in "abcdefghijklmnopqrstuvwxyz"},
    **{digit: f"Digit{digit}" for digit in "0123456789"},
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
    **{f"numpad{n}": f"Numpad{n}" for n in range(10)},
    "esc": "Escape", "minus": "Minus", "equals": "Equal", "backspace": "Backspace", "tab": "Tab",
    "leftbracket": "BracketLeft", "rightbracket": "BracketRight", "enter": "Enter", "ctrl": "ControlLeft",
    "semicolon": "Semicolon", "apostrophe": "Quote", "grave": "Backquote", "shift": "ShiftLeft",
    "backslash": "Backslash", "comma": "Comma", "period": "Period", "slash": "Slash",
    "rightshift": "ShiftRight", "numpad_multiply": "NumpadMultiply", "alt": "AltLeft", "space": "Space",
    "capslock": "CapsLock", "numpad_subtract": "NumpadSubtract", "numpad_add": "NumpadAdd",
    "numpad_decimal": "NumpadDecimal", "numpad_enter": "NumpadEnter", "rightctrl": "ControlRight",
    "numpad_divide": "NumpadDivide", "rightalt": "AltRight", "home": "Home", "up": "ArrowUp",
    "pageup": "PageUp", "left": "ArrowLeft", "right": "ArrowRight", "end": "End", "down": "ArrowDown",
    "pagedown": "PageDown", "insert": "Insert", "delete": "Delete", "pause": "Pause",
}

# Added to every page after the clock. Pointer lock is pretended: headless Chromium's real
# lock undoes every mouse move, and asking for it while the clock is held ran memory away.
# The game is told it has the lock, and look arrives as mousemove events with movementX/Y.
# Esc lets go, as in a real browser, which does not pass that Esc on to the page.
# Animation frames are counted, to know when a page has started drawing.
PAGE_SCRIPT = r"""
(() => {
  if (window.__joshuaLook) return;
  // WebRTC connects to TURN servers over TCP outside the request filter, so a page could reach any
  // address through it. Offline games have no use for it. This runs in every frame, child frames too.
  for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCIceTransport']) {
    try { delete window[name]; } catch (error) {}
    if (name in window) Object.defineProperty(window, name, { value: undefined, configurable: false });
  }
  let locked = null;
  const held = () => (locked && locked.isConnected ? locked : null);
  const announce = () => queueMicrotask(() => document.dispatchEvent(new Event('pointerlockchange')));
  Object.defineProperty(Document.prototype, 'pointerLockElement', { configurable: true, get: held });
  Element.prototype.requestPointerLock = function () { locked = this; announce(); return Promise.resolve(); };
  Document.prototype.exitPointerLock = function () { if (locked) { locked = null; announce(); } };
  window.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && held()) {
      event.stopImmediatePropagation();
      event.preventDefault();
      document.exitPointerLock();
    }
  }, true);
  const look = (dx, dy) => {
    const target = held();
    if (!target) return false;
    const motion = { bubbles: true, cancelable: true, composed: true, movementX: dx, movementY: dy };
    target.dispatchEvent(new PointerEvent('pointermove', { ...motion, pointerType: 'mouse', isPrimary: true }));
    target.dispatchEvent(new MouseEvent('mousemove', motion));
    return true;
  };
  let frames = 0, last = null;
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (callback) => raf((at) => {
    if (at !== last) { last = at; frames += 1; }
    return callback(at);
  });
  Object.defineProperty(window, '__joshuaLook', { value: look });
  Object.defineProperty(window, '__joshuaHolds', { value: () => !!held() });
  Object.defineProperty(window, '__joshuaFrames', { value: () => frames });
})();
"""

LOOK_SCRIPT = "([dx, dy]) => window.__joshuaLook ? window.__joshuaLook(dx, dy) : false"
HOLDS_SCRIPT = "() => window.__joshuaHolds ? window.__joshuaHolds() : false"

# Whether typed text would land anywhere: only in a text box that has the focus, in whichever frame that is.
TEXT_BOX_SCRIPT = """() => {
  if (!document.hasFocus()) return false;
  let at = document.activeElement;
  while (at && at.shadowRoot && at.shadowRoot.activeElement) at = at.shadowRoot.activeElement;
  if (!at) return false;
  if (at.isContentEditable) return true;
  const box = at.tagName === 'TEXTAREA' || (at.tagName === 'INPUT' && !['button', 'checkbox', 'color', 'file',
    'hidden', 'image', 'radio', 'range', 'reset', 'submit'].includes(at.type));
  return box && !at.disabled && !at.readOnly;
}"""

# Cut short in the page, so a huge state is not carried across only to be clipped.
STATE_SCRIPT = """(limit) => {
  if (typeof window.joshuaState !== 'function') return null;
  try {
    const value = window.joshuaState();
    const text = JSON.stringify(value === undefined ? null : value);
    return typeof text === 'string' ? text.slice(0, limit) : String(text);
  } catch (error) {
    return ('joshuaState() failed: ' + error).slice(0, limit);
  }
}"""


def png_size(png):
    """Width and height from a PNG's header, without decoding it."""
    if png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise JoshuaError("the browser returned a screenshot that is not a PNG")
    return struct.unpack(">II", png[16:24])


def request_allowed(url, origins):
    """Whether the page may load url. Only addresses that leave the browser are checked."""
    scheme = url.split(":", 1)[0].lower()
    if scheme in ("data", "blob", "about", "chrome-extension"):
        return True
    if scheme in ("ws", "wss"):
        url = ("http" if scheme == "ws" else "https") + url[len(scheme):]
    try:
        return config.origin_of(url, "address") in origins
    except JoshuaError:
        return False


def _clip(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


class Player:
    """Plays segments into a held page. Only here does the page's clock move.

    page needs .keyboard.down/up, .mouse.move/down/up and .clock.run_for/fast_forward;
    look(dx, dy) sends look to a page that holds the pointer and says whether it did, and holds() only
    says whether it does. in_text_box() says whether typed text would land in one.
    """

    def __init__(self, page, look, viewport, frame_ms, thrown=None, in_text_box=lambda: True,
                 holds=lambda: False):
        self.page = page
        self.look = look
        self.in_text_box = in_text_box
        self.holds = holds
        self.untyped = []      # segments of the current step whose text had nowhere to go
        self.unmoved = []      # and those whose mouse_to had no pointer to move
        # Under the clock, an exception from the page's own timers and frames comes out of the clock
        # call, after the whole interval has run. thrown(error) returns True if it was the page's.
        self.thrown = thrown or (lambda error: False)
        self.viewport = viewport
        self.frame_ms = frame_ms
        self.pointer = (0, 0)  # Playwright's mouse starts at the top left corner
        self.played = 0        # input time played in the current step
        self.ran = 0           # game time passed in the current step
        self._owed = 0         # with frames longer than a slice: game time not yet advanced

    def check(self, segments):
        timeline.check_points(segments, *self.viewport)

    def play(self, segments, settle_ms, watcher=None):
        """Returns the input time played. Every key and button is released, whatever happens.

        watcher, if given, is called as the segments play and may end them (see watch.py).
        """
        self.played = self.ran = self._owed = 0
        self.untyped, self.unmoved = [], []
        keys, buttons = [], []
        try:
            for index, segment in enumerate(segments):
                # Keep a partial frame across identical input, but play it before
                # any event changes what the page sees.
                if (set(keys) != set(segment.keys) or set(buttons) != set(segment.buttons)
                        or segment.mouse_to or segment.scroll is not None or segment.type_text):
                    self._catch_up()
                for key in [key for key in keys if key not in segment.keys]:
                    self.page.keyboard.up(KEYS[key])
                    keys.remove(key)  # only once it is up: a failed release is tried again below
                for button in [button for button in buttons if button not in segment.buttons]:
                    self.page.mouse.up(button=button)
                    buttons.remove(button)
                if segment.mouse_to:
                    if not self.holds():
                        self.pointer = segment.mouse_to
                        self.page.mouse.move(*self.pointer)
                    elif segment.mouse_to != self.pointer:
                        # A captured pointer has no place, and moving it anyway would swing the view.
                        self.unmoved.append(index)
                for key in segment.keys:
                    if key not in keys:
                        keys.append(key)
                        self.page.keyboard.down(KEYS[key])
                if segment.scroll is not None:
                    for right, down in timeline.notches(segment.scroll):
                        self.page.mouse.wheel(right * NOTCH_PIXELS, down * NOTCH_PIXELS)
                if segment.type_text:
                    if not self.in_text_box():
                        self.untyped.append(index)
                    self.page.keyboard.insert_text(segment.type_text)
                for button in segment.buttons:
                    if button not in buttons:
                        buttons.append(button)
                        self.page.mouse.down(button=button)
                during = (lambda at: watcher(index, segment, at)) if watcher else None
                passed, ended = self.advance(segment.ms, segment.mouse_move, during)
                self.played += passed
                if ended:
                    break
            self._catch_up()
        finally:
            self.release(keys, buttons)
        self.advance(settle_ms)
        self._catch_up()
        return self.played

    def release(self, keys, buttons):
        for key in reversed(keys):
            try:
                self.page.keyboard.up(KEYS[key])
            except Exception:  # the page is gone; nothing is held any more
                pass
        for button in buttons:
            try:
                self.page.mouse.up(button=button)
            except Exception:
                pass

    def advance(self, ms, look=None, during=None):
        """Let ms of game time pass, spreading look evenly over it.

        during(ms passed) is called between slices and may end it. Returns (ms passed, whether it did).
        """
        if ms <= 0:
            return 0, False
        count = math.ceil(ms / max(SLICE_MS, self.frame_ms))
        for index in range(count):
            part = ms * (index + 1) // count - ms * index // count
            if look:
                dx = look[0] * (index + 1) // count - look[0] * index // count
                dy = look[1] * (index + 1) // count - look[1] * index // count
                if dx or dy:
                    self._look(dx, dy)
            self._tick(part)
            passed = ms * (index + 1) // count
            if during and during(passed):
                return passed, True
        return ms, False

    def _look(self, dx, dy):
        self._catch_up()
        if self.look(dx, dy):
            return
        # Nothing holds the pointer: move it instead, staying on the page.
        x = min(max(self.pointer[0] + dx, 0), self.viewport[0] - 1)
        y = min(max(self.pointer[1] + dy, 0), self.viewport[1] - 1)
        self.pointer = (x, y)
        self.page.mouse.move(x, y)

    def _tick(self, ms):
        if self.frame_ms <= config.MIN_FRAME_MS:
            self._clock(self.page.clock.run_for, ms)  # every animation frame and timer, 16 ms apart
            self.ran += ms
            return
        # Longer frames: jump frame_ms at a time, so each jump draws one frame.
        self._owed += ms
        while self._owed >= self.frame_ms:
            self._clock(self.page.clock.fast_forward, self.frame_ms)
            self._owed -= self.frame_ms
            self.ran += self.frame_ms

    def _catch_up(self):
        if self._owed:
            self._clock(self.page.clock.fast_forward, self._owed)
            self.ran += self._owed
            self._owed = 0

    def _clock(self, move, ms):
        try:
            move(ms)
        except Exception as error:
            if not self.thrown(error):
                raise


class _Overdue(Exception):
    pass


class _DriverFailed(JoshuaError):
    """Playwright's driver, a Node.js program, stopped while it was starting."""


class _Worker:
    """One thread that owns every Playwright object."""

    def __init__(self):
        self._jobs = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="joshua-browser", daemon=True)
        self._thread.start()

    def _loop(self):
        while True:
            job = self._jobs.get()
            if job is None:
                return
            work, box, done = job
            try:
                box["value"] = work()
            except BaseException as error:  # handed back to the caller
                box["error"] = error
            done.set()

    def call(self, work, seconds, on_overdue):
        """Run work on the worker. If it takes longer than seconds, on_overdue() is called once and the
        work is waited for a little longer, since stopping the browser makes it fail."""
        box, done = {}, threading.Event()
        self._jobs.put((work, box, done))
        if not done.wait(seconds):
            on_overdue()
            if not done.wait(CLOSE_SECONDS):
                raise _Overdue()
        if "error" in box:
            raise box["error"]
        return box["value"]

    def stop(self):
        self._jobs.put(None)


class BrowserSession:
    """A browser game, with the surface server.Server uses: start, step, close, frame, game and alive."""

    def __init__(self, game):
        self.game = game
        self.frame = None
        self._thumb = None
        self.peak_mb = 0
        self._dead = None       # why the browser stopped, once it has
        self._closed = False
        self._roots = []        # Playwright's driver, under which Chromium runs
        self._seen = {}         # every browser process seen: pid -> when it started
        self._launched = False
        self._worker = _Worker()
        self._watching = threading.Event()
        self._pw = self._browser = self._context = self._page = self._cdp = self._player = None
        self._messages = []     # console errors and the like since the last turn
        self._dropped = 0
        self._blocked = {}      # origin -> how many requests to it were refused
        self._dialogs = []
        self._inflight = 0
        self._gate = None
        self._yes = None        # the frame that last answered yes to _any_frame
        self._unheld = False    # a worker has started that the agent has not been told of

    # -- what the server sees ---------------------------------------------------

    @property
    def process(self):
        return self  # the server asks session.process.alive()

    def alive(self):
        return self._dead is None and not self._closed

    @classmethod
    def start(cls, game):
        _check_sandbox()
        try:
            return cls._start_once(game)
        except _DriverFailed:  # seen now and then on Windows: one more try, from scratch
            return cls._start_once(game)

    @classmethod
    def _start_once(cls, game):
        session = cls(game)
        try:
            frame, ran, reported = session._run(session._open, STARTUP_SECONDS, "starting")
        except BaseException:
            session.close()
            raise
        return session, Result(frame, 0, ran, state="clock", warning=session._not_held(), reported=reported)

    def step(self, segments, settle_ms=100, watcher=None):
        if not self.alive():
            raise JoshuaError(f"the browser is no longer running ({self._dead or 'closed'}); call start_game"
                              " again")
        self._player.check(segments)
        self._player.played = self._player.ran = 0  # so that a failure below tells of this step only
        previous = self.frame
        prev_thumb = self._thumb
        game_seconds = (sum(segment.ms for segment in segments) + settle_ms) / 1000
        seconds = max(STEP_SECONDS, STEP_SECONDS_PER_GAME_SECOND * game_seconds)
        try:
            frame, reported = self._run(lambda: self._step(segments, settle_ms, watcher), seconds, "playing")
        except JoshuaError as error:
            # Part of the step may have played, so say how much, and that the last screenshot is out of date.
            why, alive = str(error), self.alive()
            return Result(None, self._player.played, self._player.ran, why,
                          "the step did not finish" if alive else why, "clock" if alive else "exited")
        if not previous or not frame:
            changed = None
        elif previous.png == frame.png:
            changed = 0.0
        elif prev_thumb and self._thumb:
            if prev_thumb[:2] == self._thumb[:2]:
                changed = capture.rgb_visual_change(prev_thumb[2], self._thumb[2],
                                                    self._thumb[0], self._thumb[1])
            else:
                changed = 100.0
        else:
            changed = None
        warnings = []
        if self._player.untyped:
            listed = ", ".join(map(str, self._player.untyped))
            warnings.append(f"no text box had the focus, so the type_text of segment {listed} probably did nothing."
                            " Click the text box first. If the game listens for key presses instead, send them as"
                            " keys.")
        if self._player.unmoved:
            listed = ", ".join(map(str, self._player.unmoved))
            warnings.append(f"the game has captured the mouse, so the mouse_to of segment {listed} did nothing. Turn"
                            " the view with mouse_move, or press esc first to get the pointer back.")
        warnings.append(self._not_held())
        return Result(frame, self._player.played, self._player.ran, state="clock",
                      warning=" Also: ".join(filter(None, warnings)) or None, reported=reported, changed=changed)

    def _not_held(self):
        """What to tell the agent, once, if the page has started something that its clock does not hold."""
        if not self._unheld:
            return None
        self._unheld = False
        return ("the page has started a Web Worker, which its clock does not hold: what runs there goes on while you"
                " think. If the game has moved on between two steps, that is why.")

    def repause(self):
        raise JoshuaError("browser games are held by their clock, so there is no pause key to press again")

    def try_pause(self, pause_key, resume_key, pause_ms, watch_ms):
        raise JoshuaError("browser games are always held by their clock; try_pause is for Windows games listed"
                          " with \"hold\": \"none\"")

    def close(self, close_game=False):
        """The browser is Joshua's own, so it is always closed."""
        if self._closed:
            return "the browser was already closed"
        was = self._dead
        self._closed = True
        try:
            self._worker.call(self._shut, CLOSE_SECONDS, self._kill)
        except BaseException:
            self._kill()
        finally:
            self._watching.set()
            self._worker.stop()
            self._sweep()
            if self._gate:
                self._gate.stop()
        return f"the browser had already stopped: {was}" if was else "the browser was closed"

    # -- the worker's side --------------------------------------------------------

    def _run(self, work, seconds, doing):
        """Run work on the worker, within seconds of real time, and explain any failure."""
        from playwright.sync_api import Error as PlaywrightError

        def overdue():
            if self._dead is None:
                self._dead = (f"{doing} took longer than {round(seconds)} s of real time, so the browser was"
                              " stopped. The page may be stuck in a loop, or too slow to draw on this machine:"
                              " try shorter steps, a smaller viewport or a larger frame_ms")
            self._kill()

        try:
            return self._worker.call(work, seconds, overdue)
        except _Overdue:
            raise JoshuaError(self._dead) from None
        except PlaywrightError as error:
            if self._dead:
                raise JoshuaError(self._dead) from None
            if self._page is not None and self._page.is_closed():
                self._dead = "the page closed"
            raise JoshuaError(f"the browser failed while {doing}: {_clip(error.message, 500)}") from None

    def _open(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise JoshuaError("browser games need Playwright, which is not installed for this Python: pip"
                              " install playwright, then python -m playwright install chromium --only-shell"
                              " (see README.md)") from None
        game = self.game
        before = set(proctree.children(os.getpid()))
        try:
            self._pw = sync_playwright().start()
        except Exception as error:
            hint = "" if sys.platform == "win32" else " (on Debian or Ubuntu it needs libatomic1)"
            raise _DriverFailed(f"Playwright's driver did not start{hint}: {_clip(str(error), 300)}") from None
        self._roots = [pid for pid in proctree.children(os.getpid()) if pid not in before]
        self._seen.update({pid: proctree.started(pid) for pid in self._roots})
        threading.Thread(target=self._watch, name="joshua-browser-watch", daemon=True).start()
        self._gate = Gate(game.origins)
        launching = {"headless": True, "chromium_sandbox": os.environ.get(NO_SANDBOX) != "1",
                     "args": ARGS + self._gate.chromium_args}
        page_options = {"viewport": {"width": game.viewport[0], "height": game.viewport[1]},
                        "device_scale_factor": 1, "accept_downloads": False, "service_workers": "block"}
        try:
            if game.keep_profile:
                profile = config.profile_dir(game)
                profile.mkdir(parents=True, exist_ok=True)
                self._context = self._pw.chromium.launch_persistent_context(str(profile), **launching,
                                                                            **page_options)
            else:
                self._browser = self._pw.chromium.launch(**launching)
                self._context = self._browser.new_context(**page_options)
        except Exception as error:
            raise JoshuaError(_launch_failure(error)) from None
        self._launched = True
        context = self._context
        context.on("page", self._new_page)
        context.on("request", self._request_started)
        context.on("requestfinished", self._request_ended)
        context.on("requestfailed", self._request_ended)
        context.route(re.compile(r".*"), self._route)
        context.route_web_socket(re.compile(r".*"), self._route_socket)
        context.clock.install()
        context.clock.pause_at(time.time() * 1000 + 1000)
        context.add_init_script(PAGE_SCRIPT)
        self._page = context.pages[0] if context.pages else context.new_page()
        page = self._page
        page.on("console", self._console)
        page.on("pageerror", self._page_error)
        page.on("crash", self._crashed)
        page.on("dialog", self._dialog)
        page.on("worker", self._worker_started)
        self._cdp = context.new_cdp_session(page)
        self._cdp.send("Animation.enable")
        self._animations(0)
        self._player = Player(page, self._send_look, game.viewport, game.frame_ms, self._thrown,
                              lambda: self._any_frame(TEXT_BOX_SCRIPT), lambda: self._any_frame(HOLDS_SCRIPT))
        try:
            page.goto(game.url, wait_until="load", timeout=60000)
        except Exception:
            _, failed = self._gate.take()
            if failed and self._dead is None:  # Chromium only knows that the gate gave no answer
                raise JoshuaError(f"{game.url} did not load. {_unreached(failed)}") from None
            raise
        ran = self._warm_up()
        return self._photograph(), ran, self._gather()

    def _warm_up(self):
        """Give a freshly loaded page game time until it has drawn a few frames.

        Time stands still while its files arrive, as it does between steps.
        """
        player, network_until = self._player, time.monotonic() + NETWORK_WAIT_SECONDS
        ran = 0
        while ran < STARTUP_GAME_MS:
            while self._inflight > 0 and time.monotonic() < network_until:
                self._page.wait_for_timeout(50)  # real time, which the page's clock ignores
            if ran and self._page.evaluate("window.__joshuaFrames ? window.__joshuaFrames() : 0") >= STARTUP_FRAMES:
                break
            player.advance(100)
            player._catch_up()
            ran += 100
        return ran

    def _step(self, segments, settle_ms, watcher=None):
        if watcher:
            watcher.begin(self._glance)
        self._animations(1)
        try:
            self._player.play(segments, settle_ms, watcher)
        finally:
            if not self._page.is_closed():
                self._animations(0)
        return self._photograph(), self._gather()

    def _photograph(self):
        png = self._page.screenshot(type="png", timeout=30000)
        width, height = png_size(png)
        self._thumb = self._capture_thumb(width, height)
        blank = bool(self._thumb and not any(self._thumb[2]))
        self.frame = Frame(png, width, height, width, height, blank)
        return self.frame

    def _glance(self, width):
        """A small picture between two slices of a step, or None."""
        if self._page.is_closed():
            return None
        self._animations(0)  # they would otherwise run on while the picture is taken
        try:
            thumb = self._capture_thumb(*self.game.viewport, width)
        finally:
            self._animations(1)
        return watch.Picture(*thumb) if thumb and any(thumb[2]) else None

    def _capture_thumb(self, width, height, most=DIFF_MAX_WIDTH):
        if self._cdp is None or width <= 0 or height <= 0:
            return None
        scale = min(1.0, most / width)
        try:
            reply = self._cdp.send("Page.captureScreenshot", {
                "format": "png",
                "clip": {"x": 0, "y": 0, "width": width, "height": height, "scale": scale},
            })
            return capture.decode_png_rgb(base64.b64decode(reply["data"]))
        except Exception:
            return None

    def _send_look(self, dx, dy):
        return self._any_frame(LOOK_SCRIPT, [dx, dy])

    def _any_frame(self, script, given=None):
        """Whether script answers yes in some frame, trying first the one that last did. Many sites keep the
        game in an iframe."""
        for frame in sorted(self._page.frames, key=lambda frame: frame is not self._yes):
            try:
                if frame.evaluate(script, given):
                    self._yes = frame
                    return True
            except Exception:  # a frame on its way out; if it is the whole page, what comes next says so
                pass
        return False

    def _animations(self, rate):
        """CSS animations and transitions are not on the page's clock: stop them between steps."""
        try:
            self._cdp.send("Animation.setPlaybackRate", {"playbackRate": rate})
        except Exception:  # an older or odd page; the clock still holds everything else
            pass

    def _gather(self):
        """What the page said since the last turn, for the agent, marked as the page's."""
        lines = []
        if self._messages:
            more = f" (and {self._dropped} more)" if self._dropped else ""
            lines.append(f"Console errors{more}:")
            lines.extend(f"- {message}" for message in self._messages)
        if self._dialogs:
            lines.append("Dialogs it opened, which were dismissed:")
            lines.extend(f"- {text}" for text in self._dialogs)
        refused, failed = self._gate.take()  # what the request filter did not see
        for address, count in refused.items():
            self._blocked[address] = self._blocked.get(address, 0) + count
        if failed:
            lines.append(_unreached(failed))
        if self._blocked:
            listed = ", ".join(f"{origin} ({count})" for origin, count in self._blocked.items())
            lines.append(f"Requests refused, to origins not in games.json: {listed}")
        state = None
        if not self._page.is_closed():
            try:
                state = self._page.evaluate(STATE_SCRIPT, 2 * MAX_STATE)
            except Exception as error:
                lines.append(f"joshuaState() could not be read: {_clip(str(error), MAX_MESSAGE)}")
        if state is not None:
            lines.append(f"joshuaState(): {_clip(state, MAX_STATE)}")
        self._messages, self._dropped, self._dialogs, self._blocked = [], 0, [], {}
        return "\n".join(lines) or None

    def _shut(self):
        try:
            if self._context:
                self._context.close()
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()

    # -- events, on the worker while it waits on Playwright -----------------------

    def _note(self, text):
        if len(self._messages) < MAX_MESSAGES:
            self._messages.append(_clip(text, MAX_MESSAGE))
        else:
            self._dropped += 1

    def _console(self, message):
        if message.type in ("error", "assert") and "ERR_BLOCKED_BY_CLIENT" not in message.text:
            self._note(message.text)  # refused requests are listed on their own

    def _page_error(self, error):
        self._note(f"uncaught {error.name or 'error'}: {error.message}")

    def _thrown(self, error):
        """An exception the page's code threw while the clock ran it: the page's, not the browser's.

        Told apart by type, never by wording, which the page chooses. Whatever a page throws, even an error
        it calls TimeoutError, arrives as Playwright's plain Error; its own failures are subclasses of that.
        """
        from playwright.sync_api import Error as PlaywrightError

        text = getattr(error, "message", "")
        if (self._dead or self._page.is_closed() or type(error) is not PlaywrightError
                or not text.startswith("Clock.")):
            return False
        text = text.split(": ", 1)[-1]
        self._note("uncaught, in a timer or animation frame: " + text.split(" at ClockController")[0])
        return True

    def _worker_started(self, worker):
        self._unheld = True

    def _crashed(self, page):
        self._dead = self._dead or "the page crashed (it may have run out of memory)"

    def _dialog(self, dialog):
        if len(self._dialogs) < MAX_MESSAGES:
            self._dialogs.append(_clip(f"{dialog.type}: {dialog.message}", MAX_MESSAGE))
        dialog.dismiss()

    def _new_page(self, page):
        if page is not self._page and self._page is not None:
            page.close()  # popups and new windows: the game has one page

    def _request_started(self, request):
        self._inflight += 1

    def _request_ended(self, request):
        self._inflight = max(0, self._inflight - 1)

    def _route(self, route):
        if request_allowed(route.request.url, self.game.origins):
            route.fallback()
        else:
            self._refused(route.request.url)
            route.abort("blockedbyclient")

    def _route_socket(self, socket):
        if request_allowed(socket.url, self.game.origins):
            socket.connect_to_server()
        else:
            self._refused(socket.url)
            socket.close()

    def _refused(self, url):
        scheme = url.split(":", 1)[0].lower()
        try:
            origin = config.origin_of({"ws": "http", "wss": "https"}.get(scheme, scheme) + url[len(scheme):],
                                      "address")
            origin = scheme + origin[origin.index(":"):]
        except (JoshuaError, ValueError):
            origin = scheme + ":"
        self._blocked[origin] = self._blocked.get(origin, 0) + 1

    # -- the browser's processes, from any thread ---------------------------------

    def _processes(self):
        listing = proctree.table()
        found = [pid for root in self._roots for pid in proctree.descendants(root, listing)]
        for pid in found:
            if pid not in self._seen:
                self._seen[pid] = proctree.started(pid, listing)
        return found

    def _sweep(self):
        """Stop any browser process that outlived its parent, which the tree no longer reaches."""
        deadline = time.monotonic() + 5
        while True:
            listing = proctree.table()
            left = [pid for pid, born in list(self._seen.items())
                    if pid in listing and born is not None and proctree.started(pid, listing) == born]
            if not left or time.monotonic() > deadline:
                break
            time.sleep(0.2)  # give the browser a moment to finish exiting on its own
        for pid in left:
            proctree.kill(pid)

    def _kill(self):
        """Stop Chromium. Playwright's driver is left to notice and fail the call that is waiting on it."""
        for pid in reversed(self._processes()):
            proctree.kill(pid)

    def _watch(self):
        """Stop a browser that uses more memory than the game is allowed, or notice one that exited."""
        limit = self.game.memory_mb * 2 ** 20
        while not self._watching.wait(WATCH_SECONDS):
            pids = self._processes()
            if not pids:
                if self._launched and not self._closed and self._dead is None:
                    self._dead = "the browser exited"
                continue
            used = sum(proctree.memory(pid) for pid in pids)
            self.peak_mb = max(self.peak_mb, used // 2 ** 20)
            if used > limit and self._dead is None and not self._closed:
                self._dead = (f"the browser used {used // 2 ** 20} MB, more than the {self.game.memory_mb} MB"
                              " allowed (memory_mb in games.json), so it was stopped")
                for pid in reversed(pids):
                    proctree.kill(pid)


def _unreached(failed):
    listed = "; ".join(f"{address} ({why})" for address, why in failed.items())
    return f"Allowed addresses that could not be reached: {_clip(listed, 2 * MAX_MESSAGE)}"


def _check_sandbox():
    if sys.platform != "win32" and os.geteuid() == 0 and os.environ.get(NO_SANDBOX) != "1":
        raise JoshuaError("Joshua is running as root, where Chromium's sandbox cannot work. Run it as an"
                          " ordinary user. If this machine is itself a throwaway sandbox (a container or VM), the"
                          f" user can set {NO_SANDBOX}=1 to run Chromium without its sandbox.")


def _launch_failure(error):
    text = getattr(error, "message", None) or str(error)
    if "Executable doesn't exist" in text:
        return ("Playwright's Chromium is not installed: python -m playwright install chromium --only-shell"
                " (on Debian or Ubuntu, install libatomic1 first and add --with-deps)")
    if "sandbox" in text.lower():
        return ("Chromium could not start its sandbox on this machine (often: user namespaces are restricted)."
                f" If this machine is itself a throwaway sandbox, the user can set {NO_SANDBOX}=1. Details: "
                + _clip(text, 300))
    return f"the browser did not start: {_clip(text, 500)}"
