"""The browser's only way out: a proxy on this PC that connects to a game's origins and nothing else.

Playwright's request filter does not see everything that leaves the browser. A redirect from an
allowed address, a WebSocket in a worker, a SharedWorker and WebTransport all went round it. Chromium
is told to send all its traffic here instead, so what is not in the game's origins is never connected
to, whichever part of the page asked. If the gate stops, nothing loads.
"""

import ipaddress
import socket
import socketserver
import threading
import urllib.request
from urllib.parse import urlsplit

from . import JoshuaError
from . import config

HEAD_BYTES = 256 * 1024    # of a request or an answering proxy's header
HEAD_SECONDS = 30
CONNECT_SECONDS = 30
CHUNK = 64 * 1024
DEFAULT_PORTS = {"http": 80, "https": 443}
DROPPED = (b"connection", b"proxy-connection", b"proxy-authorization", b"keep-alive")


def endpoint(origin):
    """(host, port) that an origin, as config.origin_of writes it, is reached at."""
    parts = urlsplit(origin)
    return parts.hostname, parts.port or DEFAULT_PORTS[parts.scheme]


def _loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost" or host.endswith(".localhost")


def system_proxy(scheme, host):
    """(host, port) of the proxy this PC uses for such an address, or None. The browser would have used it."""
    if _loopback(host) or urllib.request.proxy_bypass(host):
        return None
    parts = urlsplit(urllib.request.getproxies().get(scheme) or "")
    try:
        return (parts.hostname, parts.port or 80) if parts.scheme == "http" and parts.hostname else None
    except ValueError:  # a port that is not a number
        return None


def _read_head(connection):
    """Everything up to and including the blank line, and what came after it."""
    data = b""
    while b"\r\n\r\n" not in data:
        if len(data) > HEAD_BYTES:
            return b"", b""
        more = connection.recv(CHUNK)
        if not more:
            return b"", b""
        data += more
    head, _, rest = data.partition(b"\r\n\r\n")
    return head + b"\r\n\r\n", rest


def _pump(source, sink):
    """Copy until source ends. A sink that has gone is no reason to stop reading: an answer may be coming."""
    try:
        while data := source.recv(CHUNK):
            try:
                sink.sendall(data)
            except OSError:
                pass
    except OSError:
        pass


def _shut(connection, how=socket.SHUT_RDWR):
    try:
        connection.shutdown(how)
    except OSError:  # it already is
        pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 128


class Gate:
    def __init__(self, origins):
        self._origins = frozenset(origins)
        self._endpoints = frozenset(endpoint(origin) for origin in origins)
        self._lock = threading.Lock()
        self._refused = {}      # address -> how many connections to it were refused
        self._failed = {}       # allowed address -> why it could not be reached
        self._open = set()      # sockets, to close when the gate does
        gate = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                gate._serve(self.request)

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, name="joshua-gate",
                         daemon=True).start()

    @property
    def chromium_args(self):
        """Everything through the gate, this PC's own addresses included. The resolver rule is a second
        lock: a connection that tried to go straight out would find no address to go to."""
        return [f"--proxy-server=http://127.0.0.1:{self.port}", "--proxy-bypass-list=<-loopback>",
                "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"]

    def take(self):
        """(refused, failed) since the last call."""
        with self._lock:
            taken = self._refused, self._failed
            self._refused, self._failed = {}, {}
        return taken

    def stop(self):
        self._server.shutdown()
        self._server.server_close()
        with self._lock:
            left = list(self._open)
        for connection in left:
            _shut(connection)

    # -- one connection from the browser, on its own thread -------------------------

    def _serve(self, browser):
        with self._lock:
            self._open.add(browser)
        out = None
        try:
            browser.settimeout(HEAD_SECONDS)
            head, rest = _read_head(browser)
            browser.settimeout(None)
            if head:
                out = self._connect(browser, head)
            if out:
                self._carry(browser, out, rest)
        except OSError:  # the browser hung up
            pass
        finally:
            with self._lock:
                self._open -= {browser, out}
            if out:
                out.close()

    def _connect(self, browser, head):
        """A connection to where the request asks to go, with the request sent on, or None if refused."""
        line, _, headers = head.partition(b"\r\n")
        try:
            method, target, version = line.decode("ascii").split(" ")
            tunnel = method == "CONNECT"
            if tunnel:  # TLS, or a WebSocket: which of the two cannot be seen from here
                place = urlsplit("//" + target)
                there, name = (place.hostname, place.port), target
                allowed = there in self._endpoints
            else:
                name = config.origin_of(target, "address")
                there, allowed = endpoint(name), name in self._origins
        except (ValueError, JoshuaError):
            browser.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return None
        if not allowed:
            with self._lock:
                self._refused[name] = self._refused.get(name, 0) + 1
            browser.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return None
        proxy = system_proxy("https" if tunnel else "http", there[0])
        out = None
        try:
            out = socket.create_connection(proxy or there, CONNECT_SECONDS)
            if tunnel and proxy:
                out.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("ascii"))
                answer = _read_head(out)[0].split(b"\r\n")[0].decode("latin-1")
                if answer.split(" ")[1:2] != ["200"]:
                    raise OSError(f"this PC's proxy answered {answer or 'nothing'!r}")
            out.settimeout(None)
            if not tunnel:
                if not proxy:
                    target = "/" + target.split("://", 1)[1].partition("/")[2]
                # One request to a connection, so that the next one is checked too.
                kept = [each for each in headers.split(b"\r\n")
                        if each and each.split(b":")[0].strip().lower() not in DROPPED]
                out.sendall(b"\r\n".join([f"{method} {target} {version}".encode("ascii"), *kept,
                                          b"Connection: close", b"", b""]))
        except OSError as error:
            if out:
                out.close()
            with self._lock:
                self._failed[name] = str(error)
            if tunnel:
                browser.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return None  # an unanswered request, which the page sees as a network error
        if tunnel:
            browser.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        return out

    def _carry(self, browser, out, rest):
        """Pass bytes both ways until either side is done."""
        with self._lock:
            self._open.add(out)

        def back():
            _pump(out, browser)
            _shut(browser, socket.SHUT_WR)

        if rest:
            out.sendall(rest)
        answering = threading.Thread(target=back, name="joshua-gate-answer", daemon=True)
        answering.start()
        _pump(browser, out)
        _shut(out)  # the browser has hung up
        answering.join()
