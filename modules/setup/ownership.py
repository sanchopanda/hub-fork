"""Write deletion evidence for paths this installer has actually created."""
import json
import os
from pathlib import Path
import stat

import platforms
from core import catalog

FILE = "install-ownership.json"


def stamp(path):
    """None is absent. False is present but cannot be attested."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return False
    kind = "tree" if stat.S_ISDIR(st.st_mode) else "file" if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 else None
    return {"kind": kind, "dev": st.st_dev, "ino": st.st_ino} if kind and st.st_ino > 0 else False


def _path(state_arg, cfg_arg, path):
    from core import codexinstall
    state, config = os.path.realpath(state_arg), os.path.realpath(cfg_arg)
    absolute, canonical = os.path.abspath(path), os.path.realpath(path)
    if absolute in (os.path.abspath(cfg_arg), config) and canonical == config and config != state:
        return canonical
    base = os.path.abspath(state_arg)
    rel = os.path.relpath(absolute, base if absolute.startswith(base + os.sep) else state)
    if os.path.join(state, rel) != canonical:
        return None
    if rel == os.path.join("runtime", "chrome.json") or any(
            rel == prefix or rel.startswith(prefix + os.sep)
            for prefix in ("claude-code", os.path.join("runtime", "chrome"), os.path.join("runtime", "browser-mcp"))):
        return canonical
    own = codexinstall.own_place(state)
    if canonical in (os.path.join(state, "runtime-store"), own, codexinstall.helper_of(own), codexinstall.bwrap_of(own)):
        return canonical
    pieces = rel.split(os.sep)
    if pieces == ["runtime", "voice.json"] or (
            len(pieces) == 3 and (pieces[:2] in (["runtime", "voice"], ["runtime", "voice-models"]) or
                                    pieces[0] == "cloudflared" and pieces[2] in ("cloudflared", "cloudflared.exe"))):
        return canonical
    return None


def record(state, path, before, config=None):
    """Record creation or update of a path that matched its prior receipt. Fail closed on competing or foreign files."""
    config = config or catalog.config_dir()
    if os.path.islink(state) or os.path.islink(config):
        return False
    canonical = _path(state, config, path)
    state, config = os.path.realpath(state), os.path.realpath(config)
    after, anchor = stamp(path), stamp(state)
    if not canonical or not after or not anchor or anchor["kind"] != "tree" or before is False:
        return False
    if canonical in (config, os.path.join(state, "runtime-store")) and after["kind"] != "tree":
        return False
    if os.path.dirname(canonical) == os.path.join(state, "bin") and after["kind"] != "file":
        return False
    parts = os.path.relpath(canonical, state).split(os.sep)
    if len(parts) == 3 and parts[:2] == ["runtime", "voice"] and after["kind"] != "tree":
        return False
    if (parts == ["runtime", "voice.json"] or parts[:2] == ["runtime", "voice-models"] or
            parts[0] == "cloudflared") and after["kind"] != "file":
        return False
    header = {"version": 1, "state": state, "config": config,
              "state_id": {k: anchor[k] for k in ("dev", "ino")}}
    folder = Path(state) / "layers"
    if folder.is_symlink():
        return False
    try:
        platforms.current.makedirs_private(str(folder))
        with (folder / "install-ownership.lock").open("a+", encoding="utf-8") as lock:
            platforms.current.try_lock(lock)
            target = folder / FILE
            if target.is_symlink():
                return False
            try:
                raw = json.loads(target.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raw = {**header, "owned": []}
            if not isinstance(raw, dict) or any(raw.get(k) != v for k, v in header.items()):
                return False
            rows = raw.get("owned")
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                return False
            old = [row for row in rows if row.get("path") == canonical]
            if before is not None and old != [{"path": canonical, **before}]:
                return False
            if stamp(path) != after or stamp(state) != anchor:
                return False
            rows = [row for row in rows if row.get("path") != canonical]
            catalog.write_private(str(target), {**header, "owned": [*rows, {"path": canonical, **after}]})
            return True
    except (OSError, ValueError):
        return False
