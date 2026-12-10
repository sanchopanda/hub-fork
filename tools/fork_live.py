"""The fork as the real hub (the owner's word, 10.12): the hub that lives in a state folder takes over from the hub that ran there.

    python3 tools/fork_live.py plan    <state> <config> [--code <folder>] [--python <program>]
    python3 tools/fork_live.py config  <config>                   hub.json without the extensions the fork does not carry
    python3 tools/fork_live.py plist   <state> <config> --code <folder> --python <program> [--out <file>]
    python3 tools/fork_live.py wrappers <state> <config> --code <folder> --python <program>
    python3 tools/fork_live.py agyhooks [<hooks.json>]            take the old Antigravity extension's guard out of agy's hooks

A fork *copy* (tools/fork_up.sh) is the other way round: a sandbox, `HUB_ISOLATED`, a copy mark in the state that makes the
schedule run dry (core/schedule.dry) and the core start no work of its own (daemon.COPY_SKIPS). None of it belongs to a real
hub: its state carries no copy mark, its service sets no `HUB_ISOLATED` and runs under no sandbox. `check` refuses a state
that is a copy. Nothing is moved, copied or deleted here: the state folder stays where it is (its journal, sessions, schedule,
sign-ins, work folders), only the code and the hub's settings change.

Everything that touches the machine (stop the old service, write the plist, load it) is a step of the person doing the
switch; this file makes the pieces and checks them (tests/test_fork_live.py)."""
import json
import os
import plistlib
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # run as a script from tools/

LABEL = "com.hub-personal"          # the service keeps its label: the wrappers and the bundle (Login Items) know it
BUNDLE = "com.hub-personal"
# settings of the extensions the fork does not carry; the core's own keys (mcp, browsers, executors, rules, projects…) stay
DROP_KEYS = ("antigravity", "daybudget", "engines", "kitchen-events", "model_menu")
# modules and extensions that are not carried: their jobs and settings go
EXTENSIONS = ("engines", "limitwarn", "models", "orca-tab", "conduit-share", "telegram-out", "model-buttons", "antigravity",
              "work-progress", "trusted-task-relay", "kitchen-events", "executor-follow", "lan-gate", "open-external",
              "claude-app")
RUNTIME_BINS = ("runtime/node/bin", "runtime/gh/bin", "runtime/ffmpeg/bin")   # the packaged environment's programs, as app/start.py


def prepare_config(cfg):
    """hub.json for the fork as the real hub -> (new settings, what was taken out). Pure: the caller writes the file."""
    new = json.loads(json.dumps(cfg or {}))
    gone = []
    for key in DROP_KEYS:
        if key in new:
            del new[key]
            gone.append(key)
    mods = new.get("modules") if isinstance(new.get("modules"), dict) else {}
    if mods.get("enabled") or mods.get("paths") or mods.get("core_write"):
        gone.append("modules: " + ", ".join(mods.get("enabled") or []))
    new["modules"] = {"sources": [], "enabled": [], "paths": [], "core_write": []}
    exts = new.get("extensions") if isinstance(new.get("extensions"), dict) else {}
    if exts:
        gone.append("extensions: " + ", ".join(sorted(exts)))
    new["extensions"] = {}
    # the code is a checkout of the fork: nothing updates it from the shared repository, nothing reports out of it
    new["update"] = {**(new.get("update") if isinstance(new.get("update"), dict) else {}), "enabled": False, "report": False}
    return new, gone


def extension_jobs(state):
    """The active or paused schedule jobs whose command runs a module or an extension that is not carried -> [(id, command)]."""
    out = []
    for job in ((state or {}).get("schedule") or {}).values():
        if job.get("state") not in ("active", "paused"):
            continue
        command = job.get("command") or ""
        if any(f"/ext/{name}/" in command or f"/hub-ext/{name}/" in command for name in EXTENSIONS):
            out.append((job.get("id"), command))
    return sorted(out)


GUARD = "agy_guard.py"   # the PreToolUse guard of the old Antigravity extension (ext/antigravity)


def drop_agy_guard(hooks):
    """agy's hooks (~/.gemini/config/hooks.json) without the guard of the old Antigravity extension -> (new hooks, [commands taken
    out]). agy runs the hooks of that file for every session of the machine; the guard knows only the conversations of the
    extension's own bridge, so beside the fork's host it denied every tool call of a hub session. The other hooks stay. Pure."""
    gone, new = [], {}
    for name, events in (hooks or {}).items():
        kept_events = {}
        for event, groups in (events if isinstance(events, dict) else {}).items():
            kept_groups = []
            for group in groups if isinstance(groups, list) else []:
                inner = group.get("hooks") if isinstance(group, dict) and isinstance(group.get("hooks"), list) else None
                if inner is None:   # a hook written without a group (Orca's PreInvocation): one command
                    if GUARD in str((group or {}).get("command") if isinstance(group, dict) else ""):
                        gone.append(group["command"])
                        continue
                    kept_groups.append(group)
                    continue
                keep = [h for h in inner if GUARD not in str(h.get("command") if isinstance(h, dict) else "")]
                gone += [h["command"] for h in inner if h not in keep]
                if keep:
                    kept_groups.append({**group, "hooks": keep})
            if kept_groups:
                kept_events[event] = kept_groups
        if kept_events:
            new[name] = kept_events
    return new, gone


def check(state, state_dir):
    """What stops the fork from taking this state as a real hub -> [reason]."""
    problems = []
    if (state or {}).get("copy") is not None:
        problems.append("the state carries a copy mark (a fork copy: its schedule runs dry) — a real hub has none")
    if not os.path.isfile(os.path.join(state_dir, "journal.jsonl")):
        problems.append(f"{state_dir} has no journal.jsonl")
    return problems


def service_path(state, home=None):
    """PATH of the service, as the packaged start (app/start.py) makes it: the hub's own bin and the environment's programs first."""
    home = home or os.path.expanduser("~")
    app = os.path.join(state, "app")
    first = [os.path.join(state, "bin")] + [os.path.join(app, b) for b in RUNTIME_BINS if os.path.isdir(os.path.join(app, b))]
    rest = [os.path.join(home, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return os.pathsep.join(first + rest)


def environment(state, config, ports=(8797, 8798), home=None):
    """The service's environment. Nothing of the copy's: no HUB_ISOLATED, no sandbox, no variable that forces an engine."""
    return {
        "HUB_STATE_DIR": state,
        "HUB_CONFIG_DIR": config,
        "HUB_WEB_PORT": str(ports[0]),
        "HUB_FILES_PORT": str(ports[1]),
        "HUB_SERVICE": f"launchctl bootout gui/$(id -u)/{LABEL}",
        "HUB_SERVICE_INTERACTIVE": "1",
        "HUB_NO_REPORT": "1",
        "HUB_NO_STATS": "1",
        "PATH": service_path(state, home),
    }


def plist_dict(state, config, code, python, ports=(8797, 8798), home=None):
    """The launchd job of the real hub: through the app bundle of the old service (its identity keeps the macOS permissions the
    owner gave it), the fork's hub-up under the given Python, the state's own log."""
    launcher = os.path.join(state, "Agents Hub.app", "Contents", "MacOS", "Agents Hub")
    log = os.path.join(state, "logs", "hub-up.log")
    return {
        "AssociatedBundleIdentifiers": [BUNDLE],
        "EnvironmentVariables": environment(state, config, ports, home),
        "ExitTimeOut": 75,
        "KeepAlive": True,
        "Label": LABEL,
        "ProcessType": "Interactive",
        "ProgramArguments": [launcher, python, "-B", os.path.join(code, "bin", "hub-up")],
        "RunAtLoad": True,
        "StandardErrorPath": log,
        "StandardOutPath": log,
        "WorkingDirectory": state,
    }


def plist_bytes(*args, **kw):
    return plistlib.dumps(plist_dict(*args, **kw), sort_keys=True)


def _sh(value):
    return "'" + str(value).replace("'", "'\\''") + "'"


def wrapper(kind, state, config, code, python, ports=(8797, 8798)):
    """A shell wrapper: `hub` (the one in <state>/bin that sessions have first in PATH), `hub-personal` and `hub-telegram-personal`
    (in ~/.local/bin) — the same state and ports, the fork's program."""
    program = {"hub": "hub", "hub-personal": "hub", "hub-telegram-personal": "hub-telegram"}[kind]
    env = (f"HUB_STATE_DIR={_sh(state)} HUB_CONFIG_DIR={_sh(config)} HUB_WEB_PORT={ports[0]} HUB_FILES_PORT={ports[1]}")
    return f"#!/bin/sh\n# the fork as the real hub of this state (tools/fork_live.py)\n{env} exec {_sh(python)} {_sh(os.path.join(code, 'bin', program))} \"$@\"\n"


def write_wrapper(path, text):
    """Write a wrapper, the old file kept beside it once as .bak-pre-fork."""
    if os.path.exists(path) and not os.path.exists(path + ".bak-pre-fork"):
        shutil.copy2(path, path + ".bak-pre-fork")
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o755)
    os.replace(tmp, path)


def write_config(path, cfg):
    """hub.json written whole (atomically), the old one kept beside it once as .bak-pre-fork."""
    backup = path + ".bak-pre-fork"
    if os.path.exists(path) and not os.path.exists(backup):
        shutil.copy2(path, backup)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _load_state(state_dir):
    from core import journal
    return journal.load_state(state_dir)


def _arg(argv, flag, default=None):
    return argv[argv.index(flag) + 1] if flag in argv else default


def main(argv):
    if argv and argv[0] == "agyhooks":
        path = argv[1] if len(argv) > 1 else os.path.join(os.path.expanduser("~"), ".gemini", "config", "hooks.json")
        with open(path, encoding="utf-8") as f:
            hooks = json.load(f)
        new, gone = drop_agy_guard(hooks)
        if gone:
            write_config(path, new)
        print(f"{path}: " + (f"taken out {len(gone)} hook(s) of the old extension's guard" if gone else "nothing to take out"))
        return 0
    if len(argv) < 2 or argv[0] not in ("plan", "config", "plist", "wrappers"):
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "config":
        path = os.path.join(argv[1], "hub.json") if os.path.isdir(argv[1]) else argv[1]
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        new, gone = prepare_config(cfg)
        write_config(path, new)
        print("hub.json written; taken out: " + ("; ".join(gone) or "nothing"))
        return 0
    state_dir, config_dir = argv[1], argv[2]
    code = _arg(argv, "--code", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    python = _arg(argv, "--python", sys.executable)
    if cmd == "plan":
        st = _load_state(state_dir)
        problems = check(st, state_dir)
        with open(os.path.join(config_dir, "hub.json"), encoding="utf-8") as f:
            _, gone = prepare_config(json.load(f))
        print(f"state: {state_dir} (seq {st.get('seq')}, sessions {len(st.get('sessions') or {})}, jobs {len(st.get('schedule') or {})})")
        print("refused: " + "; ".join(problems) if problems else "ok: a real hub (no copy mark)")
        print("settings taken out of hub.json: " + ("; ".join(gone) or "nothing"))
        for jid, command in extension_jobs(st):
            print(f"job to remove: {jid} — {command[:90]}")
        return 1 if problems else 0
    if cmd == "plist":
        data = plist_bytes(state_dir, config_dir, code, python)
        out = _arg(argv, "--out")
        if out:
            with open(out, "wb") as f:
                f.write(data)
        else:
            sys.stdout.write(data.decode("utf-8"))
        return 0
    if cmd == "wrappers":
        home = os.path.expanduser("~")
        write_wrapper(os.path.join(state_dir, "bin", "hub"), wrapper("hub", state_dir, config_dir, code, python))
        for name in ("hub-personal", "hub-telegram-personal"):
            write_wrapper(os.path.join(home, ".local", "bin", name), wrapper(name, state_dir, config_dir, code, python))
        print("wrappers written (the old ones are beside them as .bak-pre-fork)")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
