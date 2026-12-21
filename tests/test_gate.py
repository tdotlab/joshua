"""The browser's way out, without a browser: what it connects to, what it refuses, and what it says."""

import re
import socket
import threading
import unittest
from unittest import mock

import support  # noqa: F401  (the import path)
from joshua import gate

REPLY = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


class Place:
    """A program listening on an address. It answers every request and keeps the connection open."""

    def __init__(self, test, address="127.0.0.1", answer=REPLY):
        self.heard = []
        self.answer = answer
        self._listener = socket.create_server((address, 0))
        self.address = f"{address}:{self._listener.getsockname()[1]}"
        test.addCleanup(self._listener.close)
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(connection,), daemon=True).start()

    def _talk(self, connection):
        with connection:
            while data := connection.recv(65536):
                head, _, body = data.partition(b"\r\n\r\n")
                length = re.search(rb"Content-Length: (\d+)", head)
                while length and len(body) < int(length[1]) and (more := connection.recv(65536)):
                    data, body = data + more, body + more  # a body may arrive after its head
                self.heard.append(data)
                connection.sendall(self.answer)
                if b"Connection: close" in data:
                    return


class GateTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(gate, "system_proxy", lambda scheme, host: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, *origins):
        made = gate.Gate(origins)
        self.addCleanup(made.stop)
        return made

    def ask(self, made, *sent):
        """What comes back until the gate hangs up. Each of sent waits for an answer to the one before."""
        with socket.create_connection(("127.0.0.1", made.port), 10) as browser:
            got = b""
            for data in sent:
                browser.sendall(data)
                got += browser.recv(65536)
            browser.settimeout(1)
            try:
                while more := browser.recv(65536):
                    got += more
            except TimeoutError:
                got += b"<still open>"
            return got

    def test_an_allowed_request_goes_through_one_to_a_connection(self):
        place = Place(self)
        made = self.open(f"http://{place.address}")
        got = self.ask(made, f"GET http://{place.address}/a/b?c=http://x/ HTTP/1.1\r\nHost: {place.address}\r\n"
                             "Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\nX-Kept: 1\r\n\r\n".encode())
        self.assertEqual(got, REPLY)  # and then the end: a second request on it would not be checked
        self.assertEqual(place.heard, [f"GET /a/b?c=http://x/ HTTP/1.1\r\nHost: {place.address}\r\nX-Kept: 1\r\n"
                                       "Connection: close\r\n\r\n".encode()])
        self.assertEqual(made.take(), ({}, {}))

    def test_a_body_is_passed_on(self):
        place = Place(self)
        made = self.open(f"http://{place.address}")
        self.ask(made, f"POST http://{place.address}/ HTTP/1.1\r\nContent-Length: 4\r\n\r\nbody".encode())
        self.assertTrue(b"".join(place.heard).endswith(b"\r\n\r\nbody"))

    def test_other_addresses_ports_and_schemes_are_never_connected_to(self):
        place, port, machine = Place(self), Place(self), Place(self, "127.0.0.2")
        made = self.open(f"http://{place.address}")
        for other in (port, machine):
            for request in (f"GET http://{other.address}/ HTTP/1.1\r\n\r\n",
                            f"GET http://{place.address}@{other.address}/ HTTP/1.1\r\n\r\n",
                            f"CONNECT {other.address} HTTP/1.1\r\nHost: {place.address}\r\n\r\n"):
                self.assertTrue(self.ask(made, request.encode()).startswith(b"HTTP/1.1 403 "), request)
        self.assertEqual(port.heard + machine.heard + place.heard, [])
        self.assertEqual(made.take(), ({f"http://{port.address}": 2, port.address: 1, f"http://{machine.address}": 2,
                                        machine.address: 1}, {}))
        self.assertEqual(made.take(), ({}, {}))  # reported once
        secure = self.open("https://game.example")
        self.assertTrue(self.ask(secure, b"GET http://game.example/ HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 "))
        self.assertTrue(self.ask(secure, b"CONNECT game.example:80 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403 "))

    def test_nonsense_is_refused(self):
        made = self.open("http://127.0.0.1:1")
        for request in (b"GET / HTTP/1.1\r\n\r\n", b"hello\r\n\r\n", b"CONNECT 127.0.0.1:x HTTP/1.1\r\n\r\n",
                        b"GET file:///etc/passwd HTTP/1.1\r\n\r\n", b"\xff \xff \xff\r\n\r\n"):
            self.assertTrue(self.ask(made, request).startswith(b"HTTP/1.1 400 "), request)

    def test_a_tunnel_carries_bytes_both_ways(self):
        place = Place(self, answer=b"pong")
        made = self.open(f"http://{place.address}")  # as a WebSocket to it arrives
        got = self.ask(made, f"CONNECT {place.address} HTTP/1.1\r\n\r\n".encode(), b"ping", b"ping")
        self.assertEqual(got, b"HTTP/1.1 200 Connection established\r\n\r\npongpong<still open>")

    def test_an_address_that_does_not_answer_is_reported(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))  # bound but not listening
            place = f"127.0.0.1:{taken.getsockname()[1]}"
            made = self.open(f"http://{place}")
            self.assertEqual(self.ask_quietly(made, f"GET http://{place}/ HTTP/1.1\r\n\r\n"), b"")
            self.assertIn(b" 502 ", self.ask_quietly(made, f"CONNECT {place} HTTP/1.1\r\n\r\n"))
        refused, failed = made.take()
        self.assertEqual((refused, set(failed)), ({}, {f"http://{place}", place}))

    def ask_quietly(self, made, request):
        with socket.create_connection(("127.0.0.1", made.port), 10) as browser:
            browser.sendall(request.encode())
            return browser.recv(65536)

    def test_stopping_ends_what_is_open_and_answers_no_more(self):
        place = Place(self, answer=b"pong")
        made = self.open(f"http://{place.address}")
        with socket.create_connection(("127.0.0.1", made.port), 10) as browser:
            browser.sendall(f"CONNECT {place.address} HTTP/1.1\r\n\r\n".encode())
            browser.recv(65536)
            made.stop()
            self.assertEqual(browser.recv(10), b"")
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", made.port), 2)

    def test_the_pcs_own_proxy_is_used_as_the_browser_would_have(self):
        proxy = Place(self, answer=b"HTTP/1.1 200 OK\r\n\r\n")
        host, port = proxy.address.split(":")
        made = self.open("https://game.example", "http://game.example")
        with mock.patch.object(gate, "system_proxy", lambda scheme, there: (host, int(port))):
            got = self.ask(made, b"CONNECT game.example:443 HTTP/1.1\r\n\r\n")
            self.assertEqual(got, b"HTTP/1.1 200 Connection established\r\n\r\n<still open>")
            self.ask(made, b"GET http://game.example/x HTTP/1.1\r\n\r\n")
        self.assertTrue(proxy.heard[0].startswith(b"CONNECT game.example:443 HTTP/1.1\r\n"))
        self.assertTrue(proxy.heard[1].startswith(b"GET http://game.example/x HTTP/1.1\r\n"))


class SystemProxyTests(unittest.TestCase):
    def test_which_proxy(self):
        with mock.patch.object(gate.urllib.request, "getproxies", lambda: {
                "http": "http://proxy.example:8080", "https": "socks5://proxy.example:1", "bad": "http://p:x"}), \
                mock.patch.object(gate.urllib.request, "proxy_bypass", lambda host: host == "near.example"):
            self.assertEqual(gate.system_proxy("http", "game.example"), ("proxy.example", 8080))
            for scheme, host in (("https", "game.example"), ("bad", "game.example"), ("ftp", "game.example"),
                                 ("http", "near.example"), ("http", "127.0.0.1"), ("http", "::1"),
                                 ("http", "localhost"), ("http", "game.localhost")):
                self.assertIsNone(gate.system_proxy(scheme, host), (scheme, host))


if __name__ == "__main__":
    unittest.main()
