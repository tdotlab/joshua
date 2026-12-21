"""Playing a timeline of keyboard and mouse input into the focused game."""

import ctypes
import time
from ctypes import wintypes as w

from . import JoshuaError
from . import win32 as api
from .timeline import KEYS, VIRTUAL_KEYS, notches

_SLICE = 0.01


class UserActivity:
    """Tells the user's own input apart from ours, using the system's last-input time."""

    def __init__(self):
        self._ours = None

    def mark(self):
        self._ours = api.GetTickCount()

    def idle_ms(self):
        """Milliseconds since input we did not send, or None if the latest input was ours."""
        info = api.LASTINPUTINFO(ctypes.sizeof(api.LASTINPUTINFO), 0)
        if not api.GetLastInputInfo(ctypes.byref(info)):
            return 0
        if self._ours is not None:
            newer = (info.dwTime - self._ours) & 0xFFFFFFFF
            if newer <= 50 or newer >= 0x80000000:
                return None
        return (api.GetTickCount() - info.dwTime) & 0xFFFFFFFF


class _PartialInput(JoshuaError):
    def __init__(self, sent):
        super().__init__("Windows blocked the input; is the game running as administrator?")
        self.sent = sent


def _send(*events):
    array = (api.INPUT * len(events))(*events)
    sent = api.SendInput(len(events), array, ctypes.sizeof(api.INPUT))
    if sent != len(events):
        raise _PartialInput(sent)


def key_event(name, down):
    scan, extended = KEYS[name]
    virtual = VIRTUAL_KEYS.get(name, 0)
    flags = 0 if virtual else api.KEYEVENTF_SCANCODE
    if extended:
        flags |= api.KEYEVENTF_EXTENDEDKEY
    if not down:
        flags |= api.KEYEVENTF_KEYUP
    event = api.INPUT(type=api.INPUT_KEYBOARD)
    event.ki = api.KEYBDINPUT(virtual, scan, flags, 0, 0)
    return event


def mouse_event(flags, dx=0, dy=0, data=0):
    event = api.INPUT(type=api.INPUT_MOUSE)
    event.mi = api.MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return event


def unicode_events(text):
    """KEYEVENTF_UNICODE down/up pairs for UTF-16 code units without touching the clipboard."""
    encoded = text.encode("utf-16-le")
    events = []
    for i in range(0, len(encoded), 2):
        code = int.from_bytes(encoded[i:i + 2], "little")
        down = api.INPUT(type=api.INPUT_KEYBOARD)
        down.ki = api.KEYBDINPUT(0, code, api.KEYEVENTF_UNICODE, 0, 0)
        up = api.INPUT(type=api.INPUT_KEYBOARD)
        up.ki = api.KEYBDINPUT(0, code, api.KEYEVENTF_UNICODE | api.KEYEVENTF_KEYUP, 0, 0)
        events.extend((down, up))
    return events


def nudge(activity):
    """Send an empty mouse event: no effect anywhere, but it counts as our input."""
    _send(mouse_event(0))
    activity.mark()


def abort_requested():
    return all(api.GetAsyncKeyState(key) & 0x8000
               for key in (api.VK_CONTROL, api.VK_MENU, api.VK_F12))


class Player:
    """Sends input while a guard confirms that the game still has the floor."""

    def __init__(self, activity, guard, to_screen, over_game):
        self._activity = activity
        self._guard = guard          # () -> reason to stop, or None
        self._to_screen = to_screen  # (x, y) in screenshot pixels -> screen pixels
        self._over_game = over_game  # () -> whether the pointer is over the game
        self._keys = []
        self._buttons = []
        self.sent_any = False
        self._ended = False  # by the watcher

    def _emit(self, *events):
        try:
            _send(*events)
        except _PartialInput as error:
            if error.sent:
                self.sent_any = True
                self._activity.mark()
            raise
        self.sent_any = True
        self._activity.mark()

    def _release(self, keys, buttons):
        """Attempt each release independently, then report the first failure."""
        events = [(button, self._buttons, mouse_event(api.MOUSE_BUTTON_FLAGS[button][1])) for button in buttons]
        events += [(name, self._keys, key_event(name, False)) for name in keys]
        failed = None
        for item, held, event in events:
            try:
                self._emit(event)
            except Exception as error:
                failed = failed or error
            held.remove(item)  # tried once; repeating a refused release would not help
        if failed:
            raise failed

    def release_all(self):
        self._release(list(reversed(self._keys)), list(self._buttons))

    def _begin(self, segment):
        self._release([k for k in self._keys if k not in segment.keys],
                      [b for b in self._buttons if b not in segment.buttons])
        if segment.mouse_to is not None:
            point = self._to_screen(segment.mouse_to)
            if not api.SetCursorPos(*point):
                raise JoshuaError("could not move the mouse cursor to the requested pixel")
            # A real movement event, for games that ignore cursor warps.
            self._emit(mouse_event(api.MOUSEEVENTF_MOVE, 0, 0))
        if segment.scroll is not None:
            dx, dy = segment.scroll
            if (dx or dy) and not self._over_game():
                raise JoshuaError("the mouse pointer is not over the game, so no scroll was sent;"
                                  " set mouse_to first")
            turns = []
            for right, down in notches(segment.scroll):
                if down:  # positive is down for Joshua, as in a browser, but up for Windows
                    turns.append(mouse_event(api.MOUSEEVENTF_WHEEL, data=-down * api.WHEEL_DELTA))
                if right:
                    turns.append(mouse_event(api.MOUSEEVENTF_HWHEEL, data=right * api.WHEEL_DELTA))
            if turns:
                self._emit(*turns)
        if segment.type_text:
            evs = unicode_events(segment.type_text)
            if evs:
                try:
                    self._emit(*evs)
                except _PartialInput as error:
                    # A prefix ending in a Unicode down needs its matching up.
                    # Windows may refuse this attempt too; preserve the original failure.
                    if error.sent % 2 and error.sent < len(evs):
                        try:
                            self._emit(evs[error.sent])
                        except Exception:
                            pass
                    raise
        for name in segment.keys:
            if name not in self._keys:
                self._emit(key_event(name, True))
                self._keys.append(name)
        for button in segment.buttons:
            if button not in self._buttons:
                if not self._over_game():
                    raise JoshuaError("the mouse pointer is not over the game, so no button was pressed;"
                                           " set mouse_to first")
                self._emit(mouse_event(api.MOUSE_BUTTON_FLAGS[button][0]))
                self._buttons.append(button)

    def play(self, segments, watch=None):
        """Play the segments. Returns (milliseconds played, reason it stopped early or None).

        watch, if given, is called as they play and may end them, which is not a reason (see watch.py).
        Input that cannot be sent is a reason too: by then the game has been running, so the caller has to
        go on and show what happened. Held input is released on every path on a best-effort basis; Windows
        may refuse a release.
        """
        self._ended = False
        started = time.perf_counter()
        reason = None
        try:
            for index, segment in enumerate(segments):
                reason = self._guard()
                if reason:
                    break
                self._begin(segment)
                reason = self._hold(index, segment, watch)
                if reason or self._ended:
                    break
        except JoshuaError as error:
            reason = str(error)
        finally:
            played = round((time.perf_counter() - started) * 1000)
            try:
                self.release_all()
            except JoshuaError as error:
                held = f"a key or button may still be held down ({error})"
                reason = f"{reason}; also, {held}" if reason else held
        return played, reason

    def _hold(self, index, segment, watch):
        begin = time.perf_counter()
        length = segment.ms / 1000
        sent_x = sent_y = 0
        while True:
            reason = self._guard()
            if reason:
                return reason
            progress = min(1.0, (time.perf_counter() - begin) / length)
            if segment.mouse_move:
                # Spread relative motion over the segment, as a hand would.
                want_x = round(segment.mouse_move[0] * progress)
                want_y = round(segment.mouse_move[1] * progress)
                if want_x != sent_x or want_y != sent_y:
                    self._emit(mouse_event(api.MOUSEEVENTF_MOVE, want_x - sent_x, want_y - sent_y))
                    sent_x, sent_y = want_x, want_y
            if progress >= 1.0:
                return None
            if watch:
                at = (time.perf_counter() - begin) * 1000
                if watch(index, segment, at, segment.ms - at):
                    self._ended = True
                    return None
            time.sleep(min(_SLICE, max(0.0, length - (time.perf_counter() - begin))))


def pointer():
    point = w.POINT()
    api.GetCursorPos(ctypes.byref(point))
    return point
