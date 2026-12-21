"""Input regressions: no real input, game or browser is started."""
import unittest
from unittest import mock

import support

if support.sys.platform != "win32":
    raise unittest.SkipTest("the Windows backend; its tests need Windows")

from joshua import JoshuaError, browser, keyboard, timeline


class NativeScrollTests(unittest.TestCase):
    def test_scroll_outside_game_is_refused_without_input(self):
        player = keyboard.Player(mock.Mock(), lambda: None, lambda point: point, lambda: False)
        with mock.patch.object(keyboard, "_send") as send:
            with self.assertRaisesRegex(JoshuaError, "pointer.*not over the game"):
                player.play(timeline.parse([{"ms": 10, "scroll": [1, 2]}]))
            send.assert_not_called()

    def test_scroll_turns_the_wheel_a_notch_at_a_time(self):
        player = keyboard.Player(mock.Mock(), lambda: None, lambda point: point, lambda: True)
        with mock.patch.object(keyboard, "_send") as send:
            player.play(timeline.parse([{"ms": 10, "scroll": [3, 4]}]))
        events = [event.mi for call in send.call_args_list for event in call.args]
        self.assertEqual([event.dwFlags for event in events],
                         [keyboard.api.MOUSEEVENTF_WHEEL, keyboard.api.MOUSEEVENTF_HWHEEL] * 3
                         + [keyboard.api.MOUSEEVENTF_WHEEL])
        # Windows counts 120 to a notch, and a wheel turned towards the user, which scrolls down, as negative.
        down, right = -120 & 0xFFFFFFFF, 120
        self.assertEqual([event.mouseData for event in events], [down, right] * 3 + [down])

    def test_scroll_up_and_left(self):
        player = keyboard.Player(mock.Mock(), lambda: None, lambda point: point, lambda: True)
        with mock.patch.object(keyboard, "_send") as send:
            player.play(timeline.parse([{"ms": 10, "scroll": [-1, -1]}]))
        self.assertEqual([event.mi.mouseData for event in send.call_args.args], [120, -120 & 0xFFFFFFFF])

    def test_scroll_checks_pointer_after_warp(self):
        over = mock.Mock(return_value=True)
        player = keyboard.Player(mock.Mock(), lambda: None, lambda point: point, over)
        with mock.patch.object(keyboard, "_send"), mock.patch.object(keyboard.api, "SetCursorPos", return_value=1) as move:
            over.side_effect = lambda: move.called
            player.play(timeline.parse([{"ms": 10, "mouse_to": [5, 6], "scroll": [0, 1]}]))
        move.assert_called_once_with(5, 6)
        over.assert_called_once()


class BrowserTimingTests(unittest.TestCase):
    def test_instant_inputs_follow_prior_segment_game_time(self):
        for field, value in (("scroll", [0, 1]), ("type_text", "hello")):
            with self.subTest(field=field):
                events = []
                page = mock.Mock()
                page.clock.fast_forward.side_effect = lambda ms: events.append(("time", ms))
                page.mouse.wheel.side_effect = lambda *args: events.append(("scroll", args))
                page.keyboard.insert_text.side_effect = lambda text: events.append(("type_text", text))
                player = browser.Player(page, lambda *_: False, (100, 100), 100)
                player.play(timeline.parse([{"ms": 20}, {"ms": 20, field: value}]), 0)
                self.assertEqual(events[0], ("time", 20))
                self.assertEqual(events[1][0], field)
                self.assertEqual(events[2], ("time", 20))
