"""OpenCode host (the fork's fourth engine): sessions on `opencode serve`, one shared server for the whole hub. A session
whose model is `opencode/<provider>/<model>` goes here (hosts/router.py).

The server is started when the first session needs it (`opencode serve --port 0 --hostname 127.0.0.1`, a random password in
OPENCODE_SERVER_PASSWORD, the port from its "listening on" line) and stopped when no session of the hub has used it for
IDLE seconds (default 30 minutes) or the hub stops. A hub session is an OpenCode session: created with the session's folder
(`POST /session?directory=…`), kept by id in <state>/sessions/<name>/opencode-sessions.json so that the conversation continues,
fed by `POST /session/<id>/prompt_async` with the model of that message (`{providerID, modelID}`), watched through the one
event stream `GET /global/event`, interrupted by `POST /session/<id>/abort`. The hub's instructions go in every message's
`system` field. The model is in every message: a change of model inside the engine is the next message's value.

Events (OpenCode 1.18, live probe): message.updated (role user|assistant), message.part.updated (text, reasoning, tool,
step-finish with tokens), session.status busy|idle, session.idle, session.error. The host says: session.started and
session.info at the launch, turn.started when the user message's text part arrives (the hook's fact, by the text), session.said
for every finished text part, turn.tool / turn.tool_result for tool parts, turn.stopped and turn.result when the session goes
idle. An error is one line in turn.result with is_error; the host does not start anything again on its own.

A hub session has no process of its own: the host keeps the session table and the lifecycle (alive, release, kill, shutdown);
what it takes from StreamHost is the queue of facts and the launch helpers.
"""
import base64
import collections
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.request

import platforms
from core import enginecatalog, engines, journal, perms
from hosts import native
from hosts.common import existing_cwd
from hosts.streamjson import RELEASING, RELEASED, StreamHost

READY = "oc.ready"        # the launch's own mark in the queue (the host says session.started)
EVENT = "oc.event"        # an event of the server for a session of the hub
DOWN = "oc.down"          # the server's stream ended: open turns end with an error
IDLE = 30 * 60            # s without a live session: the server is stopped (research 4.1)
START_WAIT = 30           # s the server may take to say which port it listens on
LISTENING = re.compile(r"listening on https?://[^:/\s]+:(\d+)")
MCP_UNSUPPORTED = ("OpenCode: addressed MCP is not supported — this engine cannot isolate MCP configuration "
                   "by hub session")
NOTE = ("You work in OpenCode under the hub. The hub's commands (`hub send`, `hub task note`, `hub waiting`…) are in the "
        "shell; how to use them — the hub-base:hub skill. You do not have Claude Code's tools (AskUserQuestion, TaskStop, "
        "run_in_background) — read the rules about them as about your own counterparts; a question to the owner is the "
        "last thing of your answer.")


def split_model(model):
    """`deepseek/deepseek-v4-pro` -> {"providerID": "deepseek", "modelID": "deepseek-v4-pro"}; the model id may itself
    hold slashes (`lmstudio/qwen/qwen3-coder-30b`). None — no model named: the server's default."""
    provider, _, rest = str(model or "").partition("/")
    return {"providerID": provider, "modelID": rest} if provider and rest else None


def problem(text):
    """One line for the feed (what happened, in the engine's words, no secrets)."""
    return "OpenCode: " + (native.one_line(text) or "the turn failed without a text")


class Server:
    """The shared `opencode serve`: its process, port and password; requests and the event stream over HTTP."""

    def __init__(self, exe, env, log):
        self.password = secrets.token_urlsafe(24)
        self.popen, self.port, self.log = None, None, log
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 127.0.0.1: no proxy
        self.auth = "Basic " + base64.b64encode(f"opencode:{self.password}".encode()).decode()
        self.env = {**env, "OPENCODE_SERVER_PASSWORD": self.password}
        self.exe = exe

    def start(self, cwd):
        self.popen = subprocess.Popen(platforms.current.below_hub(list(self.exe) + ["serve", "--port", "0", "--hostname",
                                                                                     "127.0.0.1"]),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                      encoding="utf-8", bufsize=1, cwd=cwd, env=self.env, umask=perms.user_umask(),
                                      **platforms.current.background())
        found = threading.Event()

        def drain():
            with open(self.log, "a", encoding="utf-8") as log:
                for line in self.popen.stdout:
                    log.write(line)
                    log.flush()
                    hit = LISTENING.search(line)
                    if hit and self.port is None:
                        self.port = int(hit.group(1))
                        found.set()
        threading.Thread(target=drain, daemon=True).start()
        if not found.wait(START_WAIT):
            self.stop()
            raise RuntimeError("OpenCode: the server did not say which port it listens on in "
                               f"{START_WAIT} s — see {self.log}")

    def alive(self):
        return self.popen is not None and self.popen.poll() is None and self.port is not None

    def call(self, method, path, body=None, directory=None, timeout=20):
        """(status, parsed JSON or None) of one request; an HTTP error is a status, a server that does not answer — OSError."""
        url = f"http://127.0.0.1:{self.port}{path}" + (f"?directory={urllib.request.quote(directory, safe='')}"
                                                       if directory else "")
        req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": self.auth, "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=timeout) as r:
                raw = r.read()
                return r.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, None

    def events(self):
        """The server's event stream: parsed `data:` payloads, until it ends."""
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/global/event", headers={"Authorization": self.auth})
        with self.opener.open(req, timeout=None) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:"):
                    try:
                        got = json.loads(line[5:])
                    except ValueError:
                        continue
                    if isinstance(got, dict):
                        yield got.get("payload") if isinstance(got.get("payload"), dict) else got

    def stop(self):
        if self.popen is not None and self.popen.poll() is None:
            platforms.current.terminate_session(self.popen, None)
            try:
                self.popen.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.popen.kill()
                self.popen.wait()


class Session:
    """A hub session on OpenCode (the host's table row)."""

    def __init__(self, name, session_id, cwd, model, system):
        self.name, self.session_id, self.cwd, self.model, self.system = name, session_id, cwd, model, system
        self.oc = None                 # the OpenCode session id
        self.backlog, self.sent = [], set()
        self.open = False              # a turn is running (sent, no idle yet)
        self.leaving = None            # released (instantly): True until its fact is taken
        self.reported = False
        self.pid = None                # the server's pid: what the core records as the session's process
        self.roles, self.said, self.tools = {}, set(), {}   # message id -> role; text part ids said; tool part id -> call id
        self.texts, self.tokens, self.began = [], [0, 0], 0.0
        self.error = None              # the turn's error line, when the engine reported one
        self.denied_permissions = set()  # requests already rejected, including duplicate server events
        self.last_user = None
        self.input_mods = []           # the modules that changed this session's input text (StreamHost.mod_input)


class OpencodeHost(StreamHost):
    kind = "stream"   # for the core — like stream-json: the same actions
    compact_limit = None
    liaison_settings = None   # the bus liaison is Claude's alone (hosts/router.py sends it to the default host)

    def __init__(self, state_dir, opencode=None, env=None, idle=IDLE):
        super().__init__(state_dir, env=env)
        self._fresh = True
        self._oc = opencode     # a command given (tests); None — enginecatalog.binary at every launch
        self.idle = idle
        self.server = None
        self.free_since = None  # since when no live session uses the server
        self.start_lock = threading.Lock()

    # --- the server -------------------------------------------------------------------------------------------------
    def exe(self):
        found = self._oc or enginecatalog.binary("opencode")
        if not found:
            raise RuntimeError("OpenCode: opencode is not installed — install it and add a provider with `opencode auth login`")
        return [found] if isinstance(found, str) else list(found)

    def ensure_server(self, env, cwd):
        with self.start_lock:
            if self.server is not None and self.server.alive():
                return self.server
            if self.server is not None:
                self.server.stop()
            server = Server(self.exe(), env, os.path.join(self.logs, "opencode-server.log"))
            server.start(cwd)
            self.server = server
            threading.Thread(target=self._watch, args=(server,), daemon=True).start()
            return server

    def _watch(self, server):
        """The event stream of one server life -> the queue; when it ends, open turns end with an error line."""
        while server.alive() and self.server is server:
            try:
                for payload in server.events():
                    self._route(payload)
            except (OSError, ValueError):
                pass
            time.sleep(0.5)   # portable: a reconnect pause of the reader thread, not a test wait
        with self.lock:
            for name, proc in list(self.procs.items()):
                if proc.open:
                    self.inbox.put((name, {"type": DOWN, "server": server}, self.clock()))

    def _route(self, payload):
        props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
        oc = props.get("sessionID") or (props.get("info") or {}).get("sessionID") or (props.get("part") or {}).get("sessionID")
        if not oc:
            return
        with self.lock:
            for name, proc in self.procs.items():
                if proc.oc == oc and not proc.leaving:
                    self.inbox.put((name, {"type": EVENT, "ev": payload, "proc": proc}, self.clock()))
                    return

    def maintain(self):
        """Stop the server after IDLE seconds with no live session (called from every poll)."""
        if self.server is None:
            return
        busy = any(self.alive(n) for n in self.procs)
        now = time.monotonic()
        if busy or not self.server.alive():
            self.free_since = None
            return
        self.free_since = self.free_since or now
        if now - self.free_since >= self.idle:
            server, self.server, self.free_since = self.server, None, None
            server.stop()

    # --- the table: no process of its own ---------------------------------------------------------------------------
    def alive(self, name):
        proc = self.procs.get(name)
        return proc is not None and not proc.leaving and self.server is not None and self.server.alive()

    def sessions(self):
        return [n for n in self.procs if self.alive(n)]

    def info(self, name):
        return {"pid": self.server.popen.pid, "pane": None} if self.alive(name) else None

    def leaving(self, name, session_id=None):
        return any(p.leaving and not p.reported and (n == name or session_id and p.session_id == session_id)
                   for n, p in list(self.procs.items()))

    def stamped(self):
        self.maintain()
        return super().stamped()

    def _check_mcp(self, name, tools, kind, cwd, project, effort, model):
        """Refuse a requested MCP set before touching the shared server, even on resume.

        In OpenCode 1.18, MCP clients are directory-scoped, not session-scoped. A separate process is not enough:
        OPENCODE_CONFIG_CONTENT merges with global config, and organization and managed config load after it.
        There is no strict allowlist of MCP sources before initialization. Do not translate grants into native config,
        nor claim that the ordinary OpenCode mode isolates its existing native configuration.
        """
        context = dict(name=name, tools=list(tools), kind=kind, cwd=cwd, project=project)
        if self.mcp_servers(**context):
            raise RuntimeError(MCP_UNSUPPORTED)
        # The catalog resolver alone excludes the project's MCP; use its launch policy too. Read only MCP flags,
        # not other tools/skills. Refuse malformed or unreadable configurations rather than assume they are empty.
        flags = iter(self.tool_flags(**context, effort=effort, model=model))
        for flag in flags:
            if flag == "--mcp-config":
                value = next(flags, "")
            elif flag.startswith("--mcp-config="):
                value = flag.split("=", 1)[1]
            else:
                continue
            try:
                if value.lstrip().startswith("{"):
                    config = json.loads(value)
                else:
                    with open(value, encoding="utf-8") as f:
                        config = json.load(f)
                servers = config.get("mcpServers")
            except (OSError, ValueError, AttributeError):
                raise RuntimeError(MCP_UNSUPPORTED) from None
            if not isinstance(servers, dict) or servers:
                raise RuntimeError(MCP_UNSUPPORTED)

    def spawn(self, name, session_id, resume=False, cwd=None, mode=None, tools=(), project="all", kind="work",
              profile=None, about=None, agents=(), effort=None, model=None, executor_of=None, lang=None,
              minihub=False, uncommitted=None, bus=None, ui_lang=None, liaison=False, spec=None, spec_boss=False, project_rules=None, **_):
        cwd = existing_cwd(cwd)
        self._check_mcp(name, tools, kind, cwd, project, effort, model)
        if self.alive(name):
            return "already running"
        self.procs.pop(name, None)
        agent_file = self.agent_file(profile, name, about, ui_lang) if profile else None
        env = native.environment(self, name, agent_file, {"cwd": cwd, "kind": kind, "model": model, "account": None,
                                                           "agent": profile, "resume": bool(resume)})
        system = native.instructions(self, name, session_id, agent_file, NOTE, executor_of=executor_of, agents=agents,
                                     cwd=cwd, lang=lang, minihub=minihub, uncommitted=uncommitted, bus=bus,
                                     liaison=liaison, spec=spec, spec_boss=spec_boss, project_rules=project_rules)
        choice = engines.parse(model)
        server = self.ensure_server(env, cwd)
        proc = Session(name, session_id, cwd, split_model(choice.model), system)
        store = native.Remember(self.state_dir, name, "opencode-sessions.json")
        known = store.get(session_id) if resume else None
        status, got = server.call("GET", f"/session/{known}", directory=cwd) if known else (404, None)
        if status == 200 and isinstance(got, dict) and got.get("id") == known:
            proc.oc = known
        else:
            body = {"title": name, **({"model": {"id": proc.model["modelID"], "providerID": proc.model["providerID"]}}
                                      if proc.model else {})}
            status, got = server.call("POST", "/session", body, directory=cwd)
            if status != 200 or not isinstance(got, dict) or not got.get("id"):
                raise RuntimeError(f"OpenCode: the server refused to create a session (HTTP {status})")
            proc.oc = got["id"]
            store.put(session_id, proc.oc)
        proc.pid = server.popen.pid
        self.procs[name] = proc
        self.note_prompt(name)
        self.free_since = None
        with self.lock:
            self.inbox.put((name, {"type": READY, "resume": bool(known and proc.oc == known), "cwd": cwd,
                                   "model": (choice.model or None)}, self.clock()))
        return "spawned"

    # --- output -----------------------------------------------------------------------------------------------------
    def _line(self, name, msg):
        proc = self.procs.get(name)
        kind = msg.get("type")
        if kind == RELEASED:
            if proc is not None:
                proc.reported = True
            return [("host.done", name, {"do": "release", "message": None, "attempt": None,
                                         **{k: v for k, v in msg.items() if k != "type"}})]
        if proc is None:
            return []
        if kind == READY:
            return [("session.started", name, {"session_id": proc.session_id,
                                              "source": "resume" if msg.get("resume") else "startup"}),
                    ("session.info", name, {"host": "opencode", "model": msg.get("model"), "mode": "bypassPermissions",
                                            "cwd": msg.get("cwd"), "effort": None, "version": None, "mcp": [],
                                            "plugins": [], "builtins": [], "backbone": []})]
        if kind == DOWN:
            return self._end(name, proc, "the server stopped in the middle of a turn") if proc.open else []
        if kind != EVENT or msg.get("proc") is not proc or proc.leaving:
            return []
        ev = msg["ev"]
        props = ev.get("properties") if isinstance(ev.get("properties"), dict) else {}
        what = ev.get("type")
        if what == "permission.asked":
            return self._deny_permission(name, proc, props)
        if what == "message.updated":
            info = props.get("info") or {}
            proc.roles[info.get("id")] = info.get("role")
            error = info.get("error")
            if info.get("role") == "assistant" and isinstance(error, dict):
                data = error.get("data") if isinstance(error.get("data"), dict) else {}
                proc.error = data.get("message") or error.get("name") or "error"
            return []
        if what == "message.part.updated":
            return self._part(name, proc, props.get("part") or {})
        if what == "session.error":
            error = props.get("error")
            data = error.get("data") if isinstance(error, dict) and isinstance(error.get("data"), dict) else {}
            proc.error = (data.get("message") or (error.get("name") if isinstance(error, dict) else error)
                          or "the session failed")
            return []
        if what == "session.idle" and proc.open:
            return self._end(name, proc, None)
        return []

    def _deny_permission(self, name, proc, props):
        """The host has no approval UI for OpenCode yet: refuse, never grant a permission implicitly."""
        request = props.get("id")
        if props.get("sessionID") != proc.oc or not proc.open:
            return []
        if isinstance(request, str) and request in proc.denied_permissions:
            return []
        proc.error = "permission requested but denied: approval is not supported by the hub's OpenCode host"
        if isinstance(request, str) and request:
            proc.denied_permissions.add(request)
            try:
                status, _ = self.server.call("POST", f"/permission/{urllib.request.quote(request, safe='')}/reply",
                                             {"reply": "reject"}, directory=proc.cwd)
                if 200 <= status < 300:
                    return []  # OpenCode ends the step; the usual idle event ends the turn
            except (OSError, ValueError):
                pass
        # No reply accepted: abort this session only, never stop the shared server.
        proc.error = "permission reply failed; OpenCode turn aborted"
        try:
            status, _ = self.server.call("POST", f"/session/{proc.oc}/abort", directory=proc.cwd)
            if 200 <= status < 300:
                return []
        except (OSError, ValueError):
            pass
        # The engine could not confirm an abort. Retire this host row rather than send another prompt to it.
        proc.leaving = proc.reported = True
        return self._end(name, proc, "permission reply and abort failed; the session was disconnected")

    def _part(self, name, proc, part):
        kind, pid = part.get("type"), part.get("id")
        if kind == "text" and proc.roles.get(part.get("messageID")) == "user":
            if pid in proc.said:
                return []
            proc.said.add(pid)
            from hooks.hub_hook import translate   # not at import: the hosts package imports without hooks/
            fact_kind, data = translate({"hook_event_name": "UserPromptSubmit", "prompt": part.get("text") or ""})
            return [(fact_kind, name, data)]
        if kind == "text" and (part.get("time") or {}).get("end") and pid not in proc.said:
            proc.said.add(pid)
            text = (part.get("text") or "").strip()
            if text:
                proc.texts.append(text)
                return [("session.said", name, {"text": text[:journal.TEXT_MAX]})]
        elif kind == "tool":
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            facts = []
            if pid not in proc.tools:
                proc.tools[pid] = part.get("callID") or pid
                facts.append(("turn.tool", name, {"id": proc.tools[pid], "name": str(part.get("tool") or "tool"),
                                                  "input": state.get("input") if isinstance(state.get("input"), dict)
                                                  else {}}))
            if state.get("status") in ("completed", "error") and not proc.tools.get(("done", pid)):
                proc.tools[("done", pid)] = True
                bad = state.get("status") == "error"
                out = state.get("error") if bad else state.get("output")
                facts.append(("turn.tool_result", name, {"id": proc.tools[pid], "error": bad,
                                                          "text": native.one_line(out or "", 1500)}))
            return facts
        elif kind == "step-finish":
            tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
            proc.tokens[0] += int(tokens.get("input") or 0)
            proc.tokens[1] += int(tokens.get("output") or 0)
        return []

    def _end(self, name, proc, why):
        """The turn is over: the result, or one error line; then the next waiting input goes."""
        failed = why or proc.error
        text = problem(failed) if failed else "\n\n".join(proc.texts)
        facts = [("turn.stopped", name, {}),
                 ("turn.result", name, {"text": text[:journal.TEXT_MAX], "subtype": "error_during_execution" if failed
                                        else "success", "is_error": bool(failed),
                                        "duration_ms": int((self.clock() - proc.began) * 1000), "turns": 1,
                                        "cost_usd": None, "tokens_in": proc.tokens[0], "tokens_out": proc.tokens[1]})]
        proc.open, proc.error, proc.texts, proc.tokens, proc.tools = False, None, [], [0, 0], {}
        self._flush(proc)
        return facts

    # --- input ------------------------------------------------------------------------------------------------------
    def type(self, name, text, message=None, attachments=(), **_):
        proc = self.procs.get(name)
        if not self.alive(name):
            raise RuntimeError("no process")
        if message and message in proc.sent:
            return "already sent"
        text = self.mod_input(name, text, message)
        if message:
            proc.sent.add(message)
        proc.backlog.append(text)
        self._flush(proc)
        return "sent"

    def _flush(self, proc):
        """One turn at a time: what came during a turn waits for its end (a turn per message, as the core counts them)."""
        while proc.backlog and not proc.open and not proc.leaving and self.server is not None and self.server.alive():
            text = proc.backlog.pop(0)
            body = {"parts": [{"type": "text", "text": text}], "system": proc.system,
                    **({"model": proc.model} if proc.model else {})}
            proc.open, proc.began = True, self.clock()
            status, _ = self.server.call("POST", f"/session/{proc.oc}/prompt_async", body, directory=proc.cwd)
            if status >= 300:
                proc.open = False
                proc.error = f"the server refused the message (HTTP {status})"
                with self.lock:
                    self.inbox.put((proc.name, {"type": DOWN, "server": self.server}, self.clock()))
                return

    def respond(self, name, request_id, response, **_):
        raise RuntimeError("no such request")   # OpenCode asks nothing through the host yet

    def interrupt(self, name, **_):
        proc = self.procs.get(name)
        if not self.alive(name):
            raise RuntimeError("no process")
        if proc.open:
            self.server.call("POST", f"/session/{proc.oc}/abort", directory=proc.cwd)
        return "interrupted"

    def compact(self, name, text=None, **_):
        raise RuntimeError("OpenCode has no compaction the hub can ask for")

    def recap(self, name, **_):
        raise RuntimeError("OpenCode has no recap the hub can ask for")

    def mcp_status(self, name, **_):
        return None

    def mcp_set(self, name, tools=(), live=(), **_):
        raise RuntimeError(MCP_UNSUPPORTED)

    def mcp_reconnect(self, name, server, **_):
        return None

    def mcp_login(self, name, server, attempt, **_):
        return None

    def mcp_callback(self, name, server, attempt, url, **_):
        return None

    def mcp_login_poll(self, name, server, attempt, **_):
        return None

    def resumable(self, name, sess):
        return bool(native.Remember(self.state_dir, name, "opencode-sessions.json").get(sess.get("session_id")))

    # --- the end ----------------------------------------------------------------------------------------------------
    def release(self, name, now=False, **_):
        """The session is let go: nothing to wait for (it has no process) — the turn is aborted, and the fact of the exit
        is queued at once."""
        proc = self.procs.get(name)
        if not proc:
            return "not running"
        if proc.leaving:
            return "released" if proc.reported else RELEASING
        if proc.open and self.server is not None and self.server.alive():
            self.server.call("POST", f"/session/{proc.oc}/abort", directory=proc.cwd)
        proc.leaving, proc.open, proc.backlog = True, False, []
        with self.lock:
            self.inbox.put((name, {"type": RELEASED, "result": "stopped" if now else "released", "after": 0.0,
                                   "pid": proc.pid}, self.clock()))
        return RELEASING

    def kill(self, name, **_):
        proc = self.procs.get(name)
        if proc:
            if proc.open and self.server is not None and self.server.alive():
                self.server.call("POST", f"/session/{proc.oc}/abort", directory=proc.cwd)
            proc.leaving, proc.reported, proc.open = True, True, False
        return "killed"

    def end_tree(self, name, **_):
        return None   # the engine's server holds its sessions' commands; nothing of this session is left to end

    def reap(self, pid, session_id):
        return False   # a server of an earlier life of hubd is not told apart by its command line: left alone

    def shutdown(self, wait=8.0, final=False):
        server, self.server = self.server, None
        if server is not None:
            server.stop()
        for proc in self.procs.values():
            proc.leaving, proc.reported, proc.open = True, True, False

    def kill_server(self):
        self.shutdown()
