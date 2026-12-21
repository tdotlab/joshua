"""Typed text that Windows takes only part of. No real input is sent."""
import unittest
from unittest.mock import Mock, patch

import support

if support.sys.platform != "win32":
    raise unittest.SkipTest("the Windows backend; its tests need Windows")

from joshua import JoshuaError, keyboard, timeline


class UnicodeSafetyTests(unittest.TestCase):
    def test_partial_unicode_down_attempts_release_and_records_input(self):
        calls = []
        def send(count, events, size):
            calls.append([(events[i].ki.wScan, events[i].ki.dwFlags) for i in range(count)])
            return 1 if len(calls) == 1 else count

        activity = Mock()
        player = keyboard.Player(activity, lambda: None, lambda p: p, lambda: True)
        with patch.object(keyboard.api, "SendInput", side_effect=send):
            _, reason = player.play(timeline.parse([{"ms": 10, "type_text": "ab"}]))
        self.assertIn("Windows blocked", reason)
        self.assertTrue(player.sent_any)
        self.assertEqual(calls[1], [(ord("a"), keyboard.api.KEYEVENTF_UNICODE | keyboard.api.KEYEVENTF_KEYUP)])
        activity.mark.assert_called()

    def test_partial_boundaries_and_failed_cleanup(self):
        for sent in (0, 1, 2, 3):
            with self.subTest(sent=sent):
                calls = []
                def send(count, events, size):
                    calls.append([(events[i].ki.wScan, events[i].ki.dwFlags) for i in range(count)])
                    return sent if len(calls) == 1 else 0
                player = keyboard.Player(Mock(), lambda: None, lambda p: p, lambda: True)
                with patch.object(keyboard.api, "SendInput", side_effect=send):
                    _, reason = player.play(timeline.parse([{"ms": 10, "type_text": "😀"}]))
                self.assertIn("Windows blocked", reason)
                self.assertEqual(player.sent_any, sent > 0)
                self.assertEqual(len(calls), 2 if sent % 2 else 1)
                if sent % 2:
                    self.assertEqual(calls[1], [(calls[0][sent - 1][0],
                        keyboard.api.KEYEVENTF_UNICODE | keyboard.api.KEYEVENTF_KEYUP)])

    def test_lone_surrogate_rejected_before_any_segment_plays(self):
        player = keyboard.Player(Mock(), lambda: None, lambda p: p, lambda: True)
        with patch.object(keyboard.api, "SendInput") as send:
            with self.assertRaisesRegex(JoshuaError, "segment 1.*type_text"):
                player.play(timeline.parse([{"ms": 10, "keys": ["w"]}, {"ms": 10, "type_text": "\ud800"}]))
        send.assert_not_called()
