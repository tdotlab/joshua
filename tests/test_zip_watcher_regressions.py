import unittest

import support  # noqa: F401
from joshua import timeline, watch


class WatcherRegressions(unittest.TestCase):
    def test_outdoor_motion_is_detected_as_blocked_when_view_should_move(self):
        def picture(n):
            rgb = bytearray()
            for pixel in range(10000):
                value = 255 if (pixel % 100) % 2 else 0
                if n * 100 <= pixel < (n + 1) * 100:
                    value = 255 - value
                rgb.extend((value, value, value))
            return watch.Picture(100, 100, bytes(rgb))
        shots = iter(picture(n) for n in range(8))
        watcher = watch.Watcher(view_moves=True)
        watcher.begin(lambda width: next(shots))
        segment = timeline.Segment(ms=1600, keys=('w',))
        self.assertTrue(any(watcher(0, segment, at) for at in range(200, 1601, 200)))

    def test_tiny_nonrepeating_flicker_counts_as_frozen(self):
        patterns = [(0,1,2,3), (0,1,4,5), (0,2,4,6), (0,3,5,6), (1,2,5,6), (1,3,4,6), (2,3,4,5)]
        def picture(pattern):
            rgb = bytearray(30000)
            for pixel in pattern:
                rgb[pixel * 3:pixel * 3 + 3] = b'\xff' * 3
            return watch.Picture(100, 100, bytes(rgb))
        shots = iter(map(picture, patterns))
        watcher = watch.Watcher()
        watcher.begin(lambda width: next(shots))
        segment = timeline.Segment(ms=1400, keys=('w',))
        self.assertTrue(any(watcher(0, segment, at) for at in range(200, 1401, 200)))

    def test_slow_steady_progress_does_not_stop_walk(self):
        def picture(n):
            return watch.Picture(100, 100, bytes([255]) * (n * 30) + bytes(30000 - n * 30))

        shots = iter(picture(n) for n in range(12))
        watcher = watch.Watcher()
        watcher.begin(lambda width: next(shots))
        segment = timeline.Segment(ms=2400, keys=("w",))
        self.assertFalse(any(watcher(0, segment, at) for at in range(200, 2401, 200)))

    def test_trigger_compares_against_view_before_input_starts(self):
        before = watch.Picture(10, 10, bytes(300))
        after = watch.Picture(10, 10, bytes([255]) * 300)
        current = [before]
        watcher = watch.Watcher(False, stop_on_change=((0, 0, 10, 10), (10, 10), 5))
        watcher.begin(lambda width: current[0])
        current[0] = after  # input immediately changes the view, before the first callback
        segment = timeline.Segment(ms=1000, keys=("w",))
        self.assertFalse(watcher(0, segment, 0))
        self.assertTrue(watcher(0, segment, 200))
        self.assertIsNotNone(watcher.triggered)
