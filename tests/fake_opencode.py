"""A stand-in for `opencode serve` (tests/test_opencode_host.py).

Prints the "listening on" line with a free port, wants Basic auth with OPENCODE_SERVER_PASSWORD, keeps sessions in memory,
serves the event stream GET /global/event and answers POST /session/<id>/prompt_async with a turn shaped like the one
recorded from OpenCode 1.18. FAKE_OC_LOG gets one line per request; FAKE_OC_MODE: ok (default), tool, error, slow.
"""
import base64
import json
import os
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

PASSWORD = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
MODE = os.environ.get("FAKE_OC_MODE", "ok")
LOG = os.environ.get("FAKE_OC_LOG")
sessions, streams, counter = {}, [], [0]
lock = threading.Lock()


def log(obj):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")


def nid(prefix):
    counter[0] += 1
    return f"{prefix}_{counter[0]:04d}"


def emit(kind, **props):
    event = json.dumps({"payload": {"id": nid("evt"), "type": kind, "properties": props}})
    with lock:
        for q in streams:
            q.put(event)


def turn(sid, body):
    text = "".join(p.get("text", "") for p in body.get("parts", []))
    um, am = nid("msg"), nid("msg")
    emit("message.updated", sessionID=sid, info={"id": um, "role": "user", "sessionID": sid})
    emit("message.part.updated", sessionID=sid, part={"id": nid("prt"), "messageID": um, "sessionID": sid,
                                                      "type": "text", "text": text})
    emit("session.status", sessionID=sid, status={"type": "busy"})
    emit("message.updated", sessionID=sid, info={"id": am, "role": "assistant", "sessionID": sid})
    if MODE == "slow":
        time.sleep(float(os.environ.get("FAKE_OC_SLOW", "1")))
    if MODE == "error":
        emit("session.error", sessionID=sid, error={"name": "ProviderAuthError",
                                                    "data": {"message": "no credentials for provider x api_key=sk-abcdefghijklmnop1234"}})
    else:
        if MODE == "tool":
            tid = nid("prt")
            part = {"id": tid, "messageID": am, "sessionID": sid, "type": "tool", "callID": "call-1", "tool": "bash",
                    "state": {"status": "running", "input": {"command": "ls"}}}
            emit("message.part.updated", sessionID=sid, part=part)
            emit("message.part.updated", sessionID=sid,
                 part={**part, "state": {"status": "completed", "input": {"command": "ls"}, "output": "a.txt"}})
        emit("message.part.updated", sessionID=sid, part={"id": nid("prt"), "messageID": am, "sessionID": sid,
                                                          "type": "text", "text": "pong", "time": {"start": 1, "end": 2}})
        emit("message.part.updated", sessionID=sid, part={"id": nid("prt"), "messageID": am, "sessionID": sid,
                                                          "type": "step-finish", "reason": "stop",
                                                          "tokens": {"input": 120, "output": 4}})
    emit("session.status", sessionID=sid, status={"type": "idle"})
    emit("session.idle", sessionID=sid)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def authorized(self):
        want = "Basic " + base64.b64encode(f"opencode:{PASSWORD}".encode()).decode()
        if self.headers.get("Authorization") == want:
            return True
        self.send_response(401)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def reply(self, code, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else {}

    def do_GET(self):
        if not self.authorized():
            return
        url = urlparse(self.path)
        if url.path == "/global/event":
            q = queue.Queue()
            with lock:
                streams.append(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                self.wfile.write(b'data: {"payload": {"type": "server.connected", "properties": {}}}\n\n')
                self.wfile.flush()
                while True:
                    self.wfile.write(f"data: {q.get()}\n\n".encode())
                    self.wfile.flush()
            except OSError:
                with lock:
                    streams.remove(q)
            return
        if url.path.startswith("/session/"):
            sid = url.path.split("/")[2]
            return self.reply(200, sessions[sid]) if sid in sessions else self.reply(404)
        self.reply(200, {"healthy": True})

    def do_POST(self):
        if not self.authorized():
            return
        url = urlparse(self.path)
        body = self.body()
        log({"post": url.path, "query": url.query, "body": body})
        if url.path == "/session":
            sid = "ses_" + nid("s")
            sessions[sid] = {"id": sid, "title": body.get("title"), "directory": url.query}
            return self.reply(200, sessions[sid])
        if url.path.endswith("/prompt_async"):
            sid = url.path.split("/")[2]
            self.reply(204)
            return threading.Thread(target=turn, args=(sid, body), daemon=True).start()
        if url.path.endswith("/abort"):
            return self.reply(200, True)
        self.reply(404)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
print(f"opencode server listening on http://127.0.0.1:{server.server_address[1]}", flush=True)
server.serve_forever()
