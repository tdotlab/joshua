"""The benchmark's own server, on any platform: whose scores it takes, and that it never shows an old one."""

import contextlib
import functools
import http.client
import http.server
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import support

sys.path.insert(0, str(support.PROJECT / "benchmarks"))
import serve_benchmark


class BenchmarkServerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.last_run = Path(folder.name) / ".last_run.json"
        self.last_run.write_text('{"scenario": "doorway", "grade": 2}', encoding="utf-8")
        for patcher in (mock.patch.object(serve_benchmark, "LAST_RUN", self.last_run),
                        contextlib.redirect_stdout(io.StringIO())):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)

    def serve(self):
        handler = functools.partial(serve_benchmark.BenchmarkHandler, directory=str(serve_benchmark.ROOT))
        server = serve_benchmark.BenchmarkServer(("127.0.0.1", 0), handler)
        server.state = serve_benchmark.BenchmarkState()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def ask(self, port, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers)
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def test_a_grade_from_before_this_run_is_never_shown(self):
        self.assertEqual(self.ask(self.serve(), "GET", "/grade"), (200, {"status": "no_data"}))

    def test_starting_the_server_clears_the_last_run_but_not_while_another_has_the_port(self):
        port = self.serve()
        with mock.patch.object(http.server.ThreadingHTTPServer, "serve_forever", side_effect=KeyboardInterrupt):
            with self.assertRaises(OSError):
                serve_benchmark.main(["--port", str(port)])
            self.assertTrue(self.last_run.exists())
            serve_benchmark.main(["--port", "0"])
        self.assertFalse(self.last_run.exists())

    def test_scores_are_taken_from_its_own_page_and_from_no_other_site(self):
        port, score = self.serve(), json.dumps({"scenario": "doorway", "grade": 1})
        for origin in ("https://example.com", "null", f"http://127.0.0.1:{port + 1}", f"http://example.com:{port}"):
            with self.subTest(origin):
                self.assertEqual(self.ask(port, "POST", "/telemetry", score, Origin=origin)[0], 403)
        self.assertEqual(self.ask(port, "GET", "/grade")[1], {"status": "no_data"})
        for headers in ({"Origin": f"http://127.0.0.1:{port}"}, {"Origin": f"http://localhost:{port}"}, {}):
            with self.subTest(headers):
                self.assertEqual(self.ask(port, "POST", "/telemetry", score, **headers)[0], 200)
        self.assertEqual(self.ask(port, "GET", "/grade")[1]["grade"], 1)


if __name__ == "__main__":
    unittest.main()
