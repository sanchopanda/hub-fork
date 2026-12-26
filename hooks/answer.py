"""What the guards of one kind of session share (liaison_guard, spec_guard; hosts/common.write_hook_settings puts them
on the tool calls): the call read from Claude Code and the answer to it. No objection — silence and exit 0, an
objection — a deny with its reason; no answer of the guard's own (an exception, LIMIT s gone) — exit 2 with a word on
stderr, a refusal for Claude Code too. Stdlib only: a guard imports it before the hub's code."""
import json
import os
import sys
import threading

LIMIT = 120   # s from the guard's start: an import on a loaded computer takes tens of them
NO_ANSWER = ("The hub's guard of this session did not answer ({why}) — the call was not run. Retry; the refusal repeats — "
             "tell whoever raised you or the hub.")


def _none(why, *args):
    try:
        print(NO_ANSWER.format(why=why.format(*args)), file=sys.stderr, flush=True)
    finally:
        os._exit(2)


def arm():
    """The first thing a guard run as a program does: from here on it ends with an answer."""
    sys.excepthook = lambda kind, e, tb: _none("{0.__name__}: {1}", kind, e)
    late = threading.Timer(LIMIT, _none, ("{} s", LIMIT))
    late.daemon = True
    late.start()


def give(reason):
    """Answers one call: reason(tool, tool_input, hook) -> None or the refusal's text."""
    hook = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    tool, tool_input = hook["tool_name"], hook.get("tool_input") or {}
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        raise TypeError("not a tool call")
    why = reason(tool, tool_input, hook)
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}), flush=True)
