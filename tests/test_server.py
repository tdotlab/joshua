"""The MCP protocol layer, on any platform: what a client can send and what comes back."""

import io
import json
import os
import threading
import unittest
from unittest import mock

import support  # noqa: F401  (the import path)
from joshua import capture, config
from joshua.result import Result
from joshua.server import Server


class QuietSession:
    """A browser-kind session that does nothing, so no claim is taken and nothing is started."""

    closed = []

    def __init__(self, game):
        self.game = game
        self.frame = capture.Frame(b"png", 4, 3, 4, 3, False)
        self.process = self
        self.dead = False

    def alive(self):
        return not self.dead

    @classmethod
    def start(cls, game):
        session = cls(game)
        return session, Result(session.frame, 0, 100, state="clock")

    def step(self, segments, settle_ms):
        return Result(self.frame, 0, 100, state="clock")

    def close(self, close_game=False):
        type(self).closed.append(self)
        return "closed"


def request(method, params, number=1):
    message = {"jsonrpc": "2.0", "id": number, "method": method}
    if params is not ...:
        message["params"] = params
    return message


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        QuietSession.closed = []
        self.server = Server(session_class=QuietSession, lock=mock.Mock())
        self.addCleanup(self.server.shutdown)
        game = config.BrowserGame(name="web", url="http://127.0.0.1:8000/", origins=("http://127.0.0.1:8000",))
        patcher = mock.patch.object(config, "load", lambda: {"web": game})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_end_session_rejects_non_boolean_close_game_without_closing(self):
        self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}))
        session = self.server.session
        for value in ("false", "true", 0, 1, None, [], {}):
            with self.subTest(value=value):
                reply = self.server.handle(request("tools/call", {"name": "end_session",
                                           "arguments": {"close_game": value}}))["result"]
                self.assertTrue(reply["isError"])
                self.assertIs(self.server.session, session)
                self.assertEqual(QuietSession.closed, [])

    def test_end_session_passes_only_actual_booleans_to_close(self):
        for value in (False, True):
            with self.subTest(value=value):
                self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}))
                session = self.server.session
                with mock.patch.object(session, "close", wraps=session.close) as close:
                    reply = self.server.handle(request("tools/call", {"name": "end_session",
                                               "arguments": {"close_game": value}}))["result"]
                self.assertFalse(reply["isError"])
                close.assert_called_once_with(close_game=value)

    def test_params_that_are_not_an_object_are_refused(self):
        for method in ("initialize", "tools/call", "tools/list", "ping"):
            for params in ("x", [1], 5, True):
                with self.subTest(method=method, params=params):
                    reply = self.server.handle(request(method, params))
                    self.assertEqual(reply["error"]["code"], -32602)
                    self.assertEqual(reply["id"], 1)

    def test_missing_or_null_params_are_fine(self):
        for params in (..., None, {}):
            with self.subTest(params=params):
                self.assertIn("result", self.server.handle(request("ping", params)))
                self.assertIn("result", self.server.handle(request("initialize", params)))

    def test_a_tool_name_that_is_not_a_string_is_refused(self):
        for name in (None, 5, ["step"], {"a": 1}):
            with self.subTest(name=name):
                reply = self.server.handle(request("tools/call", {"name": name}))
                self.assertEqual(reply["error"]["code"], -32602)

    def test_serving_survives_bad_messages(self):
        lines = [json.dumps(request("tools/call", "x", 1)), json.dumps(request("ping", [1], 2)),
                 json.dumps([request("ping", {}, 3)]), json.dumps(request("ping", {}, 4))]
        sink = io.BytesIO()
        self.server.serve(io.BytesIO(("\n".join(lines) + "\n").encode()), sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([reply.get("id") for reply in replies], [1, 2, None, 4])
        self.assertEqual(replies[-1]["result"], {})

    def test_serving_survives_json_that_cannot_be_read(self):
        too_much = {"nesting": b"[" * 200000, "digits": b'{"id": ' + b"1" * 5000 + b"}", "bytes": b'"\xff"'}
        for name, line in too_much.items():
            with self.subTest(name):
                sink = io.BytesIO()
                self.server.serve(io.BytesIO(line + b"\n" + json.dumps(request("ping", {}, 4)).encode() + b"\n"), sink)
                replies = [json.loads(line) for line in sink.getvalue().splitlines()]
                self.assertEqual(replies[0]["error"]["code"], -32700)
                self.assertEqual(replies[1:], [{"jsonrpc": "2.0", "id": 4, "result": {}}])

    def test_an_id_that_is_not_one_is_not_sent_back(self):
        for number in ([[]], {"a": 1}):
            with self.subTest(number):
                reply = self.server.handle(request("ping", {}, number))
                self.assertEqual((reply["id"], reply["error"]["code"]), (None, -32600))

    def test_a_client_that_hangs_up_during_a_step_ends_it(self):
        """Its next move may be to end this process, which would leave the keys of the step down."""
        playing, stopped = threading.Event(), threading.Event()

        def step(session, segments, settle_ms):
            playing.set()
            ended = stopped.wait(10)
            return Result(session.frame, 0, 100, "the agent disconnected" if ended else None, state="clock")

        read, write = os.pipe()
        sink = io.BytesIO()
        with mock.patch.object(QuietSession, "step", step), \
                mock.patch.object(QuietSession, "stop_playing", lambda session: stopped.set(), create=True), \
                open(read, "rb") as source, open(write, "wb") as client:
            serving = threading.Thread(target=self.server.serve, args=(source, sink), daemon=True)
            serving.start()
            for number, (tool, arguments) in enumerate((("start_game", {"game": "web"}),
                                                        ("step", {"segments": [{"ms": 700}]}))):
                client.write(json.dumps(request("tools/call", {"name": tool, "arguments": arguments}, number)).encode()
                             + b"\n")
            client.flush()
            self.assertTrue(playing.wait(5))
            client.close()
            serving.join(5)
            self.assertFalse(serving.is_alive())
        self.assertIn("the agent disconnected", sink.getvalue().decode())
        self.assertEqual(len(QuietSession.closed), 1)

    def test_an_unexpected_failure_is_answered_and_serving_goes_on(self):
        real = self.server.handle
        calls = []

        def flaky(message, client=None):
            calls.append(message)
            if len(calls) == 1:
                raise RuntimeError("surprise")
            return real(message, client)

        sink = io.BytesIO()
        with mock.patch.object(self.server, "handle", flaky):
            self.server.serve(io.BytesIO((json.dumps(request("ping", {}, 7)) + "\n"
                                          + json.dumps(request("ping", {}, 8)) + "\n").encode()), sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(replies[0]["id"], 7)
        self.assertEqual(replies[0]["error"]["code"], -32603)
        self.assertNotIn("surprise", replies[0]["error"]["message"])
        self.assertEqual(replies[1], {"jsonrpc": "2.0", "id": 8, "result": {}})


    def test_takeover_start_game_omits_previous_step_change(self):
        self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}), client="a")
        self.server.leave("a")
        with mock.patch.object(self.server.session, "step",
                               return_value=Result(self.server.session.frame, 0, 100, state="clock", changed=25.0)):
            reply = self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}),
                                       client="b")
        text = reply["result"]["content"][0]["text"]
        self.assertFalse(reply["result"]["isError"])
        self.assertNotIn("noticeably", text)

    def test_takeover_uses_zero_settle_for_browser_and_500_for_window(self):
        self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}), client="a")
        self.server.leave("a")
        with mock.patch.object(self.server.session, "step",
                               return_value=Result(self.server.session.frame, 0, 0, state="clock")) as step:
            self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}), client="b")
        step.assert_called_once_with([], settle_ms=0)

        window_game = config.Game("toy", config.PROJECT / "README.md", hold="none")
        with mock.patch.object(config, "load", lambda: {"toy": window_game}):
            self.server.handle(request("tools/call", {"name": "end_session"}), client="b")
            self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "toy"}}), client="a")
            self.server.leave("a")
            with mock.patch.object(self.server.session, "step",
                                   return_value=Result(self.server.session.frame, 0, 500, state="unheld")) as step:
                self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "toy"}}), client="b")
            step.assert_called_once_with([], settle_ms=500)


class TidyTests(unittest.TestCase):
    def setUp(self):
        QuietSession.closed = []
        self.server = Server(session_class=QuietSession, lock=mock.Mock())
        self.addCleanup(self.server.shutdown)
        game = config.BrowserGame(name="web", url="http://127.0.0.1:8000/", origins=("http://127.0.0.1:8000",))
        patcher = mock.patch.object(config, "load", lambda: {"web": game})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server.handle(request("tools/call", {"name": "start_game", "arguments": {"game": "web"}}))

    def test_dead_browser_is_closed_and_forgotten_by_tidy(self):
        session = self.server.session
        session.dead = True
        self.server.tidy()
        self.assertEqual(QuietSession.closed, [session])
        self.assertIsNone(self.server.session)
        self.assertIsNone(self.server.owner)

    def test_a_session_that_fails_while_being_tidied_is_still_closed(self):
        session = self.server.session
        session.process = mock.Mock()
        session.process.alive.side_effect = RuntimeError("broken")
        with mock.patch("sys.stderr", io.StringIO()):
            self.server.tidy()
        self.assertIsNone(self.server.session)
        self.assertEqual(QuietSession.closed, [session])


if __name__ == "__main__":
    unittest.main()
