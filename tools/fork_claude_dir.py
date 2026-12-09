#!/usr/bin/env python3
"""The Claude sign-in folder the fork copy's sandbox is opened for: the copy's setting `claude_config_dir` (hub.json, set on the
page in Settings → Sessions). Prints the absolute folder, or nothing for the machine's own sign-in (~/.claude, ~/.claude.json).

FORK_CLAUDE_CONFIG_DIR is only the first value: it goes into hub.json when the setting is not there yet (a copy never set up),
and never again — a value or an empty one the owner chose on the page stays.

    fork_claude_dir.py <the copy's settings folder>
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import catalog  # noqa: E402


def main(argv):
    if len(argv) != 1:
        print(__doc__)
        return 2
    path = os.path.join(argv[0], "hub.json")
    try:
        cfg = catalog.read_settings(path)
    except (OSError, ValueError):
        cfg = {}
    first = os.environ.get("FORK_CLAUDE_CONFIG_DIR", "").strip()
    if first and isinstance(cfg, dict) and "claude_config_dir" not in cfg:
        cfg["claude_config_dir"] = first
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    want = cfg.get("claude_config_dir") if isinstance(cfg, dict) else None
    want = os.path.expanduser(want.strip()) if isinstance(want, str) else ""
    if want and os.path.isabs(want):
        want = os.path.abspath(want)
        if os.path.realpath(want) != os.path.realpath(os.path.expanduser("~/.claude")):   # that one is the default sign-in
            print(want)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
