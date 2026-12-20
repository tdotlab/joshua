"""Server/watcher integration without sending input to a real game."""
import random
import unittest

import support  # noqa: F401
from joshua import capture, config, watch
from joshua.result import Result
from joshua.server import Server


class FakeSession:
    def __init__(self, degrees, pictures):
        self.game = config.BrowserGame(name="fixture", url="http://127.0.0.1/", degrees_per_100px=degrees)
        self.frame = capture.Frame(capture.encode_rgb(100, 100, bytes(30000)), 100, 100, 100, 100, False)
        self.pictures = iter(pictures)

    def step(self, segments, settle_ms=100, watcher=None):
        played = 0
        if watcher:
            watcher.begin(lambda width: next(self.pictures, None))
        for index, segment in enumerate(segments):
            for at in range(50, segment.ms + 1, 50):
                played += 50
                if watcher and watcher(index, segment, at):
                    return Result(self.frame, played, played, state="clock", changed=10)
        return Result(self.frame, played, played, state="clock", changed=10)


def outdoor_pictures():
    rng = random.Random(1)
    ground = [rng.randrange(256) for _ in range(100 * 100)]
    for n in range(12):
        shades = [200 + 20 * (n % 3) if i < 1000 else value for i, value in enumerate(ground)]
        yield watch.Picture(100, 100, bytes(c for v in shades for c in (v, v, v)))


class ServerWatcherTests(unittest.TestCase):
    def run_step(self, degrees, pictures, segments, **kwargs):
        server = Server()
        server.session = FakeSession(degrees, pictures)
        server._current = True
        content = server.tool_step(segments, **kwargs)
        return " ".join(item["text"] for item in content if item["type"] == "text")

    def test_calibrated_camera_detects_obstruction_under_moving_clouds(self):
        segments = [{"ms": 2000, "keys": ["w"]}]
        calibrated = self.run_step(9, outdoor_pictures(), segments)
        fixed = self.run_step(None, outdoor_pictures(), segments)
        self.assertIn("probably blocked", calibrated)
        self.assertNotIn("probably blocked", fixed)

    def test_short_walk_reports_stalling_but_wait_does_not(self):
        still = lambda: [watch.Picture(100, 100, bytes(30000)) for _ in range(10)]
        walk = self.run_step(9, still(), [{"ms": 800, "keys": ["w"]}])
        wait = self.run_step(9, still(), [{"ms": 800}])
        after_wait = self.run_step(9, still(), [{"ms": 800, "keys": ["w"]}, {"ms": 400}])
        self.assertIn("something may be in the way", walk)
        self.assertNotIn("in the way", wait)
        self.assertNotIn("in the way", after_wait)

    def test_short_region_trigger_still_ends_and_reports_change(self):
        black = watch.Picture(100, 100, bytes(30000))
        white = watch.Picture(100, 100, bytes([255]) * 30000)
        text = self.run_step(9, [black, white], [{"ms": 400, "keys": ["w"]}],
                             stop_on_change={"region": [0, 0, 100, 100]})
        self.assertIn("region [0, 0, 100, 100] changed", text)
        self.assertIn("Input played for 200 ms", text)
        self.assertNotIn("in the way", text)

    def test_disabling_blocked_stop_preserves_full_walk(self):
        still = [watch.Picture(100, 100, bytes(30000)) for _ in range(12)]
        text = self.run_step(9, still, [{"ms": 2000, "keys": ["w"]}], stop_when_blocked=False)
        self.assertIn("Input played for 2000 ms", text)
        self.assertNotIn("probably blocked", text)
