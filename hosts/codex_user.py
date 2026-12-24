"""Codex in the person's own folder (hub.json `codex.home`, core/codexcli.user_home) — the sign-in, the history and the
settings are theirs, as in their terminal; the hub writes none of that folder's settings, and a session of the hub gets
only what the hub gives it. Everything goes on the command line (`-c`) and into the thread's config:

- the core's hook and its trust (no hooks.json of the hub there);
- the person's own hooks (hooks.json and config.toml of the folder: source "user") switched off by their keys, and their
  `notify` program off;
- every MCP server Codex would take from that folder and the project (config/read of this very process, which starts
  none) switched off by name; a granted server whose name is taken there goes under another name — Codex merges the two
  tables otherwise (the person's env and arguments into the hub's server, or a config it refuses);
- CLAUDE.md as the project's instructions.

What Codex 0.179.0 and 0.180.0 do (probes with a fake Responses API, 2026-12-24): servers start when a thread opens,
not with the process; `-c` cannot name a server the launch folder does not have (the thread's config can); a reload
reads the files again and starts a server added since — the list is read anew before a reload. A server added in the
instant of a launch is the accepted gap.

A server that runs though not granted: config/read is asked again. The list differs from the one at the thread's
opening — the core raises the session anew, in the same conversation (session.mcp_changed), when it is free. The list
is the same (a built-in server, a layer config/read does not show, a Codex that ignores the switch-off) — a new process
would start it too: a line in the hub's log, the session goes on; Codex has no request that stops one server. A name a
new process did not take into its list does not restart the session a second time (proc.restarted).

Seam of the codex host: notice(proc, name, method, params) and response(proc, name, method, params, msg).
proc.granted — the thread's names of the hub's grants (None: not a process of the person's folder), proc.alias —
thread name -> the grant's name."""
import json
import sys

from hosts import codex_set

DOCS = 'project_doc_fallback_filenames=["CLAUDE.md"]'
TIMEOUT = 20


def process_args():
    """What every codex in the person's folder gets on its command line."""
    return ["-c", DOCS, "-c", "notify=[]"]


def toml(value):
    """A value as inline TOML: a `-c` value is one. JSON's strings are TOML's basic strings."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=False)}={toml(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(toml(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def core_hooks(trust_at=None):
    """(the core's hook as a thread config has it, its trust state); trust_at — codex_rules.flags_path."""
    from hosts import codex_rules
    events = codex_rules.hooks_json()["hooks"]
    return events, {k: {"trusted_hash": v} for k, v in codex_set.hook_trust(events, trust_at).items()}


def hook_flags(events, state):
    """`-c` of those hooks and that state. One `hooks.state` table: a second one would replace the first."""
    flags = [x for event, groups in events.items() if groups for x in ("-c", f"hooks.{event}={toml(groups)}")]
    return flags + ["-c", f"hooks.state={toml(state)}"]


def _data(answer, what):
    got = (answer or {}).get("result")
    if not isinstance(got, dict) or what not in got:
        why = ((answer or {}).get("error") or {}).get("message") or "no answer"
        raise RuntimeError(f"codex: {what} cannot be read: {why}")
    return got[what]


def servers(answer):
    """The names of the MCP servers of a config/read answer (the folder's and the project's)."""
    return sorted(_data(answer, "config").get("mcp_servers") or {})


def listed(answer):
    """The hook records of a hooks/list answer."""
    return [h for d in _data(answer, "data") or [] for h in d.get("hooks") or []]


def user_hooks(hooks):
    """The keys of the person's own hooks."""
    return sorted(h["key"] for h in hooks if h.get("source") == "user" and h.get("key"))


def core_listed(hooks, events=None):
    """Codex lists the core's hook of the command line as trusted."""
    events = events or core_hooks()[0]
    want = [h["command"] for groups in events.values() for g in groups for h in g["hooks"]]
    ours = [h for h in hooks or [] if h.get("source") == "sessionFlags" and h.get("command") in want]
    return bool(want) and len(ours) >= len(want) and all(h.get("trustStatus") == "trusted" for h in ours)


def overrides(configured, granted):
    """(the thread's mcp_servers, {the thread's name of a grant: the grant's name}): every configured server off, every
    grant under its own name unless a configured server has it."""
    out, alias = {}, {}
    for name, config in granted.items():
        at, n = name, 1
        while at in configured or at in out or at != name and at in granted:
            at, n = f"hub{n if n > 1 else ''}_{name}", n + 1
        out[at], alias[at] = config, name
    for name in configured:
        out[name] = {"enabled": False}
    return out, alias


def thread_config(config, configured, hook_keys, trust_at=None):
    """(the thread's config of a session in the person's folder, the alias of the grants): `config` is what the host
    gives a thread in the hub's folder (codex_set.thread_config, the mode's and the liaison's additions)."""
    events, _ = core_hooks(trust_at)
    theirs = {e: g for e, g in (config.get("hooks") or {}).items() if e != "state"}
    hooks = {**theirs, **{e: [*g, *theirs.get(e, [])] for e, g in events.items()}}
    state = {k: {"trusted_hash": v} for k, v in codex_set.hook_trust(hooks, trust_at).items()}
    state.update({k: {"enabled": False} for k in hook_keys})
    mcp, alias = overrides(configured, config.get("mcp_servers") or {})
    return {**config, "mcp_servers": mcp, "hooks": {**hooks, "state": state}, "notify": []}, alias


def command_flags(codex, env, cwd, trust_at=None):
    """`-c` for a codex run without a thread config of the hub's (`codex exec`, `codex resume`) in the person's folder,
    in cwd: their servers, hooks and plugins off (codex_set.args: a session's app-server gets those pins, the hub folder's
    runs have them in its config.toml), the core's hook on. The list comes from one app-server there; unread — an error,
    not a run with their servers."""
    from hosts import codex_rules
    got = codex_rules._rpc(codex, env, cwd, [("config/read", {"cwd": cwd}), ("hooks/list", {"cwds": [cwd]})], TIMEOUT)
    if got is None:
        raise RuntimeError("codex: app-server cannot be started")
    config, hooks = got[1]
    events, state = core_hooks(trust_at)
    state.update({k: {"enabled": False} for k in user_hooks(listed(hooks))})
    off = {name: {"enabled": False} for name in servers(config)}
    return [*process_args(), *codex_set.args(), *hook_flags(events, state),
            *(["-c", f"mcp_servers={toml(off)}"] if off else [])]


# --- what a running session's process reports ---------------------------------------------------------------------
def _say(name, text):
    print(f"codex: {name}: {text}", file=sys.stderr, flush=True)


def notice(proc, name, method, params):
    """A server the hub did not grant starts: the list is read anew (suspect)."""
    if method != "mcpServer/startupStatus/updated" or getattr(proc, "granted", None) is None:
        return []
    server = params.get("name")
    if params.get("status") != "starting" or not isinstance(server, str) or server in proc.granted:
        return []
    return suspect(proc, [server])


def suspect(proc, names):
    """Servers that run though not granted: config/read decides what comes of it (response). Once per name and
    process."""
    new = sorted(set(names) - proc.foreign)
    if new and proc.configured is not None:
        proc.foreign.update(new)
        proc.checks[proc.call("config/read", {"cwd": proc.start_params["cwd"]})] = new
    return []


def response(proc, name, method, params, msg):
    names = getattr(proc, "checks", {}).pop(msg.get("id"), None)
    if names is None:
        return None
    runs = f"MCP not granted runs ({', '.join(names)})"
    try:
        now = set(servers(msg))
    except RuntimeError as e:
        _say(name, f"{runs}; {e}; the session goes on")
        return []
    if now == proc.configured:
        _say(name, f"{runs}; the Codex folder's MCP list is as at the launch, a new process would start it too, and "
                   "Codex stops no single server: the session goes on")
    elif set(names) <= proc.restarted:
        _say(name, f"{runs}; a new process was given for it already and it runs again: the session goes on")
    else:
        proc.restarted.update(names)
        return changed(proc, name, names)
    return []


def changed(proc, name, names):
    """The folder's MCP list changed (names): the core raises the session anew once it is free."""
    proc.foreign.update(names)
    _say(name, f"MCP of the Codex folder changed ({', '.join(names)}) — the session gets a new process when free")
    return [("session.mcp_changed", name, {"servers": sorted(names)})]


def shown(proc, server):
    """The hub's name of a thread's server; None — not one the hub granted."""
    if getattr(proc, "granted", None) is None:
        return server
    return proc.alias.get(server)


def inside(proc, server):
    """The thread's name of the hub's server."""
    return next((at for at, name in getattr(proc, "alias", {}).items() if name == server), server)
