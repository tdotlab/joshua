"""Local loopback HTTP server and auto-grader for Joshua's headless browser benchmarks."""

import argparse
import functools
import http.server
import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LAST_RUN = ROOT / ".last_run.json"
MAX_TELEMETRY_BYTES = 16384


class BenchmarkState:
    def __init__(self):
        self._lock = threading.Lock()
        self.latest = None
        self._last_summary = None

    def update(self, payload):
        recorded = dict(payload)
        recorded["recorded_at"] = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self.latest = recorded
            tmp = LAST_RUN.with_name(f".last_run.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(json.dumps(recorded, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp, LAST_RUN)
            finally:
                tmp.unlink(missing_ok=True)
            summary = (recorded.get("scenario"), recorded.get("room"), recorded.get("grade"),
                       recorded.get("cleared_doorway"), recorded.get("facing_back"),
                       recorded.get("wall_bumps"))
            if summary != self._last_summary:
                self._last_summary = summary
                print(f"[benchmark] scenario={summary[0]} room={summary[1]} grade={summary[2]}"
                      f" cleared={summary[3]} facing_back={summary[4]} wall_bumps={summary[5]}",
                      flush=True)

    def snapshot(self):
        with self._lock:
            return dict(self.latest) if self.latest is not None else {"status": "no_data"}


class BenchmarkHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] == "/grade":
            return self._send_json(200, self.server.state.snapshot())
        return super().do_GET()

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/telemetry":
            return self._send_json(404, {"error": "not found"})
        # A browser names the site a post comes from. One without a name is a program on this PC.
        port = self.server.server_address[1]
        if self.headers.get("Origin", "").lower() not in ("", f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return self._send_json(403, {"error": "scores are only taken from the benchmark's own page"})
        length_header = self.headers.get("Content-Length", "0")
        if not length_header.isdigit():
            return self._send_json(400, {"error": "bad Content-Length"})
        length = int(length_header)
        if length <= 0 or length > MAX_TELEMETRY_BYTES:
            return self._send_json(413, {"error": "telemetry payload out of range"})
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._send_json(400, {"error": "invalid json"})
        if not isinstance(payload, dict):
            return self._send_json(400, {"error": "expected object"})
        self.server.state.update(payload)
        return self._send_json(200, {"ok": True})

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class BenchmarkServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"  # on Windows this would let a second server share the port


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve Joshua headless browser spatial benchmarks on 127.0.0.1.")
    parser.add_argument("--port", type=int, default=8738, help="Port on 127.0.0.1 (default: 8738)")
    options = parser.parse_args(argv)

    handler = functools.partial(BenchmarkHandler, directory=str(ROOT))
    server = BenchmarkServer(("127.0.0.1", options.port), handler)
    server.state = BenchmarkState()
    LAST_RUN.unlink(missing_ok=True)  # only now that the port is ours: another server may be keeping it
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    print(f"Joshua benchmark listening at {base}\n"
          f"  doorway : {base}/doorway.html?scenario=doorway&report=1\n"
          f"  obstacle: {base}/doorway.html?scenario=obstacle&report=1\n"
          f"  menu    : {base}/doorway.html?scenario=menu&report=1\n"
          f"  grade   : {base}/grade\n"
          "Ctrl+C stops the server.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
