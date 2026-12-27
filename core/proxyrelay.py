"""The hub's local relay for a proxy that has a login: the password stays out of what the hub starts.

Sessions, schedule jobs, `hub run` and the hub's parts take their proxy from the environment, and urllib cannot speak TLS
to a proxy: with HTTPS_PROXY=https://user:password@host it connects over plain TCP and sends CONNECT with
Proxy-Authorization, so everyone on the way reads the password (curl, Node and Claude Code wrap it in TLS). `mask` puts
http://<label>:<key>@127.0.0.1:<port> in place of such a value: the relay (bin/hub-proxyrelay, a part of hub-up) alone
holds the real proxy and goes to it over TLS with the certificate checked. Every other value stays as it is.

The state file <state>/proxyrelay.json (0600) holds the port and the local key, both kept between restarts (a `hub run`
outlives a restart of the hub), and the labels: which variable of which Claude settings.json (or of the service's own
environment) a label stands for. It holds no address and no password; a client cannot name a folder of its own. The relay
reads settings.json again when the file changes, so a new password needs no restart of sessions.

Fail closed: the value is replaced even while the relay is not up, and the real one is never put back. The core's own
network code that must have the real address asks for it by name (catalog.settings_env, keep_own). The stdlib only."""
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import selectors
import socket
import socketserver
import ssl
import sys
import tempfile
import threading
import time
import urllib.parse

import platforms
from core import net, netprobe, nolookup

STATE = "proxyrelay.json"
RUNNING = "proxyrelay.lock"        # held by the relay process for its life: one relay per state folder
WRITING = "proxyrelay.write.lock"  # held while the state file is rewritten
REALM = "hub-relay"
NOWHERE = "http://proxyrelay-unavailable:0@127.0.0.1:9"   # no state file can be written: still local, never the real one
MAX_CONNECTIONS = 256
FILES_EACH = 3          # open files of one connection: the client, the proxy, the selector of its tunnel
REFUSALS = 32           # callers over the places who are answered 503 at once; more are closed without an answer
FILES_SPARE = 64        # the listener, the lock, the files read (settings, state, certificates), the standard streams
HANDSHAKE = 30          # seconds for a client's request head, for the connection to the proxy and its CONNECT answer
HEAD_MAX = 64 * 1024
CHUNK = 64 * 1024
TAKEN_WAIT = 5          # seconds the recorded port is tried before it counts as taken by a stranger (a restart's overlap)
LOG_EVERY = 30          # seconds between two lines about the same failure
# headers of one hop: they are not passed from one side to the other
HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authenticate", "proxy-authorization", "te", "trailer",
       "transfer-encoding", "upgrade"}


def proxy_name(name):
    """The name of a variable that holds a proxy address: HTTP_PROXY, https_proxy, ALL_PROXY, npm_config_https_proxy…
    NO_PROXY is a list of hosts, not a proxy."""
    low = name.lower()
    return low.endswith("_proxy") and low != "no_proxy"


def secret(value):
    """An https:// proxy address with a login: the one urllib would send in clear text. An "@" anywhere after the scheme
    counts, so a password with "#", "/" or "?" that urlsplit cannot read is hidden too."""
    if not isinstance(value, str):
        return False
    value = value.strip()
    return value[:8].lower() == "https://" and "@" in value[8:]


def state_file(state):
    return os.path.join(state, STATE)


def _read(state):
    """The state file, or None if there is none or it is not one."""
    try:
        with open(state_file(state), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not (isinstance(data, dict) and isinstance(data.get("key"), str) and len(data["key"]) >= 16
            and isinstance(data.get("port"), int) and 0 < data["port"] < 65536
            and isinstance(data.get("labels"), dict)):
        return None
    return data


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _update(state, change):
    """Read the state file, apply change(data) and write it back, under a lock; a missing or broken one starts anew."""
    os.makedirs(state, exist_ok=True)
    with platforms.current.exclusive(os.path.join(state, WRITING), 10):
        data = _read(state) or {"port": _free_port(), "key": secrets.token_hex(24), "labels": {}}
        change(data)
        fd, tmp = tempfile.mkstemp(prefix=STATE + ".", dir=state)   # 0600 from the start
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            platforms.current.replace(tmp, state_file(state))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return data


def address(state, var, folder):
    """The relay's address that stands for variable var of the settings.json in folder (None: of the service's own
    environment)."""
    label = "p" + hashlib.sha256(json.dumps([folder, var]).encode()).hexdigest()[:16]
    entry = {"var": var, "folder": folder}
    try:
        data = _read(state)
        if not data or data["labels"].get(label) != entry:
            data = _update(state, lambda d: d["labels"].update({label: entry}))
    except (OSError, TimeoutError) as e:
        print(f"proxyrelay: the state file cannot be written ({type(e).__name__}): the proxy stays closed",
              file=sys.stderr, flush=True)
        return NOWHERE
    return f"http://{label}:{data['key']}@127.0.0.1:{data['port']}"


def _state_dir():
    from core.daemon import default_state_dir
    return default_state_dir()


def mask(env, folder=None, state=None):
    """A copy of env where every proxy variable with an https:// address and a login leads to the relay. folder: the
    Claude settings folder the values were read from; None: env is a process environment — a value the hub's Claude folder
    holds follows that file (a new password), any other is the service's own."""
    out = dict(env)
    hits = [k for k, v in out.items() if proxy_name(k) and secret(v)]
    if not hits:
        return out
    state = state or _state_dir()
    home, held = None, {}
    if folder is None:
        from core import catalog
        if hasattr(catalog, "claude_folder"):   # a process of the previous release keeps its core.catalog, without it
            home = catalog.claude_folder(state)
            held = catalog.settings_env(home)
    for k in hits:
        if folder is not None:
            out[k] = address(state, k, folder)
            continue
        same = next((s for s, v in held.items() if s.lower() == k.lower() and v == out[k]), None)
        out[k] = address(state, same, home) if same else address(state, k, None)
    return out


def keep_own(env=None):
    """For a process whose own calls go through core/net (the Telegram bot): its real proxy stays in core/net's memory,
    and env, which its children inherit, gets the relay."""
    env = os.environ if env is None else env
    real = {k: v for k, v in env.items() if proxy_name(k) and secret(v)}
    for k, v in sorted(real.items(), key=lambda kv: kv[0].islower()):   # lowercase last: it wins, as in urllib
        net.OWN[k.lower()[:-len("_proxy")]] = v
    env.update(mask(real))


def needed(state, env):
    """Whether the relay has work: an address was given out before (a `hub run` that outlived a restart holds it), or the
    environment or the hub's Claude settings have a proxy with a login now."""
    data = _read(state)
    if data and data["labels"]:
        return True
    from core import catalog
    return any(proxy_name(k) and secret(v)
               for values in (env, catalog.settings_env(catalog.claude_folder(state))) for k, v in values.items())


def listening(state):
    """Whether the relay answers on the recorded port (asked without the key: a stranger must not get it)."""
    data = _read(state)
    if not data:
        return False
    try:
        with socket.create_connection(("127.0.0.1", data["port"]), timeout=2) as s:
            s.sendall(b"OPTIONS * HTTP/1.1\r\n\r\n")
            answer = b""
            while b"\r\n\r\n" not in answer and len(answer) < HEAD_MAX:
                chunk = s.recv(4096)
                if not chunk:
                    break
                answer += chunk
    except OSError:
        return False
    return answer.startswith(b"HTTP/1.1 407") and f'realm="{REALM}"'.encode() in answer


class _Said:
    """One line per kind of failure per LOG_EVERY seconds: a network down would fill the log."""

    def __init__(self):
        self.at = {}

    def __call__(self, text):
        now = time.monotonic()
        if now - self.at.get(text, -LOG_EVERY) >= LOG_EVERY:
            self.at[text] = now
            print(f"proxyrelay: {text}", flush=True)


say = _Said()


def why(e):
    """A failure in words with no address and no login: the kind, and the status of the proxy's refusal."""
    status = re.search(r"HTTP/\d(?:\.\d)? (\d{3})", str(e))
    return type(e).__name__ + (f", the proxy answered {status.group(1)}" if status else "")


def places(wanted=MAX_CONNECTIONS):
    """How many connections at once the process's file limit holds, `wanted` at most: the soft limit is raised to what
    they need (a service starts with 256 under launchd), as far as the hard one and the system let, and the places are
    counted from what it ended up with. Over them a caller reads 503; without this the listener runs out of files, spins,
    and every session loses its network. Windows has no such limit."""
    try:
        import resource
    except ImportError:
        return wanted
    need = wanted * FILES_EACH + REFUSALS + FILES_SPARE   # under macOS's OPEN_MAX (10240), which it would refuse to pass
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < need:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE,
                               (need if hard == resource.RLIM_INFINITY else min(need, hard), hard))
        except (ValueError, OSError):
            pass
        soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    if soft == resource.RLIM_INFINITY:
        return wanted
    return max(1, min(wanted, (soft - REFUSALS - FILES_SPARE) // FILES_EACH))


class Server(nolookup.NoLookup, socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, state, port):
        self.state = state
        self.slots = threading.BoundedSemaphore(places())
        self.refusals = threading.BoundedSemaphore(REFUSALS)
        self.files = {}   # path -> (stamp, what was read)
        self.trusts = {}  # (extra CA file, its stamp) -> SSLContext
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self):
        platforms.current.bind_alone(self.socket)
        super().server_bind()

    def get_request(self):
        try:
            return super().get_request()
        except OSError as e:   # out of files (the whole system's too): the listener stays readable — do not spin on it
            say(f"a connection is not taken: {type(e).__name__}")
            time.sleep(0.1)
            raise

    def handle_error(self, request, client_address):
        say(f"a connection failed: {sys.exc_info()[0].__name__}")   # no traceback: its values may hold an address

    def read(self, path, parse):
        """parse(path) again only when the file changed; a file caught half written keeps what was read before."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)   # portable: only compared with itself
        had = self.files.get(path)
        if had and had[0] == stamp:
            return had[1]
        got = parse(path)
        if got is None:
            return had[1] if had else None
        self.files[path] = (stamp, got)
        return got

    def known(self):
        return self.read(state_file(self.state), lambda _: _read(self.state))

    def settings(self, folder):
        def parse(path):
            try:
                with open(path, encoding="utf-8-sig") as f:
                    env = json.load(f).get("env")
            except (OSError, ValueError, AttributeError):
                return None
            return env if isinstance(env, dict) else {}
        return self.read(os.path.join(folder, "settings.json"), parse) or {}

    def trust(self, ca):
        """The system's certificates plus NODE_EXTRA_CA_CERTS, as the sessions' claude trusts its proxy."""
        try:
            stamp = os.stat(ca).st_mtime_ns if ca else 0   # portable: only compared with itself
        except OSError:
            stamp = 0
        if (ca, stamp) not in self.trusts:
            self.trusts[(ca, stamp)] = netprobe.trust({"NODE_EXTRA_CA_CERTS": ca})
        return self.trusts[(ca, stamp)]

    def upstream(self, source):
        """(the real proxy as urlsplit, its TLS context) for a label's source, or None."""
        folder, var = source.get("folder"), source.get("var")
        env = os.environ if folder is None else self.settings(folder)
        url = str(env.get(var) or "").strip()
        if not url:
            return None
        try:
            proxy = urllib.parse.urlsplit(url if "://" in url else "http://" + url)
            port = proxy.port or (443 if proxy.scheme == "https" else 80)
        except ValueError:
            return None
        if proxy.scheme not in ("http", "https") or not proxy.hostname:
            return None
        if (net.is_local(proxy.hostname) or proxy.hostname == "0.0.0.0") and port == self.server_address[1]:
            return None   # the relay itself: a loop
        return proxy, self.trust(env.get("NODE_EXTRA_CA_CERTS") or os.environ.get("NODE_EXTRA_CA_CERTS"))


class _Reader:
    """The request body: what came with the head, then the socket."""

    def __init__(self, sock, rest):
        self.sock, self.rest = sock, rest

    def read(self, n):
        if self.rest:
            got, self.rest = self.rest[:n], self.rest[n:]
            return got
        return self.sock.recv(n)

    def exactly(self, n):
        """n bytes in pieces; a client that breaks off ends it with an error."""
        while n:
            got = self.read(min(n, CHUNK))
            if not got:
                raise OSError("the client broke off the body")
            n -= len(got)
            yield got

    def line(self):
        out = b""
        while not out.endswith(b"\n"):
            out += b"".join(self.exactly(1))
            if len(out) > 8192:
                raise ValueError("a line of the body is too long")
        return out


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        if not self.server.slots.acquire(blocking=False):
            if self.server.refusals.acquire(blocking=False):
                try:
                    self.answer("503 Service Unavailable", "too many connections")
                finally:
                    self.server.refusals.release()
            return
        try:
            self.serve()
        except (OSError, ValueError, http_client().HTTPException):
            pass   # a side broke off
        finally:
            self.server.slots.release()

    def answer(self, status, text, extra=""):
        """A response of the relay's own, then the connection closes (what is left of the request is read past, or the
        close would reset the response away)."""
        body = f"hub proxy relay: {text}\n".encode()
        head = (f"HTTP/1.1 {status}\r\n{extra}Content-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n").encode()
        try:
            self.request.sendall(head + body)
            self.request.shutdown(socket.SHUT_WR)
            self.request.settimeout(1)
            end = time.monotonic() + 2
            while time.monotonic() < end and self.request.recv(CHUNK):
                pass
        except OSError:
            pass

    def head(self):
        """(the request line's words, [(name, value)], the bytes after the head)."""
        data = b""
        deadline = time.monotonic() + HANDSHAKE
        while b"\r\n\r\n" not in data:
            left = deadline - time.monotonic()
            if left <= 0 or len(data) > HEAD_MAX:
                raise ValueError("no request head")
            self.request.settimeout(left)
            chunk = self.request.recv(CHUNK)
            if not chunk:
                raise ValueError("no request head")
            data += chunk
        head, rest = data.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        headers = []
        for line in lines[1:]:
            name, colon, value = line.partition(":")
            if not colon or not name or name != name.strip() or "\n" in line or "\r" in line:
                raise ValueError("a broken header")
            headers.append((name, value.strip()))
        words = lines[0].split(" ")
        if len(words) != 3 or not words[2].startswith("HTTP/1."):
            raise ValueError("a broken request line")
        return words, headers, rest

    def source(self, headers):
        """What the caller's label stands for, or None: no key, a wrong one, an unknown label."""
        for name, value in headers:
            if name.lower() != "proxy-authorization":
                continue
            scheme, _, token = value.partition(" ")
            try:
                label, _, key = base64.b64decode(token.strip(), validate=True).decode().partition(":")
            except (binascii.Error, ValueError):
                return None
            known = self.server.known()
            if scheme.lower() != "basic" or not known \
                    or not hmac.compare_digest(key.encode(), known["key"].encode()):
                return None
            got = known["labels"].get(label)
            return got if isinstance(got, dict) else None
        return None

    def serve(self):
        (method, target, version), headers, rest = self.head()
        source = self.source(headers)
        if source is None:
            self.answer("407 Proxy Authentication Required", "the local key is needed",
                        f'Proxy-Authenticate: Basic realm="{REALM}"\r\n')
            return
        found = self.server.upstream(source)
        if not found:
            say("no proxy for a label: the settings no longer name one")
            self.answer("502 Bad Gateway", "no proxy is set")
            return
        self.request.settimeout(None)
        if method == "CONNECT":
            self.tunnel(target, rest, *found)
        elif target.lower().startswith(("http://", "https://", "ftp://")):
            self.forward(method, target, version, headers, rest, *found)
        else:
            self.answer("400 Bad Request", "not a proxy request")

    def tunnel(self, target, rest, proxy, ctx):
        match = re.fullmatch(r"(?:\[([0-9A-Za-z:.%]+)\]|([A-Za-z0-9._\-]+)):(\d{1,5})", target)
        if not match or not 0 < int(match.group(3)) < 65536:
            self.answer("400 Bad Request", "not a host and a port")
            return
        try:
            up = net.connect(proxy, match.group(1) or match.group(2), int(match.group(3)), HANDSHAKE, ctx, dial_tls)
        except (OSError, ValueError) as e:
            say(f"no tunnel through the proxy: {why(e)}")
            self.answer("502 Bad Gateway", "the proxy did not open the tunnel")
            return
        try:
            self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            pump(Side(self.request), TlsSide(up) if isinstance(up, net.InnerTLS) else Side(up), rest)
        finally:
            up.close()

    def forward(self, method, target, version, headers, rest, proxy, ctx):
        """A plain request with a whole address: through the proxy with its own login, one request per connection."""
        client = http_client()
        lengths = {v for n, v in headers if n.lower() == "content-length"}
        chunked = any(n.lower() == "transfer-encoding" and "chunked" in v.lower() for n, v in headers)
        if len(lengths) > 1 or not all(v.isdigit() for v in lengths):
            self.answer("400 Bad Request", "a broken Content-Length")
            return
        length = 0 if chunked or not lengths else int(lengths.pop())
        named = {w.strip().lower() for n, v in headers if n.lower() == "connection" for w in v.split(",")}
        conn = client.HTTPConnection(proxy.hostname, proxy.port or 80)
        try:
            try:
                conn.sock = net.dial(proxy, HANDSHAKE, ctx)
            except (OSError, ValueError) as e:
                say(f"no connection to the proxy: {why(e)}")
                self.answer("502 Bad Gateway", "the proxy is not reached")
                return
            conn.sock.settimeout(None)
            conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            for name, value in headers:
                low = name.lower()
                if low not in HOP and low not in named and low != "expect" and not (chunked and low == "content-length"):
                    conn.putheader(name, value)
            auth = net.proxy_auth(proxy)
            if auth:
                conn.putheader("Proxy-Authorization", auth)
            if chunked:
                conn.putheader("Transfer-Encoding", "chunked")
            conn.putheader("Connection", "close")
            conn.endheaders()
            if (chunked or length) and any(n.lower() == "expect" and v.lower() == "100-continue" for n, v in headers):
                self.request.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
            try:
                self.body(conn, _Reader(self.request, rest), length, chunked)
            except (BrokenPipeError, ConnectionResetError):
                pass   # the proxy may have answered before it took the whole body
            try:
                resp = conn.getresponse()
            except (OSError, client.HTTPException) as e:
                say(f"no answer from the proxy: {why(e)}")
                self.answer("502 Bad Gateway", "the proxy did not answer")
                return
            if resp.status == 407:
                say("no request through the proxy: the proxy answered 407")
                self.answer("502 Bad Gateway", "the proxy refused the login")
                return
            with resp:   # it holds the socket: closed too when the client leaves half way through
                self.reply(method, version, resp)
        finally:
            conn.close()

    def body(self, conn, reader, length, chunked):
        for piece in reader.exactly(length):
            conn.send(piece)
        while chunked:
            size = int(reader.line().split(b";")[0].strip(), 16)
            if not size:
                while reader.line().strip():   # trailers are not passed on
                    pass
                conn.send(b"0\r\n\r\n")
                return
            conn.send(b"%x\r\n" % size)
            for piece in reader.exactly(size):
                conn.send(piece)
            conn.send(b"\r\n")
            reader.line()

    def reply(self, method, version, resp):
        """The proxy's response back to the client, streamed; one of unknown length goes in chunks, so that a body cut
        short is not taken for a whole one."""
        empty = method == "HEAD" or resp.status in (204, 304)
        chunked = not empty and version == "HTTP/1.1" and (resp.chunked or resp.length is None)
        named = {w.strip().lower() for w in (resp.getheader("Connection") or "").split(",")}
        out = [f"HTTP/1.1 {resp.status} {resp.reason}"]
        out += [f"{n}: {v}" for n, v in resp.getheaders()
                if n.lower() not in HOP and n.lower() not in named and not (chunked and n.lower() == "content-length")]
        if chunked:
            out.append("Transfer-Encoding: chunked")
        out.append("Connection: close")
        self.request.sendall(("\r\n".join(out) + "\r\n\r\n").encode("latin-1", "replace"))
        if empty:
            return
        while True:
            data = resp.read1(CHUNK)
            if not data:
                break
            self.request.sendall(b"%x\r\n%s\r\n" % (len(data), data) if chunked else data)
        if chunked and not resp.length:
            self.request.sendall(b"0\r\n\r\n")


def http_client():
    import http.client
    return http.client


class Side:
    """One end of a tunnel for pump: bytes in and out of a non-blocking socket, and a half-close."""

    def __init__(self, sock):
        self.sock, self.out = sock, b""   # out: what the socket has not taken yet
        self.more = False                 # there may be more to read without the socket becoming readable again

    def read(self):
        """Bytes; b"" — the other end has no more; None — nothing yet."""
        try:
            return self.sock.recv(CHUNK)
        except BlockingIOError:
            return None

    def queue(self, data):
        self.out = memoryview(bytes(self.out) + data) if self.out else memoryview(data)

    def write(self, data):
        self.queue(data)

    def flush(self):
        if self.out:
            try:
                self.out = self.out[self.sock.send(self.out):]
            except BlockingIOError:
                pass

    def close_write(self):
        """What the protocol says before TCP's half-close: nothing for a plain socket."""


class TlsSide(Side):
    """The end that is TLS to the proxy (net.InnerTLS, its socket bytes moved by hand): a half-close says close_notify
    first and still reads to the end — a TCP FIN alone breaks the sending of an OpenSSL peer ("unexpected EOF")."""

    def __init__(self, tls):
        super().__init__(tls._tunnel)
        self.tls, self.obj, self.inbox, self.outbox = tls, tls._obj, tls._in, tls._out
        self.more = True   # TLS may hold bytes that came with the CONNECT answer

    def _take(self):
        data = self.outbox.read()
        if data:
            self.queue(data)

    def read(self):
        self.more = False
        try:
            while True:
                try:
                    data = self.obj.read(CHUNK)
                    self.more = bool(data)
                    return data
                except ssl.SSLWantReadError:
                    raw = self.sock.recv(CHUNK)
                    if raw:
                        self.inbox.write(raw)
                    else:
                        self.inbox.write_eof()
                except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
                    return b""
        except BlockingIOError:
            return None
        finally:
            self._take()   # TLS may answer on its own (a key update)

    def write(self, data):
        self.obj.write(data)
        self._take()

    def close_write(self):
        try:
            self.obj.unwrap()
        except ssl.SSLError:   # close_notify is written; the peer's own is still to come
            pass
        self._take()


def pump(client, upstream, first=b""):
    """Both directions of a tunnel (two Sides) until both have ended, in one thread. An end of one side's sending is
    passed on as a half-close and the other direction goes on. No timeout for silence: a model's stream may be quiet for
    long; keepalive finds a peer that is gone."""
    other = {client: upstream, upstream: client}
    ended = {client: False, upstream: False}     # this side has no more to read
    closing = {client: False, upstream: False}   # close_write is said
    closed = {client: False, upstream: False}    # our sending into this side has ended
    if first:
        upstream.write(first)
    for side in other:
        side.sock.setblocking(False)
        side.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    with selectors.DefaultSelector() as sel:
        watched = {}
        while True:
            for side in other:
                if ended[other[side]] and not side.out and not closing[side]:
                    side.close_write()
                    closing[side] = True
                if closing[side] and not side.out and not closed[side]:
                    try:
                        side.sock.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    closed[side] = True
            if all(closed.values()):
                return
            for side in other:
                want = (selectors.EVENT_READ if not ended[side] and not other[side].out else 0) | \
                       (selectors.EVENT_WRITE if side.out else 0)
                if want != watched.get(side, 0):
                    if not want:
                        sel.unregister(side.sock)
                    elif watched.get(side):
                        sel.modify(side.sock, want, side)
                    else:
                        sel.register(side.sock, want, side)
                    watched[side] = want
            held = [s for s in other if s.more and watched.get(s, 0) & selectors.EVENT_READ]
            events = {key.data: got for key, got in sel.select(0 if held else None)}
            for side in held:
                events[side] = events.get(side, 0) | selectors.EVENT_READ
            for side, got in events.items():
                if got & selectors.EVENT_WRITE:
                    side.flush()
                if got & selectors.EVENT_READ and not ended[side] and not other[side].out:
                    data = side.read()
                    if data is None:
                        continue
                    if data:
                        other[side].write(data)
                        other[side].flush()
                    else:
                        ended[side] = True


def dial_tls(proxy, timeout, ctx):
    """net.dial for a tunnel that pump carries: TLS to the proxy with its bytes moved by hand (TlsSide)."""
    if proxy.scheme != "https":
        return net.dial(proxy, timeout, ctx)
    raw = socket.create_connection((proxy.hostname, proxy.port or 443), timeout)
    try:
        return net.InnerTLS(raw, proxy.hostname, ctx)
    except BaseException:
        raw.close()
        raise


def open_server(state):
    """The server on the recorded port. A port a stranger holds: another one, and a new key — programs that started
    before may have sent the old one to that stranger."""
    port = _update(state, lambda d: None)["port"]
    end = time.monotonic() + TAKEN_WAIT
    while True:
        try:
            return Server(state, port)
        except OSError:
            if time.monotonic() >= end:
                break
            time.sleep(0.3)
    server = Server(state, 0)
    _update(state, lambda d: d.update(port=server.server_address[1], key=secrets.token_hex(24)))
    print("proxyrelay: the port was taken — another one; programs started before must start again", flush=True)
    return server


def main():
    from core import lock
    state = _state_dir()
    os.makedirs(state, exist_ok=True)
    end = time.monotonic() + 10   # the previous one may still be leaving
    while not lock.hold(os.path.join(state, RUNNING)):
        if time.monotonic() >= end:
            print("proxyrelay: another relay of this hub is running — leaving", flush=True)
            return 0
        time.sleep(0.3)
    with open_server(state) as server:
        print(f"proxyrelay: listening on 127.0.0.1:{server.server_address[1]}", flush=True)
        server.serve_forever()
    return 0
