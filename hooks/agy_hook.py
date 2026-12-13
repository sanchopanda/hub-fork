#!/usr/bin/env python3
"""PreToolUse hook of Antigravity (agy) for a hub session: the same bans as the Claude and Codex sessions have.

agy calls it with {"toolCall": {"name", "args"}, "conversationId", …} on stdin (the hooks file ~/.gemini/config/hooks.json, which the
Antigravity host fills, hosts/agy.connect_hook) and takes {"decision": "deny", "reason": …} on stdout as a refusal; no output is a
pass. The rules are not written here: a shell call (agy's `run_command`, its line is `CommandLine`) goes to hooks/deny_hint.reason
as Claude's Bash call does — pkill and killall, a kill of the hub's own pid, a backtick in `hub send "…"` — so a rule changed there holds
on every engine.

Only a hub session is held: HUB_SESSION is in its environment. The owner's own `agy` in a terminal has none and passes. A failure of
the hook is a pass (agy goes on): the refusal is the hook's word, not its absence.
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHELL = ("run_command",)   # agy's shell tool


def command_of(body):
    """The shell line of the call, or None when the call is not a shell call. Also the older field names (tool_name, tool_input)."""
    call = body.get("toolCall") if isinstance(body.get("toolCall"), dict) else {}
    name = str(call.get("name") or body.get("tool_name") or body.get("toolName") or "").lower()
    args = call.get("args") if isinstance(call.get("args"), dict) else (body.get("tool_input") if isinstance(body.get("tool_input"), dict) else {})
    if name not in SHELL and name != "bash":
        return None
    line = args.get("CommandLine") if args.get("CommandLine") is not None else args.get("command")
    return line if isinstance(line, str) else None


def main():
    if not os.environ.get("HUB_SESSION"):
        return
    try:
        body = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        command = command_of(body) if isinstance(body, dict) else None
        if command is None:
            return
        sys.path.insert(0, REPO)
        from hooks import deny_hint
        why = deny_hint.reason({"command": command}, "Bash", body.get("cwd"), [])
    except Exception:  # noqa: BLE001 — a failure of the hook is a pass: agy goes on
        return
    if why:
        print(json.dumps({"decision": "deny", "reason": why}), flush=True)


if __name__ == "__main__":
    main()
