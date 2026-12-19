"""The real server, playing a real window with real input. Opt-in: it takes the screen and keyboard.

Run with JOSHUA_LIVE=1 while nobody is using the computer. The game is
pausebox.py, a harmless Tk window that pauses with P. Nothing is injected or
suspended: these tests use "hold": "pause_key" only.
"""

import base64
import http.client
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

import support

if support.sys.platform != "win32":
    raise unittest.SkipTest("the Windows backend; its tests need Windows")
from joshua import process

HERE = Path(__file__).resolve().parent


@unittest.skipUnless(os.environ.get("JOSHUA_LIVE") == "1", "takes the screen and keyboard; see README.md")
class LiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.state_path = self.directory / "pausebox.json"
        self.pythonw = Path(sys.executable).with_name("pythonw.exe")
        self.before = set(process.find_running(self.pythonw))
        self.addCleanup(self._kill_strays)
        self.server = None
        self.number = 0

    def _kill_strays(self):
        if self.server:
            self.stop_server()
        for pid in set(process.find_running(self.pythonw)) - self.before:
            process.kill(pid)

    def write_games(self, holding, *extra):
        games = self.directory / "games.json"
        games.write_text(json.dumps({"pausebox": {
            "exe": str(self.pythonw), "args": [str(HERE / "pausebox.py"), str(self.state_path), *extra],
            **holding, "startup_ms": 1500, "window_title": "pausebox", "notes": "Arrows move the box.",
        }}), encoding="utf-8")
        return games

    def serve(self, *extra, holding=None):
        games = self.write_games(holding or {"hold": "pause_key", "pause_key": "p"}, *extra)
        log = open(self.directory / "server.log", "w", encoding="utf-8")
        self.addCleanup(log.close)
        self.start_server({**os.environ, "JOSHUA_GAMES": str(games)}, log)
        self.rpc("initialize", {"protocolVersion": "2025-11-25"})

    def start_server(self, environment, log):
        self.server = subprocess.Popen(
            [sys.executable, str(support.PROJECT / "src" / "serve.py")], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=log, env=environment)

    def stop_server(self):
        self.server.stdin.close()
        self.server.wait(15)
        self.server.stdout.close()

    def kill_server(self):
        self.server.kill()
        self.server.wait(15)
        self.server.stdin.close()
        self.server.stdout.close()

    def rpc(self, method, params):
        self.number += 1
        message = {"jsonrpc": "2.0", "id": self.number, "method": method, "params": params}
        self.server.stdin.write(json.dumps(message).encode() + b"\n")
        self.server.stdin.flush()
        reply = json.loads(self.server.stdout.readline())
        self.assertEqual(reply.get("id"), self.number, reply)
        return reply["result"]

    def call(self, name, **arguments):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        text = " ".join(part["text"] for part in result["content"] if part["type"] == "text")
        images = [base64.b64decode(part["data"]) for part in result["content"] if part["type"] == "image"]
        return result["isError"], text, images

    def state(self):
        return support.read_state(self.state_path)

    def assert_held(self, seconds=0.8):
        before = self.state()
        time.sleep(seconds)
        after = self.state()
        self.assertTrue(after["paused"], after)
        self.assertEqual(before["ticks"], after["ticks"], "the game ran between steps")

    def assert_picture(self, images):
        self.assertEqual(len(images), 1)
        png = images[0]
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", png[16:24])
        self.assertGreater(width * height, 0)

    def test_pausing_holds_the_game_still(self):
        self.serve()
        error, text, images = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertIn("is now paused", text)
        self.assertNotIn("Warning", text)
        self.assert_picture(images)
        self.assertEqual(self.state()["toggles"], 1)
        self.assert_held()

        before = self.state()
        error, text, images = self.call("step", segments=[{"ms": 400, "keys": ["right"]}])
        self.assertFalse(error, text)
        self.assertIn("is now paused", text)
        self.assertNotIn("Warning", text)
        self.assert_picture(images)
        after = self.state()
        self.assertGreater(after["x"], before["x"], "the arrow key did not reach the game")
        self.assertGreater(after["ticks"], before["ticks"])
        self.assertEqual(after["toggles"], 3)
        self.assert_held()

        error, text, _ = self.call("step", segments=[{"ms": 100, "keys": ["p"]}])
        self.assertTrue(error)
        self.assertIn("pause", text)
        self.assertEqual(self.state()["toggles"], 3)

        error, text, _ = self.call("end_session", close_game=True)
        self.assertFalse(error, text)
        self.assertIn("the game closed", text)

    def test_a_long_step_shows_its_middle_and_stops_at_the_edge(self):
        self.serve(holding={"hold": "pause_key", "pause_key": "p", "degrees_per_100px": 9})
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)

        # Pictures taken by screen copy while a real key is held.
        error, text, images = self.call("step", segments=[{"ms": 800, "keys": ["right"]}])
        self.assertFalse(error, text)
        self.assertRegex(text, r"Input played for 8\d\d ms")  # real time
        self.assertEqual(len(images), 2, text)  # the screenshot and the strip
        self.assert_held()

        # The box reaches the edge, where only the spinner still moves.
        error, text, _ = self.call("step", segments=[{"ms": 8000, "keys": ["right"]}])
        self.assertFalse(error, text)
        self.assertIn("Joshua ended the input there", text)
        self.assertEqual(self.state()["x"], 280)
        self.assert_held()

        # The ended key was released: the box goes the other way at once.
        error, text, _ = self.call("step", segments=[{"ms": 400, "keys": ["left"]}])
        self.assertFalse(error, text)
        self.assertLess(self.state()["x"], 280)

        error, text, images = self.call("look_around")
        self.assertFalse(error, text)
        self.assertEqual(len(images), 1, text)
        self.assert_held()

    def test_finding_the_pause_key(self):
        self.serve(holding={"hold": "none"})
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertIn("is not held still", text)
        self.assertIn("window appeared", text)

        error, text, _ = self.call("try_pause", pause_key=["o"])  # does nothing in this game
        self.assertFalse(error, text)
        self.assertIn("still changing", text)
        self.assertEqual(self.state()["toggles"], 0)

        error, text, images = self.call("try_pause", pause_key=["p"])
        self.assertFalse(error, text)
        self.assertIn("then stayed identical", text)
        self.assertIn("the picture moved again", text)
        self.assertEqual(len(images), 2)
        after = self.state()
        self.assertEqual((after["toggles"], after["paused"]), (2, False))
        found = json.loads(text[text.index("{"):text.index("}") + 1])
        self.assertEqual(found, {"hold": "pause_key", "pause_key": "p"})

        # What the user does with the answer: approve it, and the game is now held.
        error, text, _ = self.call("end_session")
        self.assertFalse(error, text)
        self.write_games(found)
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertIn("is now paused", text)
        self.assertNotIn("Warning", text)
        self.assert_held()

    def test_a_toggle_out_of_step_is_caught_and_fixed(self):
        # The game starts paused, so the first press of P resumes it instead.
        self.serve("--paused")
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertIn("Warning: the picture kept changing", text)
        self.assertFalse(self.state()["paused"])

        error, text, images = self.call("repause")
        self.assertFalse(error, text)
        self.assertIn("pressed again", text)
        self.assertNotIn("Warning", text)
        self.assert_picture(images)
        self.assert_held()

        error, text, _ = self.call("end_session")
        self.assertFalse(error, text)
        self.assertIn("left paused", text)

    def test_a_new_server_knows_whether_the_game_was_left_paused(self):
        self.serve()
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.stop_server()  # without end_session, as when the client quits
        self.assertTrue(self.state()["paused"])

        self.serve()
        toggles = self.state()["toggles"]
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertNotIn("Warning", text)
        self.assertEqual(self.state()["toggles"], toggles + 2)
        self.assert_held()
        self.kill_server()  # with no chance to tidy up

        self.serve()
        toggles = self.state()["toggles"]
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertNotIn("Warning", text)
        self.assertEqual(self.state()["toggles"], toggles + 2)
        self.call("end_session")

        # Someone plays on in between.
        self.write_games({"hold": "none"})
        self.call("start_game", game="pausebox")
        self.call("step", segments=[{"ms": 100, "keys": ["p"]}, {"ms": 300}])
        self.call("end_session")
        self.assertFalse(self.state()["paused"])
        self.write_games({"hold": "pause_key", "pause_key": "p"})
        error, text, _ = self.call("start_game", game="pausebox")
        self.assertFalse(error, text)
        self.assertIn("earlier session left this game paused", text)
        self.assert_held()


class NetworkLiveTests(LiveTests):
    """The same games played through the network server, over loopback."""

    def start_server(self, environment, log):
        token_file = self.directory / "token.txt"
        self.server = subprocess.Popen(
            [sys.executable, str(support.PROJECT / "src" / "serve.py"), "--http", "--host", "127.0.0.1",
             "--port", "0"], stdout=subprocess.PIPE, stderr=log,
            env={**environment, "JOSHUA_TOKEN_FILE": str(token_file)})
        banner = []
        while not banner or not banner[-1].startswith(b"Ctrl+C"):
            banner.append(self.server.stdout.readline())
            self.assertTrue(banner[-1], "the server ended early")
        port = urlsplit(banner[0].split()[-1].decode()).port
        self.connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        self.addCleanup(self.connection.close)
        self.headers = {"Content-Type": "application/json",
                        "Authorization": f"Bearer {token_file.read_text().strip()}"}

    def kill_server(self):
        self.server.kill()
        self.server.wait(15)
        self.server.stdout.close()

    stop_server = kill_server

    def rpc(self, method, params):
        self.number += 1
        message = {"jsonrpc": "2.0", "id": self.number, "method": method, "params": params}
        self.connection.request("POST", "/mcp", json.dumps(message), self.headers)
        response = self.connection.getresponse()
        body = response.read()
        self.assertEqual(response.status, 200, body)
        if response.headers.get("Mcp-Session-Id"):
            self.headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
        reply = json.loads(body)
        self.assertEqual(reply.get("id"), self.number, reply)
        return reply["result"]


if __name__ == "__main__":
    unittest.main()
