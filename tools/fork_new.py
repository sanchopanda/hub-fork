"""A clean fork copy for development: no import of the personal hub (the owner's word, 08.12).

    python3 tools/fork_new.py <state folder> <settings folder> [--force]

What was in the state folder (an imported copy, an earlier clean one) is moved whole into `<state>/archive/<name>/` — nothing
is deleted — together with a copy of the old hub.json; the state folder is then a hub with no tasks, sessions, schedule,
directions or boards: an empty journal that carries the copy mark (the schedule runs dry, the core starts no work of its own,
core/schedule.dry), the hub's own session folder inside the state folder and a small hub.json with no personal paths, MCP
servers, projects or browsers. Sessions work in `<state>/workspaces/<name>`; tools/fork_up.sh starts the copy under a
sandbox that refuses writes anywhere else (tools/fork_guard.py). A copy that is already clean is left as it is (--force
archives it anyway). Refused while the copy runs.
"""
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # run as a script from tools/
from core import journal, reducer  # noqa: E402

KEEP = ("archive", "proof")        # stays where it is: the archive itself and the owner's screenshots
ALIVE_FRESH = 30                   # s: hubd touches hubd.alive every loop


def zone_name():
    """The machine's time zone as an IANA name (the page shows times in it); UTC when it cannot be told."""
    try:
        target = os.path.realpath("/etc/localtime")
        return target.split("zoneinfo/", 1)[1]
    except (IndexError, OSError):
        return "UTC"


def settings(state, tz):
    return {"title": "Fork dev",
            "hub": {"enabled": True, "name": "hub-core", "cwd": os.path.join(state, "hub-home")},
            "model": "codex/gpt-6.2-sol", "effort": "medium", "timezone": tz,
            "base": ["core:hub-base"], "hub_tools": ["core:hub-coordinator"],
            "setting_sources": "project,local", "connectors": False, "extensions": {}, "max_busy": 10,
            "modules": {"sources": [], "enabled": [], "paths": []}, "mcp": {},
            "executors": {"remove_after_hours": 24},
            "tailnet": {"enabled": False}, "push": {"enabled": False}, "update": {"enabled": False, "report": False}}


def running(state):
    try:
        return time.time() - os.path.getmtime(os.path.join(state, "hubd.alive")) < ALIVE_FRESH
    except OSError:
        return False


def clean(state):
    """Whether the state folder is already a clean copy of this tool (its journal's first event says so)."""
    try:
        with open(os.path.join(state, "journal.jsonl"), encoding="utf-8") as f:
            first = json.loads(f.readline())
        return (first.get("data") or {}).get("why") == "fork-new"
    except (OSError, ValueError):
        return False


def build(state, config, now=None, force=False):
    """-> {"archive": path or None, "state": …}. See the module doc."""
    now = time.time() if now is None else now
    state, config = os.path.abspath(state), os.path.abspath(config)
    if running(state):
        raise RuntimeError(f"{state} is running — stop the copy first (tools/fork_hub.sh stop)")
    if clean(state) and not force:
        return {"archive": None, "state": state}
    archive = None
    old = [n for n in os.listdir(state) if n not in KEEP] if os.path.isdir(state) else []
    if old:
        archive = os.path.join(state, "archive", "imported-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(now)))
        os.makedirs(archive)
        for name in old:
            os.rename(os.path.join(state, name), os.path.join(archive, name))
        old_cfg = os.path.join(config, "hub.json")
        if os.path.isfile(old_cfg):
            shutil.copy2(old_cfg, os.path.join(archive, "settings-hub.json"))
    os.makedirs(os.path.join(state, "logs"), exist_ok=True)
    os.makedirs(os.path.join(state, "hub-home"), exist_ok=True)
    os.makedirs(config, exist_ok=True)
    cfg = os.path.join(config, "hub.json")
    with open(cfg, "w", encoding="utf-8", newline="\n") as f:
        json.dump(settings(state, zone_name()), f, ensure_ascii=False, indent=2)
        f.write("\n")
    st = reducer.empty()
    st["copy"] = {"of": "", "made": now, "dry_schedule": True, "clean": True}
    j = journal.Journal(os.path.join(state, "journal.jsonl"))
    ev = j.append("core.snapshot", data={"why": "fork-new", "state": {k: v for k, v in st.items() if k != "seq"}}, ts=now)
    st["seq"] = ev["seq"]
    journal.save_state(state, st)
    return {"archive": archive, "state": state}


def main(argv):
    force = "--force" in argv
    args = [a for a in argv if a != "--force"]
    if len(args) != 2:
        print(__doc__)
        return 2
    got = build(args[0], args[1], force=force)
    print(f"clean copy ready in {got['state']}" + (f"; the old state is kept in {got['archive']}" if got["archive"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
