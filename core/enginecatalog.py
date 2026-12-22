"""The models of each engine, as the engine itself lists them (fork stage 2).

    read(provider, state_dir) -> {"provider", "models": [{"id", "label", "efforts"}], "ok", "error", "age"}

`id` is the model as the choice keeps it (core/engines): for agy without its level suffix (`gemini-4-neon`, the levels are
in `efforts`), for opencode `<provider>/<model>`, for codex the id of model/list, for claude the short name (the label says the version). The list is
cached for five minutes in <state>/cache/engine-models-<provider>.json. A source that fails (no binary, no sign-in, no
answer in time) gives ok False and one line in `error`; an older cached list, if there is one, is still given, with its
age: the page shows the age, it does not hide the list. Nothing here prints a secret: the engines' own commands list models
(OpenCode's list is then cut to its connected providers, which reads only the names in its sign-in file: core/opencodeaccounts.py).
"""
import json
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from core import engines

TTL = 300           # s: how long a list is fresh (design 8.4, as the Antigravity module kept it)
TIMEOUT = 40        # s a source may take; `agy models` fetches over the network
BIN_ENV = {"agy": "HUB_AGY_BIN", "opencode": "HUB_OPENCODE_BIN", "codex": "HUB_CODEX_BIN"}
BIN_HOME = {"agy": os.path.join("~", ".local", "bin", "agy"), "opencode": os.path.join("~", ".opencode", "bin", "opencode"),
            "codex": os.path.join("~", ".local", "bin", "codex")}
PINS_HOME = ("codex",)   # engines whose launcher script of the machine may send them to the owner's sign-in, and that the hub puts itself
BIN_MORE = {"codex": ("/opt/homebrew/bin", "/usr/local/bin")}   # where Homebrew and the installers put it, outside a service's PATH
CLAUDE = (("opus", "Opus"), ("sonnet", "Sonnet"), ("fable", "Fable"), ("haiku", "Haiku"))
LAUNCH_ENV = {**BIN_ENV, "claude": "HUB_CLAUDE"}
PIN_MARK = "HUB_ENGINE_BIN_PINS"
SELECTION = "engine_binaries"


def _pins(env=None):
    try:
        got = json.loads((os.environ if env is None else env).get(PIN_MARK, "{}"))
        return got if isinstance(got, dict) else {}
    except ValueError:
        return {}


def fixed(provider):
    """An explicit launch environment belongs to the administrator, not the settings page."""
    key = LAUNCH_ENV[provider]
    value = os.environ.get(key)
    return bool(value and _pins().get(key) != value)


def current_path(provider, state_dir):
    from core import ownclaude
    from hosts.codex import codex_bin
    readers = {"claude": lambda: (ownclaude.command(state_dir) or [""])[0],
               "codex": lambda: codex_bin(state_dir)}
    cmd = readers.get(provider, lambda: binary(provider))()
    if not cmd:
        return None
    path = shutil.which(cmd)
    return os.path.abspath(path) if path else None


def _paths(provider, state_dir):
    """Discover executable names in the same install locations as the host, not arbitrary browser paths.
    The real path identifies an installation even if several directories link to it."""
    from core import codexinstall, ownclaude
    names = [shutil.which(provider, path=d) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    local = {"claude": "~/.local/bin/claude", **BIN_HOME}
    names.append(os.path.expanduser(local[provider]))
    names.extend(os.path.join(d, provider) for d in BIN_MORE.get(provider, ()))
    extras = {"claude": lambda: [ownclaude.mine(state_dir)],
              "codex": lambda: [codexinstall.own_place(state_dir)]}
    names = extras.get(provider, lambda: [])() + names
    names.append(current_path(provider, state_dir))
    return list(dict.fromkeys(os.path.realpath(p) for p in names
                              if p and os.path.isfile(p) and os.access(p, os.X_OK)))[:16]


def _native(path):
    """Do not offer scripts/shims as new launch choices: a wrapper can silently replace the hub's profile."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return head.startswith((b"\x7fELF", b"MZ")) or head in (
        b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
        b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca")


def _version(path):
    """Only the version number leaves the probe; no auth, config contents, banners or error output.
    Use a disposable home and no provider credentials, including on Codex's version-only invocation."""
    if not _native(path):
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="hub-engine-version-") as home:
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "SystemRoot", "SYSTEMROOT", "WINDIR", "PATHEXT")}
            env.update({k: home for k in ("HOME", "USERPROFILE", "CODEX_HOME", "CLAUDE_CONFIG_DIR",
                                         "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "TMPDIR", "TEMP", "TMP")})
            result = subprocess.run([path, "--version"], env=env, cwd=home, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, errors="replace", timeout=3)
        match = re.search(r"(?<![\w.])\d+\.\d+\.\d+(?![\w.])", result.stdout[:512])
        return match.group(0) if result.returncode == 0 and match else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def candidate_id(path):
    return hashlib.sha256(path.encode("utf-8", errors="surrogatepass")).hexdigest()[:32]


def discovery(provider, state_dir):
    """The discovered installs, including unverified ones for information; never a command from a request."""
    if provider not in engines.PROVIDERS:
        return []
    paths = _paths(provider, state_dir)
    with ThreadPoolExecutor(max_workers=4) as pool:
        versions = list(pool.map(_version, paths))
    return [{"id": candidate_id(path), "path": path, "version": version,
             "selectable": bool(version and _native(path) and not fixed(provider))}
            for path, version in zip(paths, versions)]


def resolve_candidate(provider, ident, state_dir):
    """Resolve only a fresh discovered native install; an expired/forged ID or a fixed launch is refused."""
    if provider not in engines.PROVIDERS or not isinstance(ident, str) or fixed(provider):
        return None
    return next((path for path in _paths(provider, state_dir)
                 if candidate_id(path) == ident and _native(path) and _version(path)), None)


def selections(cfg):
    got = cfg.get(SELECTION)
    return {p: got[p] for p in engines.PROVIDERS if isinstance(got.get(p), str)} if isinstance(got, dict) else {}


def installation(provider, state_dir, cfg):
    """Settings/setup share discovery and effective launch resolution; the chosen ID may be pending a restart."""
    path = current_path(provider, state_dir)
    rows = discovery(provider, state_dir)
    desired = selections(cfg).get(provider)
    actual = os.path.realpath(path) if path else None
    return {"installed": bool(path), "path": path, "real_path": actual,
            "version": next((r["version"] for r in rows if r["path"] == actual), None),
            "fixed": fixed(provider), "selected": candidate_id(desired) if desired else None,
            "selected_path": desired, "pending": bool(desired != _pins().get(LAUNCH_ENV[provider])),
            "candidates": rows}


def first_installations(state_dir, cfg):
    """Setup offers a current wrapper only if it preserves the hub's profile or was explicitly named by its owner."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = dict(zip(engines.PROVIDERS, pool.map(lambda p: installation(p, state_dir, cfg), engines.PROVIDERS)))
    for provider in PINS_HOME:
        row = rows[provider]
        if row["path"] and not row.get("fixed") and pins_home(row["path"]):
            row.update(installed=False, path=None, version=None)
    return rows


def pin(state_dir):
    """At the service start, pin the selected binaries for all children, not their profiles.
    On an in-place service restart discard only our previous overrides, never the administrator's."""
    from core import catalog
    for key, value in _pins().items():
        if key in LAUNCH_ENV.values() and os.environ.get(key) == value:
            os.environ.pop(key, None)
    os.environ.pop(PIN_MARK, None)
    try:
        cfg = catalog.read_settings(catalog.config_path(state_dir))
    except (OSError, ValueError):
        cfg = {}
    pinned = {}
    for provider, path in selections(cfg if isinstance(cfg, dict) else {}).items():
        candidate = resolve_candidate(provider, candidate_id(path), state_dir)
        if candidate and candidate == path:
            key = LAUNCH_ENV[provider]
            os.environ[key] = pinned[key] = candidate
    os.environ[PIN_MARK] = json.dumps(pinned)
    forget()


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


def _run(argv, timeout=TIMEOUT, input=None):
    """(exit code, stdout) of an engine's listing command; the environment is the process's own."""
    given = {"stdin": subprocess.DEVNULL} if input is None else {"input": input, "cwd": tempfile.gettempdir()}
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **given)
    return done.returncode, done.stdout


def agy_auth(installation, run=subprocess.run):
    """Check the selected native CLI's login without loading a model or starting an interactive sign-in."""
    path, version = installation.get("real_path"), installation.get("version")
    # Only use the status flag on releases known to support it.
    if not path or not version or tuple(map(int, version.split("."))) < (1, 6, 1) or not _native(path):
        return "unknown"
    try:
        done = run([path, "login", "--status"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return {0: "known", 1: "profile_out"}.get(done.returncode, "unknown")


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


CLAUDE_ASK = json.dumps({"type": "control_request", "request_id": "hub-models", "request": {"subtype": "initialize"}}) + "\n"
CLAUDE_FULL = re.compile(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?")


def _claude_versions(state_dir, run):
    """{alias: "Opus 5.5"} — the models Claude Code's aliases stand for now, from its answer to the SDK's `initialize`
    (a short `claude -p`: no turn, no model call); {} when it does not say."""
    from core import ownclaude
    if os.environ.get("HUB_NO_MODEL"):   # tests: do not start the live claude
        return {}
    try:
        _, out = run([*ownclaude.command(state_dir), "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                      "--verbose", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"],
                     timeout=15, input=CLAUDE_ASK)
    except (OSError, subprocess.SubprocessError):
        return {}
    names = {}
    for line in out.splitlines():
        try:
            rows = json.loads(line)["response"]["response"]["models"]
        except (ValueError, KeyError, TypeError):
            continue
        for row in rows if isinstance(rows, list) else []:
            m = CLAUDE_FULL.fullmatch(str(row.get("resolvedModel"))) if isinstance(row, dict) and row.get("value") != "default" else None
            if m:
                names.setdefault(m[1], f"{m[1].capitalize()} {m[2]}" + (f".{m[3]}" if m[3] else ""))
    return names


def _claude(state_dir, run):
    names = _claude_versions(state_dir, run)
    return [{"id": m, "label": names.get(m, label), "efforts": list(engines.caps("claude").efforts)} for m, label in CLAUDE], None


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
