"""The models of each engine, as the engine itself lists them (fork stage 2).

    read(provider, state_dir) -> {"provider", "models": [{"id", "label", "efforts"}], "ok", "error", "age"}

`id` is the model as the choice keeps it (core/engines): for agy without its level suffix (`gemini-4-neon`, the levels are
in `efforts`), for opencode `<provider>/<model>`, for codex the id of model/list, for claude the short name. The list is
cached for five minutes in <state>/cache/engine-models-<provider>.json. A source that fails (no binary, no sign-in, no
answer in time) gives ok False and one line in `error`; an older cached list, if there is one, is still given, with its
age: the page shows the age, it does not hide the list. Nothing here prints a secret: the engines' own commands list models
(OpenCode's list is then cut to its connected providers, which reads only the names in its sign-in file: core/opencodeaccounts.py).
"""
import json
import os
import shutil
import subprocess
import threading
import time

from core import engines

TTL = 300           # s: how long a list is fresh (design 8.4, as the Antigravity module kept it)
TIMEOUT = 40        # s a source may take; `agy models` fetches over the network
BIN_ENV = {"agy": "HUB_AGY_BIN", "opencode": "HUB_OPENCODE_BIN", "codex": "HUB_CODEX_BIN"}
BIN_HOME = {"agy": os.path.join("~", ".local", "bin", "agy"), "opencode": os.path.join("~", ".opencode", "bin", "opencode"),
            "codex": os.path.join("~", ".local", "bin", "codex")}
PINS_HOME = ("codex",)   # engines whose launcher script of the machine may send them to the owner's sign-in, and that the hub puts itself
BIN_MORE = {"codex": ("/opt/homebrew/bin", "/usr/local/bin")}   # where Homebrew and the installers put it, outside a service's PATH
CLAUDE = (("opus", "Opus"), ("sonnet", "Sonnet"), ("fable", "Fable"), ("haiku", "Haiku"))


def pins_home(path):
    """A script of the machine's own that sets CODEX_HOME before it starts Codex (the owner's ~/.local/bin/codex): it sends
    the engine to the owner's sign-in. The hub does not find Codex by it; HUB_CODEX_BIN still names any program."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    return head.startswith(b"#!") and b"CODEX_HOME=" in head


def binary(provider):
    """The engine's command: the hub's variable, PATH, the engine's own install folder (a service starts with a short
    PATH); None — not installed. Codex is also looked for in the hub's own copy and in Homebrew's folders, and a script that
    pins CODEX_HOME is passed by (see pins_home)."""
    own = os.environ.get(BIN_ENV.get(provider, ""))
    if own:
        return own if os.path.isfile(own) else None
    found = [shutil.which(provider)]
    if provider in PINS_HOME:   # every folder of PATH: the first may be the wrapper that is passed by
        found += [os.path.join(d, provider) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
        from core import codexinstall, runtime
        state = runtime.state_dir()
        found.insert(0, codexinstall.own_place(state) if state else None)
    found.append(os.path.expanduser(BIN_HOME.get(provider, "")))
    found += [os.path.join(d, provider) for d in BIN_MORE.get(provider, ())]
    for path in found:
        if path and os.path.isfile(path) and os.access(path, os.X_OK) and not (provider in PINS_HOME and pins_home(path)):
            return path
    return None


_seen = {}   # provider -> (when, installed): the page asks on every snapshot, a program is not looked for each time
SEEN_FOR = 10   # s


def forget():
    _seen.clear()


def _claude_here(_provider):
    from core import ownclaude
    cmd = (ownclaude.command() or [""])[0]
    return bool(cmd) and (bool(shutil.which(cmd)) if not os.path.dirname(cmd) else os.path.isfile(cmd) and os.access(cmd, os.X_OK))


CHECK = {"claude": _claude_here}   # the others: their program (binary)


def installed(provider):
    """Whether the engine's program is on this machine (for Claude — the one the hub runs: HUB_CLAUDE, its own copy, PATH)."""
    now = time.time()
    hit = _seen.get(provider)
    if hit and now - hit[0] < SEEN_FOR:
        return hit[1]
    ok = CHECK.get(provider, lambda name: binary(name) is not None)(provider)
    _seen[provider] = (now, ok)
    return ok


def installed_map():
    return {p: installed(p) for p in engines.PROVIDERS}


def _run(argv, timeout=TIMEOUT):
    """(exit code, stdout) of an engine's listing command; the environment is the process's own."""
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout


def parse_agy(text):
    """`agy models` lines `<id>\\t<label>` -> models grouped by the id without its level suffix. A level suffix is low,
    medium or high (xhigh is not offered: it hangs more often and costs more); an id with none (an orchestrator) is a model
    with no levels."""
    models, order = {}, []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0].strip() or " " in parts[0].strip():
            continue   # "Fetching available models..." and the like
        mid, label = parts[0].strip(), parts[1].strip()
        base, level = engines.split_agy(mid)
        if mid.endswith("-xhigh"):
            continue
        entry = models.get(base)
        if entry is None:
            entry = models[base] = {"id": base, "label": label.rsplit(" (", 1)[0] if level else label, "efforts": []}
            order.append(base)
        if level and level not in entry["efforts"]:
            entry["efforts"].append(level)
    for entry in models.values():
        entry["efforts"].sort(key=engines.AGY_EFFORTS.index)
    return [models[b] for b in order]


def parse_opencode(text):
    """`opencode models` lines `<provider>/<model>` -> models; the id is the whole line (the provider is its first part)."""
    return [{"id": line.strip(), "label": line.strip(), "efforts": []} for line in text.splitlines()
            if "/" in line.strip() and " " not in line.strip()]


def _claude(state_dir, run):
    return [{"id": m, "label": label, "efforts": list(engines.caps("claude").efforts)} for m, label in CLAUDE], None


def _codex(state_dir, run):
    from core import codexcli
    listed, _ = codexcli.models(state_dir)
    if not listed:
        try:
            listed = codexcli.fetch_models(state_dir)
        except Exception as e:   # noqa: BLE001 — a failed source is an answer, not a crash of the page
            return None, f"Codex did not list its models: {type(e).__name__}"
    return [{"id": m["id"], "label": m.get("title") or m["id"], "efforts": m.get("efforts") or []} for m in listed], None


def _listing(provider, parse):
    """The source of an engine that lists its models by a command of its own (`<engine> models`)."""
    def source(state_dir, run):
        exe = binary(provider)
        if not exe:
            return None, f"{provider} is not installed"
        try:
            code, out = run([exe, "models"])
        except subprocess.TimeoutExpired:
            return None, f"{provider} did not list its models in {TIMEOUT} s"
        except OSError as e:
            return None, f"{provider} could not be started: {type(e).__name__}"
        if code != 0:
            return None, f"{provider} models exited with {code}"
        models = parse(out)
        return (models, None) if models else (None, f"{provider} listed no models (is it signed in?)")
    return source


def _opencode(state_dir, run):
    """OpenCode's list, cut to the providers that are connected (core/opencodeaccounts.py): the hundreds of models of providers
    with no account here only bury the few that can be used."""
    models, error = _listing("opencode", parse_opencode)(state_dir, run)
    if models:
        from core import opencodeaccounts
        models = opencodeaccounts.only_connected(models, run, binary("opencode") or "opencode")
    return models, error


SOURCES = {"claude": _claude, "codex": _codex, "agy": _listing("agy", parse_agy),
           "opencode": _opencode}   # where each engine's models come from


def _from_engine(provider, state_dir, run):
    """The live list of an engine: (models, error)."""
    return SOURCES[provider](state_dir, run)


def _path(state_dir, provider):
    return os.path.join(state_dir, "cache", f"engine-models-{provider}.json")


def _cached(state_dir, provider):
    try:
        with open(_path(state_dir, provider), encoding="utf-8") as f:
            got = json.load(f)
        return got["models"], float(got["ts"])
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


_refreshing = set()
_refresh_lock = threading.Lock()


def _refresh(provider, state_dir, now, run):
    try:
        read(provider, state_dir, now, run)
    finally:
        with _refresh_lock:
            _refreshing.discard((provider, state_dir))


def read(provider, state_dir, now=None, run=_run, stale_ok=False):
    """The catalog of one engine (see the module doc). `now` and `run` are for tests. stale_ok: an expired list is given at
    once (with its age) and read again in the background — the page does not wait for an engine to answer."""
    now = time.time() if now is None else now
    models, ts = _cached(state_dir, provider)
    if models is not None and now - ts < TTL:
        return {"provider": provider, "models": models, "ok": True, "error": None, "age": int(now - ts)}
    if models is not None and stale_ok:
        with _refresh_lock:
            if (provider, state_dir) not in _refreshing:
                _refreshing.add((provider, state_dir))
                threading.Thread(target=_refresh, args=(provider, state_dir, now, run), daemon=True).start()
        return {"provider": provider, "models": models, "ok": True, "error": None, "age": int(now - ts)}
    fresh, error = _from_engine(provider, state_dir, run)
    if fresh is not None:
        try:
            os.makedirs(os.path.dirname(_path(state_dir, provider)), exist_ok=True)
            tmp = _path(state_dir, provider) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": now, "models": fresh}, f)
            os.replace(tmp, _path(state_dir, provider))
        except OSError:
            pass   # a list that is not kept is still a list
        return {"provider": provider, "models": fresh, "ok": True, "error": None, "age": 0}
    return {"provider": provider, "models": models or [], "ok": False, "error": error,
            "age": int(now - ts) if ts else None}


def read_all(state_dir, now=None, run=_run, stale_ok=False):
    """{provider: catalog} for the four engines, read side by side (each engine's own command takes its time); the
    efforts of the engine (its passport) and whether its program is installed are given too."""
    out = {}

    def one(provider):
        out[provider] = {**read(provider, state_dir, now, run, stale_ok), "efforts": list(engines.caps(provider).efforts),
                         "installed": installed(provider)}
    threads = [threading.Thread(target=one, args=(p,)) for p in engines.PROVIDERS]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return {p: out[p] for p in engines.PROVIDERS}
