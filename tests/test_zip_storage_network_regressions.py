"""Concurrency regressions using only temporary files and loopback sockets."""
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import support  # noqa: F401  (the import path)
from joshua import network


class _Player:
    owner = None

    def tidy(self):
        pass

    def respond(self, message, client=None):
        return {"jsonrpc": "2.0", "id": message.get("id"), "result": {}}


def test_idle_connections_expire_even_when_dripping_headers():
    # A socket timeout alone is insufficient: each byte resets the timeout.
    with mock.patch.object(network._Handler, "timeout", 0.25):
        server = network.NetworkServer(("127.0.0.1", 0), _Player(), "a" * 32)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        sockets = []
        stop = threading.Event()
        try:
            for _ in range(network.MAX_CLIENTS * 2):
                sockets.append(socket.create_connection(server.server_address, timeout=2))
            def drip():
                while not stop.wait(0.08):
                    for sock in sockets:
                        try:
                            sock.sendall(b"X")
                        except OSError:
                            pass
            writer = threading.Thread(target=drip, daemon=True)
            writer.start()
            time.sleep(0.8)
            with socket.create_connection(server.server_address, timeout=2) as client:
                client.settimeout(2)
                client.sendall(b"GET /mcp HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer " + b"a" * 32 + b"\r\n\r\n")
                assert b"405" in client.recv(1024)
        finally:
            stop.set()
            for sock in sockets:
                sock.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


def test_concurrent_process_appends_preserve_every_entry(tmp_path):
    script = r'''
import sys, time
from pathlib import Path
from joshua import config, notes
config.config_path = lambda: Path(sys.argv[1]) / "games.json"
game = config.Game("toy", Path("toy.exe"))
original = notes.read
def delayed(game):
    result = original(game)
    time.sleep(0.2)
    return result
notes.read = delayed
while not (Path(sys.argv[1]) / "go").exists(): time.sleep(0.005)
notes.write(game, sys.argv[2], mode="append")
'''
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    processes = [subprocess.Popen([sys.executable, "-c", script, str(tmp_path), f"entry-{i}"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) for i in range(6)]
    time.sleep(0.5)
    (tmp_path / "go").touch()
    for proc in processes:
        out, err = proc.communicate(timeout=15)
        assert proc.returncode == 0, (out, err)
    files = list((tmp_path / "notes").glob("*.md"))
    assert len(files) == 1
    content = files[0].read_text(encoding="utf-8")
    for i in range(6):
        assert content.count(f"entry-{i}") == 1
