"""One game being played: held still between steps, running only while input plays."""

import math
import time

from . import JoshuaError
from . import capture, hold, keyboard, leftpaused, process, timeline, trial, watch, window
from . import win32 as api
from .result import Result

IDLE_BEFORE_TAKING_FOCUS_MS = 2000
IDLE_WAIT_SECONDS = 15
COMPOSE_SECONDS = 0.08
FOCUS_SETTLE_SECONDS = 0.5  # coming forward redraws the game, which must not pass for movement
STEAM_WAIT_SECONDS = 240  # Steam, then perhaps a publisher's launcher, then the game
STEAM_POLL_SECONDS = 1
CLOSE_SECONDS = 20  # for a game asked to close, which may be saving, before it is ended

# A pause screen may fade in: the picture has this long after pausing to hold still before a warning.
STILL_WITHIN_MS = 1000

CONTINUED = ("an earlier session left this game paused, but it does not show that pause screen now, so someone has"
             " probably continued it and Joshua took it to be running. If this screenshot shows the game paused,"
             " call repause.")


def still_running(change):
    left, top, right, bottom = change.box
    covered = 100 * (right - left) * (bottom - top) / change.total
    area = "under 1%" if covered < 1 else f"{covered:.0f}%"
    return (f"the picture kept changing for {STILL_WITHIN_MS / 1000:g} s after the game was paused"
            f" ({capture.describe(change)}, a box covering {area} of the picture), so it may still be running."
            " Judge by the box, not the pixel count: if it covers much of the picture, the game is probably"
            " still running, even when few pixels changed, so call repause. If it is one small area, such as a"
            " performance overlay or a clock, the game is probably paused: do not call repause, and tell the"
            " user, who can leave that area out with ignore_areas in games.json.")


class Session:
    def __init__(self, game, proc, launched):
        self.game = game
        self.process = proc
        self.launched = launched
        self.frame = None
        self._skip_change = False
        self._paused_view = None  # a small picture of the game as last paused
        self.hwnd = None
        self.appeared = None  # when the window of a game started here first showed
        self.activity = keyboard.UserActivity()
        self.hold = hold.for_game(game, proc)
        self._unwanted = False  # see stop_playing

    # -- starting and stopping -------------------------------------------------

    @staticmethod
    def _start_through_steam(game):
        """Ask Steam for the game, and return its process id once it shows a window."""
        process.open_steam(game.steam_appid)
        deadline = time.monotonic() + STEAM_WAIT_SECONDS
        while time.monotonic() < deadline:
            # A launcher may start the program more than once; the one with a window is the game.
            showing = [pid for pid in process.find_running(game.exe) if window.find(pid, game.window_title)]
            if len(showing) == 1:
                return showing[0]
            time.sleep(STEAM_POLL_SECONDS)
        raise JoshuaError(f"Steam was asked to start {game.name}, but no window from {game.exe.name} appeared"
                          f" within {STEAM_WAIT_SECONDS} s. It may still be loading, or Steam or the game's"
                          " launcher may be waiting for the user (sign-in, update, terms). Ask them to check,"
                          " then call start_game again. Do not retry in a loop.")

    @classmethod
    def start(cls, game, settle_ms=500):
        if not game.exe.is_file():
            raise JoshuaError(f"{game.exe} does not exist; fix games.json")
        running = process.find_running(game.exe)
        if len(running) > 1:
            raise JoshuaError(f"{len(running)} copies of {game.name} are running; close all but one")
        launched = not running
        through_steam = launched and game.steam_appid is not None
        if through_steam:
            pid = cls._start_through_steam(game)
        elif launched:
            if not game.launch:
                raise JoshuaError(f"{game.name} is attach-only: ask the user to start it, then try again")
            pid = process.launch(game.exe, game.args, game.cwd)
        else:
            pid = running[0]
        proc = None
        try:
            proc = process.GameProcess(pid, freezable=game.hold == "freeze")
            session = cls(game, proc, launched)
            session._wait_for_window()
            if launched:
                session.appeared = time.monotonic()
                time.sleep(game.startup_ms / 1000)
            doubt = None if launched else session._recall_pause()
            result = session.step([], settle_ms=settle_ms)
            if doubt and result.state != "exited":
                result.warning = " Also: ".join(filter(None, (doubt, result.warning)))
        except BaseException as error:
            # A launch that failed should not leave an orphaned game behind. A game that
            # came through Steam was slow to start and can be attached to, so it stays.
            if launched and not through_steam:
                try:
                    if proc:
                        proc.terminate()  # through the handle held: a pid can be reused, a handle cannot
                    else:
                        process.kill(pid)
                except Exception:
                    pass  # the original failure is the one to report
            if proc:
                proc.close()
            if through_steam and isinstance(error, JoshuaError):
                raise JoshuaError(f"{error} {game.name} was left running; call start_game again to attach to"
                                  " it.") from None
            raise
        return session, result

    def _wait_for_window(self, patience=20):
        deadline = time.monotonic() + patience
        while time.monotonic() < deadline:
            if not self.process.alive():
                raise JoshuaError("the game exited while starting. Games that a launcher starts need"
                                  " \"steam_appid\" or \"launch\": false in games.json.")
            self.hwnd = window.find(self.process.pid, self.game.window_title)
            if self.hwnd:
                return
            time.sleep(0.1)
        raise JoshuaError("the game opened no visible window")

    def _recall_pause(self):
        """For a game attached to: find out whether an earlier session left it paused.

        Returns what to tell the agent if one did but the game looks different now, else None.
        """
        if self.hold.kind != "pause_key":
            return None
        left = leftpaused.read(self.process.pid, self.process.started())
        if left is None:
            return None
        self._wait_until_idle()
        self._focus()
        time.sleep(FOCUS_SETTLE_SECONDS)
        if not leftpaused.still_shown(left, self._glance(leftpaused.WIDTH)):
            return CONTINUED
        self.hold.repaused()
        return None

    def _note_pause(self):
        """Leave word for the next session of whether the game is paused, and how that looks."""
        if self.hold.kind != "pause_key":
            return
        paused = self.hold.state() == "paused"
        if paused:
            self._paused_view = self._glance(leftpaused.WIDTH) or self._paused_view
        leftpaused.write(self.process.pid, self.process.started(), self._paused_view if paused else None)

    def _leave_open(self):
        """Let go of a game that stays open, and say how it was left."""
        self._note_pause()  # again: a pause screen that fades in has settled by now
        self.process.close()
        return self.hold.letting_go()

    def close(self, close_game=False):
        """Let go of the game, leaving it running (or paused) unless asked to close it."""
        if not self.process.alive():
            self.process.close()
            return "the game had already exited"
        if close_game and not self.launched:
            return ("the game was already running when this session began, so it was left open:"
                    f" {self._leave_open()}")
        if close_game:
            self.process.thaw()
            self.hwnd = window.find(self.process.pid, self.game.window_title) or self.hwnd
            if self.hwnd:
                api.PostMessageW(self.hwnd, api.WM_CLOSE, 0, 0)
            deadline = time.monotonic() + CLOSE_SECONDS
            while self.process.alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            forced = self.process.alive()
            if forced:
                self.process.terminate()
            self.process.close()
            if forced:
                return (f"the game did not close within {CLOSE_SECONDS} s of being asked to, so it was ended; what it"
                        " had not saved is lost")
            return "the game closed"
        return self._leave_open()

    # -- playing ---------------------------------------------------------------

    def _guard(self):
        if keyboard.abort_requested():
            return "the user pressed Ctrl+Alt+F12"
        if not self.process.alive():
            return "the game exited"
        if not window.is_foreground(self.process.pid):
            return "the game lost focus (the user or another window took over)"
        return None

    def stop_playing(self):
        """Have the agent's input end now, called from another thread when nobody waits for the step."""
        self._unwanted = True

    def _guard_input(self):
        """_guard for the agent's input, which stop_playing ends. The pause key that follows is still sent."""
        return "the agent disconnected" if self._unwanted else self._guard()

    def _to_screen(self, point):
        area = window.client_area(self.hwnd)
        if not area:
            raise JoshuaError("the game window has no visible area, so mouse_to has nowhere to go")
        x, y = point  # inside the screenshot: step() checked before playing anything
        left, top, width, height = area
        return (left + round((x + 0.5) * width / self.frame.width - 0.5),
                top + round((y + 0.5) * height / self.frame.height - 0.5))

    def _over_game(self):
        hit = api.WindowFromPoint(keyboard.pointer())
        return bool(hit) and window.owner(hit) == self.process.pid

    def _player(self, guard=None):
        return keyboard.Player(self.activity, guard or self._guard, self._to_screen, self._over_game)

    def _wait_until_idle(self):
        """Do not take the screen from someone using it. The game is still held while this waits."""
        if window.is_foreground(self.process.pid):
            return
        deadline = time.monotonic() + IDLE_WAIT_SECONDS
        while True:
            idle = self.activity.idle_ms()
            if idle is None or idle >= IDLE_BEFORE_TAKING_FOCUS_MS:
                return
            if time.monotonic() > deadline:
                raise JoshuaError("the user is using the computer, so the game was not brought forward."
                                       " Try again later, or ask them to click the game window.")
            time.sleep(0.1)

    def _focus(self):
        if window.is_foreground(self.process.pid):
            return
        if not window.focus(self.hwnd, self.process.pid, lambda: keyboard.nudge(self.activity)):
            raise JoshuaError("Windows would not bring the game forward. Ask the user to click the game"
                                   " window, then try again.")

    def _press(self, keys, ms):
        """Press keys together in the focused game for ms.

        Returns (whether anything was pressed, why it stopped early or None).
        """
        player = self._player()
        _, problem = player.play([timeline.Segment(ms=ms, keys=tuple(keys))])
        return player.sent_any, problem

    def _tap(self, keys):
        """Press the pause or resume keys, then give the game time to react. Returns what _press does."""
        pressed, problem = self._press(keys, self.game.pause_ms)
        if pressed:
            time.sleep(self.game.pause_ms / 1000)
        return pressed, problem

    def step(self, segments, settle_ms=100, watcher=None):
        """Let the game run, play the segments, hold it still again and photograph it.

        Input that cannot be played is refused with a JoshuaError before the game runs. What goes wrong
        after that is told in the Result, with how far the step got.

        watcher, from watch.py, sees small pictures of the game as the segments play.
        """
        if not self.process.alive():
            raise JoshuaError("the game is no longer running")
        self.hold.check(segments)
        if any(segment.mouse_to for segment in segments):
            if not self.frame:
                raise JoshuaError("take a screenshot before using mouse_to")
            timeline.check_points(segments, self.frame.width, self.frame.height)
        previous = self.frame
        self.hwnd = window.find(self.process.pid, self.game.window_title) or self.hwnd
        self._wait_until_idle()
        played, stopped, hidden, frame = 0, None, None, None
        self.hold.wake()
        try:
            self._focus()
            stopped = self.hold.resume(self._tap)
            if watcher and not stopped:
                # Only now: before this the pause screen is showing, or the game is suspended, and what a
                # region looked like then would make the game coming back count as a change in it.
                watcher.begin(self._glance)
            if segments and not stopped:
                played, stopped = self._player(self._guard_input).play(segments, watcher)
            # Let the game notice the releases and draw the result.
            time.sleep(settle_ms / 1000)
            if self.process.alive() and window.is_foreground(self.process.pid):
                # Hit-testing needs the game running, so it happens before holding.
                hidden = self._covered()
                if not hidden and self.hold.capture_first:
                    frame, hidden = self._photograph()
            elif self.hold.capture_first:
                hidden = "the game is not in front"
        finally:
            # Held on every path, so a failed step never leaves the game running if that can be helped.
            warning = self.hold.hold(self._tap)
        ran = self.hold.ran_ms()
        if not self.process.alive():
            # A dying game loses its window first, so any earlier reason for stopping is misleading.
            return Result(None, played, ran, "the game exited", "the game exited", "exited")
        if not hidden and not self.hold.capture_first:
            time.sleep(COMPOSE_SECONDS)
            frame, hidden = self._photograph()
        if not hidden and not warning:
            warning, newer = self._check_still(frame)
            if newer:
                frame = newer
        self._note_pause()
        skip_change, self._skip_change = self._skip_change, False
        changed = (capture.visual_change(previous, frame, self.game.ignore_areas)
                   if previous and frame and not skip_change else None)
        age = None
        if self.hold.kind == "none" and self.appeared is not None:
            age = round(time.monotonic() - self.appeared)
        return Result(frame, played, ran, stopped, hidden, self.hold.state(), warning, age, changed=changed)

    def try_pause(self, pause_key, resume_key, pause_ms, watch_ms):
        """For setting up an unheld game: see whether a key pauses it. Returns a trial.Trial."""
        if self.hold.kind != "none":
            raise JoshuaError("try_pause is for setting up a game listed with \"hold\": \"none\". This one is"
                              " already held; the user can change that in games.json.")
        if not self.process.alive():
            raise JoshuaError("the game is no longer running")
        self.hwnd = window.find(self.process.pid, self.game.window_title) or self.hwnd
        self._wait_until_idle()
        self._focus()
        time.sleep(FOCUS_SETTLE_SECONDS)
        return trial.run(self._look_while_running, lambda keys: self._press(keys, pause_ms), self._guard,
                         pause_key, resume_key, watch_ms, ignore=self.game.ignore_areas)

    def repause(self):
        """Press the pause key once more, for a toggle that got out of step with the game.

        Returns (whether it was pressed, Result).
        """
        if self.hold.kind != "pause_key":
            raise JoshuaError("repause only applies to games held with their own pause key")
        if not self.process.alive():
            raise JoshuaError("the game is no longer running")
        self.hwnd = window.find(self.process.pid, self.game.window_title) or self.hwnd
        self._wait_until_idle()
        self._focus()
        pressed, problem = self._tap(self.hold.pause_keys)
        if not pressed:
            return False, Result(None, 0, 0, None, problem, self.hold.state())
        self.hold.repaused()
        time.sleep(COMPOSE_SECONDS)
        frame, hidden = self._photograph()
        warning = f"the pause key may not have registered ({problem})" if problem else None
        if not hidden and not warning:
            warning, newer = self._check_still(frame)
            frame = newer or frame
        self._note_pause()
        if self.hold.capture_first and frame is not None:
            # repause saves the pause menu in self.frame, so the next live step must not diff against it.
            self._skip_change = True
        return True, Result(frame, 0, 0, None, hidden, self.hold.state(), warning)

    def _check_still(self, shown):
        """For a paused game, see that the picture comes to rest. Returns (warning, newer frame).

        Pictures a pause_ms apart are compared until two match, so a pause screen that fades in is
        not mistaken for a running game; only a picture still changing after STILL_WITHIN_MS warns.
        """
        if not (self.hold.check_motion and self.hold.state() == "paused"):
            return None, None
        keep = not self.hold.capture_first
        if not keep:
            # The frame shown was taken before pausing, so it cannot be one of the pair.
            shown, problem = self._photograph(keep=False)
            if problem:
                return None, None
        if shown is None:
            return None, None
        deadline = time.monotonic() + STILL_WITHIN_MS / 1000
        moved = None
        while True:
            time.sleep(self.hold.ms / 1000)
            later, problem = self._photograph(keep=keep)
            if problem:
                return None, None
            change = capture.difference(shown, later, self.game.ignore_areas)
            if change is None:
                # At rest. A picture taken after pausing shows the settled one, not one mid-fade.
                return None, (later if keep and moved else None)
            moved = capture.merge(moved, change)
            if time.monotonic() >= deadline:
                return still_running(moved), (later if keep else None)
            shown = later

    def _obstruction(self, area=None):
        if not window.is_foreground(self.process.pid):
            return "the game is not in front"
        cover = window.window_above(self.hwnd, self.process.pid, area=area)
        return f"the game is not fully visible: {cover}" if cover else None

    def _covered(self):
        """The hit-test half of the check, which needs the game's process running."""
        cover = window.window_at_points(self.hwnd, self.process.pid)
        return f"the game is not fully visible: {cover}" if cover else None

    def _look_while_running(self):
        """A photograph with both checks, for a game that is never held. Returns (frame, problem)."""
        if window.is_foreground(self.process.pid):
            problem = self._covered()
            if problem:
                return None, problem
        return self._photograph()

    def _glance(self, width):
        """A small picture while the game runs, with the same checks as _look_while_running, or None."""
        try:
            area = window.client_area(self.hwnd)
            if not area or area[2] <= 0 or area[3] <= 0 or self._obstruction(area) or self._covered():
                return None
            wide, high, rgb = capture.grab_rgb(*area, max_width=width, dpi=window.dpi(self.hwnd))
            if self._obstruction(area) or not any(rgb):  # black: it cannot be captured, or is loading
                return None
        except JoshuaError:
            return None
        scale = wide / capture.scaled_size(area[2], area[3], self.game.max_width)[0]
        ignore = tuple((math.floor(l * scale), math.floor(t * scale), math.ceil(r * scale), math.ceil(b * scale))
                       for l, t, r, b in self.game.ignore_areas)
        return watch.Picture(wide, high, rgb, ignore)

    def _photograph(self, keep=True):
        """Capture the game's area, only if nothing else can be in the picture."""
        area = window.client_area(self.hwnd)
        if not area or area[2] <= 0 or area[3] <= 0:
            return None, "the game window has no visible area"
        problem = self._obstruction(area)
        if problem:
            return None, problem
        try:
            frame = capture.grab(*area, max_width=self.game.max_width,
                                 dpi=window.dpi(self.hwnd), detail=keep)
        except JoshuaError as error:
            return None, str(error)  # not raised: what the step did still has to be told
        # Something may have popped up or moved while the picture was being taken.
        problem = self._obstruction(area)
        if problem:
            return None, problem
        if keep:
            self.frame = frame
        return frame, None
