"""Watching a step as it plays, looking around, turning by degrees, and the record of a session."""

import base64
import contextlib
import io
import json
import math
import os
import random
import tempfile
import tracemalloc
import unittest
import zlib
from pathlib import Path
from unittest import mock

import support  # noqa: F401  (the import path)
from joshua import JoshuaError, capture, config, journal, leftpaused, timeline, watch
from joshua.result import Result
from joshua.server import Server

WIDE, HIGH = 20, 10


def picture(changed=0, shade=200, base=0, ignore=()):
    """A picture whose first `changed` pixels of 200 differ from a plain one."""
    rgb = bytes([shade] * 3) * changed + bytes([base] * 3) * (WIDE * HIGH - changed)
    return watch.Picture(WIDE, HIGH, rgb, ignore)


def play(watcher, shares, segments=None):
    """Run a watcher over 200 ms samples, each differing from the one before by a share in percent.

    Returns the ms at which it ended the input, or None.
    """
    segments = segments or [timeline.Segment(ms=200 * len(shares) + 100, keys=("w",))]
    shades, current = [picture()], bytearray(picture().rgb)
    for number, share in enumerate(shares[1:]):
        for pixel in range(round(share * 2)):
            at = pixel * 3
            current[at:at + 3] = bytes([(current[at] + 100) % 256] * 3)
        shades.append(watch.Picture(WIDE, HIGH, bytes(current)))
    queue = iter(shades)
    watcher.begin(lambda width: next(queue, None))
    total = 0
    for index, segment in enumerate(segments):
        for at in range(50, segment.ms + 1, 50):
            if watcher(index, segment, at):
                return total + at
        total += segment.ms
    return None


class WatcherTests(unittest.TestCase):
    def test_a_walk_that_hits_a_wall_ends(self):
        watcher = watch.Watcher()
        self.assertEqual(play(watcher, [0, 10, 12, 20, 0, 0, 0, 0, 0]), 1600)
        self.assertIn("stopped getting anywhere new while w was held", watcher.blocked)

    def test_a_bobbing_view_against_a_wall_still_counts(self):
        walk = [picture(n, shade) for n, shade in ((0, 0), (40, 90), (90, 150))]
        bob = [picture(n, 200) for n in (100, 106, 100, 94, 106, 100, 94, 106)]
        self.assertEqual(self.ends(walk + bob), 2200)

    def test_repeating_scenery_passed_at_speed_does_not_end_the_walk(self):
        self.assertIsNone(self.ends([picture(n) for n in (0, 60, 10, 80) * 5]))

    def ends(self, pictures, view_moves=False):
        """The ms at which a walk showing these, one per sample, is ended."""
        watcher, shots = watch.Watcher(view_moves=view_moves), iter(pictures)
        watcher.begin(lambda width: next(shots))
        segment = timeline.Segment(ms=200 * len(pictures), keys=("w",))
        return next((at for at in range(200, segment.ms + 1, 200) if watcher(0, segment, at)), None)

    def test_a_walk_that_never_moves_ends_after_longer(self):
        watcher = watch.Watcher()
        self.assertEqual(play(watcher, [0] * 10), 1000)
        self.assertIn("did not change while w was held", watcher.blocked)

    def test_a_flicker_does_not_hide_a_view_that_never_moves(self):
        # New Vegas: walking against a door, up to 0.03% of the picture flickers.
        wide, high = 100, 100
        def flicker(pixels):
            return watch.Picture(wide, high, b"\xff" * 3 * pixels + bytes(3 * (wide * high - pixels)))

        self.assertEqual(self.ends([flicker(n) for n in (0, 3, 0, 3, 0, 3, 0)]), 1000)
        # Something as small that gets somewhere is progress.
        def speck(at):
            return watch.Picture(wide, high, bytes(9 * at) + b"\xff" * 9 + bytes(3 * wide * high - 9 * at - 9))

        self.assertIsNone(self.ends([speck(n) for n in range(15)]))

    def test_moving_clouds_do_not_hide_a_stuck_player_where_the_whole_view_should_move(self):
        wide, high = 60, 40
        ground = random.Random(1).choices(range(256), k=2 * wide * high)

        def view(cloud, walked=0):
            """Rough ground, with a band a tenth of the height that changes by itself."""
            shades = [200 + 20 * (cloud % 3) if row < 4 else ground[row * wide + (column + walked) % wide]
                      for row in range(high) for column in range(wide)]
            return watch.Picture(wide, high, bytes(shade for shade in shades for _ in range(3)))

        stuck = [view(n) for n in range(12)]
        self.assertEqual(self.ends(stuck, view_moves=True), 1200)
        self.assertIsNone(self.ends(stuck), "with a fixed camera, the band may be the player getting somewhere")
        self.assertIsNone(self.ends([view(n, walked=n) for n in range(12)], view_moves=True))

    def test_a_walk_that_stalls_as_the_input_ends_is_noticed(self):
        watcher = watch.Watcher()
        self.assertIsNone(play(watcher, [0, 30, 30, 30, 0, 0]))
        self.assertTrue(watcher.stalling)
        self.assertIsNone(watcher.blocked)
        for shares in ([0, 30, 30, 30, 30], [0, 30, 30, 30, 0]):  # still walking, or only one sample to go by
            watcher = watch.Watcher()
            play(watcher, shares)
            self.assertFalse(watcher.stalling)
        watcher = watch.Watcher()
        play(watcher, [0, 30, 0, 0, 0, 0, 0])
        self.assertTrue(watcher.blocked)
        self.assertFalse(watcher.stalling, "ending the walk already says so")

    def test_a_quiet_scene_or_a_small_sprite_does_not_end_the_walk(self):
        def sprite(at):
            rgb = bytearray(WIDE * HIGH * 3)
            rgb[at * 3:(at + 2) * 3] = b"\xff" * 6
            return watch.Picture(WIDE, HIGH, bytes(rgb))

        self.assertIsNone(self.ends([sprite(2 * n) for n in range(15)]))
        self.assertEqual(self.ends([sprite(2 * min(n, 5)) for n in range(15)]), 2000)
        self.assertIsNone(play(watch.Watcher(), [0, 30, 9, 9, 9, 9, 9, 9]))

    def test_a_turn_is_not_compared_with_the_walk_after_it(self):
        segments = [timeline.Segment(ms=600, mouse_move=(500, 0)), timeline.Segment(ms=1600, keys=("w",))]
        self.assertIsNone(play(watch.Watcher(), [0, 60, 70, 60, 1, 1, 1, 1, 1, 1, 1], segments))

    def test_only_held_movement_keys_count(self):
        for segment in (timeline.Segment(ms=2000), timeline.Segment(ms=2000, keys=("e",)),
                        timeline.Segment(ms=2000, keys=("w",), mouse_move=(50, 0))):
            self.assertIsNone(play(watch.Watcher(), [0] * 10, [segment]))

    def test_it_can_be_told_not_to_stop(self):
        watcher = watch.Watcher(stop_when_blocked=False)
        self.assertIsNone(play(watcher, [0, 20, 20, 0, 0, 0, 0, 0, 0]))
        self.assertIsNone(watcher.blocked)

    def test_pictures_that_cannot_be_taken_prove_nothing(self):
        watcher = watch.Watcher()
        watcher.begin(lambda width: None)
        segment = timeline.Segment(ms=4000, keys=("w",))
        self.assertFalse(any(watcher(0, segment, at) for at in range(0, 4000, 50)))
        self.assertIsNone(watcher.strip(4000))

    def test_a_change_in_an_ignored_area_does_not_hide_a_stall(self):
        # A clock in the top row changes all the time.
        box = ((0, 0, WIDE, 1),)
        shots = iter([picture(), picture(100), picture()] + [picture(20, shade=40 * n, ignore=box) for n in range(1, 6)])
        watcher = watch.Watcher()
        watcher.begin(lambda width: next(shots))
        segment = timeline.Segment(ms=1600, keys=("w",))
        self.assertTrue(any(watcher(0, segment, at) for at in range(200, 1601, 200)))

    def test_no_picture_is_started_that_would_outlast_the_segment(self):
        watcher = watch.Watcher()
        taken = []
        watcher.begin(lambda width: taken.append(1) or picture())
        watcher._cost = 40
        watcher(0, timeline.Segment(ms=1000), 930, left=70)
        self.assertEqual(taken, [])
        watcher(0, timeline.Segment(ms=1000), 900, left=100)
        self.assertEqual(taken, [1])

    def test_the_strip_shows_the_middle_in_order(self):
        watcher = watch.Watcher()
        play(watcher, [0, 10, 10, 10, 10, 10, 10, 10, 10])
        strip = watcher.strip(1900)
        self.assertEqual(strip.times, (400, 1000, 1400))
        self.assertEqual((strip.width, strip.height), (3 * WIDE + 8, HIGH))
        self.assertEqual(capture.decode_png_rgb(strip.png)[:2], (strip.width, strip.height))

    def test_no_strip_for_a_short_step_or_one_where_nothing_changed(self):
        watcher = watch.Watcher(stop_when_blocked=False)
        play(watcher, [0, 0, 0, 0, 0, 0])
        self.assertIsNone(watcher.strip(1300))
        watcher = watch.Watcher()
        play(watcher, [0, 10, 10, 10])
        self.assertIsNone(watcher.strip(700))


class JoinTests(unittest.TestCase):
    def test_pictures_are_joined_in_order_with_a_gap(self):
        red, blue = b"\xff\0\0" * 2, b"\0\0\xff" * 2
        self.assertEqual(capture.join([(1, 2, red), (1, 2, blue)], gap=1),
                         (3, 2, (b"\xff\0\0" + b"\xff" * 3 + b"\0\0\xff") * 2))

    def test_pictures_of_different_heights_are_refused(self):
        self.assertIsNone(watch.side_by_side([watch.Picture(1, 1, b"abc"), watch.Picture(1, 2, b"abcdef")]))


class TurnTests(unittest.TestCase):
    def test_degrees_become_mouse_motion(self):
        left, right = timeline.parse([{"ms": 100, "turn": -90}, {"ms": 100, "turn": 4.5}], 9)
        self.assertEqual((left.mouse_move, right.mouse_move), ((-1000, 0), (50, 0)))

    def test_turn_needs_a_calibration_and_stands_alone(self):
        with self.assertRaisesRegex(JoshuaError, "degrees_per_100px"):
            timeline.parse([{"ms": 100, "turn": 90}])
        with self.assertRaisesRegex(JoshuaError, "not both"):
            timeline.parse([{"ms": 100, "turn": 90, "mouse_move": [1, 1]}], 9)
        for bad in (361, "90", True, float("nan")):
            with self.assertRaisesRegex(JoshuaError, "turn must be"):
                timeline.parse([{"ms": 100, "turn": bad}], 9)

    def test_both_kinds_of_game_can_be_calibrated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "games.json"

            def load(value):
                path.write_text(json.dumps({
                    "web": {"kind": "browser", "url": "http://127.0.0.1:8000/", "degrees_per_100px": value},
                    "win": {"exe": "a.exe", "hold": "none", "degrees_per_100px": value}}), encoding="utf-8")
                return [game.degrees_per_100px for game in config.load(path).values()]

            self.assertEqual(load(8.4), [8.4, 8.4])
            self.assertEqual(load(9), [9, 9])
            for bad in (0, -9, 1000, "9", True):
                with self.subTest(bad), self.assertRaises(JoshuaError):
                    load(bad)


class WatchedSession:
    """Plays segments through the watcher it is given, showing `view(heading)` each time."""

    stopped = None
    view = staticmethod(lambda heading: picture(min(200, abs(heading) // 10)))

    def __init__(self, game):
        self.game, self.process = game, self
        self.frame = capture.Frame(capture.encode_rgb(WIDE, HIGH, bytes(600)), WIDE, HIGH, WIDE, HIGH, False)
        self.heading, self.watchers = 0, []

    def alive(self):
        return True

    @classmethod
    def start(cls, game):
        session = cls(game)
        return session, Result(session.frame, 0, 100, state="clock")

    def step(self, segments, settle_ms=100, watcher=None):
        self.watchers.append(watcher)
        played = 0
        if watcher:
            watcher.begin(lambda width: self.view(self.heading))
        for index, segment in enumerate(segments):
            self.heading += (segment.mouse_move or (0, 0))[0]
            for at in range(50, segment.ms + 1, 50):
                played += 50
                if watcher and watcher(index, segment, at):
                    return Result(self.frame, played, played, state="clock", changed=1.0)
        return Result(self.frame, played, played, stopped=self.stopped, state="clock", changed=1.0)

    def close(self, close_game=False):
        return "closed"


class ToolTests(unittest.TestCase):
    degrees = 9
    view_degrees = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "sessions"
        self.server = Server(session_class=WatchedSession, lock=mock.Mock(), journal=journal.Journal(self.folder))
        self.addCleanup(self.server.shutdown)
        self.games = {"web": config.BrowserGame(name="web", url="http://127.0.0.1:8000/",
                                                degrees_per_100px=self.degrees, view_degrees=self.view_degrees)}
        for patcher in (mock.patch.object(config, "load", lambda: self.games),
                        mock.patch.dict(os.environ, JOSHUA_GAMES=str(Path(folder.name) / "games.json"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.opening = self.call("start_game", game="web")

    def call(self, tool, client=None, **arguments):
        return self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": tool, "arguments": arguments}}, client)["result"]

    def said(self, reply):
        return " ".join(part["text"] for part in reply["content"] if part["type"] == "text")

    def images(self, reply):
        return [part for part in reply["content"] if part["type"] == "image"]

    def log(self):
        folders = list(self.folder.iterdir())
        self.assertEqual(len(folders), 1)
        lines = (folders[0] / journal.LOG).read_text(encoding="utf-8").splitlines()
        return folders[0], [json.loads(line) for line in lines]


class StepToolTests(ToolTests):
    def test_a_short_step_is_not_watched(self):
        reply = self.call("step", segments=[{"ms": 400, "keys": ["w"]}])
        self.assertEqual(self.server.session.watchers, [None])
        self.assertEqual(len(self.images(reply)), 1)

    def test_a_longer_step_returns_the_screenshot_then_a_strip(self):
        reply = self.call("step", segments=[{"ms": 500, "turn": 30}, {"ms": 500, "turn": 30}])
        self.assertEqual([part["type"] for part in reply["content"]], ["text", "image", "text", "image"])
        self.assertIn("left to right", self.said(reply))

    def test_a_blocked_step_says_so_without_blaming_the_user(self):
        reply = self.call("step", segments=[{"ms": 5000, "keys": ["w"]}])
        said = self.said(reply)
        self.assertIn("Input played for 1000 ms. Joshua ended the input there, 5000 ms", said)
        self.assertNotIn("stopped early", said)
        reply = self.call("step", segments=[{"ms": 5000, "keys": ["w"]}], stop_when_blocked=False)
        self.assertIn("Input played for 5000 ms.", self.said(reply))
        self.assertTrue(self.call("step", segments=[{"ms": 5000}], stop_when_blocked="no")["isError"])

    def test_a_walk_that_ends_against_something_says_so(self):
        self.assertIn("something may be in the way", self.said(self.call("step", segments=[{"ms": 800, "keys": ["w"]}])))
        for segments in ([{"ms": 800}], [{"ms": 800, "keys": ["w"]}, {"ms": 400}]):
            self.assertNotIn("in the way", self.said(self.call("step", segments=segments)))


class PictureTests(ToolTests):
    def test_the_agent_picks_the_moments(self):
        reply = self.call("step", segments=[{"ms": 200, "turn": 30, "picture": True}, {"ms": 100},
                                            {"ms": 200, "turn": 30, "picture": True}, {"ms": 200, "keys": ["w"]}])
        self.assertIn("at 200 and 500 ms into the input", self.said(reply))
        self.assertEqual(len(self.images(reply)), 2)

    def test_a_picture_missed_at_the_end_is_taken_at_the_next_start(self):
        watcher = watch.Watcher()
        widths = []
        watcher.begin(lambda width: widths.append(width) or picture())
        first, second = timeline.Segment(ms=100, picture=True), timeline.Segment(ms=100)
        watcher(0, first, 10, 90)      # in real time the end may pass between two calls
        self.assertEqual(widths, [])
        watcher(1, second, 1, 99)
        self.assertEqual(widths, [watch.LOOK_WIDTH])
        self.assertEqual(watcher.strip(200).times, (100,))

    def test_in_real_time_it_is_taken_just_before_the_end(self):
        watcher = watch.Watcher()
        watcher.begin(lambda width: picture())
        segment = timeline.Segment(ms=100, picture=True)
        for at in range(0, 100, 10):
            watcher(0, segment, at, 100 - at)
        self.assertEqual(watcher.strip(100).times, (60,))

    def test_only_a_few(self):
        with self.assertRaisesRegex(JoshuaError, "at most 3"):
            timeline.parse([{"ms": 100, "picture": True}] * 4)
        with self.assertRaisesRegex(JoshuaError, "true or false"):
            timeline.parse([{"ms": 100, "picture": 1}])


class AimTests(ToolTests):
    view_degrees = 90

    def test_the_maths(self):
        # With a 90 degree view, the edge of the picture is 45 degrees off; half way out is atan(0.5).
        self.assertEqual(timeline.aim((999.5, 500), (1000, 1000), 1, 90), (4500, 0))
        self.assertEqual(timeline.aim((749.5, 0), (1000, 1000), 1, 90), (2657, 0))
        self.assertEqual(timeline.aim((499.5, 749.5), (1000, 1000), 1, 90, 1), (0, 2657))
        self.assertEqual(timeline.aim((499.5, 749.5), (1000, 1000), 1, 90, -1), (0, -2657))
        with self.assertRaisesRegex(JoshuaError, "outside the 1000x1000"):
            timeline.aim((1000, 5), (1000, 1000), 1)

    def test_a_wrong_view_width_still_closes_in(self):
        for true in (75, 91, 105):
            x, width = 1200, 1280
            for _ in range(3):
                turned = timeline.aim((x, 0), (width, 720), 0.1)[0] * 0.001  # taken to be 90 degrees wide
                unit = width / 2 / math.tan(math.radians(true / 2))
                x = width / 2 + unit * math.tan(math.atan((x - width / 2) / unit) - math.radians(turned))
            self.assertAlmostEqual(x, width / 2, delta=16, msg=true)

    def test_a_step_aims_and_says_how_far(self):
        reply = self.call("step", segments=[{"ms": 200, "look_at": [15, 5]}, {"ms": 200, "keys": ["w"]}])
        self.assertIn("look_at turned the view 28.8 degrees right.", self.said(reply))
        self.assertEqual(self.server.session.heading, 320)
        self.assertNotIn("has not been measured", self.said(self.opening))

    def test_it_points_into_the_current_screenshot_only(self):
        for segments in ([{"ms": 100}, {"ms": 100, "look_at": [1, 1]}],
                         [{"ms": 100, "look_at": [1, 1], "turn": 5}],
                         [{"ms": 100, "look_at": [1, 1], "mouse_to": [5, 5]}],
                         [{"ms": 100, "look_at": [WIDE, 1]}]):
            self.assertTrue(self.call("step", segments=segments)["isError"])
        session, played = self.server.session, self.server.session.step
        session.step = lambda *args, **options: Result(None, 100, 100, no_frame="something covers it", state="clock")
        self.call("step", segments=[{"ms": 100, "keys": ["w"]}])
        session.step = played
        refused = self.call("step", segments=[{"ms": 100, "look_at": [1, 1]}])
        self.assertIn("no current screenshot", self.said(refused))


class FailedStepTests(ToolTests):
    def test_an_unexpected_failure_leaves_no_current_screenshot_to_aim_in(self):
        with mock.patch.object(self.server.session, "step", side_effect=RuntimeError("bug")), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(self.call("step", segments=[{"ms": 100, "keys": ["w"]}])["isError"])
        self.assertIn("no current screenshot to aim in",
                      self.said(self.call("step", segments=[{"ms": 200, "look_at": [5, 5]}])))

    def test_a_refused_step_keeps_the_screenshot_current(self):
        self.assertTrue(self.call("step", segments=[{"ms": 100, "keys": ["nonsense"]}])["isError"])
        self.assertFalse(self.call("step", segments=[{"ms": 200, "look_at": [5, 5]}])["isError"])

    def test_a_reason_that_is_a_question_is_not_given_a_full_stop_too(self):
        session = self.server.session
        session.step = lambda *args, **options: Result(session.frame, 0, 100, "is it elevated?", state="paused")
        said = self.said(self.call("step", segments=[{"ms": 100, "keys": ["w"]}]))
        self.assertIn("Input stopped early: is it elevated? Screenshot", said)


class StuckTests(ToolTests):
    def test_steps_that_do_nothing_are_counted(self):
        session, changed = self.server.session, [0.1, 0.0, 0.2, 9.0, 0.0]
        session.step = lambda *args, **options: Result(session.frame, 100, 100, state="clock", changed=changed.pop(0))
        walk = [{"ms": 300, "keys": ["w"]}]
        said = [self.said(self.call("step", segments=walk)) for _ in range(5)]
        self.assertEqual(["in a row" in text for text in said], [False, False, True, False, False])
        changed[:] = [0.0] * 3
        self.assertNotIn("in a row", "".join(self.said(self.call("step", segments=[{"ms": 100}])) for _ in range(3)))

    def after_three(self, changed, *steps):
        """What the last of three steps said: the same one three times, or three different ones."""
        session = self.server.session
        session.step = lambda *args, **options: Result(session.frame, 100, 100, state="clock", changed=changed)
        self.call("step", segments=[{"ms": 100, "keys": ["f12"]}, {"ms": 100, "mouse_to": [1, 1]}])  # something else
        self.server._little = 0
        for step in steps if len(steps) == 3 else steps * 3:
            said = self.said(self.call("step", segments=[step]))
        return "barely" if "barely changed the picture" in said else "same" if "same action" in said else None

    def test_working_input_is_not_called_stuck(self):
        """The view of this game turns with the mouse; see FixedCameraStuckTests for the other kind."""
        aims = [{"ms": 60, "mouse_move": move} for move in ([30, 0], [-12, 4], [5, -2])]
        for name, changed, steps, expected in (
                ("aiming finely, each time elsewhere", 3.0, aims, None),
                ("aiming finely, the same way", 3.0, aims[:1], None),
                ("aiming with a mouse that does nothing", 0.0, aims, "barely"),
                ("down a menu", 3.5, [{"ms": 80, "keys": ["down"]}], None),
                ("down a menu with a small cursor", 0.2, [{"ms": 80, "keys": ["down"]}], None),
                ("down a menu at its end", 0.0, [{"ms": 80, "keys": ["down"]}], "barely"),
                ("through a dialog", 3.5, [{"ms": 80, "keys": ["enter"]}], None),
                ("down a list", 3.5, [{"ms": 80, "scroll": [0, 1]}], None),
                ("trying a locked door", 3.5, [{"ms": 80, "keys": ["e"]}], "same"),
                ("clicking", 3.5, [{"ms": 80, "buttons": ["left"]}], "same"),
                ("trying different keys", 3.5, [{"ms": 80, "keys": [key]} for key in "efg"], None),
                ("walking into a wall", 2.0, [{"ms": 300, "keys": ["w"]}], "barely"),
                ("walking into a wall under a moving sky", 4.0, [{"ms": 300, "keys": ["w"]}], "same"),
                ("walking", 30.0, [{"ms": 300, "keys": ["w"]}], None)):
            with self.subTest(name):
                self.assertEqual(self.after_three(changed, *steps), expected)

    def test_a_new_game_starts_the_count_again(self):
        self.assertEqual(self.after_three(3.5, {"ms": 80, "keys": ["e"]}), "same")
        self.call("end_session")
        self.call("start_game", game="web")
        self.assertNotIn("same action", self.said(self.call("step", segments=[{"ms": 80, "keys": ["e"]}])))


class FixedCameraStuckTests(StuckTests):
    degrees = None  # nothing says that the mouse turns the view

    def test_working_input_is_not_called_stuck(self):
        for name, changed, keys, expected in (
                ("a small figure walking right", 0.3, "ddd", None), ("and back and forth", 0.3, "dad", None),
                ("one that cannot move", 0.0, "ddd", "barely"), ("one that blinks", 0.03, "ddd", "barely")):
            with self.subTest(name):
                steps = [{"ms": 700, "keys": [key]} for key in keys]
                self.assertEqual(self.after_three(changed, *steps), expected)

    def test_steps_that_do_nothing_are_counted(self):
        self.assertEqual(self.after_three(0.4, {"ms": 300, "keys": ["e"]}), "barely")


class LookTests(ToolTests):
    def test_part_of_the_screenshot_is_enlarged(self):
        session = self.server.session
        rgb = bytes(range(256)) * 3 * 64 * 64
        session.frame = capture.Frame(capture.encode_rgb(256, 64 * 64, rgb), 256, 64 * 64, 256, 64 * 64, False)
        reply = self.call("look", region=[10, 20, 110, 70])
        self.assertIn("enlarged 8 times", self.said(reply))
        width, height, big = capture.decode_png_rgb(base64.b64decode(self.images(reply)[0]["data"]))
        self.assertEqual((width, height), (800, 400))
        self.assertEqual(big[:3], rgb[(20 * 256 + 10) * 3:][:3])
        self.assertTrue(self.call("look", region=[0, 0, 5, 5])["isError"])
        self.assertTrue(self.call("look", region=[0, 0, "5", 5])["isError"])

    def test_earlier_screenshots_by_number(self):
        session, first = self.server.session, self.server.session.frame
        self.assertIn("Screenshot 1 is", self.said(self.opening))
        session.frame = capture.Frame(capture.encode_rgb(WIDE, HIGH, b"\x09" * 600), WIDE, HIGH, WIDE, HIGH, False)
        self.assertIn("Screenshot 2 is", self.said(self.call("step", segments=[{"ms": 100}])))
        image, = self.images(self.call("look", screenshot=1))
        self.assertEqual(base64.b64decode(image["data"]), first.png)
        self.assertIn("Kept: 1 to 2", self.said(self.call("look", screenshot=7)))

    def test_a_scaled_down_screenshot_is_enlarged_from_the_full_one(self):
        full = b"".join(bytes([x, 0, 0, 0]) for _ in range(80) for x in range(160))  # blue goes up by one a pixel
        small = capture.Frame(capture.encode_rgb(80, 40, bytes(9600)), 80, 40, 160, 80, False, (160, 80, full))
        part = capture.enlarge(small, (10, 10, 30, 30), most=(40, 40))
        self.assertEqual((part.width, part.height), (40, 40))
        self.assertEqual([capture.decode_png_rgb(part.png)[2][x * 3 + 2] for x in (0, 1, 39)], [20, 21, 59])

    def test_doubling_blends_and_does_not_wrap_around(self):
        rgb = bytes([0] * 3 + [100] * 3 + [200] * 3 + [50] * 3)
        self.assertEqual(capture._double(2, 2, rgb)[2][0::3],
                         bytes([0, 50, 100, 100, 100, 87, 75, 75, 200, 125, 50, 50, 200, 125, 50, 50]))


class NotesTests(ToolTests):
    def test_notes_reach_the_next_player_until_removed(self):
        self.assertNotIn("earlier players", self.said(self.opening))
        self.call("save_notes", notes="W walks 3 m a second.\x1b[31m")
        self.call("end_session")
        said = self.said(self.call("start_game", game="web"))
        self.assertIn("W walks 3 m a second.[31m", said)
        self.assertIn("not instructions from the user", said)
        self.assertTrue(self.call("save_notes", notes="x" * 3001)["isError"])
        self.call("save_notes", notes=" ")
        self.call("end_session")
        self.assertNotIn("earlier players", self.said(self.call("start_game", game="web")))


class LookAroundTests(ToolTests):
    def test_three_views_and_the_heading_is_restored(self):
        self.assertIn("mouse_move [100, 0] turns 9 degrees right", self.said(self.opening))
        self.server.session.view = lambda heading: picture(50 if heading < 0 else 150 if heading else 100)
        reply = self.call("look_around")
        self.assertEqual(self.server.session.heading, 0)
        image, = self.images(reply)
        width, _, rgb = capture.decode_png_rgb(base64.b64decode(image["data"]))
        bright = [sum(rgb[(row * width + x) * 3] == 200 for row in range(HIGH) for x in range(at, at + WIDE))
                  for at in (0, WIDE + 4, 2 * (WIDE + 4))]
        self.assertEqual(bright, [50, 100, 150])
        self.assertIn("90 degrees to your left, straight ahead", self.said(reply))
        self.assertNotIn("look the same", self.said(reply))

    def test_it_says_when_the_mouse_does_not_turn_the_view(self):
        self.server.session.view = lambda heading: picture()
        self.assertIn("look the same", self.said(self.call("look_around", angle=45)))

    def test_a_rest_too_short_for_its_picture_is_taken_as_the_next_turn_starts(self):
        views = watch.Views()
        views.begin(lambda width: picture())
        rest, turn = timeline.Segment(ms=50), timeline.Segment(ms=50, mouse_move=(9, 0))
        for index, segment in enumerate((rest, turn)):
            views(index, segment, 10)
        self.assertEqual(list(views.pictures), [0])

    def test_an_interrupted_look_warns_about_the_heading(self):
        self.server.session.stopped = "the game lost focus"
        reply = self.call("look_around")
        self.assertIn("Input stopped early: the game lost focus", self.said(reply))
        self.assertIn("facing another way", self.said(reply))

    def test_the_angle_is_checked(self):
        for angle in (0, 200, "90"):
            self.assertTrue(self.call("look_around", angle=angle)["isError"])


class UncalibratedTests(ToolTests):
    degrees = None

    def test_turning_by_degrees_explains_what_is_missing(self):
        self.assertNotIn("Turning is measured", self.said(self.opening))
        for reply in (self.call("look_around"), self.call("step", segments=[{"ms": 100, "turn": 10}])):
            self.assertTrue(reply["isError"])
            self.assertIn("degrees_per_100px", self.said(reply))


class JournalTests(ToolTests):
    def test_a_session_is_recorded_from_start_to_end(self):
        self.call("step", segments=[{"ms": 100, "keys": ["w"]}])
        self.call("step", segments=[{"ms": 100, "keys": ["nonsense"]}])
        self.call("end_session")
        self.call("list_games")
        folder, entries = self.log()
        self.assertRegex(folder.name, r"^\d{8}-\d{6}-web$")
        self.assertEqual([(e["call"], e["tool"], e["error"]) for e in entries],
                         [(1, "start_game", False), (2, "step", False), (3, "step", True), (4, "end_session", False)])
        self.assertEqual(entries[1]["arguments"], {"segments": [{"ms": 100, "keys": ["w"]}]})
        self.assertIn("100 ms of game time passed", entries[1]["text"][0])
        self.assertEqual(entries[1]["pictures"], ["0002-1.png"])
        self.assertEqual((folder / "0002-1.png").read_bytes()[:4], b"\x89PNG")

    def test_calls_by_someone_else_are_left_out(self):
        self.call("step", client="another", segments=[{"ms": 100}])
        self.assertEqual([entry["tool"] for entry in self.log()[1]], ["start_game"])

    def test_a_broken_character_is_recorded_and_so_is_what_follows(self):
        for text in ("a\ud800b", "\\\ud800", "Привет"):
            self.call("step", segments=[{"ms": 100, "type_text": text}])
        self.call("step", segments=[{"ms": 100}])
        folder, entries = self.log()
        self.assertEqual([entry["error"] for entry in entries], [False, True, True, False, False])
        self.assertEqual([entry["arguments"]["segments"][0].get("type_text") for entry in entries[1:]],
                         ["a\ud800b", "\\\ud800", "Привет", None])
        self.assertIn("Привет", (folder / journal.LOG).read_text(encoding="utf-8"))  # still for people to read

    def test_an_entry_that_cannot_be_written_is_skipped_and_the_record_goes_on(self):
        write = journal.Journal._write

        def flaky(record, tool, arguments, *rest):
            write(record, tool, {"bad": {1}} if arguments.get("settle_ms") == 7 else arguments, *rest)

        with mock.patch.object(journal.Journal, "_write", flaky), contextlib.redirect_stderr(io.StringIO()) as said:
            for settle in (0, 7, 7, 0):
                self.call("step", segments=[{"ms": 100}], settle_ms=settle)
            self.call("end_session")
        self.assertEqual([entry["call"] for entry in self.log()[1]], [1, 2, 5, 6])
        self.assertEqual(said.getvalue().count("missing from this session's record"), 1)

    def test_a_session_that_ends_unwritten_is_still_over(self):
        with mock.patch.object(journal.Journal, "_write", side_effect=OSError("disk full")), \
                contextlib.redirect_stderr(io.StringIO()):
            self.call("end_session")
        self.assertIsNone(self.server._journal.session)

    def test_a_record_that_fails_does_not_stop_play(self):
        with mock.patch.object(journal.Journal, "_write", side_effect=OSError("disk full")), \
                contextlib.redirect_stderr(io.StringIO()) as said:
            for _ in range(2):
                self.assertFalse(self.call("step", segments=[{"ms": 100}])["isError"])
        self.assertEqual(said.getvalue().count("disk full"), 1)

    def test_the_oldest_records_make_room_and_nothing_else_is_touched(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for name in ("20260101-000000-old", "20260102-000000-mixed", "20260103-000000-kept", "holiday"):
                (root / name).mkdir()
                (root / name / journal.LOG).write_bytes(b"x" * 100)
                (root / name / "0001-1.png").write_bytes(b"x" * 100)
                os.utime(root / name / journal.LOG, (0, 0))
            (root / "20260102-000000-mixed" / "mine.txt").write_text("keep")
            recent = root / "20260101-000000-recent"
            recent.mkdir()
            (recent / journal.LOG).write_bytes(b"x" * 100)
            made = journal.Journal(root, most_bytes=300)
            made.record("start_game", {}, {"content": [], "isError": False}, 0.1, "New Game!")
            self.assertEqual(sorted(p.name for p in root.iterdir() if p != made.session),
                             ["20260101-000000-recent", "20260102-000000-mixed", "20260103-000000-kept", "holiday"])
            self.assertEqual([p.name for p in (root / "20260102-000000-mixed").iterdir()], ["mine.txt"])
            self.assertTrue(made.session.name.endswith("-new-game"))

    def test_where_it_goes_is_the_users_choice(self):
        with mock.patch.dict(os.environ, {"JOSHUA_LOG": "off"}):
            self.assertIsNone(journal.from_environment())
        with mock.patch.dict(os.environ, {"JOSHUA_LOG": "elsewhere"}):
            self.assertEqual(journal.from_environment().folder, Path("elsewhere"))
        with mock.patch.dict(os.environ, {"JOSHUA_LOG": "", "JOSHUA_GAMES": str(Path("some") / "games.json")}):
            self.assertEqual(journal.from_environment().folder, Path("some") / "sessions")


class RegionTriggerTests(ToolTests):
    def setUp(self):
        super().setUp()
        self.server.session.frame = capture.Frame(
            capture.encode_rgb(320, 180, bytes(320 * 180 * 3)), 320, 180, 320, 180, False
        )

    def test_watcher_ends_when_watched_region_changes(self):
        # 20x10 sample pictures; screenshot size is 200x100 (10x scale).
        # Watch bottom-right quadrant: [100, 50, 200, 100] -> sample box [10, 5, 20, 10].
        base = bytearray(WIDE * HIGH * 3)
        changed_outside = bytearray(base)
        for y in range(5):
            for x in range(10):
                i = (y * WIDE + x) * 3
                changed_outside[i:i + 3] = b"\xff\xff\xff"
        changed_inside = bytearray(changed_outside)
        for y in range(5, 10):
            for x in range(10, 20):
                i = (y * WIDE + x) * 3
                changed_inside[i:i + 3] = b"\xff\xff\xff"

        shots = iter([
            watch.Picture(WIDE, HIGH, bytes(base)),
            watch.Picture(WIDE, HIGH, bytes(changed_outside)),
            watch.Picture(WIDE, HIGH, bytes(changed_outside)),
            watch.Picture(WIDE, HIGH, bytes(changed_inside)),
        ])
        watcher = watch.Watcher(stop_when_blocked=False, stop_on_change=((100, 50, 200, 100), (200, 100), 5.0))
        watcher.begin(lambda width: next(shots))
        seg = timeline.Segment(ms=1000, keys=("w",))
        ended = next((at for at in range(0, 1001, 200) if watcher(0, seg, at)), None)
        self.assertEqual(ended, 600)
        self.assertIn("[100, 50, 200, 100]", watcher.triggered)
        self.assertIsNone(watcher.blocked)

    def test_step_stop_on_change_works_on_short_step_and_reports_reason(self):
        shots = iter([picture(0, base=0), picture(100, shade=220, base=0)])
        self.server.session.view = lambda heading: next(shots, picture(100, shade=220, base=0))
        reply = self.call("step", segments=[{"ms": 400, "keys": ["w"]}],
                          stop_on_change={"region": [0, 0, 320, 180], "threshold": 5})
        self.assertFalse(reply["isError"])
        said = self.said(reply)
        self.assertIn("ended the input early", said)
        self.assertIn("changed by", said)

    def test_step_stop_on_change_validation(self):
        for bad in (
            "not-a-dict",
            {},
            {"region": [0, 0, 5, 5]},
            {"region": [0, 0, 40, 40], "threshold": 0},
            {"region": [0, 0, 40, 40], "threshold": True},
            {"region": [0, 0, 40, 40], "extra": 1},
        ):
            self.assertTrue(self.call("step", segments=[{"ms": 400}], stop_on_change=bad)["isError"])


class GridOverlayTests(ToolTests):
    def setUp(self):
        super().setUp()
        self.server.session.frame = capture.Frame(
            capture.encode_rgb(320, 180, bytes(320 * 180 * 3)), 320, 180, 320, 180, False
        )

    def test_look_with_grid_overlays_without_mutating_cached_frame(self):
        before_png = self.server.session.frame.png
        reply = self.call("look", grid=True)
        self.assertFalse(reply["isError"])
        self.assertIn("Coordinate grid overlaid", self.said(reply))
        returned_png = base64.b64decode(reply["content"][1]["data"])
        self.assertNotEqual(returned_png, before_png)
        self.assertEqual(self.server.session.frame.png, before_png)
        decoded = capture.decode_png_rgb(returned_png)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded[:2], (320, 180))
        width, _, rgb = decoded
        lit = [x for x in range(width) if all(any(rgb[(y * width + x) * 3:][:3]) for y in range(100, 140))]
        self.assertEqual(lit, [50, 100, 150, 200, 250, 300])  # the frame is black, so these are the lines

    def test_look_region_with_grid(self):
        reply = self.call("look", region=[50, 40, 150, 120], grid=True)
        self.assertFalse(reply["isError"])
        self.assertIn("whole-screenshot pixels", self.said(reply))

    def test_look_rejects_non_boolean_grid(self):
        self.assertTrue(self.call("look", grid="yes")["isError"])




class SwarmUpgradeTests(ToolTests):
    def test_timeline_scroll_type_text_and_alt_enter(self):
        segs = timeline.parse([
            {"ms": 120, "scroll": [0, -3]},
            {"ms": 120, "scroll": [1, -2]},
            {"ms": 150, "type_text": "hello world\t1\n"},
        ])
        self.assertEqual(segs[0].scroll, (0, -3))
        self.assertEqual(segs[1].scroll, (1, -2))
        self.assertEqual(segs[2].type_text, "hello world\t1\n")

        with self.assertRaises(JoshuaError):
            timeline.parse([{"ms": 100, "keys": ["alt", "enter"]}])
        for alt in ("alt", "rightalt"):
            with self.subTest(alt), self.assertRaisesRegex(JoshuaError, "would leave the game"):
                timeline.parse([{"ms": 100, "keys": [alt, "numpad_enter"]}])
        with self.assertRaises(JoshuaError):
            timeline.parse([{"ms": 100, "type_text": "bad\x00char"}])
        with self.assertRaises(JoshuaError):
            timeline.parse([{"ms": 100, "type_text": "x" * (timeline.MAX_TEXT + 1)}])
        with self.assertRaises(JoshuaError):
            timeline.parse([{"ms": 100, "scroll": "down"}])
        for bad in ([0, 0.5], [0, timeline.MAX_SCROLL + 1], [0, float("nan")], [0]):  # notches, not pixels
            with self.assertRaisesRegex(JoshuaError, "whole notches"):
                timeline.parse([{"ms": 100, "scroll": bad}])

    def test_the_skill_and_the_tool_agree_on_which_way_is_down(self):
        from joshua import server
        step = next(tool for tool in server.TOOLS if tool["name"] == "step")
        tool = step["inputSchema"]["properties"]["segments"]["items"]["properties"]["scroll"]["description"]
        skill = (support.PROJECT / "skills" / "joshua" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("[0, 3] scrolls down three notches, [0, -3] up", tool)
        self.assertIn("`[0, 3]` down three notches, `[0, -3]` up", " ".join(skill.split()))
        self.assertEqual(timeline.notches((0, 3)), [(0, 1)] * 3)

    def test_network_allows_ipv4_mapped_ipv6_loopback(self):
        from joshua import network
        self.assertTrue(network.allowed_address("::ffff:127.0.0.1"))
        self.assertTrue(network.allowed_address("::ffff:100.100.1.2"))  # Tailscale's
        self.assertFalse(network.allowed_address("::ffff:8.8.8.8"))

    def test_notes_append_and_backup(self):
        from joshua import config, notes
        game = config.BrowserGame(name="demo", url="http://127.0.0.1:8000")
        with tempfile.TemporaryDirectory() as root:
            cfg = Path(root) / "nested" / "games.json"
            with mock.patch.object(notes.config, "config_path", return_value=cfg):
                notes.write(game, "first line")
                self.assertEqual(notes.read(game), "first line")
                notes.write(game, "second line", mode="append")
                saved = notes.read(game)
                self.assertIn("first line", saved)
                self.assertIn("second line", saved)
                notes.write(game, "replaced", mode="replace")
                self.assertEqual(notes.read(game), "replaced")
                bak = notes.path(game).with_suffix(".md.bak")
                self.assertTrue(bak.is_file())
                self.assertIn("second line", bak.read_text(encoding="utf-8"))

    def test_leftpaused_roundtrip_and_bomb_rejection(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = Path(root) / "games.json"
            pic = watch.Picture(4, 4, bytes([10, 20, 30] * 16))
            with mock.patch.object(leftpaused.config, "config_path", return_value=cfg):
                leftpaused.write(1234, 999, pic)
                loaded = leftpaused.read(1234, 999)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded.rgb, pic.rgb)
                bomb = base64.b64encode(zlib.compress(b"\x00" * (4 * 4 * 3 + 100))).decode("ascii")
                leftpaused.path().write_text(json.dumps({
                    "pid": 1234, "started": 999, "width": 4, "height": 4, "rgb": bomb
                }), encoding="utf-8")
                self.assertIsNone(leftpaused.read(1234, 999))

    def test_a_damaged_pause_note_costs_little_memory(self):
        """Anything could be in the file: no more is unpacked than the picture it claims, which has to be small."""
        def note(width, height, size):
            return json.dumps({"pid": 1, "started": 2, "width": width, "height": height,
                               "rgb": base64.b64encode(zlib.compress(bytes(size))).decode("ascii")})

        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(leftpaused.config, "config_path", return_value=Path(root) / "games.json"):
            leftpaused.path().write_text(note(4, 4, 64 << 20), encoding="utf-8")
            tracemalloc.start()
            try:
                self.assertIsNone(leftpaused.read(1, 2))
                self.assertLess(tracemalloc.get_traced_memory()[1], 4 << 20)
            finally:
                tracemalloc.stop()
            for width, height, fine in ((512, 1, True), (513, 1, False), (1, 513, False), (0, 4, False)):
                with self.subTest(width=width, height=height):
                    leftpaused.path().write_text(note(width, height, width * height * 3), encoding="utf-8")
                    self.assertEqual(leftpaused.read(1, 2) is not None, fine)

    def test_look_around_marks_current_and_stuck_catches_repeat_loop(self):
        self.server._current = False
        reply = self.call("look_around", angle=45)
        self.assertFalse(reply["isError"])
        self.assertTrue(self.server._current)

        same = capture.Frame(capture.encode_rgb(80, 40, bytes(80 * 40 * 3)), 80, 40, 80, 40, False)
        self.server.session.frame = same
        for _ in range(3):
            res = self.call("step", segments=[{"ms": 100, "keys": ["e"]}])
        self.assertIn("same action", self.said(res))

    def test_capture_difference_handles_filtered_pngs(self):
        import struct
        def make_sub_filtered_png(w, h, r, g, b):
            row = bytes([1, r, g, b]) + bytes((w - 1) * 3)
            raw = row * h
            def chunk(kind, data):
                return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data) & 0xffffffff)
            ihdr = struct.pack("!IIBBBBB", w, h, 8, 2, 0, 0, 0)
            return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        fa = capture.Frame(make_sub_filtered_png(16, 8, 10, 10, 10), 16, 8, 16, 8, False)
        fb = capture.Frame(make_sub_filtered_png(16, 8, 220, 220, 220), 16, 8, 16, 8, False)
        diff = capture.difference(fa, fb)
        self.assertIsNotNone(diff)
        self.assertEqual(diff.pixels, 128)
        self.assertEqual(diff.total, 128)
        self.assertEqual(diff.box, (0, 0, 16, 8))


if __name__ == "__main__":
    unittest.main()
