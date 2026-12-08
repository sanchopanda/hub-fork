"""Import the whole live hub into an isolated fork copy without touching the live hub.

    python3.12 tools/fork_copy.py <src state> <src config dir> <copy state> <copy config dir>

Live files are only read. Sessions get new ids and sleep (except the hub), active schedule jobs stay active under a dry
copy mark, extension jobs and extension settings are stripped, paths under the live state folder are moved via
import.json, and Claude Code project memory for moved session folders is copied to the new project slugs.
"""
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import platforms  # noqa: E402
from core import journal, pathmap  # noqa: E402
from hosts import worktree  # noqa: E402
from tools import lab_copy  # noqa: E402

KEEP_MCP = ("framelink-figma",)
HUB_DIRS = ("agents", "directions", "comments", "tasks", "attachments", "direction-repos", "my-skills", "specs",
            "hub-home", "workspaces", "sandbox")
HUB_FILES = ("boards.json",)
EXT_KEYS = ("antigravity", "daybudget", "engines", "model_menu", "kitchen-events", "limitwarn", "poolpass",
            "model-buttons", "executor-follow", "codex-tools", "conduit-share", "claude-app", "work-progress")

_OPERATORS = pathmap.OPERATORS[False]


def clone_tree(src: str, dst: str) -> None:
    """Copy a directory tree, preferring APFS copy-on-write clones on macOS."""
    if not os.path.exists(src):
        return
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    if sys.platform == "darwin" and not os.path.exists(dst):
        try:
            # portable: APFS clone, falls back to copytree
            r = subprocess.run(["cp", "-cR", src, dst], capture_output=True, text=True)
            if r.returncode == 0:
                return
        except OSError:
            pass
        if os.path.exists(dst):
            platforms.current.rmtree(dst)
    shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)


def rotated_from(first_line: bytes) -> str | None:
    """Archive filename named by a leading core.snapshot with why == 'rotate-start', else None."""
    if not first_line or b'"core.snapshot"' not in first_line[:300]:
        return None
    try:
        ev = json.loads(first_line)
    except ValueError:
        return None
    if not isinstance(ev, dict) or ev.get("type") != "core.snapshot":
        return None
    data = ev.get("data")
    if isinstance(data, dict) and data.get("why") == "rotate-start" and isinstance(data.get("archive"), str):
        return os.path.basename(data["archive"])
    return None


def copy_journal(src_state: str, dst_state: str, ids: dict) -> int:
    """Copy complete, valid JSONL lines of journal.jsonl with session ids remapped -> line count."""
    src_path = os.path.join(src_state, "journal.jsonl")
    dst_path = os.path.join(dst_state, "journal.jsonl")
    os.makedirs(dst_state, exist_ok=True)
    count = 0
    with open(src_path, "rb") as f, open(dst_path, "w", encoding="utf-8", newline="\n") as out:
        while True:
            raw = f.readline()
            if not raw:
                break
            if not raw.endswith(b"\n"):
                break   # torn last line while live hub writes
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                text = raw.decode("utf-8")
                json.loads(text)
            except (UnicodeDecodeError, ValueError):
                break
            out.write(lab_copy.remap_ids(text, ids))
            count += 1
    return count


def copy_config(src_cfg_dir: str, dst_state: str, dst_cfg_dir: str, keep_mcp: tuple,
                ext_names: set) -> tuple[dict, list, list]:
    """Build isolated hub.json for the fork copy -> (cfg, dropped_keys, dropped_mcp)."""
    src_cfg = os.path.join(src_cfg_dir, "hub.json")
    dst_real = os.path.realpath(dst_state)
    cfg = lab_copy.lab_config(src_cfg, dst_real)
    drop_set = set(EXT_KEYS) | set(ext_names)
    dropped_keys = sorted(k for k in list(cfg) if k in drop_set)
    for k in dropped_keys:
        del cfg[k]
    cfg["extensions"] = {}
    cfg["modules"] = {"sources": [], "enabled": [], "paths": []}
    mcp = cfg.get("mcp") if isinstance(cfg.get("mcp"), dict) else {}
    keep_set = set(keep_mcp)
    dropped_mcp = sorted(k for k in mcp if k not in keep_set)
    cfg["mcp"] = {k: v for k, v in mcp.items() if k in keep_set}
    if cfg.get("host") == "codex":   # the fork drives four engines itself (hosts/router.py): not "the whole hub on Codex";
        del cfg["host"]              # the hub's own `model` (codex/…) still says which engine a session without a model runs on
    cfg["tailnet"] = {"enabled": False}
    cfg["push"] = {"enabled": False}
    cfg["update"] = {"enabled": False, "report": False}
    cfg["title"] = "Fork copy"
    os.makedirs(dst_cfg_dir, exist_ok=True)
    with open(os.path.join(dst_cfg_dir, "hub.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return cfg, dropped_keys, dropped_mcp


def _path_pairs(src_state: str, dst_real: str) -> list[list[str]]:
    live_real = os.path.realpath(src_state)
    live_abs = os.path.abspath(src_state)
    pairs = [[live_real, dst_real]]
    if live_abs != live_real:
        pairs.append([live_abs, dst_real])
    return pairs


def _ext_prefixes(src_state: str, home: str) -> tuple[str, ...]:
    live_real = os.path.realpath(src_state)
    live_abs = os.path.abspath(src_state)
    prefixes = [live_real + "/ext/", live_abs + "/ext/"]
    for h in {os.path.normpath(home), os.path.realpath(home)}:
        for base in {live_real, live_abs}:
            if base.startswith(h + os.sep):
                rel = os.path.relpath(base, h).replace(os.sep, "/")
                prefixes.append(f"~/{rel}/ext/")
                prefixes.append(f"$HOME/{rel}/ext/")
                prefixes.append(f"${{HOME}}/{rel}/ext/")
    return tuple(dict.fromkeys(prefixes))


def _is_extension_job(job: dict, prefixes: tuple[str, ...]) -> bool:
    for field in ("command", "check"):
        val = job.get(field)
        if isinstance(val, str) and any(p in val for p in prefixes):
            return True
    return False


def _rewrite_shell_aliases(text: str, src_state: str, dst_real: str, home: str) -> str:
    """Expand ~/ and $HOME/ prefixes pointing into src_state to dst_real so missing_paths sees them too."""
    live_real = os.path.realpath(src_state)
    live_abs = os.path.abspath(src_state)
    rels = set()
    for h in {os.path.normpath(home), os.path.realpath(home)}:
        for base in {live_real, live_abs}:
            if base.startswith(h + os.sep):
                rels.add(os.path.relpath(base, h).replace(os.sep, "/"))
    for rel in sorted(rels, key=len, reverse=True):
        for form in (f"${{HOME}}/{rel}", f"$HOME/{rel}", f"~/{rel}"):
            pattern = re.compile(re.escape(form) + r"(?=/|$|[\s;&|<>()`'\"])")
            text = pattern.sub(dst_real, text)
    return text


def _shell_paths(text: str, home: str) -> list[str]:
    """Extract absolute/home-relative path words from a shell command string."""
    if not isinstance(text, str) or not text:
        return []
    out = []
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace() or text[i] in _OPERATORS:
            i += 1
            continue
        quote = text[i] if text[i] in "'\"" else ""
        if quote:
            k = text.find(quote, i + 1)
            word = text[i + 1:(k if k >= 0 else n)]
            i = n if k < 0 else k + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in _OPERATORS:
                j += 1
            word = text[i:j]
            i = j
        if "=" in word and not word.startswith(("/", "~", "$")):
            word = word.split("=", 1)[1].strip("'\"")
        if word.startswith("~/"):
            word = os.path.join(home, word[2:])
        elif word.startswith("$HOME/"):
            word = os.path.join(home, word[6:])
        elif word.startswith("${HOME}/"):
            word = os.path.join(home, word[8:])
        if word.startswith("/") and len(word) > 1 and word not in ("/dev/null", "/bin/sh", "/bin/bash"):
            out.append(word)
    return out


def _collect_missing_paths(state: dict, dst_real: str, src_state: str, home: str) -> list[str]:
    sim = copy.deepcopy(state)
    table = pathmap.Table(_path_pairs(src_state, dst_real))
    pathmap.move_state(sim, table)
    candidates = set()
    for sess in (sim.get("sessions") or {}).values():
        if not isinstance(sess, dict) or sess.get("state") in ("removed", "closed", "failed"):
            continue
        for keys in pathmap.SESSION_PATHS:
            holder = sess
            for k in keys[:-1]:
                holder = holder.get(k) if isinstance(holder, dict) else None
            val = holder.get(keys[-1]) if isinstance(holder, dict) else None
            if isinstance(val, str) and os.path.isabs(val):
                candidates.add(val)
    for job in (sim.get("schedule") or {}).values():
        if not isinstance(job, dict) or job.get("state") in ("removed", "done", "expired"):
            continue
        cwd = job.get("cwd")
        if isinstance(cwd, str) and os.path.isabs(cwd):
            candidates.add(cwd)
        for field in ("command", "check"):
            val = job.get(field)
            if isinstance(val, str):
                rewritten = _rewrite_shell_aliases(val, src_state, dst_real, home)
                for p in _shell_paths(rewritten, home):
                    candidates.add(p)
    directions_root = os.path.join(dst_real, "directions")
    if os.path.isdir(directions_root):
        for slug_name in sorted(os.listdir(directions_root)):
            dpath = os.path.join(directions_root, slug_name, "direction.json")
            try:
                with open(dpath, encoding="utf-8") as f:
                    repo = json.load(f).get("repo")
                if isinstance(repo, str) and os.path.isabs(repo):
                    candidates.add(repo)
            except (OSError, ValueError, AttributeError):
                pass
    return sorted(p for p in candidates if not os.path.exists(p))


def _rewrite_directions(dst_real: str, table: pathmap.Table) -> None:
    directions_root = os.path.join(dst_real, "directions")
    if not os.path.isdir(directions_root):
        return
    for root, dirs, files in os.walk(directions_root):
        dirs.sort()
        if "direction.json" not in files:
            continue
        dpath = os.path.join(root, "direction.json")
        try:
            with open(dpath, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get("repo"), str):
            continue
        moved = table.move(data["repo"])
        if moved and moved != data["repo"]:
            data["repo"] = moved
            with open(dpath, "w", encoding="utf-8", newline="\n") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")


def _copy_claude_memory(old_cwds: dict, live_real: str, dst_real: str, claude_projects: str) -> None:
    if not os.path.isdir(claude_projects):
        return
    prefix = live_real + os.sep
    seen = set()
    for cwd in old_cwds.values():
        if not cwd:
            continue
        real_cwd = os.path.realpath(cwd)
        if real_cwd != live_real and not real_cwd.startswith(prefix):
            continue
        rel = os.path.relpath(real_cwd, live_real)
        new_cwd = dst_real if rel == "." else os.path.join(dst_real, rel)
        pair = (worktree.slug(real_cwd), worktree.slug(new_cwd))
        if pair in seen or pair[0] == pair[1]:
            continue
        seen.add(pair)
        src_mem = os.path.join(claude_projects, pair[0], "memory")
        dst_mem = os.path.join(claude_projects, pair[1], "memory")
        if os.path.isdir(src_mem):
            clone_tree(src_mem, dst_mem)


def main(src_state: str, src_cfg_dir: str, dst_state: str, dst_cfg_dir: str, *,
         keep_mcp: tuple = KEEP_MCP, claude_projects: str | None = None,
         now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if os.path.exists(os.path.join(dst_state, "journal.jsonl")):
        sys.exit(f"{dst_state}: the copy already exists — delete the folder to build it again")
    os.makedirs(dst_state, exist_ok=True)
    os.makedirs(dst_cfg_dir, exist_ok=True)
    live_real = os.path.realpath(src_state)
    dst_real = os.path.realpath(dst_state)
    home = os.path.expanduser("~")
    claude_projects = os.path.expanduser("~/.claude/projects") if claude_projects is None else claude_projects

    src_arch = os.path.join(src_state, journal.ARCHIVE)
    dst_arch = os.path.join(dst_state, journal.ARCHIVE)
    dst_journal = os.path.join(dst_state, "journal.jsonl")
    retries = 0
    live = None
    ids = {}
    for attempt in range(3):
        if os.path.isdir(src_arch):
            clone_tree(src_arch, dst_arch)
        live = journal.load_state(src_state)
        ids = {s["session_id"]: str(uuid.uuid4()) for s in live["sessions"].values() if s.get("session_id")}
        copy_journal(src_state, dst_state, ids)
        with open(dst_journal, "rb") as f:
            first_line = f.readline()
        need_arch = rotated_from(first_line)
        if need_arch and not os.path.exists(os.path.join(dst_arch, need_arch)):
            if attempt < 2:
                if os.path.exists(dst_journal):
                    os.unlink(dst_journal)
                if os.path.exists(dst_arch):
                    platforms.current.rmtree(dst_arch)
                retries += 1
                continue
            sys.exit(f"{dst_state}: live journal rotated during copy and archive {need_arch} was missed after 3 tries")
        break

    old_cwds = {name: s.get("cwd") for name, s in live["sessions"].items() if isinstance(s, dict)}

    for name in HUB_DIRS:
        sdir = os.path.join(src_state, name)
        if os.path.isdir(sdir):
            clone_tree(sdir, os.path.join(dst_state, name))
    for name in HUB_FILES:
        sfile = os.path.join(src_state, name)
        if os.path.isfile(sfile):
            shutil.copy2(sfile, os.path.join(dst_state, name))
    for sub in ("hub-home", "sandbox", "workspaces", "logs", "bin"):
        os.makedirs(os.path.join(dst_state, sub), exist_ok=True)

    state = json.loads(lab_copy.remap_ids(json.dumps(live, ensure_ascii=False), ids))
    state = lab_copy.prepare(state, now, ids, live_real, dst_real, pause_jobs=False)

    prefixes = _ext_prefixes(src_state, home)
    removed_jobs = []
    for jid, job in sorted((state.get("schedule") or {}).items()):
        if job.get("state") != "removed" and _is_extension_job(job, prefixes):
            job["state"] = "removed"
            job["paused_why"] = "copy: extension job"
            job["since"] = now
            removed_jobs.append(jid)

    # a launch the live hub had decided but not finished (run_slot without ran_slot) would be executed by the copy's clock:
    # nothing may be in flight in a copy
    for job in (state.get("schedule") or {}).values():
        if job.get("run_slot"):
            job["ran_slot"] = job["started_slot"] = job["run_slot"]

    state["copy"] = {"of": live_real, "made": now, "dry_schedule": True}

    j = journal.Journal(dst_journal)
    ev = j.append("core.snapshot",
                  data={"why": "fork-copy", "state": {k: v for k, v in state.items()
                                                      if not k.startswith("_") and k != "seq"}},
                  ts=now)
    state["seq"] = ev["seq"]
    journal.save_state(dst_state, state)

    pairs = _path_pairs(src_state, dst_real)
    mark = {"paths": pairs}
    with open(os.path.join(dst_state, "import.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(mark, f, ensure_ascii=False, indent=2)
        f.write("\n")

    table = pathmap.Table(pairs)
    _rewrite_directions(dst_real, table)
    _copy_claude_memory(old_cwds, live_real, dst_real, claude_projects)
    missing_paths = _collect_missing_paths(state, dst_real, src_state, home)

    ext_dir = os.path.join(src_state, "ext")
    ext_names = {n for n in os.listdir(ext_dir) if os.path.isdir(os.path.join(ext_dir, n))} \
        if os.path.isdir(ext_dir) else set()
    _, dropped_keys, dropped_mcp = copy_config(src_cfg_dir, dst_real, dst_cfg_dir, keep_mcp, ext_names)

    awake = sorted(n for n, s in state["sessions"].items()
                   if s.get("state") not in ("asleep", "parked", "retired", "removed", "closed", "failed"))
    return {
        "events": ev["seq"],
        "ids_replaced": len(ids),
        "awake": awake,
        "removed_jobs": removed_jobs,
        "dropped_keys": dropped_keys,
        "dropped_mcp": dropped_mcp,
        "missing_paths": missing_paths,
        "retries": retries,
    }


def _print_report(rep: dict) -> None:
    print(f"events: {rep['events']}")
    print(f"ids_replaced: {rep['ids_replaced']}")
    print(f"awake: {', '.join(rep['awake']) or 'none'}")
    print(f"removed_jobs ({len(rep['removed_jobs'])}): {', '.join(rep['removed_jobs']) or 'none'}")
    print(f"dropped_keys ({len(rep['dropped_keys'])}): {', '.join(rep['dropped_keys']) or 'none'}")
    print(f"dropped_mcp ({len(rep['dropped_mcp'])}): {', '.join(rep['dropped_mcp']) or 'none'}")
    print(f"retries: {rep['retries']}")
    print(f"missing_paths ({len(rep['missing_paths'])}):")
    for p in rep["missing_paths"]:
        print(f"  {p}")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__.strip())
    _print_report(main(*sys.argv[1:]))
