"""A session's own folder: where it works if no folder was named (owner decision 2026-10-08: it starts not in a shared
sandbox but in a folder with its own ID). A folder shared by several sessions mixed their files, Claude Code settings and conversations."""
import os


def path(state_dir, name):
    """<state folder>/workspaces/<name> — created on first access."""
    d = os.path.join(state_dir, "workspaces", name)
    os.makedirs(d, exist_ok=True)
    return d


def cwd_command(name, folder, put, rejected, current):
    """`hub session cwd <name> <folder>`: the folder is moved first, then the core is told (the owner or the hub).
    put, rejected, current — bin/hub's own: record a fact, the refused seqs, the state."""
    import sys
    from core import i18n
    there = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(there):
        sys.exit(i18n.t("cli.session.cwd_missing", path=there))
    seq = put("session.cwd_set", name, {"cwd": there})
    # only once it is recorded: a revive before that still names the old folder
    if seq is not None and seq not in rejected \
            and (current()["sessions"].get(name) or {}).get("state") in ("closed", "failed"):
        print(i18n.t("cli.session.cwd_stopped", name=name))   # nothing starts it by itself
