"""One request at a time on an open connection: the hub's HTTP/1.1 servers (the page, "Files") answer the next request
only when the body of this one was read to its end.

A handler may answer before it reads the body (a refusal, a method that takes no body, a body over its limit), and
every new early answer would have to remember to close the connection. Here the server itself compares what was
declared with what was read, after any handler: not equal, or the length is not certain — the answer says
"Connection: close" and the connection ends. A request read whole keeps its connection, as before."""
import re
import time

HEADER = re.compile(rb"([!#$%&'*+\-.^_`|~0-9A-Za-z]+):([^\r\n\0]*)\r\n")
SIZE = re.compile(rb"[0-9]{1,18}")
CHUNK = 64 << 10
# the rest of an answered request is read off, up to this much and this long: a socket closed with bytes unread sends a
# reset, and the client may lose the answer it already has
READ_OFF = 32 << 20
READ_OFF_FOR = 2.0


class Counted:
    """The handler's rfile that counts the bytes taken from it, and keeps the lines while `head` is a list."""

    def __init__(self, raw):
        self.raw, self.taken, self.head = raw, 0, None

    def _took(self, data):
        self.taken += len(data)
        return data

    def read(self, size=0):
        # "to the end" (no size, a negative Content-Length) would wait for the client to leave: a body has a length
        return self._took(self.raw.read(max(0, size or 0)))

    def read1(self, *size):
        return self._took(self.raw.read1(*size))

    def readinto(self, buffer):
        n = self.raw.readinto(buffer)
        self.taken += n or 0
        return n

    def readline(self, *size):
        line = self._took(self.raw.readline(*size))
        if self.head is not None:
            self.head.append(line)
        return line

    def __getattr__(self, name):
        return getattr(self.raw, name)


def declared(head):
    """The body length by the header lines as they came: 0 without one, None when it is not certain (chunked, sent
    twice, not a number, a line that is no header or ends otherwise than CRLF: another reader may take it differently)."""
    size = None
    if head and head[-1] not in (b"\r\n", b""):   # the empty line after the headers (or the client left)
        return None
    for line in head[:-1]:
        m = HEADER.fullmatch(line)
        if not m or m[1].lower() == b"transfer-encoding":
            return None
        if m[1].lower() == b"content-length":
            value = m[2].strip(b" \t")
            if size is not None or not SIZE.fullmatch(value):
                return None
            size = int(value)
    return size or 0


class WholeBody:
    """Mix it in before BaseHTTPRequestHandler."""
    _request = None         # (rfile.taken where the body starts, its declared length or None) of the request being answered
    _said_connection = False

    def setup(self):
        super().setup()
        self.rfile = Counted(self.rfile)

    def parse_request(self):
        self.rfile.head = []
        try:
            ok = super().parse_request()
        finally:
            head, self.rfile.head = self.rfile.head, None
        if ok:
            self._request = (self.rfile.taken, declared(head))
        return ok

    def body_left(self):
        """How many bytes of this request's body were not read; None — not certain."""
        if self._request is None:
            return 0
        start, size = self._request
        return None if size is None else size - (self.rfile.taken - start)

    def send_header(self, keyword, value):
        if keyword.lower() == "connection":
            self._said_connection = True
        super().send_header(keyword, value)

    def end_headers(self):
        if self._request is not None:   # else: "100 Continue", or a request that was not parsed (send_error closes)
            if self.body_left() != 0:
                self.close_connection = True
            if self.close_connection and not self._said_connection:   # said aloud, for a proxy in front too
                self.send_header("Connection", "close")
        super().end_headers()

    def handle_one_request(self):
        self._request, self._said_connection = None, False
        super().handle_one_request()
        left = self.body_left()
        if left != 0:
            self.close_connection = True
            self.read_off(left)

    def read_off(self, left):
        until = time.monotonic() + READ_OFF_FOR
        try:
            while left and 0 < left <= READ_OFF and time.monotonic() < until:
                self.connection.settimeout(max(0.01, until - time.monotonic()))
                chunk = self.rfile.read1(min(CHUNK, left))
                if not chunk:
                    break
                left -= len(chunk)
        except (OSError, ValueError):   # the client left or went silent
            pass
