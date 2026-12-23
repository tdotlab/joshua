"""Tests that launch no game, suspend nothing and send no real input."""

import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path
from unittest import mock

import support

if support.sys.platform != "win32":
    raise unittest.SkipTest("the Windows backend; its tests need Windows")
from joshua import JoshuaError, capture, config, hold, keyboard, leftpaused, process, timeline, trial, watch, window
from joshua import session as session_module
from joshua.lock import PlayerLock
from joshua.server import Server
from joshua.session import Result, Session


class TimelineTests(unittest.TestCase):
    def test_accepts_a_normal_step(self):
        segments = timeline.parse([{"ms": 200, "keys": ["Up", "up", "left"]},
                                   {"ms": 100, "buttons": ["left"], "mouse_to": [10.4, 20.6]}])
        self.assertEqual(segments[0].keys, ("up", "left"))
        self.assertEqual(segments[1].mouse_to, (10, 21))

    def test_escape_is_esc_under_the_same_rules(self):
        self.assertEqual(timeline.parse([{"ms": 100, "keys": ["Escape"]}])[0].keys, ("esc",))
        with self.assertRaises(JoshuaError):
            timeline.parse([{"ms": 100, "keys": ["alt", "escape"]}])

    def test_common_aliases_and_forbidden_alias_combinations(self):
        parsed = timeline.parse([
            {"ms": 100, "keys": ["Return", "Spacebar", "Control", "LShift", "ArrowUp", "PgUp", "PgDn", "Del", "Ins"]},
            {"ms": 100, "keys": ["RAlt"]},
        ])
        self.assertEqual(parsed[0].keys, (
            "enter", "space", "ctrl", "shift", "up", "pageup", "pagedown", "delete", "insert"))
        self.assertEqual(parsed[1].keys, ("rightalt",))
        for bad in (["lalt", "tab"], ["control", "escape"], ["rctrl", "lalt", "f12"], ["lalt", "f4"]):
            with self.subTest(bad=bad), self.assertRaises(JoshuaError):
                timeline.parse([{"ms": 100, "keys": bad}])

    def test_rejects_bad_steps(self):
        bad = {
            "empty": [],
            "not a list": {"ms": 100},
            "too short": [{"ms": 1}],
            "boolean duration": [{"ms": True}],
            "total too long": [{"ms": 10000}, {"ms": 10000}],
            "too many": [{"ms": 10}] * (timeline.MAX_SEGMENTS + 1),
            "unknown key": [{"ms": 100, "keys": ["windows"]}],
            "unknown button": [{"ms": 100, "buttons": ["fourth"]}],
            "unknown field": [{"ms": 100, "hold": True}],
            "bad point": [{"ms": 100, "mouse_to": [1]}],
            "alt tab": [{"ms": 100, "keys": ["alt", "tab"]}],
            "ctrl esc": [{"ms": 100, "keys": ["rightctrl", "esc"]}],
            "abort chord": [{"ms": 100, "keys": ["ctrl", "alt", "f12"]}],
        }
        for name, raw in bad.items():
            with self.subTest(name), self.assertRaises(JoshuaError):
                timeline.parse(raw)

    def test_alt_f4_cannot_close_the_game(self):
        # end_session leaves open a game the user started; Alt+F4 must not get around that
        for alt in ("alt", "rightalt"):
            with self.subTest(alt), self.assertRaisesRegex(JoshuaError, "end_session"):
                timeline.parse([{"ms": 100, "keys": [alt, "f4"]}])
        self.assertEqual(timeline.parse([{"ms": 100, "keys": ["f4"]}])[0].keys, ("f4",))


class PlayerTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        patcher = mock.patch.object(keyboard, "_send", lambda *events: self.sent.extend(events))
        patcher.start()
        self.addCleanup(patcher.stop)

    def player(self, guard=lambda: None, over_game=lambda: True):
        return keyboard.Player(keyboard.UserActivity(), guard, lambda point: point, over_game)

    def releases(self):
        return [(e.ki.wScan, bool(e.ki.dwFlags & 0x0002)) for e in self.sent if e.type == 1]

    def test_sends_nothing_when_the_game_is_not_ready(self):
        _, reason = self.player(guard=lambda: "no focus").play(timeline.parse([{"ms": 50, "keys": ["w"]}]))
        self.assertEqual(reason, "no focus")
        self.assertEqual(self.sent, [])

    def test_releases_keys_when_interrupted(self):
        calls = iter([None, None])
        _, reason = self.player(guard=lambda: next(calls, "lost focus")).play(
            timeline.parse([{"ms": 500, "keys": ["w", "shift"]}]))
        self.assertEqual(reason, "lost focus")
        self.assertEqual([up for _, up in self.releases()], [False, False, True, True])

    def test_input_that_cannot_be_sent_ends_the_step_and_says_how_far_it_got(self):
        played, reason = self.player(over_game=lambda: False).play(
            timeline.parse([{"ms": 30, "keys": ["w"]}, {"ms": 5000, "keys": ["w"], "buttons": ["left"]}]))
        self.assertIn("not over the game, so no button was pressed", reason)
        self.assertGreaterEqual(played, 30)
        self.assertLess(played, 2000)
        self.assertEqual([up for _, up in self.releases()], [False, True])

    def test_a_pointer_that_will_not_move_clicks_nothing(self):
        with mock.patch.object(keyboard.api, "SetCursorPos", return_value=0):
            _, reason = self.player().play(
                timeline.parse([{"ms": 20, "mouse_to": [5, 6], "buttons": ["left"]}]))
        self.assertIn("could not move the mouse cursor", reason)
        self.assertEqual(self.sent, [])

    def test_when_windows_cannot_say_the_user_is_taken_to_be_active(self):
        with mock.patch.object(keyboard.api, "GetTickCount", return_value=10 ** 6), \
                mock.patch.object(keyboard.api, "GetLastInputInfo", return_value=0):
            self.assertEqual(keyboard.UserActivity().idle_ms(), 0)

    def test_a_watcher_sees_the_segments_and_can_end_them(self):
        seen = []

        def watcher(index, segment, at, left):
            seen.append((index, round(at + left)))
            return index == 1

        played, reason = self.player().play(
            timeline.parse([{"ms": 40, "keys": ["w"]}, {"ms": 5000, "keys": ["w", "a"]}, {"ms": 5000}]), watcher)
        self.assertIsNone(reason)
        self.assertLess(played, 2000)
        self.assertEqual(seen[0], (0, 40))
        self.assertEqual(seen[-1], (1, 5000))
        self.assertEqual([up for _, up in self.releases()], [False, False, True, True])

    def test_a_watcher_that_fails_does_not_leave_keys_held(self):
        def watcher(*_):
            raise RuntimeError("bug")

        with self.assertRaises(RuntimeError):
            self.player().play(timeline.parse([{"ms": 50, "keys": ["w"]}]), watcher)
        self.assertEqual([up for _, up in self.releases()], [False, True])

    def test_one_release_that_fails_does_not_keep_the_others_held(self):
        attempts = []

        def send(*events):
            attempts.extend(events)
            ups = [e for e in attempts if e.type == 1 and e.ki.dwFlags & 0x0002]
            if len(ups) == 1 and events[0] is ups[0]:
                raise JoshuaError("Windows blocked the input")
            self.sent.extend(events)

        with mock.patch.object(keyboard, "_send", send):
            _, reason = self.player().play(
                timeline.parse([{"ms": 20, "keys": ["w", "a", "shift"], "buttons": ["left"]}]))
        self.assertIn("may still be held down (Windows blocked the input)", reason)
        attempted_ups = [e.ki.wScan for e in attempts if e.type == 1 and e.ki.dwFlags & 0x0002]
        self.assertEqual(sorted(attempted_ups), sorted(timeline.KEYS[k][0] for k in ("w", "a", "shift")))
        self.assertEqual(len([e for e in attempts if e.type == 0]), 2)  # the button went down and up

    def test_the_pause_key_is_sent_as_a_virtual_key(self):
        # Pause has no usable single scan code: scan 0x45 on its own reads as Num Lock.
        self.player().play(timeline.parse([{"ms": 20, "keys": ["alt", "pause"]}]))
        pause = [e.ki for e in self.sent if e.ki.wVk]
        self.assertEqual([k.wVk for k in pause], [0x13, 0x13])
        self.assertEqual([k.wScan for k in pause], [0x45, 0x45])
        self.assertEqual([k.dwFlags for k in pause], [0, 0x0002])
        alt = [e.ki for e in self.sent if not e.ki.wVk]
        self.assertEqual([k.dwFlags for k in alt], [0x0008, 0x000A])

    def test_keeps_a_key_held_across_segments(self):
        self.player().play(timeline.parse([{"ms": 10, "keys": ["w"]}, {"ms": 10, "keys": ["w", "a"]}]))
        scans = self.releases()
        w_scan = timeline.KEYS["w"][0]
        self.assertEqual([up for scan, up in scans if scan == w_scan], [False, True])


class CaptureTests(unittest.TestCase):
    def test_png_holds_the_pixels(self):
        data = capture.encode_png(2, 1, bytes([3, 2, 1, 0, 6, 5, 4, 0]))
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        position, chunks = 8, {}
        while position < len(data):
            length = struct.unpack_from(">I", data, position)[0]
            kind = data[position + 4:position + 8]
            body = data[position + 8:position + 8 + length]
            self.assertEqual(struct.unpack_from(">I", data, position + 8 + length)[0],
                             zlib.crc32(kind + body))
            chunks[kind] = body
            position += 12 + length
        self.assertEqual(struct.unpack(">II", chunks[b"IHDR"][:8]), (2, 1))
        self.assertEqual(zlib.decompress(chunks[b"IDAT"]), bytes([0, 1, 2, 3, 4, 5, 6]))

    def test_scaling_keeps_the_shape(self):
        self.assertEqual(capture.scaled_size(1920, 1080, 1280), (1280, 720))
        self.assertEqual(capture.scaled_size(640, 480, 1280), (640, 480))

    def test_rounded_corners_show_nothing_from_behind_the_window(self):
        pixels = bytearray(b"\xff") * (32 * 24 * 4)
        capture.blacken_corners(pixels, 32, 24, 8)

        def lit(x, y):
            return any(pixels[(y * 32 + x) * 4:(y * 32 + x) * 4 + 3])

        # Windows 11 at 100% scaling: the pixels seen showing through, seven in from each side.
        for x, y in ((0, 23), (6, 23), (0, 17), (31, 23), (25, 23), (0, 0), (31, 0)):
            self.assertFalse(lit(x, y), (x, y))
        for x, y in ((16, 12), (8, 23), (0, 15), (4, 19), (31, 8)):
            self.assertTrue(lit(x, y), (x, y))

    def test_no_radius_leaves_the_picture_alone(self):
        pixels = bytearray(b"\xff") * (8 * 8 * 4)
        capture.blacken_corners(pixels, 8, 8, 0)
        self.assertEqual(pixels, bytearray(b"\xff") * (8 * 8 * 4))

    def test_the_corner_grows_with_display_scaling_and_shrinks_with_the_picture(self):
        self.assertEqual(capture.corner_radius(96, 1.0), 8)
        self.assertEqual(capture.corner_radius(144, 1.0), 12)
        self.assertEqual(capture.corner_radius(96, 0.5), 5)   # halved, plus one for blended edges


def picture(width=8, height=6, *lit):
    """A real black frame with the given (x, y) pixels turned white."""
    pixels = bytearray(width * height * 4)
    for x, y in lit:
        pixels[(y * width + x) * 4:(y * width + x) * 4 + 3] = b"\xff\xff\xff"
    return capture.Frame(capture.encode_png(width, height, pixels), width, height, width, height, not lit)


class DifferenceTests(unittest.TestCase):
    def test_the_same_pixels_are_no_change(self):
        self.assertIsNone(capture.difference(picture(8, 6, (1, 1)), picture(8, 6, (1, 1))))

    def test_counts_and_bounds_what_changed(self):
        change = capture.difference(picture(8, 6, (2, 1)), picture(8, 6, (5, 4)))
        self.assertEqual((change.pixels, change.total, change.box), (2, 48, (2, 1, 6, 5)))

    def test_one_colour_channel_is_enough(self):
        pixels = bytearray(8 * 6 * 4)
        pixels[(3 * 8 + 7) * 4 + 1] = 1  # the faintest green, in the last column
        faint = capture.Frame(capture.encode_png(8, 6, pixels), 8, 6, 8, 6, False)
        change = capture.difference(picture(), faint)
        self.assertEqual((change.pixels, change.box), (1, (7, 3, 8, 4)))

    def test_a_new_size_is_a_whole_change(self):
        change = capture.difference(picture(8, 6), picture(4, 3))
        self.assertEqual((change.pixels, change.box), (12, (0, 0, 4, 3)))

    def test_ignored_areas_do_not_count(self):
        before, after = picture(8, 6, (2, 1)), picture(8, 6, (5, 4))
        change = capture.difference(before, after, ignore=((4, 3, 7, 6),))
        self.assertEqual((change.pixels, change.box), (1, (2, 1, 3, 2)))
        self.assertIsNone(capture.difference(before, after, ignore=((4, 3, 7, 6), (0, 0, 3, 2))))

    def test_an_ignored_area_past_the_edge_is_cut_to_the_picture(self):
        before, after = picture(8, 6, (7, 5)), picture(8, 6)
        self.assertIsNone(capture.difference(before, after, ignore=((6, 4, 900, 900),)))
        self.assertIsNotNone(capture.difference(before, after, ignore=((900, 0, 950, 6),)))

    def test_visual_change_detects_noticeable_differences_and_ignores_noise(self):
        base = picture(8, 6)
        self.assertEqual(capture.visual_change(base, picture(8, 6)), 0.0)
        faint_pixels = bytearray(8 * 6 * 4)
        faint_pixels[0:3] = b"\x0f\x0f\x0f"  # 15 < NOTICEABLE_DELTA (16)
        faint = capture.Frame(capture.encode_png(8, 6, faint_pixels), 8, 6, 8, 6, False)
        self.assertEqual(capture.visual_change(base, faint), 0.0)
        moved = picture(8, 6, (2, 1))
        self.assertAlmostEqual(capture.visual_change(base, moved), 100 / 48)
        self.assertEqual(capture.visual_change(base, moved, ignore=((2, 1, 3, 2),)), 0.0)
        self.assertEqual(capture.visual_change(base, picture(4, 3)), 100.0)
        self.assertEqual(capture.visual_change(frame(b"a"), frame(b"a")), 0.0)
        self.assertIsNone(capture.visual_change(frame(b"a"), frame(b"b")))

    def test_decode_png_rgb_handles_all_filters_rgba_and_multi_idat(self):
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        def make_png(width, height, color_type, raw_scanlines, split=False):
            ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
            comp = zlib.compress(raw_scanlines, 4)
            idats = chunk(b"IDAT", comp[:len(comp) // 2]) + chunk(b"IDAT", comp[len(comp) // 2:]) if split else chunk(b"IDAT", comp)
            return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + idats + chunk(b"IEND", b"")

        # 4x5 RGBA image (color_type=6) using all 5 filter types (0..4) across the 5 rows
        w, h, bpp = 4, 5, 4
        rgba = bytearray()
        for y in range(h):
            for x in range(w):
                rgba.extend(((x * 37 + y * 53) & 255, (x * 19 + y * 71) & 255, (x * 11 + y * 29) & 255, 255))
        raw = bytearray()
        stride = w * bpp
        for y in range(h):
            cur = rgba[y * stride:(y + 1) * stride]
            prev = rgba[(y - 1) * stride:y * stride] if y > 0 else bytes(stride)
            raw.append(y)  # filter type 0, 1, 2, 3, 4
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                if y == 0:
                    pred = 0
                elif y == 1:
                    pred = a
                elif y == 2:
                    pred = b
                elif y == 3:
                    pred = (a + b) >> 1
                else:
                    pred = capture._paeth(a, b, c)
                raw.append((cur[i] - pred) & 255)
        decoded = capture.decode_png_rgb(make_png(w, h, 6, bytes(raw), split=True))
        expected_rgb = bytearray(w * h * 3)
        expected_rgb[0::3], expected_rgb[1::3], expected_rgb[2::3] = rgba[0::4], rgba[1::4], rgba[2::4]
        self.assertEqual(decoded, (w, h, bytes(expected_rgb)))

        # Unfiltered RGB PNG matches encode_png pixels
        rgb_frame = picture(4, 3, (2, 1))
        dec_rgb = capture.decode_png_rgb(rgb_frame.png)
        self.assertEqual(dec_rgb[:2], (4, 3))
        self.assertEqual(capture.rgb_visual_change(dec_rgb[2], dec_rgb[2], 4, 3), 0.0)
        base_rgb = capture.decode_png_rgb(picture(4, 3).png)
        self.assertAlmostEqual(capture.rgb_visual_change(base_rgb[2], dec_rgb[2], 4, 3), 100 / 12)
        self.assertIsNone(capture.decode_png_rgb(b"not a png"))
        # Unsupported color_type (grayscale=0) cannot decode -> visual_change returns None
        self.assertIsNone(capture.visual_change(rgb_frame, capture.Frame(make_png(4, 3, 0, bytes((1 + 4) * 3)), 4, 3, 4, 3, False)))
        # Supported RGBA PNG on small frame decodes cleanly in visual_change
        blank_rgba = capture.Frame(make_png(4, 3, 6, bytes((1 + 4 * 4) * 3)), 4, 3, 4, 3, False)
        self.assertAlmostEqual(capture.visual_change(rgb_frame, blank_rgba), 100 / 12)

    def test_rgb_visual_change_handles_noise_and_ignore_boxes(self):
        w, h = 8, 6
        a = bytes(w * h * 3)
        b = bytearray(a)
        b[0:3] = b"\x0f\x00\x00"  # below NOTICEABLE_DELTA (16)
        self.assertEqual(capture.rgb_visual_change(a, bytes(b), w, h), 0.0)
        b[(3 * w + 5) * 3] = 20
        self.assertAlmostEqual(capture.rgb_visual_change(a, bytes(b), w, h), 100 / (w * h))
        self.assertEqual(capture.rgb_visual_change(a, bytes(b), w, h, ignore=((5, 3, 6, 4),)), 0.0)


class World:
    """A pretend game under a pretend clock, for trying pause keys.

    A dot crosses the top row while the game runs. P pauses it, `lag` seconds
    later. With `overlay`, a pixel in the bottom row blinks whatever happens.
    """

    def __init__(self, toggles="p", lag=0.0, overlay=False, moving=True):
        self.toggles, self.lag, self.overlay, self.moving = toggles, lag, overlay, moving
        self.now = 0.0
        self.paused_at = None
        self.ran = 0.0  # game time before the current run
        self.since = 0.0
        self.pressed = []
        self.stop_when = lambda: None
        self.cover_when = lambda: None
        self.send = (True, None)

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def game_time(self):
        until = self.now if self.paused_at is None else min(self.now, self.paused_at)
        return self.ran + (max(0.0, until - self.since) if self.moving else 0.0)

    def look(self):
        problem = self.cover_when()
        if problem:
            return None, problem
        lit = [(int(self.game_time() * 10) % 16, 0)]
        if self.overlay and int(self.now * 4) % 2:
            lit.append((15, 8))
        return picture(16, 9, *lit), None

    def press(self, keys):
        self.pressed.append("+".join(keys))
        if self.send[0] and "+".join(keys) == self.toggles:
            if self.paused_at is None:
                self.paused_at = self.now + self.lag
            else:
                self.ran, self.since, self.paused_at = self.game_time(), self.now, None
        return self.send

    def run(self, pause_key=("p",), resume_key=None, watch_ms=3000, ignore=()):
        return trial.run(self.look, self.press, self.stop_when, pause_key, resume_key or pause_key, watch_ms,
                         clock=self.clock, sleep=self.sleep, ignore=ignore)


class TrialTests(unittest.TestCase):
    def said(self, found, pause_key=("p",), resume_key=None, pause_ms=100):
        parts = trial.report("toy", found, pause_key, resume_key or pause_key, pause_ms)
        return " ".join(p for p in parts if isinstance(p, str)), [p for p in parts if not isinstance(p, str)]

    def offered(self, text):
        return json.loads(text[text.index("{"):text.index("}") + 1])

    def test_a_key_that_pauses_is_confirmed_both_ways(self):
        world = World()
        found = world.run()
        self.assertEqual((found.verdict, found.came_back, found.problem), ("stopped", True, None))
        self.assertEqual(world.pressed, ["p", "p"])
        self.assertIsNone(world.paused_at, "the game was left paused")
        text, pictures = self.said(found)
        self.assertEqual(self.offered(text), {"hold": "pause_key", "pause_key": "p"})
        self.assertIn("never edits games.json", text)
        self.assertEqual(len(pictures), 2)

    def test_a_key_that_does_nothing_is_reported_as_still_moving(self):
        world = World()
        found = world.run(pause_key=("o",))
        self.assertEqual(found.verdict, "changing")
        self.assertEqual(world.pressed, ["o", "o"])
        self.assertEqual(found.leftover.box[1::2], (0, 1))  # the dot's row
        text, pictures = self.said(found, ("o",))
        self.assertIn("still changing", text)
        self.assertIn("Only if", text)
        self.assertIs(self.offered(text)["check_pause"], False)
        self.assertEqual(len(pictures), 4)
        self.assertNotEqual(pictures[1].png, pictures[2].png)  # the two taken while it should be paused

    def test_a_blinking_overlay_is_shown_as_a_small_area(self):
        found = World(overlay=True).run()
        self.assertEqual(found.verdict, "changing")
        self.assertEqual(found.leftover.box, (15, 8, 16, 9))
        self.assertIn("x 15-15, y 8-8", self.said(found)[0])

    def test_whole_view_movement_does_not_offer_check_pause_false(self):
        found = trial.Trial(
            verdict="changing", pressed=True, resumed=True, came_back=True,
            before=picture(16, 9), motion=capture.Change(50, 144, (0, 0, 16, 9)),
            earlier=picture(16, 9), paused=picture(16, 9, (1, 1)),
            leftover=capture.Change(30, 144, (0, 0, 12, 6)),
            after=picture(16, 9, (2, 2)),
        )
        text, _ = self.said(found, ("p",))
        self.assertIn("Too much of the view kept moving", text)
        self.assertNotIn("{", text)

    def test_a_small_changing_area_is_offered_as_one_to_ignore(self):
        text, _ = self.said(World(overlay=True).run())
        offered = self.offered(text)
        self.assertNotIn("check_pause", offered, "the check should stay on")
        left, top, right, bottom = offered["ignore_areas"][0]
        self.assertTrue(left <= 15 <= right and top <= 8 <= bottom, offered)
        self.assertTrue(right <= 15 and bottom <= 8, "cut to the picture")
        self.assertIn("widen", text)

    def test_an_ignored_overlay_lets_the_pause_be_seen(self):
        found = World(overlay=True).run(ignore=((15, 8, 16, 9),))
        self.assertEqual((found.verdict, found.came_back), ("stopped", True))
        self.assertNotIn("ignore_areas", self.offered(self.said(found)[0]))

    def test_every_offer_says_what_to_do_about_a_covering_pause_screen(self):
        for world in (World(), World(overlay=True)):
            text, _ = self.said(world.run())
            self.assertIn('"capture": "before_pause"', text)
            self.assertNotIn("capture", self.offered(text))

    def test_nothing_is_pressed_when_nothing_moves(self):
        world = World(moving=False)
        found = world.run()
        self.assertEqual(found.verdict, "already_still")
        self.assertEqual(world.pressed, [])
        self.assertIn("Nothing was pressed", self.said(found)[0])

    def test_a_slow_pause_asks_for_a_longer_pause_ms(self):
        found = World(lag=0.6).run()
        self.assertEqual(found.verdict, "stopped")
        self.assertTrue(500 <= found.settled_ms <= 800, found.settled_ms)
        needed = trial.suggested_pause_ms(100, found.settled_ms)
        self.assertGreaterEqual(needed, found.settled_ms)
        text, _ = self.said(found)
        self.assertIn(f"again with pause_ms {needed}", text)
        self.assertEqual(self.offered(text)["pause_ms"], needed)

    def test_quick_settling_keeps_the_pause_ms_used(self):
        self.assertEqual(trial.suggested_pause_ms(100, 0), 100)
        self.assertEqual(trial.suggested_pause_ms(100, 150), 100)
        self.assertEqual(trial.suggested_pause_ms(100, 410), 450)
        self.assertEqual(trial.suggested_pause_ms(100, 9000), 2000)

    def test_a_pause_that_lands_late_in_the_watch_is_not_called_stopped(self):
        found = World(lag=2.5).run(watch_ms=3000)
        self.assertEqual(found.verdict, "changing")

    def test_a_key_that_cannot_resume_gets_no_settings(self):
        world = World()
        found = world.run(resume_key=("o",))
        self.assertEqual((found.verdict, found.came_back), ("stopped", False))
        self.assertEqual(world.pressed, ["p", "o"])
        text, pictures = self.said(found, resume_key=("o",))
        self.assertIn("not confirmed", text)
        self.assertNotIn("{", text)
        self.assertEqual(len(pictures), 3)

    def test_a_game_that_only_stops_on_the_second_press_gets_no_settings(self):
        world = World()
        presses = []

        def press(keys):  # the first press is swallowed, as during a loading screen
            presses.append(keys)
            return world.press(keys) if len(presses) > 1 else (True, None)

        found = trial.run(world.look, press, world.stop_when, ("p",), ("p",), 3000,
                          clock=world.clock, sleep=world.sleep)
        self.assertEqual((found.verdict, found.came_back), ("changing", False))
        text, _ = self.said(found)
        self.assertIn("may be paused now", text)
        self.assertNotIn("{", text)

    def test_a_separate_resume_key_is_kept_in_the_settings(self):
        self.assertEqual(trial.settings(("f5",), ("alt", "f6"), 100),
                         {"hold": "pause_key", "pause_key": "f5", "resume_key": ["alt", "f6"]})

    def test_an_unsent_key_ends_the_trial(self):
        world = World()
        world.send = (False, "the game lost focus")
        found = world.run()
        self.assertEqual((found.verdict, found.pressed, world.pressed), (None, False, ["p"]))
        self.assertIn("Nothing was pressed", self.said(found)[0])

    def test_nothing_more_is_sent_after_the_user_steps_in(self):
        world = World()
        world.stop_when = lambda: "the user pressed Ctrl+Alt+F12" if world.pressed else None
        found = world.run()
        self.assertEqual(world.pressed, ["p"])
        self.assertTrue(found.pressed)
        text, _ = self.said(found)
        self.assertIn("Ctrl+Alt+F12", text)
        self.assertIn("may be paused", text)

    def test_a_window_appearing_over_the_game_ends_the_trial(self):
        world = World()
        world.cover_when = lambda: "covered" if world.now > 2 else None
        found = world.run()
        self.assertEqual((found.problem, world.pressed), ("covered", ["p"]))

    def test_an_interruption_after_resuming_offers_no_settings(self):
        world = World()
        world.cover_when = lambda: "covered" if len(world.pressed) == 2 else None
        found = world.run()
        self.assertEqual((found.verdict, found.resumed, found.problem), ("stopped", True, "covered"))
        self.assertNotIn("{", self.said(found)[0])


class SessionTests(unittest.TestCase):
    def test_screenshots_are_taken_with_the_corners_masked(self):
        session = Session.__new__(Session)
        session.hwnd = 1
        session.game = game(max_width=640)
        asked = {}

        def grab(*area, **options):
            asked.update(options, area=area)
            return frame(b"x")

        with mock.patch.object(session, "_obstruction", lambda *_: None), \
                mock.patch("joshua.window.client_area", lambda _: (1, 2, 3, 4)), \
                mock.patch("joshua.window.dpi", lambda _: 144), \
                mock.patch("joshua.capture.grab", grab):
            session._photograph()
        self.assertEqual(asked, {"area": (1, 2, 3, 4), "max_width": 640, "dpi": 144, "detail": True})

    def test_a_window_that_vanishes_before_the_picture_is_reported(self):
        session = Session.__new__(Session)
        session.hwnd = 1
        session.game = game()
        with mock.patch.object(session, "_obstruction", lambda *_: None), \
                mock.patch("joshua.window.client_area", lambda _: None), \
                mock.patch("joshua.capture.grab") as grab:
            self.assertEqual(session._photograph(), (None, "the game window has no visible area"))
        grab.assert_not_called()

    def test_a_window_that_moves_before_grab_is_not_photographed(self):
        session = Session(game(), mock.Mock(pid=1), launched=True)
        session.hwnd = 1
        areas = [(0, 0, 100, 100), (50, 50, 100, 100)]
        with mock.patch("joshua.window.client_area", lambda _: areas.pop(0)), \
                mock.patch("joshua.window.is_foreground", lambda _: True), \
                mock.patch("joshua.window._on_screen", lambda _: True), \
                mock.patch("joshua.window.api.GetWindow", return_value=0), \
                mock.patch("joshua.capture.grab") as grab:
            got, problem = session._photograph()
        self.assertIsNone(got)
        self.assertIn("moved", problem)
        grab.assert_not_called()

    def test_a_covering_window_over_the_captured_area_is_caught_even_if_the_game_moves(self):
        session = Session(game(), mock.Mock(pid=1), launched=True)
        session.hwnd = 1
        areas = [(0, 0, 100, 100), (0, 0, 100, 100), (200, 200, 100, 100)]
        phase = ["before"]
        seen_rects = []

        def grab(*args, **_):
            phase[0] = "after"
            return frame(b"leaked")

        def overlaps(hwnd, rect):
            seen_rects.append((hwnd, rect))
            return rect == (0, 0, 100, 100)

        with mock.patch("joshua.window.client_area", lambda _: areas.pop(0)), \
                mock.patch("joshua.window.is_foreground", lambda _: True), \
                mock.patch("joshua.window._on_screen", lambda _: True), \
                mock.patch("joshua.window.owner", return_value=2), \
                mock.patch("joshua.window._shows_pixels", return_value=True), \
                mock.patch("joshua.window._overlaps", side_effect=overlaps), \
                mock.patch("joshua.window.dpi", return_value=96), \
                mock.patch("joshua.window.api.GetWindow", side_effect=lambda *_: 99 if phase[0] == "after" else 0), \
                mock.patch("joshua.capture.grab", side_effect=grab):
            got, problem = session._photograph()
        self.assertIsNone(got)
        self.assertIsNone(session.frame)
        self.assertIn(window.COVERED, problem)
        self.assertEqual(seen_rects, [(99, (0, 0, 100, 100))])

    def test_a_game_that_moves_during_capture_is_rejected_even_without_a_covering_window(self):
        session = Session(game(), mock.Mock(pid=1), launched=True)
        session.hwnd = 1
        areas = [(0, 0, 100, 100), (0, 0, 100, 100), (200, 200, 100, 100)]
        with mock.patch("joshua.window.client_area", lambda _: areas.pop(0)), \
                mock.patch("joshua.window.is_foreground", lambda _: True), \
                mock.patch("joshua.window._on_screen", lambda _: True), \
                mock.patch("joshua.window.dpi", return_value=96), \
                mock.patch("joshua.window.api.GetWindow", return_value=0), \
                mock.patch("joshua.capture.grab", return_value=frame(b"desktop")):
            got, problem = session._photograph()
        self.assertIsNone(got)
        self.assertIsNone(session.frame)
        self.assertIn("moved or changed size", problem)

    def test_screenshot_points_map_to_screen_pixels(self):
        session = Session.__new__(Session)
        session.hwnd = 1
        session.frame = capture.Frame(b"", 1280, 720, 2560, 1440, False)
        with mock.patch("joshua.window.client_area", lambda _: (100, 50, 2560, 1440)):
            self.assertEqual(session._to_screen((0, 0)), (100, 50))
            self.assertEqual(session._to_screen((640, 360)), (1380, 770))

    def test_a_screen_that_cannot_be_copied_is_a_reason_not_an_error(self):
        session = Session(game(), mock.Mock(pid=1), launched=True)
        session.hwnd = 1
        with mock.patch.object(session, "_obstruction", lambda *_: None), \
                mock.patch("joshua.window.client_area", lambda _: (0, 0, 100, 100)), \
                mock.patch("joshua.window.dpi", lambda _: 96), \
                mock.patch("joshua.capture.grab", side_effect=JoshuaError("the screen could not be captured")):
            self.assertEqual(session._photograph(), (None, "the screen could not be captured"))


def frame(tag):
    return capture.Frame(tag, 4, 3, 4, 3, False)


def game(**settings):
    return config.Game("toy", Path("toy.exe"), **settings)


class PauseHoldTests(unittest.TestCase):
    """The pause strategy's bookkeeping, with a fake key press."""

    def setUp(self):
        self.pressed = []
        self.outcome = (True, None)

    def tap(self, keys):
        self.pressed.append(keys)
        return self.outcome

    def test_toggles_with_one_key(self):
        pause = hold.Pause(game(hold="pause_key", pause_key=("p",)))
        self.assertIsNone(pause.resume(self.tap))   # a fresh game is running: nothing to resume
        self.assertIsNone(pause.hold(self.tap))
        self.assertEqual(pause.state(), "paused")
        self.assertIsNone(pause.hold(self.tap))     # already paused: no second press
        pause.resume(self.tap)
        self.assertEqual(self.pressed, [("p",), ("p",)])

    def test_uses_a_separate_resume_key(self):
        pause = hold.Pause(game(hold="pause_key", pause_key=("f5",), resume_key=("f6",)))
        pause.hold(self.tap)
        pause.resume(self.tap)
        self.assertEqual(self.pressed, [("f5",), ("f6",)])

    def test_reports_a_pause_that_did_not_happen(self):
        pause = hold.Pause(game(hold="pause_key", pause_key=("p",)))
        self.outcome = (False, "the game lost focus")
        self.assertIn("still running", pause.hold(self.tap))
        self.assertEqual(pause.state(), "running")
        self.outcome = (True, "the game lost focus")
        self.assertIn("may not have registered", pause.hold(self.tap))
        self.assertEqual(pause.state(), "paused")

    def test_a_resume_that_did_not_happen_keeps_it_paused(self):
        pause = hold.Pause(game(hold="pause_key", pause_key=("p",)))
        pause.hold(self.tap)
        self.outcome = (False, "no focus")
        self.assertIn("not resumed", pause.resume(self.tap))
        self.assertEqual(pause.state(), "paused")

    def test_refuses_input_that_holds_the_pause_key(self):
        pause = hold.Pause(game(hold="pause_key", pause_key=("shift", "p")))
        pause.check(timeline.parse([{"ms": 100, "keys": ["p"]}]))  # p alone is fine
        with self.assertRaises(JoshuaError):
            pause.check(timeline.parse([{"ms": 100, "keys": ["p", "shift", "up"]}]))


real_note_path = leftpaused.path


def setUpModule():
    """No test may touch the user's own note of which game is paused."""
    temporary = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temporary.cleanup)
    patcher = mock.patch.object(leftpaused, "path", lambda: Path(temporary.name) / "left-paused.json")
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class LeftPausedTests(unittest.TestCase):
    """One session after another on a game whose pause key is a toggle, with only Windows replaced."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.paused, self.presses, self.started, self.shown = False, 0, 1000, True
        self.proc = mock.Mock(pid=7)
        self.proc.alive.return_value = True
        self.proc.started.side_effect = lambda: self.started

        def press(session, keys, ms):
            self.paused, self.presses = not self.paused, self.presses + 1
            return True, None

        def glance(session, width):
            return watch.Picture(16, 9, (b"\x20" if self.paused else b"\xc0") * (16 * 9 * 3)) if self.shown else None

        for target, name, value in (
                (leftpaused, "path", lambda: Path(temporary.name) / "left-paused.json"),
                (process, "find_running", lambda _: [7]),
                (process, "GameProcess", lambda pid, freezable: self.proc),
                (window, "find", lambda *_: 1),
                (window, "is_foreground", lambda _: True),
                (session_module, "FOCUS_SETTLE_SECONDS", 0),
                (session_module, "COMPOSE_SECONDS", 0),
                (Session, "_covered", lambda _: None),
                (Session, "_press", press),
                (Session, "_glance", glance),
                (Session, "_photograph", lambda _, keep=True: (frame(b"same"), None))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def attach(self, **settings):
        settings = {"hold": "pause_key", "pause_key": ("esc",), "pause_ms": 20, "capture": "before_pause",
                    "check_pause": False, **settings}
        toy = config.Game("toy", Path(sys.executable), **settings)
        return Session.start(toy, settle_ms=0)

    def test_the_right_hand_modifiers_do_not_get_round_the_pause_key(self):
        for pause, keys in ((("ctrl", "p"), ["rightctrl", "p"]), (("rightalt", "pause"), ["alt", "pause"]),
                            (("shift", "p"), ["p", "rightshift", "w"])):
            with self.subTest(pause=pause, keys=keys), self.assertRaisesRegex(JoshuaError, "uses to pause"):
                hold.Pause(game(hold="pause_key", pause_key=pause)).check(timeline.parse([{"ms": 20, "keys": keys}]))

    def test_refuses_text_that_a_game_could_take_for_the_pause_key(self):
        cases = (
            # pause key, resume key, text, other keys held, refused
            (("p",), None, "p", [], True),
            (("p",), None, "Stop", [], True),
            (("p",), None, "P", [], True),
            (("p",), None, "hello", [], False),
            (("p",), ("r",), "or", [], True),
            (("space",), None, "a b", [], True),
            (("tab",), None, "a\tb", [], True),
            (("numpad5",), None, "5", [], True),
            (("shift", "1"), None, "!", [], True),
            (("1",), None, "!", [], False),
            (("ctrl", "p"), None, "p", [], False),
            (("ctrl", "p"), None, "p", ["rightctrl"], True),
            (("alt", "pause"), None, "pause", [], False),
            (("esc",), None, "esc", [], False),
        )
        for pause, resume, text, held, refused in cases:
            with self.subTest(pause=pause, resume=resume, text=text, held=held):
                strategy = hold.Pause(game(hold="pause_key", pause_key=pause, resume_key=resume))
                steps = timeline.parse([{"ms": 20}, {"ms": 20, "type_text": text, "keys": held}])
                if refused:
                    with self.assertRaisesRegex(JoshuaError, "segment 1 types .* the game may take for"):
                        strategy.check(steps)
                else:
                    strategy.check(steps)

    def test_the_next_session_knows_the_game_was_left_paused(self):
        session, _ = self.attach()
        self.assertTrue(self.paused)
        self.assertIn("left paused", session.close())
        self.presses = 0
        session, result = self.attach()
        self.assertTrue(self.paused, "the pause key was pressed out of step")
        self.assertEqual((self.presses, result.state, result.warning), (2, "paused", None))
        # And again, through the close that was asked for but refused.
        self.assertIn("left paused", session.close(close_game=True))
        self.attach()
        self.assertTrue(self.paused)

    def test_a_session_that_was_killed_still_left_word(self):
        self.attach()  # and never closed
        _, result = self.attach()
        self.assertTrue(self.paused)
        self.assertIsNone(result.warning)

    def test_the_note_lies_beside_games_json(self):
        with mock.patch.dict(os.environ, {"JOSHUA_GAMES": str(Path("somewhere") / "games.json")}):
            self.assertEqual(real_note_path(), Path("somewhere") / "left-paused.json")

    def test_a_game_continued_in_between_is_taken_to_be_running(self):
        session, _ = self.attach()
        session.close()
        self.paused = False  # the user pressed Esc and played on
        _, result = self.attach()
        self.assertTrue(self.paused)
        self.assertIn("earlier session left this game paused", result.warning)

    def test_a_doubt_does_not_hide_another_warning(self):
        session, _ = self.attach()
        session.close()
        self.paused = False
        with mock.patch.object(Session, "_check_still", lambda *_: ("it moved", None)):
            _, result = self.attach()
        self.assertIn("call repause. Also: it moved", result.warning)

    def test_another_process_with_the_same_id_is_not_mistaken_for_it(self):
        session, _ = self.attach()
        session.close()
        self.paused, self.started = False, 2000
        _, result = self.attach()
        self.assertTrue(self.paused)
        self.assertIsNone(result.warning)

    def test_the_pause_screen_seen_during_play_is_used_if_the_game_is_covered_at_the_end(self):
        session, _ = self.attach()
        self.shown = False
        session.close()
        self.shown = True
        self.attach()
        self.assertTrue(self.paused)

    def test_a_game_left_running_leaves_no_note(self):
        session, _ = self.attach()
        session.close()
        self.assertTrue(leftpaused.path().exists())
        session, _ = self.attach()
        session.hold.paused = False
        session.close()
        self.assertFalse(leftpaused.path().exists())

    def test_a_damaged_or_unwritable_note_is_only_lost(self):
        session, _ = self.attach()
        session.close()
        for damage in ("", "[]", '{"pid": 7, "started": 1000}',
                       '{"pid": 7, "started": 1000, "width": 16, "height": 9, "rgb": "eJw="}'):
            leftpaused.path().write_text(damage, encoding="utf-8")
            self.assertIsNone(leftpaused.read(7, 1000), damage)
        with mock.patch.object(leftpaused.os, "replace", side_effect=OSError("no")), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertIn("left paused", session.close())


class FreezeHoldTests(unittest.TestCase):
    def test_a_freeze_that_fails_is_a_warning_not_a_lost_step(self):
        # Like a pause that did not happen: the step keeps its picture and says the game is running.
        process = mock.Mock(frozen=False)
        process.alive.return_value = True
        process.freeze.side_effect = JoshuaError("could not freeze the game (0xc0000001)")
        freeze = hold.Freeze(process)
        freeze.wake()
        self.assertIn("still running", freeze.hold(lambda keys: (True, None)))
        self.assertEqual(freeze.state(), "running")
        process.frozen = True
        self.assertEqual(freeze.state(), "frozen")


class SessionStepTests(unittest.TestCase):
    """A whole step with every Windows call replaced: what is pressed, in what order."""

    def make(self, **settings):
        self.events = []
        self.frames = []
        self.after = lambda: frame(b"same")  # once self.frames runs out
        self.lost_focus_after = None
        proc = mock.Mock(pid=1)
        proc.alive.return_value = True
        proc.thaw.side_effect = lambda: self.events.append("thaw")
        proc.freeze.side_effect = lambda: self.events.append("freeze")
        session = Session(game(**settings), proc, launched=True)
        session.hwnd = 1

        def send(*inputs):
            for event in inputs:
                name = next(n for n, (scan, _) in timeline.KEYS.items() if scan == event.ki.wScan)
                self.events.append(f"{name} {'up' if event.ki.dwFlags & 0x0002 else 'down'}")

        def guard():
            if self.lost_focus_after and self.lost_focus_after in self.events:
                return "the game lost focus"
            return None

        def photograph(keep=True):
            self.events.append("photo")
            return (self.frames.pop(0) if self.frames else self.after()), None

        for target, name, value in (
                (keyboard, "_send", send),
                (window, "find", lambda *_: 1),
                (window, "is_foreground", lambda _: True),
                (window, "window_at_points", lambda *_: None),
                (session_module, "COMPOSE_SECONDS", 0),
                (session_module, "STILL_WITHIN_MS", 100),
                (session, "_guard", guard),
                (session, "_photograph", photograph),
                (session, "_wait_until_idle", lambda: self.events.append("idle")),
                (session, "_focus", lambda: self.events.append("focus"))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return session

    def glance(self, session, obstruction=lambda area: None, covered=lambda: None, rgb=b"\1" * (320 * 180 * 3)):
        with mock.patch.object(window, "client_area", lambda _: (0, 0, 2560, 1440)), \
                mock.patch.object(window, "dpi", lambda _: 96), \
                mock.patch.object(session, "_obstruction", obstruction), \
                mock.patch.object(session, "_covered", covered), \
                mock.patch.object(session_module.capture, "grab_rgb", return_value=(320, 180, rgb)) as grab:
            return session._glance(320), grab.called

    def test_a_glance_scales_ignored_areas_and_keeps_the_screenshot(self):
        session = self.make(ignore_areas=((10, 10, 101, 51),))
        session.frame = before = frame(b"same")
        taken, _ = self.glance(session)
        self.assertEqual((taken.width, taken.height, taken.ignore), (320, 180, ((2, 2, 26, 13),)))
        self.assertIs(session.frame, before)

    def test_a_glance_never_shows_another_window(self):
        session = self.make()
        self.assertEqual(self.glance(session, obstruction=lambda area: "covered"), (None, False))
        self.assertEqual(self.glance(session, covered=lambda: "covered"), (None, False))
        answers = iter([None, "a window popped up"])
        self.assertEqual(self.glance(session, obstruction=lambda area: next(answers)), (None, True))
        self.assertEqual(self.glance(session, rgb=bytes(320 * 180 * 3)), (None, True))  # black proves nothing

    def test_a_watcher_sees_the_input_but_not_the_pause_keys(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        session.step([], settle_ms=0)
        seen = []

        class Watcher:
            def begin(self, grab):
                seen.append(grab)

            def __call__(self, index, segment, at, left):
                seen.append(segment.keys)
                return True

        self.events.clear()
        result = session.step(timeline.parse([{"ms": 5000, "keys": ["w"]}]), settle_ms=0, watcher=Watcher())
        self.assertEqual(seen, [session._glance, ("w",)])
        self.assertIsNone(result.stopped)
        self.assertEqual(result.state, "paused")
        self.assertEqual(self.events[:8],
                         ["idle", "focus", "p down", "p up", "w down", "w up", "p down", "p up"])

    def stop_on_change(self, session):
        """A wait in a game whose own picture never changes, watched for a change over all of it.

        While the game is held, its pause screen covers the picture.
        """
        game_view, pause_screen = watch.Picture(10, 10, bytes(300)), watch.Picture(10, 10, b"\xff" * 300)
        watcher = watch.Watcher(False, stop_on_change=((0, 0, 10, 10), (10, 10), 5))
        with mock.patch.object(session, "_glance",
                               lambda width: pause_screen if session.hold.state() == "paused" else game_view), \
                mock.patch.object(session, "_note_pause"):
            result = session.step(timeline.parse([{"ms": 450}]), settle_ms=0, watcher=watcher)
        return watcher, result

    def test_the_pause_screen_closing_is_not_a_change(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        session.step([], settle_ms=0)
        self.assertEqual(session.hold.state(), "paused")
        watcher, result = self.stop_on_change(session)
        self.assertIsNone(watcher.triggered)
        self.assertGreaterEqual(result.played_ms, 440)

    def test_a_frozen_game_is_not_looked_at_before_it_runs(self):
        session = self.make(hold="freeze")
        with mock.patch.object(session, "_glance", lambda width: self.events.append("glance")):
            watcher = watch.Watcher(False, stop_on_change=((0, 0, 10, 10), (10, 10), 5))
            session.step(timeline.parse([{"ms": 20}]), settle_ms=0, watcher=watcher)
        self.assertLess(self.events.index("thaw"), self.events.index("glance"))

    def test_pauses_after_input_and_resumes_before_the_next(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        result = session.step(timeline.parse([{"ms": 20, "keys": ["w"]}]), settle_ms=0)
        self.assertEqual(result.state, "paused")
        self.assertIsNone(result.warning)
        self.assertEqual(self.events, ["idle", "focus", "w down", "w up", "p down", "p up", "photo", "photo"])
        self.events.clear()
        session.step(timeline.parse([{"ms": 20, "keys": ["w"]}]), settle_ms=0)
        self.assertEqual(self.events, ["idle", "focus", "p down", "p up", "w down", "w up", "p down", "p up",
                                       "photo", "photo"])
        self.assertNotIn("thaw", self.events)

    def keep_moving(self):
        """From now on every picture differs from the one before, along row 3."""
        count = iter(range(10 ** 6))
        self.after = lambda: picture(8, 6, (next(count) % 6, 3))

    def test_warns_when_the_paused_picture_keeps_changing(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        self.keep_moving()
        with mock.patch.object(session_module, "STILL_WITHIN_MS", 500):  # time for all six places on a slow PC
            result = session.step([], settle_ms=0)
        self.assertIn("kept changing", result.warning)
        self.assertIn("within x 0-5, y 3-3", result.warning)  # where, so an overlay can be told apart
        self.assertIn("a box covering 12% of the picture", result.warning)  # how wide, whatever the pixel count
        self.assertIn("repause", result.warning)
        self.assertGreater(self.events.count("photo"), 3, "it should keep looking before it warns")

    def test_a_pause_screen_that_fades_in_is_not_a_warning(self):
        # New Vegas: the Esc menu takes about 170 ms to fade in, then holds still.
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        self.frames = [picture(8, 6, (1, 1)), picture(8, 6, (2, 2)), picture(8, 6, (3, 3)), picture(8, 6, (3, 3))]
        result = session.step([], settle_ms=0)
        self.assertIsNone(result.warning)
        self.assertEqual(result.frame.png, picture(8, 6, (3, 3)).png, "the settled picture, not one mid-fade")

    def test_changes_in_an_ignored_area_are_not_a_warning(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20, ignore_areas=((6, 0, 8, 2),))
        self.frames = [picture(8, 6, (7, 1)), picture(8, 6)]
        self.assertIsNone(session.step([], settle_ms=0).warning)
        self.frames = [picture(8, 6, (7, 1))]
        self.keep_moving()
        self.assertIn("kept changing", session.step([], settle_ms=0).warning)

    def test_a_toggle_out_of_step_is_caught_when_photographing_before_pausing(self):
        # The game sat at its pause screen when the session began, so the pause key unpaused it.
        session = self.make(hold="pause_key", pause_key=("esc",), pause_ms=20, capture="before_pause",
                            ignore_areas=((6, 0, 8, 2),))
        self.frames = [picture(8, 6, (1, 1))]
        self.keep_moving()
        result = session.step([], settle_ms=0)
        self.assertIn("kept changing", result.warning)
        self.assertEqual(result.frame.png, picture(8, 6, (1, 1)).png, "the picture from before pausing")

    def test_can_photograph_before_pausing(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20, capture="before_pause")
        self.frames = [frame(b"shown"), frame(b"a"), frame(b"a")]
        result = session.step([], settle_ms=0)
        self.assertEqual(self.events, ["idle", "focus", "photo", "p down", "p up", "photo", "photo"])
        self.assertEqual(result.frame.png, b"shown")
        self.assertIsNone(result.warning)

    def test_a_pause_that_cannot_be_sent_is_reported(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        self.lost_focus_after = "w down"
        result = session.step(timeline.parse([{"ms": 500, "keys": ["w"]}]), settle_ms=0)
        self.assertEqual(result.stopped, "the game lost focus")
        self.assertEqual(result.state, "running")
        self.assertIn("could not be paused", result.warning)
        self.assertNotIn("p down", self.events)

    def test_input_nobody_waits_for_ends_with_its_keys_up_and_the_game_paused(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20, check_pause=False)

        class Watcher:
            def begin(self, grab):
                pass

            def __call__(self, index, segment, at, left):
                session.stop_playing()  # as from the thread that saw the client hang up

        result = session.step(timeline.parse([{"ms": 5000, "keys": ["w"]}]), settle_ms=0, watcher=Watcher())
        self.assertEqual((result.stopped, result.state), ("the agent disconnected", "paused"))
        self.assertLess(result.played_ms, 1000)
        self.assertEqual(self.events[2:6], ["w down", "w up", "p down", "p up"])

    def close(self, exits_after):
        """Close the game of a session, on a pretend clock. Returns (what was said, the window asked, the session)."""
        session = self.make(hold="none")
        now = [0.0]
        session.process.alive.side_effect = lambda: now[0] < exits_after
        with mock.patch.object(window, "find", lambda *_: 2), \
                mock.patch.object(session_module.api, "PostMessageW") as post, \
                mock.patch.object(session_module.time, "monotonic", lambda: now[0]), \
                mock.patch.object(session_module.time, "sleep", lambda s: now.__setitem__(0, now[0] + s)):
            said = session.close(close_game=True)
        post.assert_called_once_with(2, session_module.api.WM_CLOSE, 0, 0)  # the window it has now
        return said, session

    def test_a_game_that_saves_as_it_closes_gets_time_to(self):
        said, session = self.close(exits_after=12)
        self.assertEqual(said, "the game closed")
        session.process.terminate.assert_not_called()

    def test_a_game_that_does_not_close_is_ended_and_the_agent_told(self):
        said, session = self.close(exits_after=1e9)
        self.assertIn("so it was ended; what it had not saved is lost", said)
        session.process.terminate.assert_called_once_with()

    def test_the_pause_key_is_refused_before_anything_happens(self):
        session = self.make(hold="pause_key", pause_key=("esc",), pause_ms=20)
        with self.assertRaises(JoshuaError):
            session.step(timeline.parse([{"ms": 20, "keys": ["esc"]}]))
        self.assertEqual(self.events, [])

    def test_a_point_outside_the_screenshot_is_refused_before_anything_happens(self):
        session = self.make(hold="pause_key", pause_key=("esc",), pause_ms=20)
        steps = timeline.parse([{"ms": 20, "keys": ["w"]}, {"ms": 20, "mouse_to": [4, 0]}])
        with self.assertRaisesRegex(JoshuaError, "take a screenshot"):
            session.step(steps)
        session.frame = frame(b"4x3")
        with self.assertRaisesRegex(JoshuaError, "segment 1: mouse_to .* outside the 4x3 screenshot"):
            session.step(steps)
        self.assertEqual(self.events, [])

    def test_a_step_that_fails_partway_tells_what_it_did_and_shows_it(self):
        session = self.make(hold="pause_key", pause_key=("esc",), pause_ms=20, check_pause=False)
        with mock.patch.object(session, "_over_game", lambda: False):
            result = session.step(timeline.parse([{"ms": 40, "keys": ["w"]}, {"ms": 20, "buttons": ["left"]}]),
                                  settle_ms=0)
        self.assertGreaterEqual(result.played_ms, 40)
        self.assertIn("no button was pressed", result.stopped)
        self.assertIsNotNone(result.frame)
        self.assertEqual(result.state, "paused")
        self.assertEqual(self.events, ["idle", "focus", "w down", "w up", "esc down", "esc up", "photo"])

    def test_a_pause_key_that_windows_blocks_is_a_warning_not_a_lost_step(self):
        session = self.make(hold="pause_key", pause_key=("esc",), pause_ms=20)
        send = keyboard._send

        def block_esc(*events):
            if events[0].ki.wScan == timeline.KEYS["esc"][0]:
                raise keyboard._PartialInput(0)
            send(*events)

        with mock.patch.object(keyboard, "_send", block_esc):
            result = session.step(timeline.parse([{"ms": 20, "keys": ["w"]}]), settle_ms=0)
        self.assertIn("still running (Windows blocked the input", result.warning)
        self.assertEqual(result.state, "running")
        self.assertIsNotNone(result.frame)

    def test_freezing_waits_for_the_user_before_thawing(self):
        session = self.make(hold="freeze")
        result = session.step(timeline.parse([{"ms": 20, "keys": ["w"]}]), settle_ms=0)
        self.assertEqual(self.events, ["idle", "thaw", "focus", "w down", "w up", "freeze", "photo"])
        self.assertEqual(result.state, "frozen")

    def test_a_failed_step_still_freezes(self):
        session = self.make(hold="freeze")

        def refuse():
            self.events.append("focus")
            raise JoshuaError("no")
        with mock.patch.object(session, "_focus", refuse), self.assertRaises(JoshuaError):
            session.step([], settle_ms=0)
        self.assertEqual(self.events, ["idle", "thaw", "focus", "freeze"])

    def test_a_game_that_exits_is_not_blamed_on_the_user(self):
        session = self.make(hold="none")
        # A dying game loses its window first, so the input guard notices that before the exit.
        self.lost_focus_after = "w down"
        session.process.alive.side_effect = lambda: "w up" not in self.events
        result = session.step(timeline.parse([{"ms": 20, "keys": ["w"]}]), settle_ms=0)
        self.assertEqual((result.state, result.stopped), ("exited", "the game exited"))

    def test_says_why_there_is_no_picture_of_an_unheld_game(self):
        session = self.make(hold="none")
        with mock.patch.object(window, "is_foreground", lambda _: False):
            result = session.step([], settle_ms=0)
        self.assertIsNone(result.frame)
        self.assertIn("not in front", result.no_frame)

    def test_an_unheld_game_is_photographed_running(self):
        session = self.make(hold="none")
        result = session.step(timeline.parse([{"ms": 20, "keys": ["w"]}]), settle_ms=0)
        self.assertEqual(self.events, ["idle", "focus", "w down", "w up", "photo"])
        self.assertEqual(result.state, "unheld")

    def test_only_an_unheld_game_can_be_tried(self):
        for settings in ({"hold": "freeze"}, {"hold": "pause_key", "pause_key": ("p",)}):
            with self.subTest(settings), self.assertRaisesRegex(JoshuaError, "already held"):
                self.make(**settings).try_pause(("p",), ("p",), 100, 3000)
            self.assertEqual(self.events, [])

    def test_trying_a_pause_key_waits_for_the_user_and_presses_through_the_guard(self):
        session = self.make(hold="none", ignore_areas=((1, 2, 3, 4),))

        def run(look, press, guard, pause_key, resume_key, watch_ms, ignore):
            self.assertEqual(ignore, ((1, 2, 3, 4),))
            self.assertIsNone(look()[1])
            self.assertEqual(press(pause_key), (True, None))
            return "found"

        with mock.patch.object(trial, "run", run), \
                mock.patch.object(session_module, "FOCUS_SETTLE_SECONDS", 0):
            self.assertEqual(session.try_pause(("p",), ("p",), 20, 3000), "found")
        self.assertEqual(self.events, ["idle", "focus", "photo", "p down", "p up"])

    def test_a_covered_game_is_not_photographed_while_being_tried(self):
        session = self.make(hold="none")
        with mock.patch.object(window, "window_at_points", lambda *_: window.COVERED):
            frame_, problem = session._look_while_running()
        self.assertIsNone(frame_)
        self.assertIn(window.COVERED, problem)
        self.assertEqual(self.events, [])

    def test_reports_the_window_age_of_an_unheld_game_it_started(self):
        session = self.make(hold="none")
        self.assertIsNone(session.step([], settle_ms=0).window_age)  # attached: age unknown
        session.appeared = session_module.time.monotonic() - 42
        self.assertEqual(session.step([], settle_ms=0).window_age, 42)

    def test_repause_presses_the_pause_key_once(self):
        session = self.make(hold="pause_key", pause_key=("p",), pause_ms=20)
        session.step([], settle_ms=0)
        self.events.clear()
        pressed, result = session.repause()
        self.assertTrue(pressed)
        self.assertEqual(self.events[:4], ["idle", "focus", "p down", "p up"])
        self.assertEqual(result.state, "paused")
        with self.assertRaises(JoshuaError):
            self.make(hold="freeze").repause()

    def test_reports_visual_change_after_previous_screenshot(self):
        session = self.make(hold="none", ignore_areas=((7, 5, 8, 6),))
        faint_pixels = bytearray(8 * 6 * 4)
        faint_pixels[0:3] = b"\x0a\x0a\x0a"
        faint = capture.Frame(capture.encode_png(8, 6, faint_pixels), 8, 6, 8, 6, False)
        first_pic = picture(8, 6)
        self.frames = [first_pic, faint, picture(8, 6, (7, 5)), picture(8, 6, (2, 1))]
        first = session.step([], settle_ms=0)
        self.assertIsNone(first.changed)
        session.frame = first.frame
        second = session.step([], settle_ms=0)
        self.assertEqual(second.changed, 0.0)
        session.frame = second.frame
        ignored = session.step([], settle_ms=0)
        self.assertEqual(ignored.changed, 0.0)
        session.frame = ignored.frame
        moved = session.step([], settle_ms=0)
        self.assertAlmostEqual(moved.changed, 100 / 47)

    def test_repause_on_before_pause_skips_next_step_change(self):
        session = self.make(hold="pause_key", pause_key=("esc",), pause_ms=20, capture="before_pause")
        world = picture(8, 6)
        pause_menu = picture(8, 6, (1, 1))
        next_world = picture(8, 6, (2, 2))
        self.frames = [world, pause_menu, pause_menu, pause_menu, pause_menu, pause_menu,
                       world, pause_menu, pause_menu]
        first = session.step([], settle_ms=0)
        self.assertEqual(first.frame.png, world.png)
        session.frame = first.frame
        pressed, repaused = session.repause()
        self.assertTrue(pressed)
        self.assertEqual(repaused.frame.png, pause_menu.png)
        session.frame = repaused.frame
        resumed = session.step([], settle_ms=0)
        self.assertEqual(resumed.frame.png, world.png)
        self.assertIsNone(resumed.changed, "must not diff live world against pause menu from repause")
        session.frame = resumed.frame
        self.frames = [next_world, pause_menu, pause_menu]
        following = session.step([], settle_ms=0)
        self.assertAlmostEqual(following.changed, 100 / 48)


class ProcessTests(unittest.TestCase):
    def test_a_pausable_game_is_opened_without_the_right_to_suspend_it(self):
        own = process.GameProcess(os.getpid(), freezable=False)
        try:
            self.assertTrue(own.alive())
            self.assertGreater(own.started(), 0)
            again = process.GameProcess(os.getpid(), freezable=False)
            self.assertEqual(again.started(), own.started())
            again.close()
            self.assertIsNone(again.started())
            with self.assertRaisesRegex(JoshuaError, "not held by freezing"):
                own.freeze()
        finally:
            own.close()

    def test_starts_a_program_in_its_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            process.launch(sys.executable, ["-c", "open('ran', 'w').close()"], directory)
            process._started[-1].wait(30)
            self.assertTrue((Path(directory) / "ran").exists())

    def test_programs_that_exited_are_forgotten(self):
        gone, going = mock.Mock(), mock.Mock()
        gone.poll.return_value, going.poll.return_value = 0, None
        with mock.patch.object(process, "_started", [gone, going]), \
                mock.patch.object(process.subprocess, "Popen", return_value=mock.Mock(pid=7)) as opened:
            self.assertEqual(process.launch("game.exe", [], "."), 7)
            self.assertEqual(process._started, [going, opened.return_value])

    def test_nothing_is_stopped_once_the_process_was_let_go(self):
        with mock.patch.object(process.api, "OpenProcess", return_value=5), \
                mock.patch.object(process.api, "CloseHandle"), \
                mock.patch.object(process.api, "WaitForSingleObject"), \
                mock.patch.object(process.api, "TerminateProcess") as stop:
            mine = process.GameProcess(1, freezable=False)
            mine.close()
            mine.terminate()
            stop.assert_not_called()


class SteamStartTests(unittest.TestCase):
    """Starting through Steam, with Steam, the process list and the windows replaced."""

    def setUp(self):
        self.running = []     # what each look at the process list finds; the last answer repeats
        self.windows = {}     # pid -> window handle
        self.proc = mock.Mock(pid=42)
        self.proc.alive.return_value = True

        def find_running(_):
            return list(self.running.pop(0) if len(self.running) > 1 else (self.running or [[]])[0])

        self.steam = self.patch(process, "open_steam", mock.Mock())
        self.launch = self.patch(process, "launch", mock.Mock(return_value=7))
        self.kill = self.patch(process, "kill", mock.Mock())
        self.opened = self.patch(process, "GameProcess", mock.Mock(return_value=self.proc))
        self.patch(process, "find_running", find_running)
        self.patch(window, "find", lambda pid, _: self.windows.get(pid))
        self.patch(session_module, "STEAM_POLL_SECONDS", 0)
        self.step = self.patch(Session, "step", mock.Mock(return_value=Result(None, 0, 0)))

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def start(self, **settings):
        listed = config.Game("toy", Path(sys.executable), startup_ms=0, steam_appid=12210, **settings)
        return Session.start(listed)

    def test_asks_steam_and_waits_for_a_window(self):
        # Not running, then not yet there, then a process without a window, then the game.
        self.running = [[], [], [41], [42]]
        self.windows = {42: 1}
        session, _ = self.start()
        self.steam.assert_called_once_with(12210)
        self.launch.assert_not_called()
        self.assertEqual(self.opened.call_args.args[0], 42)
        self.assertTrue(session.launched)

    def test_attaches_to_a_copy_that_is_already_running(self):
        self.running = [[42]]
        self.windows = {42: 1}
        session, _ = self.start()
        self.steam.assert_not_called()
        self.assertFalse(session.launched)

    def test_gives_up_without_killing_anything(self):
        with mock.patch.object(session_module, "STEAM_WAIT_SECONDS", 0), \
                self.assertRaisesRegex(JoshuaError, "Steam.*start_game again"):
            self.start()
        self.kill.assert_not_called()

    def test_a_failed_first_step_leaves_a_steam_game_running(self):
        self.running = [[], [42]]
        self.windows = {42: 1}
        self.step.side_effect = JoshuaError("no focus.")
        with self.assertRaisesRegex(JoshuaError, "no focus.*left running"):
            self.start()
        self.kill.assert_not_called()
        self.proc.close.assert_called_once_with()

    def test_a_failed_first_step_still_closes_a_game_started_directly(self):
        self.windows = {42: 1}  # the window belongs to the opened process, so the first step is reached
        self.step.side_effect = JoshuaError("no focus.")
        with self.assertRaisesRegex(JoshuaError, "no focus"):
            Session.start(config.Game("toy", Path(sys.executable), startup_ms=0))
        self.proc.terminate.assert_called_once_with()  # through the handle held, so a reused pid is safe
        self.kill.assert_not_called()
        self.steam.assert_not_called()

    def test_a_game_that_cannot_be_opened_is_stopped_by_its_pid(self):
        self.opened.side_effect = JoshuaError("cannot control process 7")
        with self.assertRaises(JoshuaError):
            Session.start(config.Game("toy", Path(sys.executable), startup_ms=0))
        self.kill.assert_called_once_with(7)


class SteamRequestTests(unittest.TestCase):
    def test_hands_the_request_to_the_windows_shell(self):
        with mock.patch.object(process, "_steam_registered", return_value=True), \
                mock.patch.object(process.subprocess, "Popen") as popen:
            process.open_steam(12210)
        command = popen.call_args.args[0]
        self.assertEqual(Path(command[0]).name.lower(), "explorer.exe")
        self.assertTrue(Path(command[0]).is_absolute())
        self.assertEqual(command[1:], ["steam://rungameid/12210"])

    def test_says_when_steam_is_not_there(self):
        with mock.patch.object(process, "_steam_registered", return_value=False), \
                mock.patch.object(process.subprocess, "Popen") as popen, \
                self.assertRaisesRegex(JoshuaError, "Steam"):
            process.open_steam(12210)
        popen.assert_not_called()


WS_EX_TRANSPARENT = 0x00000020  # clicks go through it


class PrivacyTests(unittest.TestCase):
    def test_visible_click_through_layered_overlay_is_not_ignored(self):
        with mock.patch.object(window.api, "IsWindowVisible", return_value=True), \
             mock.patch.object(window.api, "IsIconic", return_value=False), \
             mock.patch.object(window, "_attribute", return_value=False), \
             mock.patch.object(window.api, "GetWindowLongW", return_value=(
                 window.api.WS_EX_LAYERED | WS_EX_TRANSPARENT)), \
             mock.patch.object(window.api, "GetLayeredWindowAttributes", return_value=False):
            self.assertTrue(window._shows_pixels(123))

    def test_visible_click_through_overlay_blocks_screenshot(self):
        overlay = 123
        with mock.patch.object(window, "client_area", return_value=(0, 0, 100, 100)), \
             mock.patch.object(window, "_on_screen", return_value=True), \
             mock.patch.object(window, "owner", return_value=2), \
             mock.patch.object(window, "_overlaps", return_value=True), \
             mock.patch.object(window.api, "GetWindow", return_value=overlay), \
             mock.patch.object(window.api, "IsWindowVisible", return_value=True), \
             mock.patch.object(window.api, "IsIconic", return_value=False), \
             mock.patch.object(window, "_attribute", return_value=False), \
             mock.patch.object(window.api, "GetWindowLongW", return_value=(
                 window.api.WS_EX_LAYERED | WS_EX_TRANSPARENT)), \
             mock.patch.object(window.api, "GetLayeredWindowAttributes", return_value=False):
            self.assertEqual(window.window_above(1, 1), window.COVERED)

    def test_a_covering_window_is_not_named(self):
        other, mine = 7, 1
        with mock.patch.multiple(window, client_area=lambda _: (0, 0, 100, 100),
                                 owner=lambda _: other, title=lambda _: "private title"), \
             mock.patch.object(window.api, "WindowFromPoint", lambda _: 5), \
             mock.patch.object(window.api, "GetAncestor", lambda hwnd, _: hwnd):
            self.assertEqual(window.window_at_points(2, mine), window.COVERED)

    def test_zero_sized_window_has_no_visible_area_in_hit_tests(self):
        with mock.patch.object(window, "client_area", return_value=(10, 20, 0, 100)):
            self.assertEqual(window.window_at_points(2, 1), "the game window has no visible area")


class ViewSettingsTests(unittest.TestCase):
    def load(self, **settings):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "games.json"
            path.write_text(json.dumps({"g": {"exe": "g.exe", "hold": "none", **settings}}), encoding="utf-8")
            return config.load(path)["g"]

    def test_the_view_is_described_in_degrees(self):
        found = self.load(degrees_per_100px=8.4, view_degrees=91, tilt_per_100px=-8)
        self.assertEqual((found.degrees_per_100px, found.view_degrees, found.tilt_per_100px), (8.4, 91.0, -8.0))
        for wrong in ({"view_degrees": 91}, {"degrees_per_100px": 9, "view_degrees": 180},
                      {"degrees_per_100px": 9, "tilt_per_100px": 0}, {"degrees_per_100px": True}):
            with self.assertRaises(JoshuaError):
                self.load(**wrong)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "games.json"

    def load(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return config.load(self.path)

    def test_defaults_are_the_cautious_ones(self):
        game = self.load({"a": {"exe": "bin/a.exe", "hold": "freeze"}})["a"]
        self.assertEqual(game.exe, (self.path.parent / "bin/a.exe").resolve())
        self.assertEqual(game.cwd, game.exe.parent)
        game = self.load({"a": {"exe": "a.exe", "hold": "none", "startup_ms": 0, "max_width": 640}})["a"]
        self.assertEqual((game.startup_ms, game.max_width), (0, 640))

    def test_reads_pause_keys(self):
        games = self.load({"a": {"exe": "a.exe", "hold": "pause_key", "pause_key": "P"},
                           "b": {"exe": "b.exe", "hold": "pause_key", "pause_key": ["ctrl", "p"],
                                 "resume_key": "f6", "pause_ms": 50, "capture": "before_pause"}})
        self.assertEqual(games["a"].pause_key, ("p",))
        self.assertEqual((games["a"].pause_ms, games["a"].capture), (100, "after_pause"))
        self.assertEqual(games["b"].pause_key, ("ctrl", "p"))
        self.assertEqual(games["b"].resume_key, ("f6",))

    def test_reads_areas_to_ignore_as_inclusive_screenshot_pixels(self):
        games = self.load({"a": {"exe": "a.exe", "hold": "pause_key", "pause_key": "esc",
                                 "ignore_areas": [[780, 0, 1279, 15], [0, 700, 9, 719]]},
                           "b": {"exe": "b.exe", "hold": "none", "ignore_areas": [[1, 2, 1, 2]]},
                           "c": {"exe": "c.exe", "hold": "freeze"}})
        self.assertEqual(games["a"].ignore_areas, ((780, 0, 1280, 16), (0, 700, 10, 720)))
        self.assertEqual(games["b"].ignore_areas, ((1, 2, 2, 3),), "try_pause uses them too")
        self.assertEqual(games["c"].ignore_areas, ())

    def test_rejects_bad_areas_to_ignore(self):
        base = {"exe": "a.exe", "hold": "pause_key", "pause_key": "esc"}
        for areas in ([1, 2, 3, 4], [[1, 2, 3]], [[1, 2, 3, 4, 5]], [[-1, 0, 3, 4]], [[5, 0, 3, 4]],
                      [[0, 5, 3, 4]], [[0, 0, True, 4]], [[0, 0, 3.5, 4]], [[0, 0, 3, 100000]],
                      "0,0,3,4", [[0, 0, 1, 1]] * 17):
            with self.subTest(areas=areas), self.assertRaisesRegex(JoshuaError, "ignore_areas"):
                self.load({"a": {**base, "ignore_areas": areas}})

    def test_reads_a_steam_app_id(self):
        game = self.load({"a": {"exe": "a.exe", "hold": "none", "steam_appid": 12210}})["a"]
        self.assertEqual(game.steam_appid, 12210)
        self.assertIsNone(self.load({"a": {"exe": "a.exe", "hold": "none"}})["a"].steam_appid)

    def test_rejects_what_steam_cannot_honour(self):
        steam = {"exe": "a.exe", "hold": "none", "steam_appid": 12210}
        for change in ({"steam_appid": "12210"}, {"steam_appid": True}, {"steam_appid": 0},
                       {"steam_appid": -1}, {"launch": False}, {"args": ["-windowed"]}, {"cwd": "."}):
            with self.subTest(change=change), self.assertRaisesRegex(JoshuaError, "a\\."):
                self.load({"a": {**steam, **change}})

    def test_rejects_mistakes(self):
        pausing = {"exe": "a.exe", "hold": "pause_key"}
        for entry in ({}, {"exe": 1}, {"exe": "a.exe"}, {"exe": "a.exe", "hold": "suspend"},
                      {"exe": "a.exe", "hold": "freeze", "hok_clock": True},
                      {"exe": "a.exe", "hold": "freeze", "startup_ms": "10"},
                      {"exe": "a.exe", "hold": "freeze", "startup_ms": -1},
                      {"exe": "a.exe", "hold": "freeze", "startup_ms": 10 ** 9},
                      {"exe": "a.exe", "hold": "freeze", "max_width": 0},
                      {"exe": "a.exe", "hold": "freeze", "max_width": 100000},
                      {"exe": "a.exe", "hold": "freeze", "args": [1]},
                      pausing, {**pausing, "pause_key": "windows"}, {**pausing, "pause_key": ["alt", "tab"]},
                      {**pausing, "pause_key": ["ctrl", "alt", "f12"]}, {**pausing, "pause_key": 5},
                      {**pausing, "pause_key": "p", "pause_ms": 5},
                      {**pausing, "pause_key": "p", "capture": "never"},
                      {**pausing, "pause_key": "p", "capture": 1},
                      {"exe": "a.exe", "hold": "freeze", "pause_key": "p"},
                      {"exe": "a.exe", "hold": "none", "check_pause": False}):
            with self.subTest(entry=entry), self.assertRaises(JoshuaError):
                self.load({"a": entry})

    def test_a_missing_hold_explains_the_choices(self):
        with self.assertRaisesRegex(JoshuaError, "pause_key.*freeze.*none"):
            self.load({"a": {"exe": "a.exe"}})

    def test_explains_a_missing_file(self):
        with self.assertRaisesRegex(JoshuaError, "does not exist"):
            config.load(self.path)

    def test_the_example_file_loads(self):
        self.assertTrue(config.load(support.PROJECT / "games.example.json"))


class FakeSession:
    closed = []

    def __init__(self, game):
        self.game = game
        self.frame = capture.Frame(b"png", 4, 3, 4, 3, False)
        self.process = mock.Mock()
        self.process.alive.return_value = True

    @classmethod
    def start(cls, game):
        session = cls(game)
        return session, Result(session.frame, 0, 500)

    def step(self, segments, settle_ms):
        return Result(self.frame, sum(s.ms for s in segments), 400, state="paused",
                      warning="the picture kept changing")

    def repause(self):
        return True, Result(self.frame, 0, 0, state="paused")

    def try_pause(self, pause_key, resume_key, pause_ms, watch_ms):
        self.tried = (pause_key, resume_key, pause_ms, watch_ms)
        return trial.Trial(verdict="already_still", before=self.frame)

    def close(self, close_game=False):
        self.closed.append(close_game)
        return "done"


def request(method, params=None, number=1):
    return {"jsonrpc": "2.0", "id": number, "method": method, "params": params or {}}


class ServerTests(unittest.TestCase):
    def setUp(self):
        FakeSession.closed = []
        # A claim of its own: a real game being played must neither fail these tests nor be disturbed.
        self.server = Server(session_class=FakeSession, lock=PlayerLock(f"Local\\JoshuaTest-{uuid.uuid4().hex}"))
        self.addCleanup(self.server.shutdown)
        game = config.Game("toy", Path("toy.exe"), hold="pause_key", pause_key=("p",), notes="Arrows move.")
        patcher = mock.patch.object(config, "load", lambda: {"toy": game})
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, name, **arguments):
        return self.server.handle(request("tools/call", {"name": name, "arguments": arguments}))["result"]

    def test_handshake(self):
        result = self.server.handle(request("initialize", {"protocolVersion": "2025-06-18"}))["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in self.server.handle(request("tools/list"))["result"]["tools"]]
        self.assertEqual(names, ["list_games", "start_game", "step", "look_around", "repause", "try_pause", "look",
                                 "save_notes", "end_session"])

    def test_protocol_errors(self):
        self.assertEqual(self.server.handle(request("nope"))["error"]["code"], -32601)
        reply = self.server.handle(request("tools/call", {"name": "nope"}))
        self.assertEqual(reply["error"]["code"], -32602)

    def test_tool_errors_are_reported_to_the_agent(self):
        for name, arguments in (("step", {"segments": [{"ms": 100}]}), ("start_game", {"game": "other"}),
                                ("start_game", {}), ("look", {"extra": 1})):
            with self.subTest(name=name, arguments=arguments):
                self.assertTrue(self.call(name, **arguments)["isError"])

    def test_a_whole_session(self):
        started = self.call("start_game", game="toy")
        self.assertFalse(started["isError"])
        self.assertIn("image", [part["type"] for part in started["content"]])
        self.assertIn("own pause key (p)", started["content"][-1]["text"])
        self.assertTrue(self.call("start_game", game="toy")["isError"])
        stepped = self.call("step", segments=[{"ms": 300, "keys": ["up"]}])
        summary = stepped["content"][0]["text"]
        self.assertIn("is now paused", summary)
        self.assertIn("Input played for 300 ms", summary)
        self.assertIn("Warning: the picture kept changing", summary)
        repaused = self.call("repause")["content"][0]["text"]
        self.assertIn("pressed again", repaused)
        self.assertIn("held still, so the game is paused", repaused)
        self.assertNotIn("pause screen", repaused)
        self.assertFalse(self.call("look")["isError"])
        self.assertFalse(self.call("end_session", close_game=True)["isError"])
        self.assertEqual(FakeSession.closed, [True])

    def test_a_repause_picture_of_the_pause_screen_is_called_expected(self):
        # Its steps are photographed before pausing, so the agent never sees the pause screen there;
        # seeing it after repause must not read as the toggle being out of step again.
        game = config.Game("toy", Path("toy.exe"), hold="pause_key", pause_key=("esc",), capture="before_pause")
        with mock.patch.object(config, "load", lambda: {"toy": game}):
            self.call("start_game", game="toy")
            repaused = self.call("repause")["content"][0]["text"]
        self.assertIn("shows the game's pause screen", repaused)
        self.assertIn("expected", repaused)

    def test_look_does_not_call_an_unheld_game_still(self):
        self.call("start_game", game="toy")
        self.assertIn("has not run since", self.call("look")["content"][0]["text"])
        self.server.session.game = config.Game("toy", Path("toy.exe"), hold="none")
        said = self.call("look")["content"][0]["text"]
        self.assertNotIn("has not run", said)
        self.assertIn("kept running since", said)

    def test_step_describes_noticeable_change(self):
        f = frame(b"x")
        cases = [
            (None, None),
            (0.0, "The picture did not change noticeably."),
            (0.05, "Under 0.1% of the picture changed noticeably."),
            (1.4, "1.4% of the picture changed noticeably."),
            (38.2, "38% of the picture changed noticeably."),
        ]
        for value, expected in cases:
            with self.subTest(changed=value):
                text = self.server._describe(Result(f, 100, 100, state="paused", changed=value))[0]["text"]
                if expected is None:
                    self.assertNotIn("noticeably", text)
                else:
                    self.assertIn(expected, text)

    def test_trying_a_pause_key(self):
        self.call("start_game", game="toy")
        tried = self.call("try_pause", pause_key=["Alt", "pause"])
        self.assertFalse(tried["isError"], tried)
        self.assertEqual(self.server.session.tried, (("alt", "pause"), ("alt", "pause"), 100, 3000))
        self.assertEqual([part["type"] for part in tried["content"]], ["text", "text", "image"])
        self.call("try_pause", pause_key="f5", resume_key=["f6"], pause_ms=300, watch_ms=5000)
        self.assertEqual(self.server.session.tried, (("f5",), ("f6",), 300, 5000))

    def test_trying_a_pause_key_checks_its_arguments_first(self):
        self.call("start_game", game="toy")
        for arguments in ({}, {"pause_key": []}, {"pause_key": ["alt", "tab"]}, {"pause_key": "windows"},
                          {"pause_key": 5}, {"pause_key": "p", "resume_key": []},
                          {"pause_key": "p", "pause_ms": 5}, {"pause_key": "p", "pause_ms": True},
                          {"pause_key": "p", "watch_ms": 60000}):
            with self.subTest(arguments):
                self.assertTrue(self.call("try_pause", **arguments)["isError"])
        self.assertFalse(hasattr(self.server.session, "tried"))

    def test_hanging_up_releases_the_game(self):
        lines = [json.dumps(request("tools/call", {"name": "start_game", "arguments": {"game": "toy"}})),
                 "not json"]
        sink = io.BytesIO()
        self.server.serve(io.BytesIO(("\n".join(lines) + "\n").encode()), sink)
        self.assertEqual(FakeSession.closed, [False])
        self.assertEqual(json.loads(sink.getvalue().splitlines()[1])["error"]["code"], -32700)


class StdioTests(unittest.TestCase):
    def test_the_real_server_speaks_clean_json(self):
        with tempfile.TemporaryDirectory() as directory:
            games = Path(directory) / "games.json"
            games.write_text(json.dumps({"toy": {"exe": "toy.exe", "hold": "none", "notes": "Hi."}}),
                             encoding="utf-8")
            messages = [request("initialize", {"protocolVersion": "2025-11-25"}, 1),
                        request("tools/call", {"name": "list_games"}, 2)]
            result = subprocess.run(
                [sys.executable, str(support.PROJECT / "src" / "serve.py")],
                input="".join(json.dumps(m) + "\n" for m in messages), capture_output=True, text=True,
                timeout=30, env={**os.environ, "JOSHUA_GAMES": str(games)})
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertEqual(replies[1]["result"]["content"][0]["text"], "toy: Hi.")


if __name__ == "__main__":
    unittest.main()
