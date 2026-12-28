"""A proxy with a login (HTTPS_PROXY=https://user:password@host) never reaches the environment of what the hub starts:
urllib cannot speak TLS to a proxy, so it sent CONNECT and Proxy-Authorization in clear text. Sessions, schedule jobs and
`hub run` get a local relay of the core (core/proxyrelay.py) instead, which alone holds the proxy and goes to it over TLS.

A fake proxy on 127.0.0.1 records the first raw bytes of every connection (TLS or a clear CONNECT) and, inside TLS,
serves CONNECT and plain requests. The password and the certificates are made up for the run."""
import tests  # noqa: F401 — hide the machine's settings
import base64
import json
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import platforms

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY = os.path.join(REPO, "bin", "hub-proxyrelay")
OPENSSL = shutil.which("openssl")
PASSWORD = "pw-SECRET-7Qx"
TARGET = "target.test"      # https, reached through CONNECT
PLAIN = "plain.test"        # http, sent to the proxy in absolute form
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")

CHILD = """import json, os, ssl, sys, urllib.request
ctx = ssl.create_default_context(cafile=sys.argv[2])
out = {"env": {k: v for k, v in os.environ.items() if k.lower().endswith("_proxy")}}
opener = urllib.request.build_opener(urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=ctx))
for key, url in (("https", "https://target.test/s"), ("http", "http://plain.test/p")):
    try:
        out[key] = opener.open(url, timeout=20).read().decode()
    except Exception as e:
        out[key] = "ERR " + type(e).__name__ + ": " + str(e)
with open(sys.argv[1] + ".tmp", "w") as f:
    json.dump(out, f)
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
"""


def certificates(folder):
    """A test CA and a leaf for the fake proxy and the fake targets; Python 3.14 refuses a leaf without an Authority Key
    Identifier."""
    def run(*args):
        subprocess.run([OPENSSL, *args], cwd=folder, check=True, capture_output=True)
    with open(os.path.join(folder, "leaf.ext"), "w") as f:
        f.write("basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n"
                f"subjectAltName=DNS:localhost,IP:127.0.0.1,DNS:{TARGET},DNS:{PLAIN}\n")
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=hub test CA", "-keyout", "ca.key",
        "-out", "ca.pem", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        # LibreSSL (macOS /usr/bin/openssl) adds none of these by itself
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "subjectKeyIdentifier=hash",
        "-addext", "authorityKeyIdentifier=keyid:always")
    run("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-keyout", "leaf.key", "-out", "leaf.csr")
    run("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "2",
        "-extfile", "leaf.ext", "-out", "leaf.pem")
    return os.path.join(folder, "ca.pem"), os.path.join(folder, "leaf.pem"), os.path.join(folder, "leaf.key")


def read_head(sock):
    data = b""
    while not data.endswith(b"\r\n\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            break
        data += chunk
    return data


def listen(test, handle):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(64)
    test.addCleanup(srv.close)

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(conn,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return srv.getsockname()[1]


def loopback(address):
    """A connection to 127.0.0.1. A loaded Mac loses one now and then (ETIMEDOUT, with no code of the hub involved):
    it is tried again."""
    for attempt in (1, 2, 3):
        try:
            return socket.create_connection(address, timeout=30)
        except TimeoutError:
            if attempt == 3:
                raise


def copy(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            socket.socket.shutdown(dst, socket.SHUT_WR)
        except OSError:
            pass


class FakeProxy:
    """A proxy that listens on TLS. raw — the first bytes of every connection as they were on the wire; heads — the request
    heads it read inside TLS. CONNECT to TARGET goes to the fake https server, to `tunnel.test` to the given port; a plain
    request is answered here. refuse — answer every request with that status."""

    def __init__(self, test, ctx, targets, password=PASSWORD):
        self.ctx, self.targets, self.password = ctx, targets, password
        self.raw, self.heads, self.refuse = [], [], None
        self.patience = 20   # s of silence after which it gives a connection up
        self.port = listen(test, self.serve)
        self.url = f"https://owner:{password}@127.0.0.1:{self.port}"

    def serve(self, conn):
        with conn:
            try:
                conn.settimeout(self.patience)
                first = conn.recv(4096, socket.MSG_PEEK)
                self.raw.append(first)
                if not first.startswith(b"\x16"):   # not TLS: what urllib does with an https:// proxy
                    self.raw.append(read_head(conn))
                    conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                    return
                with self.ctx.wrap_socket(conn, server_side=True) as tls:
                    self.inside(tls)
            except (OSError, ssl.SSLError):
                pass

    def inside(self, tls):
        head = read_head(tls)
        if not head:
            return
        self.heads.append(head)
        want = "Basic " + base64.b64encode(f"owner:{self.password}".encode()).decode()
        if self.refuse or f"Proxy-Authorization: {want}".encode() not in head:
            tls.sendall((self.refuse or "HTTP/1.1 407 Proxy Authentication Required").encode() +
                        b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        method, target = head.split(b" ")[:2]
        if method == b"CONNECT":
            port = self.targets.get(target.decode())
            if port is None:   # an unknown target: the connection is dropped without an answer
                return
            with socket.create_connection(("127.0.0.1", port), timeout=20) as up:
                tls.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                up.settimeout(self.patience)
                back = threading.Thread(target=copy, args=(up, tls), daemon=True)
                back.start()
                copy(tls, up)
                back.join(self.patience)
            return
        body = b""
        length = [int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.lower().startswith(b"content-length:")]
        while length and len(body) < length[0]:
            body += tls.recv(65536)
        if b"\r\ntransfer-encoding: chunked" in head.lower():   # read to its end: a close with bytes unread is a reset
            while not body.endswith(b"0\r\n\r\n"):
                piece = tls.recv(65536)
                if not piece:
                    break
                body += piece
            self.chunked, body = body, b""
        answer = b"plain ok " + method + b" " + target + b" " + str(len(body)).encode()
        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(answer) + answer)


@unittest.skipUnless(OPENSSL, "no openssl: cannot make a certificate for TLS")
class Stand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="relay-ca-")
        cls.addClassCleanup(platforms.current.rmtree, cls.dir)
        cls.ca, cert, key = certificates(cls.dir)
        cls.server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_ctx.load_cert_chain(cert, key)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="relay-")
        self.addCleanup(platforms.current.rmtree, self.tmp)
        self.state = os.path.join(self.tmp, "state")
        self.claude = os.path.join(self.tmp, "claude")
        os.makedirs(self.state)
        os.makedirs(self.claude)
        self.config = os.path.join(self.tmp, "hub.json")
        with open(self.config, "w") as f:
            json.dump({}, f)
        clean = {k: v for k, v in os.environ.items() if k not in PROXY_VARS}
        clean.update(HUB_STATE_DIR=self.state, HUB_CONFIG=self.config, CLAUDE_CONFIG_DIR=self.claude)
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.script = os.path.join(self.tmp, "child.py")
        with open(self.script, "w") as f:
            f.write(CHILD)
        self.https = listen(self, self.https_server)
        self.proxy = self.fake()
        self.settings(self.claude, self.proxy)
        self.procs = []
        self.addCleanup(self.stop_procs)

    def fake(self, password=PASSWORD):
        proxy = FakeProxy(self, self.server_ctx, {}, password)
        proxy.targets[f"{TARGET}:443"] = self.https
        return proxy

    def https_server(self, conn):
        with conn:
            try:
                with self.server_ctx.wrap_socket(conn, server_side=True) as tls:
                    head = read_head(tls)
                    if head:
                        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\nConnection: close\r\n\r\nsecure ok")
            except (OSError, ssl.SSLError):
                pass

    def settings(self, folder, proxy, url=None, extra=None):
        url = url or proxy.url
        env = {"HTTPS_PROXY": url, "HTTP_PROXY": url, "https_proxy": url, "http_proxy": url,
               "NODE_EXTRA_CA_CERTS": self.ca, **(extra or {})}
        with open(os.path.join(folder, "settings.json"), "w") as f:
            json.dump({"env": env}, f)

    def stop_procs(self):
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    def start_relay(self):
        """The relay process, as hub-up starts it: with this process's environment (old code: there is no relay)."""
        if not os.path.exists(RELAY):
            return
        log = open(os.path.join(self.tmp, "relay.log"), "a")
        self.addCleanup(log.close)
        self.procs.append(subprocess.Popen([sys.executable, RELAY], env=dict(os.environ), stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT))
        from core import proxyrelay
        end = time.time() + 30
        while time.time() < end:
            if proxyrelay.listening(self.state):
                return
            time.sleep(0.05)
        self.fail("the relay did not come up: " + self.relay_log())

    def relay_log(self):
        try:
            with open(os.path.join(self.tmp, "relay.log")) as f:
                return f.read()
        except OSError:
            return ""

    def wait_for(self, path, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            if os.path.exists(path):
                with open(path) as f:
                    return json.load(f)
            time.sleep(0.05)
        self.fail(f"{path} did not appear; relay: {self.relay_log()}")

    def assert_hidden(self, got, proxy=None):
        """Only TLS reached the proxy, the password is in no clear byte and in no environment, the requests went through."""
        proxy = proxy or self.proxy
        clear = [x for x in proxy.raw if not x.startswith(b"\x16")]
        leaked = [x for x in clear if PASSWORD.encode() in x or b"Proxy-Authorization" in x]
        self.assertEqual(leaked, [], "the password went to the proxy in clear text")
        self.assertEqual(clear, [], "a clear connection to a proxy that listens on TLS")
        self.assertNotIn(PASSWORD, json.dumps(got["env"]), "the password is in the child's environment")
        for name, value in got["env"].items():
            if name.lower() in ("http_proxy", "https_proxy"):
                self.assertRegex(value, r"^http://[^:@/]+:[^:@/]+@127\.0\.0\.1:\d+$", name)
        self.assertEqual(got["https"], "secure ok", got)
        self.assertEqual(got["http"], f"plain ok GET http://{PLAIN}/p 0", got)

    def run_child(self, env, out="out.json"):
        out = os.path.join(self.tmp, out)
        subprocess.run([sys.executable, self.script, out, self.ca], env=env, check=True, timeout=120,
                       capture_output=True)
        return self.wait_for(out)


class Environments(Stand):
    """What the hub starts: a session's claude, a schedule command and pre-check, `hub run`."""

    def session_env(self):
        from hosts.streamjson import StreamHost
        host = StreamHost(self.state, claude=("claude",))
        return host.launch_env("gp")

    def test_a_session_launch_reaches_the_proxy_over_tls_only(self):
        env = self.session_env()
        self.start_relay()
        self.assert_hidden(self.run_child(env))

    def test_a_proxy_of_the_service_environment_is_not_passed_on_either(self):
        with open(os.path.join(self.claude, "settings.json"), "w") as f:
            json.dump({"env": {}}, f)
        os.environ.update(HTTPS_PROXY=self.proxy.url, HTTP_PROXY=self.proxy.url, https_proxy=self.proxy.url,
                          http_proxy=self.proxy.url, NODE_EXTRA_CA_CERTS=self.ca)
        self.start_relay()   # the relay has the service's own environment, as hub-up gives it
        self.assert_hidden(self.run_child(self.session_env()))

    def schedule_job(self, out, key):
        return {"id": "j", key: f'"{sys.executable}" "{self.script}" "{out}" "{self.ca}"', "run_slot": 0,
                "session": "gp", "by": "owner"}

    def clock(self):
        from modules.scheduler.clock import Clock
        return Clock(self.state)

    def test_a_schedule_command(self):
        clock, out = self.clock(), os.path.join(self.tmp, "command.json")
        self.start_relay()
        clock.start(self.schedule_job(out, "command"), time.time())
        clock.running["j"][0].wait(120)
        self.assert_hidden(self.wait_for(out))

    def test_a_schedule_pre_check(self):
        clock, out = self.clock(), os.path.join(self.tmp, "check.json")
        self.start_relay()
        clock.check(self.schedule_job(out, "check"), 0, time.time(), {"sessions": {}})
        clock.running["j"][0].wait(120)
        self.assert_hidden(self.wait_for(out))

    def test_a_hub_run(self):
        from tests.test_runjobs import Stand as Runs
        out = os.path.join(self.tmp, "run.json")
        runs = Runs(self)
        rid = runs.request(f'"{sys.executable}" "{self.script}" "{out}" "{self.ca}"')
        self.start_relay()
        runs.until(rid, ("ended",), seconds=90)
        self.assert_hidden(self.wait_for(out))
        spec = os.path.join(runs.folder(rid), "spec.json")
        if os.path.exists(spec):
            with open(spec) as f:
                self.assertNotIn(PASSWORD, f.read())

    @unittest.skipUnless(shutil.which("curl"), "no curl")
    def test_curl_goes_through_and_no_proxy_holds(self):
        self.settings(self.claude, self.proxy, extra={"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        env = self.session_env()
        self.start_relay()
        got = subprocess.run(["curl", "-sS", "--max-time", "30", "--cacert", self.ca, f"https://{TARGET}/s",
                              f"http://{PLAIN}/p"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(got.stdout, f"secure ok" f"plain ok GET http://{PLAIN}/p 0", got.stderr + self.relay_log())
        seen = len(self.proxy.heads)

        def direct(conn):
            with conn:
                read_head(conn)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\ndirect")
        port = listen(self, direct)
        got = subprocess.run(["curl", "-sS", "--max-time", "30", f"http://127.0.0.1:{port}/"], env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual((got.stdout, len(self.proxy.heads)), ("direct", seen), got.stderr)

    def test_without_the_relay_nothing_reaches_the_proxy(self):
        env = self.session_env()
        got = self.run_child(env)   # the relay is not started
        self.assertEqual(self.proxy.raw, [], "something reached the proxy without the relay")
        self.assertTrue(got["https"].startswith("ERR"), got)
        self.assertTrue(got["http"].startswith("ERR"), got)
        self.assertNotIn(PASSWORD, json.dumps(got["env"]))


class Mask(Stand):
    def test_only_an_https_address_with_a_login_is_replaced(self):
        from core import catalog
        kept = {"HTTP_PROXY": "http://u:p@proxy.example:8080", "HTTPS_PROXY": "socks5://u:p@proxy.example:1080",
                "http_proxy": "https://proxy.example:443", "https_proxy": "u:p@proxy.example:443",
                "NO_PROXY": "https://u:p@example.org", "ANTHROPIC_BASE_URL": "https://u:p@api.example"}
        self.assertEqual(catalog.masked(dict(kept)), kept)
        secret = {"HTTPS_PROXY": f"https://owner:{PASSWORD}@proxy.example:443",
                  "ALL_PROXY": f"HTTPS://only-a-token@proxy.example", "npm_config_https_proxy":
                  f"https://owner:p#{PASSWORD}@proxy.example:443"}
        got = catalog.masked(dict(secret))
        for name, value in got.items():
            self.assertRegex(value, r"^http://[^:@/]+:[^:@/]+@127\.0\.0\.1:\d+$", name)
        self.assertNotIn(PASSWORD, json.dumps(got))
        self.assertEqual(catalog.masked(got), got)   # a second pass changes nothing

    def test_the_real_address_is_only_behind_an_explicit_call(self):
        from core import catalog
        self.assertEqual(catalog.settings_env()["HTTPS_PROXY"], self.proxy.url)
        self.assertNotIn(PASSWORD, json.dumps(catalog.user_env()))

    def test_the_state_file_is_private_and_holds_no_password(self):
        from core import catalog, proxyrelay
        first = catalog.user_env()["HTTPS_PROXY"]
        path = proxyrelay.state_file(self.state)
        with open(path) as f:
            text = f.read()
        self.assertNotIn(PASSWORD, text)
        if os.name != "nt":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(catalog.user_env()["HTTPS_PROXY"], first)   # the same address after a restart

    def test_the_local_key_is_masked_in_the_journal(self):
        from core import catalog, redact
        url = catalog.user_env()["HTTPS_PROXY"]
        key = url.split(":")[2].split("@")[0]
        for text in (url, f"HTTPS_PROXY={url}", f'{{"https_proxy": "{url}"}}', f"curl -x {url} https://x.example"):
            self.assertNotIn(key, redact.mask(text), text)


class Relay(Stand):
    def address(self):
        from core import catalog
        url = catalog.user_env()["HTTPS_PROXY"]
        label, rest = url[len("http://"):].split(":", 1)
        key, place = rest.split("@")
        host, port = place.split(":")
        return label, key, host, int(port)

    def raw(self, request, auth=None):
        label, key, host, port = self.address()
        sock = loopback((host, port))
        self.addCleanup(sock.close)
        auth = f"{label}:{key}" if auth is None else auth
        if auth:
            request = request.replace(b"\r\n\r\n", b"\r\nProxy-Authorization: Basic "
                                      + base64.b64encode(auth.encode()) + b"\r\n\r\n", 1)
        sock.sendall(request)
        return sock

    def everything(self, sock):
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                return data
            data += chunk

    def ask_tunnel(self, target="tunnel.test:5", auth=None):
        """(the socket, the status line of the relay's answer to CONNECT). A 502 — a loopback connection of the relay or
        of the fake proxy lost, as in loopback() — is asked again."""
        for _ in range(3):
            sock = self.raw(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode(), auth)
            sock.settimeout(20)
            status = read_head(sock).split(b"\r\n")[0]
            if b" 502 " not in status:
                break
            sock.close()
        return sock, status

    def tunnel(self, target="tunnel.test:5", auth=None):
        sock, status = self.ask_tunnel(target, auth)
        self.assertIn(b" 200 ", status, self.relay_log())
        return sock

    def echo(self):
        """A target that reads to the end of what it is sent (the client's half-close) and answers with it, doubled."""
        def handle(conn):
            with conn:
                data = self.everything(conn)
                conn.sendall(data + data)
        self.proxy.targets["tunnel.test:5"] = listen(self, handle)

    def test_no_key_or_a_wrong_one_is_refused(self):
        self.start_relay()
        label, key, _, _ = self.address()
        for auth in ("", f"{label}:wrong", f"{label}:", f"nobody:{key}", f"{key}:{label}"):
            sock = self.raw(f"CONNECT {TARGET}:443 HTTP/1.1\r\n\r\n".encode(), auth)
            self.assertTrue(self.everything(sock).startswith(b"HTTP/1.1 407"), auth)
        sock = self.raw(f"GET http://{PLAIN}/p HTTP/1.1\r\nHost: {PLAIN}\r\n\r\n".encode(), "")
        self.assertIn(b"Proxy-Authenticate: Basic", self.everything(sock))
        self.assertEqual(self.proxy.raw, [])

    def test_two_claude_folders_use_their_own_proxies(self):
        from core import catalog
        other = os.path.join(self.tmp, "claude-pool")
        os.makedirs(other)
        second = self.fake("pw-SECOND-5Zt")
        self.settings(other, second)
        envs = {"first": catalog.user_env(), "second": catalog.user_env(other)}
        self.start_relay()
        for name, proxy in (("first", self.proxy), ("second", second)):
            got = self.run_child({**os.environ, **envs[name]}, name + ".json")
            self.assertEqual(got["https"], "secure ok", got)
            self.assertEqual(len(proxy.heads), 2, name)
            self.assertNotIn(b"pw-", b"".join(x for x in proxy.raw if not x.startswith(b"\x16")))

    def test_a_new_password_in_the_settings_holds_without_a_restart(self):
        self.start_relay()
        sock = self.raw(f"CONNECT {TARGET}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertTrue(read_head(sock).startswith(b"HTTP/1.1 200"))
        second = self.fake("pw-CHANGED-3Lm")
        self.settings(self.claude, second)
        sock = self.raw(f"CONNECT {TARGET}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertTrue(read_head(sock).startswith(b"HTTP/1.1 200"), self.relay_log())
        self.assertEqual(len(second.heads), 1)

    def test_a_refusal_of_the_real_proxy_is_502_without_address_or_login(self):
        self.proxy.refuse = "HTTP/1.1 407 Proxy Authentication Required"
        self.start_relay()
        for request in (f"CONNECT {TARGET}:443 HTTP/1.1\r\n\r\n", f"GET http://{PLAIN}/p HTTP/1.1\r\n\r\n"):
            answer = self.everything(self.raw(request.encode()))
            self.assertTrue(answer.startswith(b"HTTP/1.1 502"), answer)
            for secret in (PASSWORD, "owner", str(self.proxy.port), "Proxy-Authenticate"):
                self.assertNotIn(secret.encode(), answer)
        for secret in (PASSWORD, "owner", str(self.proxy.port)):
            self.assertNotIn(secret, self.relay_log())

    def test_a_half_close_still_gets_the_whole_answer(self):
        self.echo()
        self.start_relay()
        sock = self.tunnel()
        body = os.urandom(5 << 20)
        sender = threading.Thread(target=lambda: (sock.sendall(body), sock.shutdown(socket.SHUT_WR)), daemon=True)
        sender.start()
        self.assertEqual(self.everything(sock), body + body)

    def test_parallel_tunnels_and_a_dropped_one(self):
        self.echo()
        self.start_relay()
        dropped = self.tunnel()
        dropped.sendall(b"x" * 100000)
        dropped.close()
        results = {}

        def one(n):
            sock = self.tunnel()
            body = bytes([n]) * 200000
            sock.sendall(body)
            sock.shutdown(socket.SHUT_WR)
            results[n] = self.everything(sock) == body + body
        threads = [threading.Thread(target=one, args=(n,), daemon=True) for n in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(results, {n: True for n in range(20)}, self.relay_log())

    def test_bodies_of_plain_requests_stream_both_ways(self):
        self.start_relay()
        body = b"z" * (2 << 20)
        sock = self.raw(f"POST http://{PLAIN}/u HTTP/1.1\r\nHost: {PLAIN}\r\nContent-Length: {len(body)}\r\n"
                        "Expect: 100-continue\r\n\r\n".encode())
        self.assertTrue(read_head(sock).startswith(b"HTTP/1.1 100"))
        sock.sendall(body)
        self.assertIn(f"plain ok POST http://{PLAIN}/u {len(body)}".encode(), self.everything(sock))
        chunks = b"5\r\nabcde\r\n3;x=1\r\nfgh\r\n0\r\nT: 1\r\n\r\n"
        sock = self.raw(f"POST http://{PLAIN}/c HTTP/1.1\r\nHost: {PLAIN}\r\n"
                        "Transfer-Encoding: chunked\r\n\r\n".encode() + chunks)
        self.assertIn(f"plain ok POST http://{PLAIN}/c".encode(), self.everything(sock))
        self.assertEqual(self.proxy.chunked, b"5\r\nabcde\r\n3\r\nfgh\r\n0\r\n\r\n")
        sent = self.proxy.heads[-1]
        self.assertNotIn(self.address()[1].encode(), sent)   # the local key does not go to the real proxy
        self.assertNotIn(base64.b64encode(":".join(self.address()[:2]).encode()), sent)

    def test_a_proxy_that_points_back_at_the_relay_is_refused(self):
        _, _, _, port = self.address()
        self.settings(self.claude, self.proxy, url=f"https://owner:{PASSWORD}@127.0.0.1:{port}")
        self.start_relay()
        answer = self.everything(self.raw(f"CONNECT {TARGET}:443 HTTP/1.1\r\n\r\n".encode()))
        self.assertTrue(answer.startswith(b"HTTP/1.1 502"), answer)

    def test_a_port_taken_by_a_stranger_moves_and_changes_the_key(self):
        _, key, _, port = self.address()
        stranger = socket.socket()
        stranger.bind(("127.0.0.1", port))
        stranger.listen(1)
        self.addCleanup(stranger.close)
        if not os.path.exists(RELAY):
            self.skipTest("no relay")
        self.procs.append(subprocess.Popen([sys.executable, RELAY], env=dict(os.environ), stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        end = time.time() + 40
        while time.time() < end and self.address()[3] == port:
            time.sleep(0.2)
        _, new_key, _, new_port = self.address()
        self.assertNotEqual((new_port, new_key), (port, key))
        self.assertTrue(self.everything(self.raw(f"GET http://{PLAIN}/p HTTP/1.1\r\n\r\n".encode())).startswith(
            b"HTTP/1.1 200"))


# the relay under its own soft file limit, as launchd gives a service 256: argv — the limit, the relay
LIMITED = """import os, resource, sys
resource.setrlimit(resource.RLIMIT_NOFILE, (int(sys.argv[1]), resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
os.execv(sys.executable, [sys.executable, sys.argv[2]])
"""


def cpu_seconds(pid):
    """The processor time the process has taken."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except FileNotFoundError:   # macOS: [days-]hours:minutes:seconds.hundredths
        got = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout  # portable: POSIX only (Load)
        total = 0.0
        for part in got.strip().replace("-", ":").split(":"):
            total = total * 60 + float(part)
        return total


LSOF = shutil.which("lsof") or ("/usr/sbin/lsof" if os.path.exists("/usr/sbin/lsof") else None)


def usage(pid):
    """(open files, threads) of the process."""
    if os.path.isdir(f"/proc/{pid}/fd"):
        return len(os.listdir(f"/proc/{pid}/fd")), len(os.listdir(f"/proc/{pid}/task"))
    files = subprocess.run([LSOF, "-a", "-p", str(pid), "-d", "0-99999", "-Ff"], capture_output=True, text=True).stdout
    threads = subprocess.run(["ps", "-M", "-p", str(pid)], capture_output=True, text=True, check=True).stdout  # portable: POSIX only (Load)
    return sum(line.startswith("f") for line in files.splitlines()), len(threads.strip().splitlines()) - 1


@unittest.skipIf(os.name == "nt", "Windows has no file limit of this kind (and no resource module)")
class Load(Stand):
    """Many tunnels at once: the file limit of a service (256 under launchd) must not stop them."""

    address, raw, everything, ask_tunnel = Relay.address, Relay.raw, Relay.everything, Relay.ask_tunnel

    def setUp(self):
        import resource
        super().setUp()
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)   # the test itself holds 4 sockets a tunnel
        want = 4096 if hard == resource.RLIM_INFINITY else min(4096, hard)
        if soft != resource.RLIM_INFINITY and soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
            self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        if want < 1500:
            self.skipTest("the file limit is too low for the test itself")
        self.proxy.patience = 300

        def echo(conn):   # answers each piece at once and stays until the other end is done
            with conn:
                try:
                    while True:
                        data = conn.recv(65536)
                        if not data:
                            return
                        if data == b"proxy drops":
                            return
                        conn.sendall(data)
                except OSError:
                    pass
        self.proxy.targets["tunnel.test:5"] = listen(self, echo)

    def limited_relay(self, soft):
        log = open(os.path.join(self.tmp, "relay.log"), "a")
        self.addCleanup(log.close)
        p = subprocess.Popen([sys.executable, "-c", LIMITED, str(soft), RELAY], env=dict(os.environ),
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        self.procs.append(p)
        from core import proxyrelay
        end = time.time() + 30
        while not proxyrelay.listening(self.state):
            self.assertLess(time.time(), end, "the relay did not come up: " + self.relay_log())
            time.sleep(0.05)
        return p

    def assert_no_trouble_taking_connections(self):
        for line in ("is not taken", "a connection failed"):
            self.assertNotIn(line, self.relay_log())

    def echoed(self, sock, text=b"ping"):
        sock.sendall(text)
        got = b""
        while len(got) < len(text):
            chunk = sock.recv(65536)
            if not chunk:
                break
            got += chunk
        return got == text

    def fill(self):
        """Tunnels until the relay refuses one -> (the open ones, the refusal's status line)."""
        opened = []
        while len(opened) <= 300:
            sock, status = self.ask_tunnel()
            if b" 200 " not in status:
                return opened, status
            if not self.echoed(sock):
                return opened, b"a tunnel that was said to be open carries nothing"
            opened.append(sock)
        return opened, b""

    def settled(self, pid, want=None):
        """The files and threads of the relay once it is at rest: `want`, or with one thread (the listener)."""
        end = time.time() + 30
        got = usage(pid)
        while (got != want if want else got[1] != 1) and time.time() < end:
            time.sleep(0.1)
            got = usage(pid)
        return got

    def test_one_series_of_tunnels_under_a_service_file_limit(self):
        """One series, a few hundred loopback connections in all (more would get in the way of other runs on the
        machine): at least 200 tunnels at once under a limit of 256 files, 503 over the places, no spinning, a freed
        place taken again; then every tunnel ends — cleanly, by the client's reset, by the far end — and nothing is left
        open."""
        from core import proxyrelay
        relay = self.limited_relay(256)
        counted = LSOF or os.path.isdir("/proc/self/fd")
        sock, status = self.ask_tunnel()
        self.assertTrue(self.echoed(sock), status)
        sock.close()
        baseline = counted and self.settled(relay.pid)
        opened, status = self.fill()
        self.assertGreaterEqual(len(opened), 200, status + self.relay_log().encode())
        self.assertEqual(status, b"HTTP/1.1 503 Service Unavailable", self.relay_log())
        # a place or two short of all: one asked again after a lost loopback connection may still be letting go
        self.assertIn(proxyrelay.MAX_CONNECTIONS - len(opened), (0, 1, 2), self.relay_log())
        silent = []   # more callers than the refusals answered at once: none of them may cost the listener its files
        for _ in range(100):
            _, _, host, port = self.address()
            silent.append(loopback((host, port)))
            self.addCleanup(silent[-1].close)
        before = cpu_seconds(relay.pid)
        time.sleep(2)   # portable: the window the processor time is measured over
        self.assertLess(cpu_seconds(relay.pid) - before, 1.0, "the relay spins while it holds the tunnels")
        self.assertTrue(self.echoed(opened[0]) and self.echoed(opened[-1]), self.relay_log())
        for sock in opened[:10]:
            sock.close()
        end = time.time() + 20
        sock, status = self.ask_tunnel()
        while b" 200 " not in status and time.time() < end:
            time.sleep(0.1)
            sock, status = self.ask_tunnel()
        self.assertIn(b" 200 ", status, self.relay_log())
        self.assertTrue(self.echoed(sock))
        for n, tunnel in enumerate(opened[10:] + [sock]):
            if n % 3 == 0:   # a clean end
                tunnel.shutdown(socket.SHUT_WR)
                self.assertEqual(self.everything(tunnel), b"", n)
            elif n % 3 == 1:   # the client vanishes with a reset while bytes are on the way
                tunnel.sendall(b"x" * 100000)
                tunnel.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            else:   # the far end drops the tunnel
                tunnel.sendall(b"proxy drops")
                self.assertEqual(self.everything(tunnel), b"", n)
            tunnel.close()
        for _ in range(5):   # given up before there is a tunnel: by the client half way, by the proxy instead of an answer
            _, _, host, port = self.address()
            half = loopback((host, port))
            half.sendall(b"CONNECT tunnel.te")
            half.close()
            refused = self.raw(b"CONNECT refused.test:9 HTTP/1.1\r\n\r\n")   # no such target: the fake proxy drops it
            self.assertIn(b" 502 ", self.everything(refused).split(b"\r\n")[0])
            refused.close()
        for caller in silent:
            caller.close()
        if counted:
            self.assertEqual(self.settled(relay.pid, baseline), baseline, "open files and threads of the relay at the end")
        self.assert_no_trouble_taking_connections()


@unittest.skipIf(os.name == "nt", "Windows has no file limit of this kind (and no resource module)")
class Places(unittest.TestCase):
    def test_places_come_from_the_file_limit_the_process_ends_up_with(self):
        import resource
        from core import proxyrelay
        limits = {"now": (256, resource.RLIM_INFINITY)}

        def setrlimit(_, value):
            limits["now"] = value

        def refused(*_):
            raise ValueError("not allowed")
        with mock.patch.object(resource, "getrlimit", lambda _: limits["now"]):
            with mock.patch.object(resource, "setrlimit", setrlimit):
                self.assertEqual(proxyrelay.places(), proxyrelay.MAX_CONNECTIONS)   # raised to what they need
                self.assertEqual(limits["now"][0], proxyrelay.MAX_CONNECTIONS * 3 + 32 + 64)
                limits["now"] = (256, 256)   # the hard limit holds it: places are taken off
                self.assertEqual(proxyrelay.places(), (256 - 32 - 64) // 3)
            limits["now"] = (512, resource.RLIM_INFINITY)
            with mock.patch.object(resource, "setrlimit", refused):   # not raised: the soft limit is what there is
                self.assertEqual(proxyrelay.places(), (512 - 32 - 64) // 3)


PART ="""import json, os, subprocess, sys, time
out, script, ca = sys.argv[1:4]
subprocess.run([sys.executable, script, out, ca], timeout=60)   # a part's own child inherits the part's environment
time.sleep(600)
"""


class HubUp(Stand):
    """hub-up brings the relay up when a proxy has a login, gives it to the parts and leaves the rest alone."""

    def hub_up(self, parts, **env):
        p = subprocess.Popen([sys.executable, os.path.join(REPO, "bin", "hub-up")],
                             env={**os.environ, **env, "HUB_UP_PARTS": json.dumps(parts), "HUB_UP_EXT": "{}"},
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop():
            open(os.path.join(self.state, "stop"), "w").close()
            try:
                p.wait(60)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        self.addCleanup(stop)
        return p

    def parts(self, out):
        part = os.path.join(self.tmp, "part.py")
        with open(part, "w") as f:
            f.write(PART)
        return {"proxyrelay": [RELAY], "web": [part, out, self.script, self.ca]}

    def test_the_parts_and_their_children_get_the_relay(self):
        os.environ.update(HTTPS_PROXY=self.proxy.url, HTTP_PROXY=self.proxy.url, NODE_EXTRA_CA_CERTS=self.ca)
        out = os.path.join(self.tmp, "part.json")
        self.hub_up(self.parts(out))
        self.assert_hidden(self.wait_for(out))

    def test_a_proxy_that_appears_later_is_picked_up_without_a_restart(self):
        from core import catalog, proxyrelay
        with open(os.path.join(self.claude, "settings.json"), "w") as f:
            json.dump({"env": {}}, f)
        out = os.path.join(self.tmp, "part.json")
        self.hub_up(self.parts(out))
        self.wait_for(out)   # the parts run: hub-up has had its look before them
        self.assertFalse(os.path.exists(proxyrelay.state_file(self.state)), "nothing to do without a proxy with a login")
        self.settings(self.claude, self.proxy)
        end = time.time() + 40
        while time.time() < end and not proxyrelay.listening(self.state):
            time.sleep(0.2)
        self.assertTrue(proxyrelay.listening(self.state))
        self.assert_hidden(self.run_child({**os.environ, **catalog.user_env()}, "later.json"))


class OwnCalls(Stand):
    """The core's own network code keeps the real proxy in its own process; its children get the relay."""

    def test_the_bot_keeps_the_real_address_to_itself(self):
        from core import net, proxyrelay
        os.environ.update(https_proxy=self.proxy.url, HTTPS_PROXY=self.proxy.url)
        self.addCleanup(net.OWN.clear)
        proxyrelay.keep_own()
        self.assertEqual(net.proxy_for("https", "api.telegram.org").password, PASSWORD)
        self.assertNotIn(PASSWORD, json.dumps(dict(os.environ)))
        self.assertRegex(os.environ["https_proxy"], r"^http://.+@127\.0\.0\.1:\d+$")


if __name__ == "__main__":
    unittest.main()
