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
# New Vegas, blocked: the picture stands still but for a flicker of up to 0.03. Progress, however slow, adds up,
# so a view is only frozen if it is this close to every one of the last STALL_SAMPLES pictures.
FLICKER = 0.05
# Outdoors, clouds, grass and dust move on while a player is stuck: up to 9 from one sample to the next. But where
# the mouse turns the view, walking moves all of it, about as much as shifting the picture by a few pixels does.
# New Vegas, change over DRIFT_SAMPLES as a share of that: stuck, 0.01 to 0.2 (once 0.39); sliding slowly along a
# fence, 0.53 and up; walking, 0.86 and up. In the bright benchmark: 0, and 1.05 and up.
DRIFT = 0.25
DRIFT_SAMPLES = 3
SHIFT_PIXELS = 3
RECENT_SAMPLES = 10
STALL_SAMPLES = 4        # in a row
LATE_SAMPLES = 2         # in a row as the input ends: too few to end it for, but worth a word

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


def if_shifted(picture):
    """The change if everything in the picture moved a few pixels sideways."""
    cut = SHIFT_PIXELS * 3
    return capture.rgb_visual_change(picture.rgb, picture.rgb[cut:] + picture.rgb[:cut], picture.width,
                                     picture.height, picture.ignore)


def side_by_side(pictures, times=()):
    """The pictures as one image, or None if they are not all the same height."""
    if not pictures or len({picture.height for picture in pictures}) != 1:
        return None
    width, height, rgb = capture.join([(p.width, p.height, p.rgb) for p in pictures])
    return Strip(capture.encode_rgb(width, height, rgb), width, height, tuple(times))


class Watcher:
    """Samples a step: keeps pictures for a strip, and ends the input when a walk is blocked."""

    def __init__(self, stop_when_blocked=True, stop_on_change=None, view_moves=False):
        """view_moves: walking moves the whole view, as in first person, and not just a figure in it."""
        self.blocked = None      # what was seen, if the input was ended for it
        self.triggered = None    # what changed, if a region trigger ended the input
        self._stop = stop_when_blocked
        self._view_moves = view_moves
        self._trigger = stop_on_change  # (region, frame_size, threshold) or None
        self._baseline = None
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
        if self._trigger:
            began = time.perf_counter()
            self._baseline = self._grab(STRIP_WIDTH)
            self._cost = max(self._cost, (time.perf_counter() - began) * 1000)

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
        if self._trigger and self._baseline is None and (left is None or left >= 2 * self._cost):
            began = time.perf_counter()
            self._baseline = self._grab(STRIP_WIDTH)
            self._cost = max(self._cost, (time.perf_counter() - began) * 1000)
        # A picture takes real time, which must not make the input last longer.
        if now < self._next or (left is not None and left < 2 * self._cost):
            return False
        self._next = now + SAMPLE_MS
        began = time.perf_counter()
        picture = self._grab(STRIP_WIDTH)
        stalled = triggered = False
        if picture is None:
            self._walk()
        else:
            self._samples.append((round(now), picture))
            triggered = self._check_trigger(picture)
            stalled = not triggered and self._stop and self._stalled(segment, picture)
        self._cost = max(self._cost, (time.perf_counter() - began) * 1000)
        return triggered or stalled

    def _check_trigger(self, picture):
        if not self._trigger or self._baseline is None:
            return False
        if (self._baseline.width, self._baseline.height) != (picture.width, picture.height):
            return False
        region, (fw, fh), threshold = self._trigger
        sx, sy = picture.width / fw, picture.height / fh
        sl = max(0, min(picture.width - 1, round(region[0] * sx)))
        st = max(0, min(picture.height - 1, round(region[1] * sy)))
        sr = max(sl + 1, min(picture.width, round(region[2] * sx)))
        sb = max(st + 1, min(picture.height, round(region[3] * sy)))
        pct = capture.rgb_region_change(self._baseline.rgb, picture.rgb, picture.width, picture.height, (sl, st, sr, sb))
        if pct >= threshold:
            self.triggered = f"region {list(region)} changed by {pct:.1f}% (threshold {threshold:g}%)"
            return True
        return False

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
        frozen = step <= UNCHANGED or all(change(old, picture) <= FLICKER for old in self._recent[-STALL_SAMPLES:-1])
        if frozen or (step <= BOBBING and any(change(old, picture) <= near for old in older)):
            self._still += 1
        elif self._drifting(picture):
            # Compared over several samples, so the first time already tells of more than one.
            self._still = max(self._still + 1, LATE_SAMPLES)
        else:
            self._still, self._moved = 0, True
        if self._still >= STALL_SAMPLES:
            self.blocked = (f"the view {'stopped getting anywhere new' if self._moved else 'did not change'}"
                            f" while {'+'.join(moving)} was held")
        return self.blocked is not None

    def _drifting(self, picture):
        """Whether only parts of a view that should all be moving have moved lately."""
        if not self._view_moves or len(self._recent) <= DRIFT_SAMPLES:
            return False
        return change(self._recent[-1 - DRIFT_SAMPLES], picture) < DRIFT * if_shifted(picture)

    @property
    def stalling(self):
        """Whether a walk that was not ended seemed blocked as the input finished."""
        return not self.blocked and self._still >= LATE_SAMPLES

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
        self._prev_rest = None

    def begin(self, grab):
        self._grab = grab

    def __call__(self, index, segment, at, left=None):
        if self._prev_rest is not None and index != self._prev_rest and self._prev_rest not in self.pictures:
            self.pictures[self._prev_rest] = self._grab(LOOK_WIDTH)
        self._prev_rest = None if segment.mouse_move else index
        if not segment.mouse_move and index not in self.pictures and at >= VIEW_AFTER_MS:
            self.pictures[index] = self._grab(LOOK_WIDTH)
        return False
