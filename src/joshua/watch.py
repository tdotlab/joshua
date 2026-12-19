"""Looking at the game while input plays: the middle of a step, a walk that is blocked, a look around.

A Player calls a watcher as it goes: watcher(index, segment, at, left) is told which segment is
playing, how many ms into it the game is, and how many ms of real time are left of it (None if real
time does not matter). Returning True ends the input there. The session says how to take a picture
with begin(). Pictures taken here are small and never replace the session's screenshot.
"""

import time
from dataclasses import dataclass

from . import capture

SAMPLE_MS = 200
MIN_WATCH_MS = 800       # a shorter step has no middle worth showing, and no time to see a stall
STRIP_PICTURES = 3
END_MS = 40              # in real time, a picture of a segment's end is taken this long before it
STRIP_WIDTH = 320        # of each picture
LOOK_WIDTH = 426         # three make one 1280-pixel image

MOVE_KEYS = ("w", "a", "s", "d", "up", "down", "left", "right")
# Shares of the picture, 0 to 100, that changed noticeably. A blocked view can bob, as a walking animation
# plays on, so it may never stand still; but it keeps coming back to pictures it has already shown.
# Measured in the doorway benchmark, bright and look=dark: every blocked sample was within 2 of one from
# the last 2 s, and at most 7.3 from the one before. Walking past evenly spaced stripes comes back too,
# but changes more in between.
SEEN_BEFORE = 2.0        # and at most a third of the most that the walk changed in one sample
BOBBING = 8.0            # from one sample to the next, at most
UNCHANGED = 0.02
RECENT_SAMPLES = 10
STALL_SAMPLES = 4        # in a row

TURN_MS = 300            # for each quarter of a look around
REST_MS = 200
VIEW_AFTER_MS = 100      # into a rest, so that the view has settled


@dataclass(frozen=True)
class Picture:
    width: int
    height: int
    rgb: bytes
    ignore: tuple = ()   # boxes left out of comparisons, in this picture's pixels


@dataclass(frozen=True)
class Strip:
    """Pictures side by side in one image."""
    png: bytes
    width: int
    height: int
    times: tuple = ()    # ms into the input of each


def change(before, after):
    if (before.width, before.height) != (after.width, after.height):
        return 100.0
    return capture.rgb_visual_change(before.rgb, after.rgb, after.width, after.height, after.ignore)


def side_by_side(pictures, times=()):
    """The pictures as one image, or None if they are not all the same height."""
    if not pictures or len({picture.height for picture in pictures}) != 1:
        return None
    width, height, rgb = capture.join([(p.width, p.height, p.rgb) for p in pictures])
    return Strip(capture.encode_rgb(width, height, rgb), width, height, tuple(times))


class Watcher:
    """Samples a step: keeps pictures for a strip, and ends the input when a walk is blocked."""

    def __init__(self, stop_when_blocked=True):
        self.blocked = None      # what was seen, if the input was ended for it
        self._stop = stop_when_blocked
        self._grab = lambda width: None
        self._samples = []       # (ms into the input, Picture)
        self._index, self._before, self._ms = None, 0, 0
        self._next = SAMPLE_MS
        self._cost = 0
        self._asked = []         # the pictures the agent asked for, as samples
        self._due = False        # one is to be taken
        self._walk()

    def begin(self, grab):
        """grab(width) returns a Picture at most that wide, or None if none can be taken."""
        self._grab = grab

    def _walk(self, held=None, picture=None):
        """Start following a new walk, or none."""
        self._held = held
        self._recent = [picture] if picture else []
        self._most, self._still, self._moved = 0.0, 0, False

    def __call__(self, index, segment, at, left=None):
        if index != self._index:
            if self._due:  # the last segment ended before its picture was taken; this is the next best moment
                self._take(self._before + self._ms)
            self._before += self._ms
            self._index, self._ms, self._due = index, segment.ms, segment.picture
        now = self._before + at
        if self._due and segment.ms - at <= (0 if left is None else max(END_MS, 1.5 * self._cost)):
            self._take(now)
            return False
        # A picture takes real time, which must not make the input last longer.
        if now < self._next or (left is not None and left < 2 * self._cost):
            return False
        self._next = now + SAMPLE_MS
        began = time.perf_counter()
        picture = self._grab(STRIP_WIDTH)
        stalled = False
        if picture is None:
            self._walk()
        else:
            self._samples.append((round(now), picture))
            stalled = self._stop and self._stalled(segment, picture)
        self._cost = max(self._cost, (time.perf_counter() - began) * 1000)
        return stalled

    def _take(self, now):
        self._due = False
        began = time.perf_counter()
        picture = self._grab(LOOK_WIDTH)
        self._cost = max(self._cost, (time.perf_counter() - began) * 1000)
        if picture:
            self._asked.append((round(now), picture))

    def _stalled(self, segment, picture):
        moving = [key for key in segment.keys if key in MOVE_KEYS]
        held = None if segment.mouse_move or not moving else (segment.keys, segment.buttons)
        if held is None or held != self._held or not self._recent:
            # Compare only pictures from the same walk: a turn in between changes everything.
            self._walk(held, picture if held else None)
            return False
        *older, last = self._recent
        self._recent = (self._recent + [picture])[-RECENT_SAMPLES:]
        step = change(last, picture)
        self._most = max(self._most, step)
        near = min(SEEN_BEFORE, self._most / 3)
        if step <= UNCHANGED or (step <= BOBBING and any(change(old, picture) <= near for old in older)):
            self._still += 1
        else:
            self._still, self._moved = 0, True
        if self._still >= STALL_SAMPLES:
            self.blocked = (f"the view {'stopped getting anywhere new' if self._moved else 'did not change'}"
                            f" while {'+'.join(moving)} was held")
        return self.blocked is not None

    def strip(self, played):
        """The moments asked for; or some from the middle, or None if it was short or nothing changed."""
        if self._asked:
            return side_by_side([picture for _, picture in self._asked], [at for at, _ in self._asked])
        if played < MIN_WATCH_MS or not self._samples:
            return None
        chosen = []
        for part in range(1, STRIP_PICTURES + 1):
            target = played * part / (STRIP_PICTURES + 1)
            nearest = min(self._samples, key=lambda sample: abs(sample[0] - target))
            if abs(nearest[0] - target) < SAMPLE_MS and nearest not in chosen:
                chosen.append(nearest)
        distinct = chosen[:1]
        for sample in chosen[1:]:
            if change(distinct[-1][1], sample[1]) > UNCHANGED:
                distinct.append(sample)
        if not distinct or (len(distinct) == 1 and len(chosen) > 1):
            return None
        return side_by_side([picture for _, picture in distinct], [at for at, _ in distinct])


class Views:
    """Takes one picture in each segment that rests, once the view has settled."""

    def __init__(self):
        self.pictures = {}  # segment index -> Picture or None
        self._grab = lambda width: None

    def begin(self, grab):
        self._grab = grab

    def __call__(self, index, segment, at, left=None):
        if not segment.mouse_move and index not in self.pictures and at >= VIEW_AFTER_MS:
            self.pictures[index] = self._grab(LOOK_WIDTH)
        return False
