"""Antigravity host (the fork's third engine): a session host on `agy` — one long process per session speaking stream-json
both ways (`agy -p= --input-format stream-json --output-format stream-json`). A session whose model is `agy/<model>` goes
here (hosts/router.py). Nothing is translated into Claude Code's format: the engine's own events become the core's facts.

What agy says (agy 1.5.x, live probes; the lines of a turn):
- {"event": "init", "conversation_id", "init": {"model", "cwd", "tools": […]}} — once per process;
- {"event": "step_update", "step_update": {"step_index", "state": ACTIVE|DONE|ERROR, "step_type": user_input|agent_response|
  tool|checkpoint, "text_delta", "tool_info": {"name", "parameters", "output", "error"}, "usage"}};
- {"event": "result", "result": {"status": SUCCESS|ERROR|…, "response", "error", "duration_seconds", "usage" (cumulative)}}.
What the host says to the core: session.started and session.info at the launch; turn.started (the hook's fact, by the text
the owner sent) at the user_input step; session.said for every finished agent_response step; turn.tool / turn.tool_result
for tool steps; turn.stopped and turn.result at the result. An error — of the engine, of its sign-in, of its quota, or the
process gone — is one line in turn.result with is_error, once: the process is not raised again by the host.

The conversation continues across processes by `--conversation <id>`: a change of model between turns (the model id with
its level is the launch's --model) closes the process cleanly and starts the next one on the same conversation. The hub's
instructions go in front of the first message of a new conversation, long ones by agy's SessionStart hook (start_hook): agy
cuts the end of a long message off without a word (MESSAGE_MAX), and that is where the task stands. The ceiling of
live processes is `agy.max_sessions` in hub.json (default 5). The bans of a hub session (pkill…) are the PreToolUse hook hooks/agy_hook.py, declared in
`.agents/hooks.json` in the session's added directory. MCP: agy's own customizations stay as in a terminal; the hub's
set (base, the hub's own, grants, a plugin's servers, the project's .mcp.json) goes to agy's documented place —
`.agents/mcp_config.json` in a folder of the session given by `--add-dir` (mcp_workspace; agy 1.5.30 raises its servers
on a new conversation and with `--conversation` alike). A grant or a revoke mid-session takes effect at the next launch
(the core restarts the session after its turn, as with Codex). Not here yet (later stages): quota groups, hand-over
from another engine.
"""
import ast
import collections
import filecmp
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import platforms
from core import enginecatalog, engines, journal, perms
from hosts import codex_set, native
from hosts.common import existing_cwd
from hosts.streamjson import OOM_SESSION, RELEASED, StreamHost, StreamProcess, _close

READY = "agy.ready"      # the launch's own mark in the queue: the process is up (the host says session.started)
GONE = "agy.gone"        # the reader's mark after the process's last line: the exit code and the stderr tail
CUT = "agy.cut"          # the host's own mark: not all of what it had to say went to the model in the text itself
MAX_SESSIONS = 5
# What agy (1.6.2, a stand with a fake Gemini API) lets through to the model, in bytes of UTF-8, for every model and message:
# the text of one user message with agy's own wrapper (about 420 bytes), and one system message a hook injects. The rest is
# replaced by "<truncated N bytes>" without an event or an error. The whole request has no such limit.
MESSAGE_MAX, SYSTEM_MAX = 192_000, 49_152
MESSAGE_ROOM = MESSAGE_MAX - 4_000   # what the hub may write into one message: agy's wrapper grows with its notices
PART = SYSTEM_MAX - 1_152            # one part of the instructions, below agy's and our own wrapper
INSTRUCTIONS = "hub-instructions.md"  # the whole text of long instructions, in the session's folder
INLINE = 100_000                     # instructions up to this go in the first message, the rest of it is the task's
STDERR_KEEP = 20
NOTE = ("You work in Antigravity (agy) under the hub. The hub's commands (`hub send`, `hub task note`, `hub waiting`…) are in "
        "the shell; how to use them — the hub-base:hub skill. You do not have Claude Code's tools (AskUserQuestion, "
        "TaskStop, run_in_background) — read the rules about them as about your own counterparts; a question to the "
        "owner is the last thing of your answer.")
MODES = {"bypassPermissions": ["--dangerously-skip-permissions"], "plan": ["--mode", "plan"],
         "acceptEdits": ["--mode", "accept-edits"], "default": ["--mode", "accept-edits"], "auto": ["--mode", "auto"]}
AUTH = re.compile(r"authentication (failed|required)|please sign in|not (signed|logged) in|log in", re.I)
QUOTA = re.compile(r"resource_exhausted|\b429\b|quota|rate.?limit|too many requests|spend.?cap|credits?\b.{0,40}?"
                   r"(exhaust|insufficient|depleted)", re.I)
RESETS = re.compile(r"resets? in ([0-9hms ]+)", re.I)
BAD_MODEL = re.compile(r"invalid model selection|is not recognized as a known model", re.I)
NOT_FOUND = re.compile(
    r"conversation\s+[\"']?[^\s\"']+[\"']?\s+not found|\bNOT_FOUND\b.*\b404\b|"
    r"error_code[\"']?\s*:\s*404|Requested entity was not found", re.I
)


def problem(text, status=""):
    """One line for the feed: what happened, why, what to do (the engine's own words go through native.one_line)."""
    if AUTH.search(text):
        return "Antigravity: not signed in — run `agy` in a terminal and sign in, then send the message again"
    if QUOTA.search(text):
        when = RESETS.search(text)
        return "Antigravity: quota is used up" + (f", resets in {when.group(1).strip()}" if when else "") + \
            " — pick another model or wait"
    return "Antigravity: " + (native.one_line(text) or status.lower() or "the turn failed without a text")


def agy_names(servers):
    """agy (1.5.30) raises a server whose name has a character outside [A-Za-z0-9_-] (browser:laptop) and reads its
    tools/list, but shows the model none of its tools. Such a name becomes its underscored form, with a number added
    when a neighbour already has that name: the grant is not lost, and no other server is overridden."""
    out = {n: s for n, s in servers.items() if re.fullmatch(r"[A-Za-z0-9_-]+", n)}
    for n, s in servers.items():
        if n in out and out[n] is s:
            continue
        base = re.sub(r"[^A-Za-z0-9_-]", "_", n) or "mcp"
        name, i = base, 2
        while name in out:
            name, i = f"{base}_{i}", i + 1
        out[name] = s
    return out


HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "agy_hook.py")


def workspace_hooks(command=None):
    line = command or f'"{sys.executable}" "{HOOK}"'
    handler = {"type": "command", "command": line, "timeout": 10}
    return {"agents-hub": {"PreToolUse": [{"matcher": "*", "hooks": [handler]}]}}


def _guard_body(path):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    if ast.get_docstring(tree, clean=False) is not None:
        del tree.body[0]
    return ast.dump(tree)


def _same_legacy_hook(group, current):
    if group == current:
        return True
    try:
        command = group["PreToolUse"][0]["hooks"][0]["command"]
        if group != workspace_hooks(command)["agents-hub"]:
            return False
        match = re.fullmatch(r'"([^"]+)" "([^"]+)"', command)
        if not match:
            return False
        python, hook = match.groups()
        if not os.path.isabs(python) or not os.path.isabs(hook) or os.path.basename(hook) != "agy_hook.py":
            return False
        if not os.access(python, os.X_OK) or not filecmp.cmp(python, sys.executable, shallow=False):
            return False
        rules = os.path.join(os.path.dirname(hook), "deny_hint.py")
        current_rules = os.path.join(os.path.dirname(HOOK), "deny_hint.py")
        return filecmp.cmp(rules, current_rules, shallow=False) and _guard_body(hook) == _guard_body(HOOK)
    except (OSError, ValueError, SyntaxError, KeyError, IndexError, TypeError):
        return False


def session_hooks(env):
    """Reuse the legacy hook when it already runs this command. Agy loads both scopes independently."""
    want = workspace_hooks()
    home = env.get("USERPROFILE" if platforms.current.APP_OS == "windows" else "HOME")
    if not home:
        return want
    try:
        with open(os.path.join(home, ".gemini", "config", "hooks.json"), encoding="utf-8") as f:
            global_hooks = json.load(f)
    except (OSError, ValueError):
        return want
    if isinstance(global_hooks, dict) and _same_legacy_hook(global_hooks.get("agents-hub"), want["agents-hub"]):
        return {}
    return want


def write_text(path, text):
    """A file of the session for its owner only (0600), byte for byte as the text (the offsets named to the model are its)."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(text.encode("utf-8", "surrogatepass"))


def head(text, size):
    """The beginning of `text` that fits in `size` bytes of UTF-8: whole characters, up to a line end when one is near."""
    data = text.encode("utf-8", "surrogatepass")
    if len(data) <= size:
        return text
    while size > 0 and data[size] & 0xC0 == 0x80:   # not in the middle of a character
        size -= 1
    line = data.rfind(b"\n", 0, size) + 1
    return data[:line if line > size // 2 else size].decode("utf-8", "surrogatepass")


def parts(text, size=PART):
    out = []
    while text:
        out.append(head(text, size))
        text = text[len(out[-1]):]
    return out


def start_hook(settings, text):
    """Long instructions of a new conversation: agy's SessionStart hook injects them as system messages right after the first
    user message, once per conversation (a resumed one keeps them), with no turn of their own. The hook only prints a file
    agy reads as its answer (up to 1 MiB, or nothing is injected); its working folder is that of hooks.json.
    -> (its group, the number of parts)."""
    cut = parts(text)
    steps = [f'<hub-instructions part="{i} of {len(cut)}">\n{t}\n</hub-instructions>' for i, t in enumerate(cut, 1)]
    steps[-1] += "\n\nThe hub's instructions end here. Now do what the user's message above them asks."
    write_text(os.path.join(settings, "hub-start.json"),
               json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": t}} for t in steps]}, ensure_ascii=False))
    show = "type" if platforms.current.APP_OS == "windows" else "cat"
    return {"SessionStart": [{"type": "command", "command": f"{show} hub-start.json", "timeout": 30}]}, len(cut)


class AgyProcess(StreamProcess):
    def __init__(self, popen, session_id, model, effort, mode):
        super().__init__(popen)
        self.session_id = session_id
        self.model, self.effort, self.mode = model, effort, mode   # the choice the process runs: model, level
        self.conv = None            # the agy conversation id (init names it)
        self.fresh = True           # no conversation yet: the hub's instructions go with the first message
        self.instr = ""             # goes in front of a new conversation's first message: the instructions or where they are
        self.workspace = ""         # the session's own folder agy is given (mcp_workspace)
        self.injected = 0           # parts of the instructions the SessionStart hook still owes (agy says a step for each)
        self.texts = collections.deque()   # what was written to agy, waiting for its user_input step (the turn's start)
        self.backlog = []           # input while a turn runs: agy takes a turn per line, not an insertion
        self.open = False           # a turn is running (written, no result yet)
        self.said = {}              # step index -> text chunks of a running agent_response step
        self.tools = {}             # step index -> the tool call id handed to the core
        self.final = []             # the texts said in this turn: the turn's answer when the result carries none
        self.err = collections.deque(maxlen=STDERR_KEEP)
        self.started = 0.0          # when the turn began (the clock of the host)
        self.cum = {}               # the usage agy reported last (cumulative per process)
        self.interrupted = False
        self.log = None             # the session's stderr log of the process
        self.resumed = False        # launched with --conversation <id>
        self.retried_model = False  # already fell back to agy's default model without --model
        self.retried_resume = False # already fell back to a fresh conversation after 404/not-found
        self.current = None         # message text of the in-flight turn (for transparent recovery before any output)
        self.launch = None          # saved launch context (cwd, env, flags, text) for in-place recovery


class AgyHost(StreamHost):
    kind = "stream"   # for the core — like stream-json: the same actions
    compact_limit = None
    liaison_settings = None   # the bus liaison is Claude's alone (hosts/router.py sends it to the default host)

    def __init__(self, state_dir, agy=None, env=None, max_sessions=None):
        super().__init__(state_dir, env=env)
        self._fresh = True   # we assemble the instructions ourselves, `claude --help` is not needed
        self._agy = agy      # a command given (tests); None — enginecatalog.binary at every launch
        self.max_sessions = max_sessions

    # --- launch -----------------------------------------------------------------------------------------------------
    def agy(self):
        found = self._agy or enginecatalog.binary("agy")
        if not found:
            raise RuntimeError("Antigravity: agy is not installed — install it and sign in with `agy` in a terminal")
        return [found] if isinstance(found, str) else list(found)

    def limit(self):
        cfg = (self.hub_config() or {}).get("agy") if callable(getattr(self, "hub_config", None)) else None
        own = cfg.get("max_sessions") if isinstance(cfg, dict) else None
        return own if isinstance(own, int) and not isinstance(own, bool) and own > 0 else self.max_sessions or MAX_SESSIONS

    def argv(self, proc, resume_conv, log=None, workspace=None):
        cmd = self.agy() + ["-p=", "--input-format", "stream-json", "--output-format", "stream-json"]
        if resume_conv:
            cmd += ["--conversation", resume_conv]
        if workspace:   # every launch, new or resumed: the session's MCP (mcp_workspace)
            cmd += ["--add-dir", workspace]
        model = engines.agy_id(*proc.model) if isinstance(proc.model, tuple) else ""
        if model:
            cmd += ["--model", model]
        return cmd + MODES.get(proc.mode or "bypassPermissions", MODES["bypassPermissions"])

    def mcp_workspace(self, name, flags, env, start=None):
        """The session's own folder for agy's `--add-dir` with `.agents/mcp_config.json`: the MCP servers of the hub's
        set (the catalog's --mcp-config files, as Codex reads them: codex_set.flag_servers), ${NAME} expanded from the
        session's environment now (agy does not expand them). Written at every launch, an empty map without a grant: a
        conversation of agy remembers the folders of its earlier turns and raises their servers again, so a revoke is
        this same file rewritten. 0600: the servers' env may hold keys. `start` — the group of start_hook."""
        from core import catalog
        servers = agy_names(codex_set.flag_servers(flags, env))
        ws = os.path.join(self.state_dir, "sessions", name, "agy-ws")
        settings = os.path.join(ws, ".agents")
        os.makedirs(settings, exist_ok=True)
        catalog.write_private(os.path.join(settings, "mcp_config.json"), {"mcpServers": servers})
        catalog.write_private(os.path.join(settings, "hooks.json"),
                              {**session_hooks(env), **({"agents-hub-start": start} if start else {})})
        return ws

    def opening(self, name, text):
        """The instructions of a new conversation -> (what goes in front of its first message, the SessionStart group, its
        parts). Long ones go by the hook; they are also in a file the message names: agy goes on without a word when a hook
        fails."""
        size = len(text.encode("utf-8", "surrogatepass"))
        if size <= INLINE:
            return f"<hub-instructions>\n{text}\n</hub-instructions>" if text else "", None, 0
        ws = os.path.join(self.state_dir, "sessions", name, "agy-ws")
        os.makedirs(os.path.join(ws, ".agents"), exist_ok=True)
        path = os.path.join(ws, INSTRUCTIONS)
        write_text(path, text)
        group, count = start_hook(os.path.join(ws, ".agents"), text)
        return (f"<hub-instructions>\nThe hub's instructions for this session ({size} bytes) follow this message as {count} system "
                f"messages; obey them. If they are not there, read the file {path} to its end before you do anything "
                "else.\n</hub-instructions>"), group, count

    def spawn(self, name, session_id, resume=False, cwd=None, mode=None, tools=(), project="all", kind="work",
              profile=None, about=None, agents=(), effort=None, model=None, executor_of=None, lang=None,
              minihub=False, uncommitted=None, bus=None, ui_lang=None, liaison=False, spec=None, spec_boss=False, project_rules=None, **_):
        cwd = existing_cwd(cwd)
        if self.alive(name):
            return "already running"
        if name in self.procs:
            _close(self.procs.pop(name))
        live = [n for n in self.procs if self.alive(n)]
        if len(live) >= self.limit():
            raise RuntimeError(f"Antigravity: {len(live)} agy processes already run (agy.max_sessions in hub.json is "
                               f"{self.limit()}) — one of those sessions must finish first")
        self.end_orphans(name)
        agent_file = self.agent_file(profile, name, about, ui_lang) if profile else None
        env = native.environment(self, name, agent_file, {"cwd": cwd, "kind": kind, "model": model, "account": None,
                                                           "agent": profile, "resume": bool(resume)})
        choice = engines.parse(model)
        level = effort if effort in engines.caps("agy").efforts else choice.effort
        conv = native.Remember(self.state_dir, name, "agy-conversations.json")
        known = conv.get(session_id) if resume else None
        text = native.instructions(self, name, session_id, agent_file, NOTE, executor_of=executor_of, agents=agents,
                                   cwd=cwd, lang=lang, minihub=minihub, uncommitted=uncommitted, bus=bus,
                                   liaison=liaison, spec=spec, spec_boss=spec_boss, project_rules=project_rules)
        flags = self.tool_flags(name=name, tools=tools, kind=kind, cwd=cwd, project=project, effort=effort, model=None)
        opening, start, injected = ("", None, 0) if known else self.opening(name, text)
        workspace = self.mcp_workspace(name, flags, env, start)
        proc = AgyProcess(None, session_id, (choice.model, level), level, mode)
        proc.log = os.path.join(self.logs, f"{name}.stderr.log")
        proc.conv, proc.fresh, proc.instr = known, not known, opening
        proc.resumed = bool(known)
        proc.workspace, proc.injected = workspace, injected
        proc.launch = {"cwd": cwd, "env": env, "flags": flags, "text": text}
        cmd = self._start_proc(name, proc, known)
        self.procs[name] = proc
        self.note_prompt(name)
        self._put(name, {"type": READY, "resume": bool(known), "cwd": cwd, "model": cmd[cmd.index("--model") + 1]
                         if "--model" in cmd else "", "pid": proc.popen.pid})
        return "spawned"

    def _start_proc(self, name, proc, known):
        cmd = self.argv(proc, known, workspace=proc.workspace)
        popen = subprocess.Popen(platforms.current.below_hub(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                                 cwd=proc.launch["cwd"], env=proc.launch["env"],
                                 umask=perms.user_umask(), **platforms.current.background())
        platforms.current.oom_first(popen.pid, OOM_SESSION)
        proc.popen = popen
        proc.tree = platforms.current.session_tree(popen)
        import threading
        threading.Thread(target=self.reader(name, popen), daemon=True).start()
        threading.Thread(target=self._read_err, args=(proc, popen), daemon=True).start()
        return cmd

    def _restart_proc(self, name, proc, known):
        _close(proc)
        proc.err.clear()
        proc.said.clear()
        proc.tools.clear()
        proc.final.clear()
        if proc.current is not None:
            if proc.texts and proc.texts[-1] == proc.current:
                proc.texts.pop()
            proc.backlog.insert(0, proc.current)
            proc.current = None
        proc.open = False
        self._start_proc(name, proc, known)
        self._flush(name, proc)

    def _recover(self, name, proc, err_text):
        """Transparently recover from an unavailable --model (drop --model without changing the session's saved model)
        or a 404/not-found --conversation (forget the dead id and start fresh with hub instructions), once each."""
        if not proc.launch:
            return False
        if BAD_MODEL.search(err_text) and isinstance(proc.model, tuple) and proc.model[0] and not proc.retried_model \
                and not proc.final and not proc.tools:
            proc.retried_model = True
            proc.model = ("", None)
            self._restart_proc(name, proc, proc.conv if proc.resumed else None)
            return True
        if NOT_FOUND.search(err_text) and proc.resumed:
            native.Remember(self.state_dir, name, "agy-conversations.json").forget(proc.session_id)
            if not proc.retried_resume and not proc.final and not proc.tools:
                proc.retried_resume = True
                proc.resumed = False
                proc.conv = None
                proc.fresh = True
                opening, start, injected = self.opening(name, proc.launch["text"])
                proc.workspace = self.mcp_workspace(name, proc.launch["flags"], proc.launch["env"], start)
                proc.instr, proc.injected = opening, injected
                self._restart_proc(name, proc, None)
                return True
        return False

    # --- output -----------------------------------------------------------------------------------------------------
    def _put(self, name, msg):
        with self.lock:
            self.inbox.put((name, msg, self.clock()))

    def _read_err(self, proc, popen):
        """agy's stderr: the last lines for an error's words, all of it into the session's log file."""
        try:
            with open(proc.log, "a", encoding="utf-8") as log:
                for line in popen.stderr:
                    if proc.popen is popen:
                        proc.err.append(line.rstrip()[:300])
                    log.write(line)
                    log.flush()
        except (ValueError, OSError):
            pass
        finally:
            try:
                popen.stderr.close()
            except (ValueError, OSError):
                pass

    def reader(self, name, popen):
        def read():
            try:
                for line in popen.stdout:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        msg["_popen"] = popen
                        self._put(name, msg)
            except (ValueError, OSError):
                pass   # released: its channels are closed
            code = popen.wait()
            self._put(name, {"type": GONE, "popen": popen, "code": code})
        return read

    def _line(self, name, msg):
        if msg.get("type") == RELEASED:
            return super()._line(name, msg)
        proc = self.procs.get(name)
        if proc is None:
            return []
        if msg.get("type") == READY:
            return [("session.started", name, {"session_id": proc.session_id,
                                              "source": "resume" if msg.get("resume") else "startup"}),
                    ("session.info", name, {"host": "agy", "model": msg.get("model") or None, "mode": proc.mode or
                                            "bypassPermissions", "cwd": msg.get("cwd"), "effort": proc.effort or None,
                                            "version": None, "mcp": [], "plugins": [], "builtins": [], "backbone": []})]
        if msg.get("type") == GONE:
            return self._gone(name, proc, msg) if proc.popen is msg.get("popen") else []
        if msg.get("type") == CUT:
            return [("session.input_cut", name, {k: msg[k] for k in ("what", "bytes", "file")})]
        if msg.get("_popen") is not None and msg.get("_popen") is not proc.popen:
            return []
        kind = msg.get("event")
        body = msg.get(kind) if isinstance(kind, str) and isinstance(msg.get(kind), dict) else msg
        conv = msg.get("conversation_id") or body.get("conversation_id")
        if conv and conv != proc.conv:
            proc.conv = conv
            if not proc.fresh:
                self._remember(name, proc)
        if kind == "step_update":
            return self._step(name, proc, body)
        if kind == "result":
            return self._result(name, proc, body)
        return []

    def _remember(self, name, proc):
        """The conversation to go on with after a restart. Only once it has a message: agy names it at its start, and one
        remembered without a message would go on without the hub's instructions."""
        if proc.conv:
            native.Remember(self.state_dir, name, "agy-conversations.json").put(proc.session_id, proc.conv)

    def _step(self, name, proc, ev):
        idx, state, stype = ev.get("step_index", 0), ev.get("state"), ev.get("step_type")
        facts = []
        if stype == "system_message" and state == "DONE":
            proc.injected = max(0, proc.injected - 1)
        elif stype in ("agent_response", "tool") and proc.injected:   # the model answers, and not all the parts were there
            proc.injected = 0
            path = os.path.join(proc.workspace, INSTRUCTIONS)
            facts.append(("session.input_cut", name, {"what": "instructions", "bytes": os.path.getsize(path), "file": path}))
        if stype == "user_input" and state == "DONE" and proc.texts:
            from hooks.hub_hook import translate   # not at import: the hosts package imports without hooks/
            kind, data = translate({"hook_event_name": "UserPromptSubmit", "prompt": proc.texts.popleft()})
            facts.append((kind, name, data))
        elif stype == "agent_response":
            if ev.get("text_delta"):
                proc.said.setdefault(idx, []).append(str(ev["text_delta"]))
            if state == "DONE":
                text = "".join(proc.said.pop(idx, [])).strip()
                if text:
                    proc.final.append(text)
                    facts.append(("session.said", name, {"text": text[:journal.TEXT_MAX]}))
        elif stype == "tool":
            info = ev.get("tool_info") if isinstance(ev.get("tool_info"), dict) else {}
            if idx not in proc.tools:
                proc.tools[idx] = f"agy-{proc.conv or 'c'}-{idx}"
                params = info.get("parameters")
                facts.append(("turn.tool", name, {"id": proc.tools[idx], "name": str(info.get("name") or ev.get("tool_name")
                                                                                     or "tool"),
                                                  "input": params if isinstance(params, dict) else {"value": params}}))
            if state in ("DONE", "ERROR") and not proc.tools.get(("done", idx)):
                proc.tools[("done", idx)] = True
                err = info.get("error")
                out = (err.get("message") if isinstance(err, dict) else err) if err else info.get("output")
                facts.append(("turn.tool_result", name, {"id": proc.tools[idx], "error": bool(err) or state == "ERROR",
                                                          "text": native.one_line(out if isinstance(out, str) else json.dumps(out), 1500)
                                                          if out is not None else ""}))
        if ev.get("usage"):
            proc.last_usage = ev["usage"]
        return facts

    def _result(self, name, proc, ev):
        status = str(ev.get("status") or "").upper()
        ok = status in ("SUCCESS", "") and not ev.get("error")
        response = ev.get("response") if isinstance(ev.get("response"), str) else ""
        error = ev.get("error")
        error = error.get("message") if isinstance(error, dict) else (error if isinstance(error, str) else "")
        if not ok and self._recover(name, proc, error + " " + " ".join(proc.err)):
            return []
        usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
        used = {k: max(0, int(usage.get(k) or 0) - int(proc.cum.get(k) or 0)) for k in ("input_tokens", "output_tokens")}
        proc.cum = usage
        text = response.strip() or "\n\n".join(proc.final) if ok else problem(error + " " + " ".join(proc.err), status)
        facts = [("turn.stopped", name, {}),
                 ("turn.result", name, {"text": text[:journal.TEXT_MAX], "subtype": "success" if ok else "error_during_execution",
                                        "is_error": not ok,
                                        "duration_ms": int((self.clock() - proc.started) * 1000), "turns": 1,   # agy's duration is cumulative
                                        "cost_usd": None, "tokens_in": used["input_tokens"],
                                        "tokens_out": used["output_tokens"],
                                        **({"context": usage["input_tokens"]} if usage.get("input_tokens") else {})})]
        self._turn_over(name, proc)
        return facts

    def _turn_over(self, name, proc):
        proc.open, proc.said, proc.final = False, {}, []
        proc.current = None
        proc.tools = {}
        self._flush(name, proc)

    def _gone(self, name, proc, msg):
        """The process is gone: an open turn ends with one error line (the engine's own words, the exit code); the host
        does not raise it again — the core does, at the next message, with the conversation."""
        why = " ".join(proc.err) or f"the process exited with code {msg.get('code')}"
        if not proc.interrupted and self._recover(name, proc, why):
            return []
        if not proc.open:
            return []
        text = "Antigravity: interrupted" if proc.interrupted else problem(why, f"exit {msg.get('code')}")
        self._turn_over(name, proc)
        return [("turn.stopped", name, {}),
                ("turn.result", name, {"text": text, "subtype": "error_during_execution", "is_error": True,
                                       "duration_ms": int((self.clock() - proc.started) * 1000), "turns": 1, "cost_usd": None,
                                       "tokens_in": 0, "tokens_out": 0})]

    # --- input ------------------------------------------------------------------------------------------------------
    def type(self, name, text, message=None, attachments=(), **_):
        proc = self.procs.get(name)
        if proc is not None and not self.alive(name):
            self._recover(name, proc, " ".join(proc.err))
        if not self.alive(name):
            raise RuntimeError("no process")
        if message and message in proc.sent:
            return "already sent"
        text = self.mod_input(name, text, message)
        if message:
            proc.sent.add(message)
        proc.backlog.append(text)
        self._flush(name, proc)
        return "sent"

    def _fit(self, name, proc, text, room):
        """A message agy passes to the model whole. A longer one goes into a file of the session's folder; the model gets its
        beginning, the place where it stops and the file (agy's read_file takes a byte offset), the feed a line."""
        size = len(text.encode("utf-8", "surrogatepass"))
        if size <= room:
            return text
        fd, path = tempfile.mkstemp(dir=proc.workspace, prefix="message-", suffix=".md")
        os.close(fd)
        write_text(path, text)
        above = head(text, room - 2_000)
        at = len(above.encode("utf-8", "surrogatepass"))
        self._put(name, {"type": CUT, "what": "message", "bytes": size, "file": path})
        return (f"{above}\n\n[hub] The message above is not complete: it is {size} bytes long, and Antigravity passes at most "
                f"{MESSAGE_MAX} bytes of one message to the model. You have its first {at} bytes. The whole message is in the "
                f"file {path}. Before you act on it, read the rest of it: read_file with this Path and ByteOffset={at}, then "
                "on to the end of the file.")

    def _flush(self, name, proc):
        """One turn at a time: agy takes a turn per line. What came during a turn waits for its result."""
        while proc.backlog and not proc.open and proc.popen.poll() is None:
            text = proc.backlog.pop(0)
            proc.texts.append(text)
            # the first message of a new conversation carries the hub's instructions (or says where they are)
            front = proc.instr + "\n\n" if proc.fresh and proc.instr else ""
            sent = front + self._fit(name, proc, text, MESSAGE_ROOM - len(front.encode("utf-8", "surrogatepass")))
            if proc.fresh:
                proc.fresh = False
                self._remember(name, proc)
            proc.open, proc.started, proc.final = True, self.clock(), []
            proc.current = text
            proc.write({"event": "user", "message": {"content": sent}})

    def respond(self, name, request_id, response, **_):
        raise RuntimeError("no such request")   # agy asks nothing through the host yet

    def interrupt(self, name, **_):
        """agy has no interrupt message: SIGINT ends the process (its turn ends with an error "interrupted"); the next
        message of the session raises it again on the same conversation."""
        proc = self.procs.get(name)
        if not self.alive(name):
            raise RuntimeError("no process")
        if proc.open:
            proc.interrupted = True
            try:
                platforms.current.interrupt_process(proc.popen)
            except OSError:
                pass
        return "interrupted"

    def compact(self, name, text=None, **_):
        raise RuntimeError("agy has no compaction the hub can ask for")

    def recap(self, name, **_):
        raise RuntimeError("agy has no recap the hub can ask for")

    def mcp_status(self, name, **_):
        return "unsupported"

    def mcp_set(self, name, tools=(), live=(), **_):
        return "unsupported"   # never inherit Claude's mcp_set_servers control request

    def mcp_reconnect(self, name, server, **_):
        return "unsupported"

    def mcp_login(self, name, server, attempt, **_):
        return "unsupported"

    def mcp_callback(self, name, server, attempt, url, **_):
        return "unsupported"

    def mcp_login_poll(self, name, server, attempt, **_):
        return "unsupported"

    def resumable(self, name, sess):
        return bool(native.Remember(self.state_dir, name, "agy-conversations.json").get(sess.get("session_id")))


