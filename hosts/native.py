"""What the hosts of the native engines (agy, opencode) share: the launch environment, the instructions text, a stored map
of the engine's own conversation ids, and the one-line errors.

The hosts are StreamHosts, as CodexHost is: the process table, release, kill, orphans and the queue of facts are the
StreamHost's. A host of an engine adds its own launch, its own parsing of the engine's output into the core's facts
(session.started, turn.started, session.said, turn.tool, turn.tool_result, turn.stopped, turn.result) and its own input.
"""
import json
import os
import re

import platforms

# Claude Code's sign-in and gateway are not for another engine: the token would go to a foreign process and its steps
CLAUDE_ENV = ("CLAUDE", "ANTHROPIC", "HUB_ACCOUNT", "HUB_REAL_CLAUDE", "HUB_NESTED", "HUB_OWNER_CLAUDE", "MCP_TIMEOUT")
SECRET = re.compile(r"(?i)(key|token|secret|password|authorization)[\"'=: ]+[A-Za-z0-9_\-./+=]{12,}")


def environment(host, name, agent_file, info):
    """The process environment of a session on a native engine: the owner's, the hub's variables (HUB_SESSION and the
    like), the modules' launch.env — without Claude's sign-in, gateway and wrapper, with this hub's own `hub` first in PATH."""
    from core import modlaunch
    added = modlaunch.adds(host.modules, {"session": name, **info}) if host.modules else []
    host.note_missing(name, modlaunch.missing(host.modules, added) if host.modules else [])
    env = {k: v for k, v in host._launch_env(name, None, agent_file, added).items() if not k.startswith(CLAUDE_ENV)}
    folder, extra = platforms.current.own_hub(host.state_dir)   # this hub's `hub` first (windows.own_hub)
    if folder:
        env.update(extra, PATH=folder + os.pathsep + env.get("PATH", ""))
    return env


def instructions(host, name, session_id, agent_file, note, **kw):
    """The core's suffix (what claude gets: language, rules, the agent list, mini-hub…) + the agent's own CLAUDE.md + the
    engine's own line: what a native engine reads once, at the start of a conversation."""
    from hosts.streamjson import SKILLS, SKILLS_CODEX
    cmd = host.command(name, session_id, agent_file=agent_file, **kw)
    text = ""
    for i, a in enumerate(cmd[:-1]):
        if a == "--append-system-prompt-file":
            with open(cmd[i + 1], encoding="utf-8") as f:
                text = f.read()
        elif a == "--append-system-prompt":
            text = cmd[i + 1]
    text = text.replace(SKILLS, SKILLS_CODEX)   # no Skill tool outside Claude Code: read the SKILL.md
    return (text.rstrip() + "\n\n" + note).strip()


class Remember:
    """The engine's own conversation of a hub session: the hub's session id -> the engine's id (an agy conversation, an
    OpenCode session). One small file per session, written whole and replaced."""

    def __init__(self, state_dir, name, file):
        self.path = os.path.join(state_dir, "sessions", name, file)

    def get(self, session_id):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f).get(session_id)
        except (OSError, ValueError, AttributeError):
            return None

    def put(self, session_id, value):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        try:
            with open(self.path, encoding="utf-8") as f:
                known = json.load(f)
        except (OSError, ValueError):
            known = {}
        known = known if isinstance(known, dict) else {}
        known[session_id] = value
        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(known, f)
        os.replace(self.path + ".tmp", self.path)

    def forget(self, session_id):
        try:
            with open(self.path, encoding="utf-8") as f:
                known = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(known, dict) or session_id not in known:
            return
        known.pop(session_id, None)
        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(known, f)
        os.replace(self.path + ".tmp", self.path)


def one_line(text, limit=300):
    """An error as one line of the feed: no secrets that look like keys, no line breaks, cut."""
    return SECRET.sub(r"\1=…", " ".join(str(text).split()))[:limit]
