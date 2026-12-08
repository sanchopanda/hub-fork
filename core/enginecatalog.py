"""The models of each engine, as the engine itself lists them (fork stage 2).

    read(provider, state_dir) -> {"provider", "models": [{"id", "label", "efforts"}], "ok", "error", "age"}

`id` is the model as the choice keeps it (core/engines): for agy without its level suffix (`gemini-4-neon`, the levels are
in `efforts`), for opencode `<provider>/<model>`, for codex the id of model/list, for claude the short name. The list is
cached for five minutes in <state>/cache/engine-models-<provider>.json. A source that fails (no binary, no sign-in, no
answer in time) gives ok False and one line in `error`; an older cached list, if there is one, is still given, with its
age: the page shows the age, it does not hide the list. Nothing here reads a sign-in file or prints a secret: the engines'
own commands list models.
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
BIN_ENV = {"agy": "HUB_AGY_BIN", "opencode": "HUB_OPENCODE_BIN"}
BIN_HOME = {"agy": os.path.join("~", ".local", "bin", "agy"), "opencode": os.path.join("~", ".opencode", "bin", "opencode")}
CLAUDE = (("opus", "Opus"), ("sonnet", "Sonnet"), ("fable", "Fable"), ("haiku", "Haiku"))


def binary(provider):
    """The engine's command: the hub's variable, PATH, the engine's own install folder (a service starts with a short
    PATH); None — not installed."""
    own = os.environ.get(BIN_ENV.get(provider, ""))
    if own:
        return own if os.path.isfile(own) else None
    found = shutil.which(provider)
    if found:
        return found
    home = os.path.expanduser(BIN_HOME.get(provider, ""))
    return home if home and os.path.isfile(home) and os.access(home, os.X_OK) else None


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


SOURCES = {"claude": _claude, "codex": _codex, "agy": _listing("agy", parse_agy),
           "opencode": _listing("opencode", parse_opencode)}   # where each engine's models come from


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
    efforts of the engine (its passport) are given too."""
    out = {}

    def one(provider):
        out[provider] = {**read(provider, state_dir, now, run, stale_ok), "efforts": list(engines.caps(provider).efforts)}
    threads = [threading.Thread(target=one, args=(p,)) for p in engines.PROVIDERS]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return {p: out[p] for p in engines.PROVIDERS}
