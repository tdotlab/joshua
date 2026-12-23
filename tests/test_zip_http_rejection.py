"""Regression tests for bounded HTTP rejection handling."""
import http.client
import json
import socket
import threading
import time
import unittest
from unittest import mock

import support  # noqa: F401  (the import path)
from joshua import network


class RejectionTests(unittest.TestCase):
    def setUp(self):
        class Player:
            def tidy(self):
                pass
        self.server = network.NetworkServer(("127.0.0.1", 0), Player(), "x" * 32)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_rejection_is_immediate_but_connection_waits_for_bounded_body(self):
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=2) as sock:
            sock.sendall(b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nContent-Length: 4\r\n\r\n")
            response = http.client.HTTPResponse(sock)
            response.begin()
            self.assertEqual(response.status, 401)
            response.read()
            sock.settimeout(0.2)
            with self.assertRaises(socket.timeout):
                sock.recv(1)  # No reset/EOF while a bounded body is still in flight.
            sock.sendall(b"test")
            sock.settimeout(2)
            self.assertEqual(sock.recv(1), b"")

    def raw(self, request):
        """The status of a request sent as it is, or None if the connection was dropped without a reply."""
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=5) as sock:
            try:
                sock.sendall(request)
                return int(sock.makefile("rb").readline().split()[1])
            except (ConnectionError, IndexError):
                return None

    def test_two_lengths_for_one_body_are_refused(self):
        request = "POST /mcp HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {}\r\n{}\r\n{{}}"
        one, two = "Content-Length: 2\r\n", "Content-Length: 2\r\nContent-Length: 2\r\n"
        self.assertEqual(self.raw(request.format("x" * 32, one).encode()), 415)  # past the framing checks
        self.assertEqual(self.raw(request.format("x" * 32, two).encode()), 400)

    def test_json_that_cannot_be_read_is_refused(self):
        for name, body in (("nesting", b"[" * 200000), ("digits", b'{"id": ' + b"1" * 5000 + b"}")):
            with self.subTest(name):
                head = ("POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                        f"Authorization: Bearer {'x' * 32}\r\nContent-Length: {len(body)}\r\n\r\n")
                self.assertEqual(self.raw(head.encode() + body), 400)

    def test_a_big_reply_reaches_a_slow_reader_whole(self):
        """The time limits are for a client that stops, not for one that takes a while."""
        picture = "A" * (12 << 20)
        self.server.player.respond = lambda message, client: {"jsonrpc": "2.0", "id": 1, "result": picture}
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        with mock.patch.object(network._Handler, "timeout", 0.5), mock.patch.object(network, "SEND_SECONDS", 1.5), \
                socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
            sock.settimeout(5)
            sock.connect(self.server.server_address)
            sock.sendall((f"POST /mcp HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {'x' * 32}\r\nContent-Type:"
                          f" application/json\r\nContent-Length: {len(body)}\r\n\r\n{body}").encode())
            time.sleep(0.8)  # longer than a request may take to arrive
            began, got = time.monotonic(), 0
            while piece := sock.recv(65536):
                got += len(piece)
                time.sleep(max(0, began + 3 * got / len(picture) - time.monotonic()))  # 3 s for all of it
        self.assertGreater(got, len(picture))

    def test_connections_past_the_most_allowed_are_dropped_until_one_ends(self):
        get = b"GET /mcp HTTP/1.1\r\nHost: x\r\n\r\n"
        most = network.MAX_CLIENTS * 2
        with mock.patch.object(network._Handler, "timeout", 30):
            waiting = [socket.create_connection(("127.0.0.1", self.server.server_port)) for _ in range(most)]
            try:
                support.wait_for(lambda: self.server._active._value == 0, what="every worker to be taken")
                self.assertIsNone(self.raw(get))
            finally:
                for sock in waiting:
                    sock.close()
            support.wait_for(lambda: self.server._active._value == most, what="the workers to end")
            self.assertEqual(self.raw(get), 401)

    def test_dripping_rejected_body_cannot_extend_total_deadline(self):
        with mock.patch.object(network._Handler, "timeout", 0.6):
            with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=2) as sock:
                start = time.monotonic()
                sock.sendall(b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nContent-Length: 100\r\n\r\n")
                response = http.client.HTTPResponse(sock)
                response.begin()
                self.assertEqual(response.status, 401)
                response.read()
                sock.settimeout(0.12)
                while time.monotonic() - start < 1.5:
                    try:
                        sock.sendall(b"x")
                        if not sock.recv(1):
                            break
                    except socket.timeout:
                        continue
                    except ConnectionError:
                        break
                else:
                    self.fail("dripping body kept rejected request open past its deadline")
                self.assertLess(time.monotonic() - start, 1.5)

    def test_oversized_rejected_body_is_not_drained(self):
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=2) as sock:
            headers = (f"POST /mcp HTTP/1.1\r\nHost: localhost\r\n"
                       f"Content-Length: {network.MAX_BODY + 1}\r\n\r\n").encode()
            sock.sendall(headers)
            response = http.client.HTTPResponse(sock)
            response.begin()
            self.assertEqual(response.status, 401)
            response.read()
            self.assertEqual(sock.recv(1), b"")
