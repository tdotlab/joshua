"""The input language an agent speaks: a list of timed segments."""

import math
from dataclasses import dataclass

from . import JoshuaError

MAX_SEGMENTS = 60
MAX_TOTAL_MS = 15000

# name -> (scan code, needs the extended-key flag)
KEYS = {
    "esc": (0x01, False), "1": (0x02, False), "2": (0x03, False), "3": (0x04, False),
    "4": (0x05, False), "5": (0x06, False), "6": (0x07, False), "7": (0x08, False),
    "8": (0x09, False), "9": (0x0A, False), "0": (0x0B, False), "minus": (0x0C, False),
    "equals": (0x0D, False), "backspace": (0x0E, False), "tab": (0x0F, False),
    **{letter: (code, False) for letter, code in zip("qwertyuiop", range(0x10, 0x1A))},
    "leftbracket": (0x1A, False), "rightbracket": (0x1B, False), "enter": (0x1C, False),
    "ctrl": (0x1D, False),
    **{letter: (code, False) for letter, code in zip("asdfghjkl", range(0x1E, 0x27))},
    "semicolon": (0x27, False), "apostrophe": (0x28, False), "grave": (0x29, False),
    "shift": (0x2A, False), "backslash": (0x2B, False),
    **{letter: (code, False) for letter, code in zip("zxcvbnm", range(0x2C, 0x33))},
    "comma": (0x33, False), "period": (0x34, False), "slash": (0x35, False),
    "rightshift": (0x36, False), "numpad_multiply": (0x37, False), "alt": (0x38, False),
    "space": (0x39, False), "capslock": (0x3A, False),
    **{f"f{n}": (0x3A + n, False) for n in range(1, 11)},
    "numpad7": (0x47, False), "numpad8": (0x48, False), "numpad9": (0x49, False),
    "numpad_subtract": (0x4A, False), "numpad4": (0x4B, False), "numpad5": (0x4C, False),
    "numpad6": (0x4D, False), "numpad_add": (0x4E, False), "numpad1": (0x4F, False),
    "numpad2": (0x50, False), "numpad3": (0x51, False), "numpad0": (0x52, False),
    "numpad_decimal": (0x53, False), "f11": (0x57, False), "f12": (0x58, False),
    "numpad_enter": (0x1C, True), "rightctrl": (0x1D, True), "numpad_divide": (0x35, True),
    "rightalt": (0x38, True), "home": (0x47, True), "up": (0x48, True), "pageup": (0x49, True),
    "left": (0x4B, True), "right": (0x4D, True), "end": (0x4F, True), "down": (0x50, True),
    "pagedown": (0x51, True), "insert": (0x52, True), "delete": (0x53, True),
    "pause": (0x45, False),
}

# Keys Windows only understands by virtual-key code: Pause's hardware sequence has
# no single scan code, and 0x45 on its own reads as Num Lock.
VIRTUAL_KEYS = {"pause": 0x13}

# Other spellings agents reach for, as the names above.
ALIASES = {
    "escape": "esc",
    "return": "enter",
    "spacebar": "space",
    "control": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "rightctrl",
    "lshift": "shift",
    "rshift": "rightshift",
    "lalt": "alt",
    "ralt": "rightalt",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "del": "delete",
    "ins": "insert",
}

# The characters that keys type, besides letters and digits, and what Shift makes of them on a US keyboard.
TYPED = {
    "space": " ", "tab": "\t", "enter": "\n", "minus": "-", "equals": "=", "leftbracket": "[", "rightbracket": "]",
    "semicolon": ";", "apostrophe": "'", "grave": "`", "backslash": "\\", "comma": ",", "period": ".", "slash": "/",
    "numpad_enter": "\n", "numpad_multiply": "*", "numpad_subtract": "-", "numpad_add": "+", "numpad_decimal": ".",
    "numpad_divide": "/", **{f"numpad{n}": str(n) for n in range(10)},
}
_SHIFTED = dict(zip("1234567890-=[];'`\\,./", "!@#$%^&*()_+{}:\"~|<>?"))
MODIFIERS = {"shift", "rightshift", "ctrl", "rightctrl", "alt", "rightalt"}

# Combinations that would leave the game for the desktop, or trip the abort chord.
_ALT = {"alt", "rightalt"}
_CTRL = {"ctrl", "rightctrl"}
_FORBIDDEN = ((_ALT, {"tab"}), (_ALT, {"esc"}), (_CTRL, {"esc"}), (_ALT, {"space"}), (_ALT, {"enter", "numpad_enter"}))
BUTTONS = ("left", "right", "middle")
MAX_TURN = 360
MAX_PICTURES = 3         # segments of one step that may ask for a picture
MAX_SCROLL = 30          # notches of the wheel in a single segment
MAX_TEXT = 200           # characters in a single type_text segment
VIEW_DEGREES = 90        # a common field of view, for a game whose own has not been measured
UNCALIBRATED = ("turning by degrees needs this game's degrees_per_100px in games.json. Use mouse_move instead: measure"
                " how far [100, 0] turns the view, against a compass or by counting them in a full turn, and tell"
                " the user the number so they can add it.")


@dataclass(frozen=True)
class Segment:
    ms: int
    keys: tuple = ()
    buttons: tuple = ()
    mouse_to: tuple | None = None
    mouse_move: tuple | None = None
    scroll: tuple | None = None  # (right, down) in notches of the wheel
    type_text: str = ""
    picture: bool = False  # the agent wants to see the end of this segment


def _names(value, allowed, field, index):
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise JoshuaError(f"segment {index}: {field} must be a list of names")
    names = []
    for item in value:
        name = item.strip().lower()
        name = ALIASES.get(name, name)
        if name not in allowed:
            hint = ", ".join(sorted(allowed))
            raise JoshuaError(f"segment {index}: unknown name {item!r} in {field}. Known: {hint}")
        if name not in names:
            names.append(name)
    return tuple(names)


def _pair(value, field, index):
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) != 2
            or not all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in value)):
        raise JoshuaError(f"segment {index}: {field} must be [x, y]")
    if not all(abs(n) <= 100000 for n in value):
        raise JoshuaError(f"segment {index}: {field} is out of range")
    return (round(value[0]), round(value[1]))


def _scroll(value, index):
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) != 2
            or not all(isinstance(n, (int, float)) and not isinstance(n, bool) and n == n // 1 for n in value)
            or not all(abs(n) <= MAX_SCROLL for n in value)):
        raise JoshuaError(f"segment {index}: scroll must be [right, down] in whole notches of the mouse wheel, from"
                          f" -{MAX_SCROLL} to {MAX_SCROLL} each")
    return (int(value[0]), int(value[1]))


def notches(scroll):
    """A scroll as the single notches a hand would turn, each (right, down) with -1, 0 or 1.

    Games often count the turns of a wheel, not how far each went, so one big turn would pass for one notch.
    """
    right, down = scroll
    return [((right > 0) - (right < 0) if turn < abs(right) else 0, (down > 0) - (down < 0) if turn < abs(down) else 0)
            for turn in range(max(abs(right), abs(down)))]


def chord(value, field):
    """A key name, or a list of names pressed together, checked like step input."""
    names = [value] if isinstance(value, str) else value
    try:
        keys = parse([{"ms": 100, "keys": names}])[0].keys
    except JoshuaError as error:
        raise JoshuaError(f"{field} is not usable: {error}") from None
    if not keys:
        raise JoshuaError(f"{field} must name at least one key")
    return keys


def typed_as(keys):
    """The characters a game could take for these keys pressed together, leaving Ctrl and Alt aside."""
    rest = [key for key in keys if key not in MODIFIERS]
    if len(rest) != 1:
        return set()
    plain = rest[0] if len(rest[0]) == 1 else TYPED.get(rest[0])
    if plain is None:
        return set()
    shifted = {_SHIFTED.get(plain, plain)} if {"shift", "rightshift"} & set(keys) else set()
    return {plain, plain.upper()} | shifted


def check_points(segments, width, height):
    """Refuse a step whose mouse_to misses the screenshot before any of it plays, not when its turn comes."""
    for index, segment in enumerate(segments):
        if segment.mouse_to and not (0 <= segment.mouse_to[0] < width and 0 <= segment.mouse_to[1] < height):
            raise JoshuaError(f"segment {index}: mouse_to {list(segment.mouse_to)} is outside the"
                              f" {width}x{height} screenshot")


def pixels(degrees, degrees_per_100px):
    """The relative mouse motion that turns the view this far; right is positive."""
    return round(degrees * 100 / degrees_per_100px)


def aim(point, size, degrees_per_100px, view_degrees=None, tilt_per_100px=None):
    """The mouse motion that brings a screenshot pixel to the middle of a perspective view.

    size is the screenshot's. Without tilt_per_100px the view only turns, and does not tilt. If
    the real view is 75 to 105 degrees wide, taking it to be 90 leaves at most a third of the distance, so
    aiming again from the new screenshot closes in. A much narrower one would swing from side to side.
    """
    (x, y), (width, height) = point, size
    if not (0 <= x < width and 0 <= y < height):
        raise JoshuaError(f"look_at {list(point)} is outside the {width}x{height} screenshot")
    # How far off the middle the pixel is, on a screen one unit in front of the eye.
    unit = 2 * math.tan(math.radians(view_degrees or VIEW_DEGREES) / 2) / width
    across, down = (x + 0.5 - width / 2) * unit, (y + 0.5 - height / 2) * unit
    right = pixels(math.degrees(math.atan(across)), degrees_per_100px)
    if not tilt_per_100px:
        return right, 0
    return right, pixels(math.degrees(math.atan(down / math.hypot(1, across))), tilt_per_100px)


def _turn(item, index, degrees_per_100px, aimed):
    """A segment's mouse_move, worked out from its look_at or turn if it has one."""
    given = [field for field in ("mouse_move", "turn", "look_at", "mouse_to") if item.get(field) is not None]
    if "look_at" in given:
        if given != ["look_at"]:
            other = next(field for field in given if field != "look_at")
            raise JoshuaError(f"segment {index}: use look_at or {other}, not both")
        if index:
            raise JoshuaError(f"segment {index}: look_at points into the latest screenshot, so it only works in"
                              " the first segment, before anything has moved")
        point = _pair(item["look_at"], "look_at", index)
        if not degrees_per_100px or aimed is None:
            raise JoshuaError(f"segment {index}: {UNCALIBRATED}")
        return aimed(point)
    turn = item.get("turn")
    if turn is None:
        return _pair(item.get("mouse_move"), "mouse_move", index)
    if not isinstance(turn, (int, float)) or isinstance(turn, bool) or not -MAX_TURN <= turn <= MAX_TURN:
        raise JoshuaError(f"segment {index}: turn must be degrees from -{MAX_TURN} (left) to {MAX_TURN} (right)")
    if item.get("mouse_move") is not None:
        raise JoshuaError(f"segment {index}: use turn or mouse_move, not both")
    if not degrees_per_100px:
        raise JoshuaError(f"segment {index}: {UNCALIBRATED}")
    return (pixels(turn, degrees_per_100px), 0)


def parse(raw, degrees_per_100px=None, aimed=None):
    """Validate the agent's segments before anything touches the keyboard.

    aimed(point) gives the mouse motion for a look_at.
    """
    if not isinstance(raw, list) or not raw:
        raise JoshuaError("segments must be a non-empty list")
    if len(raw) > MAX_SEGMENTS:
        raise JoshuaError(f"at most {MAX_SEGMENTS} segments per step")
    segments = []
    total = 0
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise JoshuaError(f"segment {index} must be an object")
        extra = set(item) - {"ms", "keys", "buttons", "mouse_to", "mouse_move", "turn", "look_at", "scroll", "type_text", "picture"}
        if extra:
            raise JoshuaError(f"segment {index}: unknown fields {sorted(extra)}")
        ms = item.get("ms")
        if not isinstance(ms, int) or isinstance(ms, bool) or not 10 <= ms <= MAX_TOTAL_MS:
            raise JoshuaError(f"segment {index}: ms must be an integer from 10 to {MAX_TOTAL_MS}")
        keys = _names(item.get("keys"), KEYS, "keys", index)
        for modifiers, others in _FORBIDDEN:
            if modifiers & set(keys) and others & set(keys):
                raise JoshuaError(f"segment {index}: that key combination would leave the game")
        if _ALT & set(keys) and "f4" in keys:  # end_session decides whether the game closes
            raise JoshuaError(f"segment {index}: Alt+F4 would close the game; use end_session")
        if _ALT & set(keys) and _CTRL & set(keys) and "f12" in keys:
            raise JoshuaError(f"segment {index}: Ctrl+Alt+F12 is reserved for the user's abort")
        scroll = _scroll(item.get("scroll"), index)
        type_text = item.get("type_text", "")
        if not isinstance(type_text, str):
            raise JoshuaError(f"segment {index}: type_text must be a string")
        if len(type_text) > MAX_TEXT:
            raise JoshuaError(f"segment {index}: type_text may be at most {MAX_TEXT} characters")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in type_text):
            raise JoshuaError(f"segment {index}: type_text must not contain surrogate code points")
        if any(ord(ch) < 32 and ch not in "\t\n" for ch in type_text):
            raise JoshuaError(f"segment {index}: type_text must not contain control characters")
        picture = item.get("picture", False)
        if not isinstance(picture, bool):
            raise JoshuaError(f"segment {index}: picture must be true or false")
        segments.append(Segment(
            ms=ms, keys=keys,
            buttons=_names(item.get("buttons"), BUTTONS, "buttons", index),
            mouse_to=_pair(item.get("mouse_to"), "mouse_to", index),
            mouse_move=_turn(item, index, degrees_per_100px, aimed),
            scroll=scroll,
            type_text=type_text,
            picture=picture,
        ))
        total += ms
    if sum(segment.picture for segment in segments) > MAX_PICTURES:
        raise JoshuaError(f"at most {MAX_PICTURES} segments of a step may ask for a picture")
    if total > MAX_TOTAL_MS:
        raise JoshuaError(f"a step may last at most {MAX_TOTAL_MS} ms; this one is {total} ms")
    return segments
