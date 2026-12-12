"""Per-instance choices for downloads initiated by the public app."""
import json
import os
from pathlib import Path
import sys

import platforms
from core import catalog, packaged

COMPONENT = {"claude": "claude", "claude_upgrade": "claude", "codex": "codex", "chrome": "chrome",
             "login": "claude-login", "codex_login": "codex-login", "voice": "voice", "browser_mcp": "browser-mcp",
             "test_chrome": "test-chrome", "cloudflared": "cloudflared", "video": "video",
             "plugin_catalogs": "plugin-catalogs"}
FILE = "component-consent.json"


def restricted(mark=None):
    data = packaged.info() if mark is None else mark
    return os.name != "nt" and packaged.is_app(data) and data.get("layout") == "layer" and data.get("flavor") == "open"


def _read(state):
    try:
        raw = json.loads((Path(state) / "setup" / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("components"), dict):
        return {}
    return raw["components"]


def allowed(state, component, update=False):
    entry = _read(state).get(component)
    return isinstance(entry, dict) and entry.get("approved") is True and (not update or entry.get("updates") is True)


def grant(state, component, updates=False):
    if component not in COMPONENT.values():
        raise ValueError("unknown component")
    folder = Path(state) / "setup"
    platforms.current.makedirs_private(str(folder))
    with (folder / "component-consent.lock").open("a+", encoding="utf-8") as lock:
        platforms.current.try_lock(lock)
        rows = _read(state)
        old = rows.get(component)
        rows[component] = {"approved": True, "updates": updates is True or (
            isinstance(old, dict) and old.get("approved") is True and old.get("updates") is True)}
        catalog.write_private(str(folder / FILE), {"version": 1, "components": rows})


def terminal(state, component, *, yes=False, updates=False):
    """The public CLI offers only the selected component. No terminal means skip unless explicitly approved."""
    if not restricted():
        return True
    if not yes:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            return False
        try:
            print(f"Download optional component {component}? [y/N] ", end="", file=sys.stderr, flush=True)  # i18n-ok
            yes = sys.stdin.readline().strip().lower() in {"y", "yes"}
        except (EOFError, OSError):
            return False
    if yes:
        grant(state, component, updates=updates)
    return yes
