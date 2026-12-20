"""Regression tests for bounded HTTP rejection handling."""
import http.client
import socket
import threading
import time
import unittest
from unittest import mock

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
