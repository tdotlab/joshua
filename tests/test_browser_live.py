"""The browser backend with a real headless Chromium, playing browserpage.html.

Runs only where Playwright and its Chromium are installed (see README.md). It is headless: it
takes neither the screen nor the keyboard.
"""

import base64
import functools
import http.server
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import support
from joshua import browser, capture, config, proctree, timeline
from joshua.server import Server


def playwright_missing():
    """Why the browser cannot be used here, or None."""
    if support.sys.platform != "win32" and os.geteuid() == 0 and os.environ.get(browser.NO_SANDBOX) != "1":
        return f"running as root, where Joshua refuses to start Chromium unless {browser.NO_SANDBOX}=1"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "Playwright is not installed for this Python"
    try:
        with sync_playwright() as playwright:
            playwright.chromium.launch(chromium_sandbox=os.environ.get(browser.NO_SANDBOX) != "1").close()
    except Exception as error:
        return f"Playwright's Chromium does not start: {str(error).splitlines()[0][:200]}"
    return None


class Elsewhere:
    """An address the game may not reach, and what reached it."""

    def __init__(self, address):
        self.reached = []
        self._listener = socket.create_server((address, 0))
        self.place = f"{address}:{self._listener.getsockname()[1]}"

    def __enter__(self):
        threading.Thread(target=self._listen, daemon=True).start()
        return self

    def __exit__(self, *_):
        self._listener.close()

    def _listen(self):
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            self.reached.append(connection.recv(200))
            connection.close()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        path, _, there = self.path.partition("?")
        if path == "/go":
            self.send_response(302)
            self.send_header("Location", there)
            self.end_headers()
        elif path == "/framed":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<body style='margin:0'><p style='margin:0;height:100px'>A site with a game in it</p>"
                             b"<iframe src='/browserpage.html' width=600 height=400 style='border:0'></iframe>")
        elif path == "/worker":
            script = f"fetch('/go?{there}')".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript")
            self.send_header("Content-Length", str(len(script)))
            self.end_headers()
            self.wfile.write(script)
        else:
            super().do_GET()

    def log_message(self, format, *args):
        pass


MISSING = playwright_missing()
SERVER = None


def setUpModule():
    global SERVER
    if MISSING:
        return
    SERVER = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(
        support.PROJECT / "tests")))
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()


def tearDownModule():
    if SERVER:
        SERVER.shutdown()
        SERVER.server_close()


@unittest.skipIf(MISSING, MISSING)
class BrowserLiveTests(unittest.TestCase):
    def start(self, query="", page="browserpage.html", **settings):
        origin = f"http://127.0.0.1:{SERVER.server_address[1]}"
        game = config.BrowserGame(name="test page", url=f"{origin}/{page}{query}", origins=(origin,),
                                  **settings)
        session, result = browser.BrowserSession.start(game)
        self.addCleanup(session.close)
        return session, result

    def page(self, session):
        return session._run(lambda: session._page.evaluate("JSON.parse(JSON.stringify(s))"), 30, "testing")

    def step(self, session, *raw, settle_ms=0):
        return session.step(timeline.parse(list(raw)), settle_ms)

    def test_nothing_runs_between_steps(self):
        session, result = self.start()
        self.assertEqual(result.state, "clock")
        self.assertEqual((result.frame.width, result.frame.height), (1280, 720))
        before = self.page(session)
        time.sleep(0.5)
        after = self.page(session)
        self.assertEqual((before["frames"], before["timers"]), (after["frames"], after["timers"]))

    def test_a_step_runs_exactly_its_game_time(self):
        session, _ = self.start()
        still = self.step(session, {"ms": 100})
        self.assertEqual(still.changed, 0.0)
        before = self.page(session)
        result = self.step(session, {"ms": 1000, "keys": ["d"]})
        self.assertIsNotNone(result.changed)
        self.assertGreater(result.changed, 0.0)
        self.assertLess(result.changed, 100.0)
        after = self.page(session)
        self.assertEqual((result.played_ms, result.ran_ms), (1000, 1000))
        self.assertAlmostEqual(after["x"], 100, delta=2)  # 100 px a second of game time
        self.assertEqual(after["timers"] - before["timers"], 10)
        self.assertAlmostEqual(after["frames"] - before["frames"], 62, delta=2)
        self.assertEqual((after["downs"], after["ups"]), (["KeyD"], ["KeyD"]))
        self.assertIn('"held":[]', result.reported)

    def test_longer_frames(self):
        session, _ = self.start(frame_ms=50)
        before = self.page(session)
        result = self.step(session, {"ms": 1000, "keys": ["d"]})
        after = self.page(session)
        self.assertEqual(result.ran_ms, 1000)
        self.assertAlmostEqual(after["frames"] - before["frames"], 20, delta=1)
        self.assertAlmostEqual(after["x"], 100, delta=6)

    def test_a_captured_mouse_turns_exactly_and_esc_lets_go(self):
        session, _ = self.start()
        self.step(session, {"ms": 100, "buttons": ["left"], "mouse_to": [400, 300]},
                  {"ms": 500, "mouse_move": [300, -50]})
        state = self.page(session)
        self.assertEqual((state["locked"], state["yaw"], state["pitch"], state["clicks"]), (True, 300, -50, 1))
        self.step(session, {"ms": 100, "keys": ["esc"]}, {"ms": 100, "mouse_move": [40, 40]})
        state = self.page(session)
        self.assertEqual((state["locked"], state["yaw"]), (False, 300))
        self.assertNotIn("Escape", state["downs"])  # a browser keeps the Esc that ends a capture

    def test_mouse_to_does_not_swing_a_captured_view(self):
        session, _ = self.start()
        self.step(session, {"ms": 100, "buttons": ["left"], "mouse_to": [400, 300]})
        result = self.step(session, {"ms": 100, "buttons": ["left"], "mouse_to": [900, 100]})
        state = self.page(session)
        self.assertEqual((state["yaw"], state["pitch"], state["clicks"]), (0, 0, 2))  # and the click still counts
        self.assertIn("mouse_to of segment 0 did nothing", result.warning)
        result = self.step(session, {"ms": 100, "keys": ["esc"]}, {"ms": 100, "mouse_to": [900, 100]})
        self.assertIsNone(result.warning)
        self.assertEqual(session._player.pointer, (900, 100))

    def test_a_game_in_an_iframe_turns_as_far_as_asked(self):
        session, _ = self.start(page="framed")

        def game():
            return session._run(lambda: session._page.frames[1].evaluate("JSON.parse(JSON.stringify(s))"), 30, "testing")

        self.step(session, {"ms": 100, "buttons": ["left"], "mouse_to": [300, 300]},
                  {"ms": 500, "mouse_move": [2000, -50]})
        state = game()
        self.assertEqual((state["locked"], state["yaw"], state["pitch"]), (True, 2000, -50))
        self.assertIn("mouse_to of segment 0", self.step(session, {"ms": 50, "mouse_to": [10, 110]}).warning)
        self.assertEqual(game()["yaw"], 2000)

    def test_a_web_worker_is_told_of_once(self):
        session, result = self.start()
        self.assertIsNone(result.warning)
        session._run(lambda: session._page.evaluate("""() => {
            window.ticks = 0;
            new Worker(URL.createObjectURL(new Blob(['setInterval(() => postMessage(1), 20)']))).onmessage =
              () => { ticks += 1; };
        }"""), 30, "testing")
        self.assertIn("a Web Worker, which its clock does not hold", self.step(session, {"ms": 200}).warning)

        def ticks():
            return session._run(lambda: session._page.evaluate("ticks"), 30, "testing")

        before = ticks()
        support.wait_for(lambda: ticks() > before, what="the worker, which nothing holds, to go on")
        self.assertIsNone(self.step(session, {"ms": 50}).warning)

    def test_a_scroll_arrives_as_notches_and_positive_is_down(self):
        session, _ = self.start()
        self.step(session, {"ms": 100, "mouse_to": [400, 300], "scroll": [0, 3]})
        self.step(session, {"ms": 100, "scroll": [1, -1]})
        self.assertEqual(self.page(session)["wheel"], [[0, 100]] * 3 + [[100, -100]])

    def test_misbehaviour_is_contained_and_reported(self):
        session, result = self.start("?blocked=http://127.0.0.2:9/x&popup=1&alert=1&error=deliberate%20test%20error")
        said = result.reported
        self.assertIn("deliberate test error", said)
        self.assertIn("alert: hello from the page", said)
        self.assertIn("http://127.0.0.2:9 (1)", said)
        self.assertIn("ws://127.0.0.2:9 (1)", said)
        self.assertNotIn("ERR_BLOCKED_BY_CLIENT", said)
        pages = session._run(lambda: len(session._context.pages), 30, "testing")
        self.assertEqual(pages, 1)
        again = self.step(session, {"ms": 100})
        self.assertNotIn("deliberate", again.reported or "")  # reported once

    def test_text_with_no_text_box_to_go_to_is_reported(self):
        make = """(kind) => {
          const box = kind === 'frame' ? document.body.appendChild(document.createElement('iframe')) : null;
          const page = box ? box.contentDocument : document;
          const made = page.body.appendChild(page.createElement(kind === 'div' ? 'div' : 'input'));
          if (kind === 'div') made.contentEditable = 'true';
          if (kind === 'checkbox') made.type = 'checkbox';
          if (kind === 'readonly') made.readOnly = true;
          made.focus();
          window.typed = () => made.value || made.textContent;
        }"""
        typed = {"ms": 50, "type_text": "Ann"}
        session, _ = self.start()
        result = self.step(session, {"ms": 50}, typed)
        self.assertIn("no text box had the focus, so the type_text of segment 1", result.warning)
        self.assertEqual(self.page(session)["downs"], [])  # and a game that listens for keys got nothing
        self.assertIsNone(self.step(session, {"ms": 50}).warning)
        for kind, lands in (("input", True), ("div", True), ("frame", True), ("checkbox", False), ("readonly", False)):
            with self.subTest(kind):
                session._run(lambda: session._page.evaluate(make, kind), 30, "testing")
                self.assertEqual(self.step(session, typed).warning is None, lands)
                got = session._run(lambda: session._page.evaluate("window.typed()"), 30, "testing")
                self.assertEqual(got == "Ann", lands)

    def test_whatever_a_page_throws_is_told_and_the_step_goes_on(self):
        """The words are the game's own, so none of them may pass for a failure of the browser."""
        thrown = {
            "new Error('Timeout loading level 2')": "Timeout loading level 2",
            "new Error('socket closed')": "socket closed",
            "new Error('Target page, context or browser has been closed')": "has been closed",
            "new DOMException('took too long', 'TimeoutError')": "took too long",
            "Object.assign(new Error('gone'), { name: 'TargetClosedError' })": "gone",
            "'Timeout'": "Timeout",
        }
        for frame_ms in (16, 50):  # each moves the clock its own way
            session, _ = self.start(frame_ms=frame_ms)
            for error, words in thrown.items():
                with self.subTest(error, frame_ms=frame_ms):
                    session._run(lambda: session._page.evaluate(
                        "(code) => setTimeout(() => { throw (0, eval)('(' + code + ')'); }, 100)", error),
                        30, "testing")
                    result = self.step(session, {"ms": 300})
                    self.assertEqual((result.played_ms, result.ran_ms, result.stopped), (300, 300, None))
                    self.assertIsNotNone(result.frame)
                    self.assertIn("uncaught, in a timer or animation frame", result.reported)
                    self.assertIn(words, result.reported)

    def test_a_game_that_throws_about_a_timeout_while_loading_still_starts(self):
        _, result = self.start("?error=Timeout%20loading%20level%201")
        self.assertIn("Timeout loading level 1", result.reported)
        self.assertIsNotNone(result.frame)

    def test_a_failure_of_the_browser_is_not_taken_for_the_pages(self):
        from playwright.sync_api import Error, TimeoutError

        session, _ = self.start()
        self.assertTrue(session._run(lambda: session._thrown(Error("Clock.run_for: Error: boom")), 30, "testing"))
        for error in (TimeoutError("Clock.run_for: Timeout 30000ms exceeded."), Error("Page.evaluate: boom"),
                      RuntimeError("Clock.run_for: boom")):
            with self.subTest(error):
                self.assertFalse(session._run(lambda: session._thrown(error), 30, "testing"))
        session._run(session._context.close, 30, "testing")
        with self.assertRaisesRegex(Exception, "closed"):
            session._run(lambda: session._player.advance(100), 30, "testing")

    def test_no_way_round_the_request_filter_leaves_the_origin(self):
        """Each of these got past the filter alone. Port and address both have to match."""
        ways = {
            "fetch, redirected": "fetch('/go?http://%s/').catch(() => {})",
            "image, redirected": "new Image().src = '/go?http://%s/'",
            "frame, redirected": "document.body.appendChild(document.createElement('iframe')).src = '/go?http://%s/'",
            "socket in a worker": "new Worker(URL.createObjectURL(new Blob([\"new WebSocket('ws://%s/')\"])))",
            "shared worker": "new SharedWorker(URL.createObjectURL(new Blob([\"fetch('http://%s/')\"])))",
            "shared worker, redirected": "new SharedWorker('/worker?http://%s/')",
            "page, redirected": "location.href = '/go?http://%s/'",  # last, since it leaves the page
        }
        for address in ("127.0.0.2", "127.0.0.1"):  # another machine, and another program on this one
            session, _ = self.start()
            for name, script in ways.items():
                with self.subTest(name, address=address), Elsewhere(address) as other:
                    session._run(lambda: session._page.evaluate(f"() => {{ {script % other.place} }}"), 30, "testing")
                    said = ""
                    deadline = time.monotonic() + 5
                    while other.place not in said and time.monotonic() < deadline:
                        time.sleep(0.05)
                        said += self.step(session, {"ms": 20}).reported or ""
                    self.assertEqual(other.reached, [])
                    self.assertRegex(said, f"Requests refused.*{other.place}")

    def test_webtransport_leaves_nothing(self):
        for address in ("127.0.0.2", "127.0.0.1"):
            with self.subTest(address), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
                other.bind((address, 0))
                other.settimeout(1)
                session, _ = self.start()
                session._run(lambda: session._page.evaluate(
                    f"() => {{ new WebTransport('https://{address}:{other.getsockname()[1]}/').ready.catch(() => {{}}) }}"),
                    30, "testing")
                with self.assertRaises(TimeoutError):
                    other.recv(1)

    def test_a_game_that_is_not_being_served_says_so(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))  # bound but not listening, so nothing answers here
            origin = f"http://127.0.0.1:{taken.getsockname()[1]}"
            game = config.BrowserGame(name="test page", url=f"{origin}/", origins=(origin,))
            with self.assertRaisesRegex(Exception, f"did not load.*could not be reached: {origin}"):
                browser.BrowserSession.start(game)

    def test_webrtc_is_gone_in_every_frame(self):
        # WebRTC reaches TURN servers over TCP outside the request filter; see docs/BROWSER.md.
        session, _ = self.start()
        found = session._run(lambda: session._page.evaluate("""() => {
            const names = ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCIceTransport'];
            const blank = document.createElement('iframe');
            document.body.appendChild(blank);
            const seen = [];
            for (const [where, w] of [['page', window], ['iframe', blank.contentWindow]])
                for (const name of names) if (typeof w[name] === 'function') seen.push(where + ':' + name);
            try { new RTCPeerConnection(); seen.push('constructed'); } catch (error) {}
            return seen;
        }"""), 30, "testing")
        self.assertEqual(found, [])
        frames = session._run(lambda: [frame.evaluate("typeof RTCPeerConnection")
                                       for frame in session._page.frames], 30, "testing")
        self.assertEqual(set(frames), {"undefined"})
        self.assertGreaterEqual(len(frames), 2)

    def test_a_page_that_eats_memory_is_stopped(self):
        session, _ = self.start("?hog=20", memory_mb=512)
        result = self.step(session, {"ms": 5000})
        self.assertEqual(result.state, "exited")
        self.assertIn("more than the 512 MB allowed", result.stopped)
        self.assertFalse(session.alive())
        with self.assertRaisesRegex(Exception, "no longer running"):
            self.step(session, {"ms": 100})

    def test_a_game_starts_and_ends_through_the_real_server(self):
        """Over stdio, as an agent's program runs it. It goes on reading while the browser starts, which on Windows
        would hang a program that was given the same input."""
        origin = f"http://127.0.0.1:{SERVER.server_address[1]}"
        with tempfile.TemporaryDirectory() as folder:
            games = os.path.join(folder, "games.json")
            with open(games, "w", encoding="utf-8") as file:
                json.dump({"web": {"kind": "browser", "url": f"{origin}/browserpage.html"}}, file)
            server = subprocess.Popen([support.sys.executable, str(support.PROJECT / "src" / "serve.py")],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      env={**os.environ, "JOSHUA_GAMES": games, "JOSHUA_LOG": "off"})
            stop = threading.Timer(90, server.kill)
            stop.start()
            try:
                for number, (tool, arguments) in enumerate((("start_game", {"game": "web"}),
                                                            ("step", {"segments": [{"ms": 300, "keys": ["d"]}]}))):
                    server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": "tools/call",
                                                   "params": {"name": tool, "arguments": arguments}}).encode() + b"\n")
                    server.stdin.flush()
                    reply = json.loads(server.stdout.readline())["result"]
                    self.assertFalse(reply["isError"], reply["content"][0])
                self.assertIn('"x":30', reply["content"][0]["text"])
                server.stdin.close()
                self.assertEqual(server.wait(30), 0)
            finally:
                stop.cancel()
                server.kill()
                server.stdin.close()
                server.stdout.close()
                server.wait()

    def test_closing_leaves_no_browser_behind(self):
        session, _ = self.start()
        seen = session._processes()
        self.assertTrue(seen)
        session.close()
        listing = proctree.table()
        self.assertEqual([pid for pid in seen + session._roots if pid in listing
                          and proctree.started(pid, listing) == session._seen.get(pid)], [])


@unittest.skipIf(MISSING, MISSING)
class BenchmarkBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0),
            functools.partial(Quiet, directory=str(support.PROJECT / "benchmarks")),
        )
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def start_bench(self, query):
        origin = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        game = config.BrowserGame(name="bench", url=f"{origin}/doorway.html{query}", origins=(origin,))
        session, result = browser.BrowserSession.start(game)
        self.addCleanup(session.close)
        return session, result

    def state(self, session):
        return session._run(lambda: session._page.evaluate("window.__benchmarkState()"), 30, "testing")

    def step(self, session, *raw, settle_ms=0):
        return session.step(timeline.parse(list(raw)), settle_ms)

    def serve(self, query="?scenario=doorway", **settings):
        """The benchmark played through the server's own tools, as an agent would."""
        origin = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        game = config.BrowserGame(name="bench", url=f"{origin}/doorway.html{query}", origins=(origin,),
                                  degrees_per_100px=9, **settings)
        server = Server(lock=mock.Mock())
        self.addCleanup(server.shutdown)
        patcher = mock.patch.object(config, "load", lambda: {"bench": game})
        patcher.start()
        self.addCleanup(patcher.stop)

        def call(tool, **arguments):
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": tool, "arguments": arguments}})["result"]
            text = " ".join(part["text"] for part in reply["content"] if part["type"] == "text")
            self.assertFalse(reply["isError"], text)
            return text, [base64.b64decode(p["data"]) for p in reply["content"] if p["type"] == "image"]

        call("start_game", game="bench")
        call("step", segments=[{"ms": 100, "buttons": ["left"], "mouse_to": [640, 360]}])
        return server, call

    def test_each_side_of_the_dividing_wall_has_its_rooms_colour(self):
        session, _ = self.start_bench("?scenario=doorway")  # in the lobby, facing south-west
        self.step(session, {"ms": 100, "buttons": ["left"], "mouse_to": [640, 360]})

        def wall():
            width, height, rgb = session._thumb
            at = (round(height * 0.5 - 6) * width + width // 2) * 3  # above the crosshair and the mid band
            return rgb[at:at + 3]

        self.step(session, {"ms": 400, "mouse_move": [1500, 0]})  # north, at the wall beside the doorway
        red, _, blue = wall()
        self.assertGreater(blue, red, "the lobby's side should be blue")
        self.step(session, {"ms": 400, "mouse_move": [237, 0]}, {"ms": 2300, "keys": ["w"]})
        self.step(session, {"ms": 400, "mouse_move": [1300, 0]})  # in the bay, facing south beside the doorway
        self.assertEqual(self.state(session)["room"], "target")
        red, _, blue = wall()
        self.assertGreater(red, blue, "the bay's side should be amber")

    def test_look_at_brings_what_it_points_at_to_the_middle(self):
        """Judged by the picture alone: an edge on one side of it must end up in the middle."""
        def edge(session, low, high):
            """The column in low..high where the wall's colour changes most, half way up."""
            width, height, rgb = capture.decode_png_rgb(session.frame.png)
            row = rgb[(height // 2 - 24) * width * 3:][:width * 3]
            return max(range(low, high), key=lambda x: sum(abs(row[x * 3 + c] - row[x * 3 - 3 + c]) for c in range(3)))

        for low, high in ((100, 400), (880, 1180)):
            server, call = self.serve(view_degrees=75)
            call("step", segments=[{"ms": 400, "turn": 156}])  # facing the doorway
            start = edge(server.session, low, high)
            said, _ = call("step", segments=[{"ms": 300, "look_at": [start, 360]}])
            self.assertIn("look_at turned the view", said)
            self.assertAlmostEqual(edge(server.session, 560, 720), 640, delta=6, msg=f"from {start}")

    def test_a_step_into_a_wall_ends_early_and_shows_its_middle(self):
        server, call = self.serve()
        said, images = call("step", segments=[{"ms": 400, "turn": 135}, {"ms": 10000, "keys": ["w"]}])
        self.assertIn("Joshua ended the input there, 10400 ms", said)
        self.assertEqual(len(images), 2)
        state = self.state(server.session)
        self.assertLess(state["wall_bumps"], 75)  # frames spent against it: about a second
        self.assertAlmostEqual(state["z"], 5.85, delta=0.1)  # up against the dividing wall

    def test_a_wall_is_noticed_in_a_dark_room_while_the_view_bobs(self):
        server, call = self.serve("?scenario=doorway&look=dark")
        said, _ = call("step", segments=[{"ms": 400, "turn": 135}, {"ms": 10000, "keys": ["w"]}])
        self.assertIn("Joshua ended the input there", said)
        self.assertLess(self.state(server.session)["wall_bumps"], 150)

    def test_a_walk_along_a_dark_wall_is_left_alone(self):
        server, call = self.serve("?scenario=doorway&look=dark")
        said, _ = call("step", segments=[{"ms": 400, "turn": 45}, {"ms": 1800, "keys": ["s"]}])
        self.assertIn("Input played for 2200 ms", said)

    def test_look_around_returns_three_views_and_the_same_picture_ahead(self):
        server, call = self.serve()
        before = server.session.frame.png
        said, images = call("look_around")
        self.assertIn("straight ahead", said)
        self.assertNotIn("look the same", said)
        self.assertEqual(browser.png_size(images[0]), (3 * 426 + 8, 240))
        self.assertEqual(server.session.frame.png, before)

    def test_doorway_benchmark_blind_hides_joshua_state_and_scores_navigation(self):
        blind, blind_start = self.start_bench("?scenario=doorway")
        self.assertIsNone(blind_start.reported)

        session, start = self.start_bench("?scenario=doorway&state=1")
        initial = json.loads(start.reported.removeprefix("joshuaState(): "))
        self.assertEqual((initial["room"], initial["grade"]), ("lobby", 0))

        # Capture look, turn 156 deg right from SW (225) to doorway bearing (~21 deg), walk into bay
        turned = self.step(session, {"ms": 100, "buttons": ["left"], "mouse_to": [640, 360]},
                           {"ms": 400, "mouse_move": [1737, 0]})
        self.assertGreater(turned.changed, 10.0)
        walked = self.step(session, {"ms": 2300, "keys": ["w"]})
        self.assertGreater(walked.changed, 10.0)
        # Turn straight north (yaw ~ 0), walk into north wall, verify <5% change when blocked
        self.step(session, {"ms": 200, "mouse_move": [-237, 0]}, {"ms": 1500, "keys": ["w"]})
        blocked = self.step(session, {"ms": 400, "keys": ["w"]})
        self.assertLess(blocked.changed, 5.0)
        self.assertGreater(self.state(session)["wall_bumps"], 0)
        # Back south toward center of Amber Bay and turn to face the doorway (~201 deg)
        self.step(session, {"ms": 1200, "keys": ["s"]}, {"ms": 400, "mouse_move": [2200, 0]})
        final = self.state(session)
        self.assertEqual(final["room"], "target")
        self.assertTrue(final["cleared_doorway"])
        self.assertTrue(final["facing_back"])
        self.assertEqual(final["grade"], 2)


if __name__ == "__main__":
    unittest.main()
