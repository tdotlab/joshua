"""Headless input regression with an inline page; no HTTP service or real input."""

import time
import unittest

import support  # noqa: F401
from joshua import browser, timeline

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class OfflineBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = None
        try:
            starter = sync_playwright()
            playwright = starter.start()
            cls.chromium = playwright.chromium.launch(
                headless=True, chromium_sandbox=True,
                args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        except Exception as error:
            if playwright is not None:
                playwright.stop()
            detail = (str(error).splitlines() or [type(error).__name__])[0][:200]
            raise unittest.SkipTest(f"Playwright's Chromium does not start: {detail}") from error
        cls.addClassCleanup(playwright.stop)
        cls.addClassCleanup(cls.chromium.close)

    def test_equivalent_short_segments_match_one_long_segment(self):
        counts = []
        for raw in ([{"ms": 600, "keys": ["d"]}],
                    [{"ms": 10, "keys": ["d"]} for _ in range(60)]):
            context = self.chromium.new_context()
            self.addCleanup(context.close)
            context.route("**/*", lambda route: route.abort())
            context.clock.install()
            context.clock.pause_at(time.time() * 1000 + 1000)
            page = context.new_page()
            page.set_content("""<script>
                window.count = 0; window.held = false;
                addEventListener('keydown', () => held = true);
                addEventListener('keyup', () => held = false);
                setInterval(() => { if (held) count++; }, 10);
            </script>""")
            made = browser.Player(page, lambda dx, dy: False, (1280, 720), 100)
            made.play(timeline.parse(raw), settle_ms=0)
            counts.append(page.evaluate("count"))
            self.assertEqual((made.played, made.ran), (600, 600))
        self.assertEqual(counts, [6, 6])

    def test_short_long_frame_segments_reach_the_page_before_release(self):
        context = self.chromium.new_context()
        self.addCleanup(context.close)
        context.route("**/*", lambda route: route.abort())
        context.clock.install()
        context.clock.pause_at(time.time() * 1000 + 1000)
        page = context.new_page()
        page.set_content("""<script>
            window.held = new Set(); window.samples = [];
            addEventListener('keydown', e => held.add(e.code));
            addEventListener('keyup', e => held.delete(e.code));
            setInterval(() => samples.push([...held]), 10);
        </script>""")
        made = browser.Player(page, lambda dx, dy: False, (1280, 720), 100)
        made.play(timeline.parse([{"ms": 30, "keys": ["d"]},
                                  {"ms": 40, "keys": ["w"]}]), settle_ms=20)
        self.assertEqual(page.evaluate("samples"), [["KeyD"], ["KeyW"], []])
        self.assertEqual((made.played, made.ran), (70, 90))
