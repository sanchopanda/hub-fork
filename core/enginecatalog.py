"""The models of each engine, as the engine itself lists them (fork stage 2).

    read(provider, state_dir) -> {"provider", "models": [{"id", "label", "efforts"}], "ok", "error", "age"}

`id` is the model as the choice keeps it (core/engines): for agy without its level suffix (`gemini-4-neon`, the levels are
in `efforts`), for opencode `<provider>/<model>`, for codex the id of model/list, for claude the short name (the label says the version; a model with no short name in the
core — its full id). The list is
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
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import platforms
from core import engines

TTL = 300           # s: how long a list is fresh (design 8.4, as the Antigravity module kept it)
TIMEOUT = 40        # s a source may take; `agy models` fetches over the network
BIN_ENV = {"agy": "HUB_AGY_BIN", "opencode": "HUB_OPENCODE_BIN", "codex": "HUB_CODEX_BIN"}
BIN_HOME = {"agy": os.path.join("~", ".local", "bin", "agy"), "opencode": os.path.join("~", ".opencode", "bin", "opencode"),
            "codex": os.path.join("~", ".local", "bin", "codex")}
PINS_HOME = ("codex",)   # engines whose launcher script of the machine may send them to the owner's sign-in, and that the hub puts itself
BIN_MORE = {"codex": ("/opt/homebrew/bin", "/usr/local/bin")}   # where Homebrew and the installers put it, outside a service's PATH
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


def _run(argv, timeout=TIMEOUT, input=None, env=None):
    """(exit code, stdout) of an engine's listing command; the environment is the process's own unless given."""
    given = {"stdin": subprocess.DEVNULL} if input is None else {"input": input, "cwd": tempfile.gettempdir()}
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env, **given)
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


# Claude Code lists its models in the answer to the SDK's `initialize`: a short process of its own, no turn and no model call.
# Not asked of a live session: its stdin is the session's, and an SDK `initialize` there also sets the hooks and the agents.
CLAUDE_ASK = json.dumps({"type": "control_request", "request_id": "hub-models", "request": {"subtype": "initialize"}}) + "\n"
CLAUDE_ARGS = ("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--setting-sources", "",
               "--strict-mcp-config", "--no-session-persistence", "--tools", "")
CLAUDE_FULL = re.compile(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?")
CLAUDE_SAID = re.compile(r"[A-Z][A-Za-z]* \d+(?:\.\d+)*")   # the head of a description: "Opus 5.6 · For complex work…"
CLAUDE_TIMEOUT = 15
ACCOUNT = {"active": None}   # the pool account the sessions are on (the page server and `hub engines` put it from the core's state)


def _claude_env(state_dir):
    """The environment the hub's Claude sessions have (their sign-in folder, login, network and remaps of the aliases: the
    question is what an alias stands for there), before the pool account's login; nothing of a session that called us."""
    from core import catalog, proxyrelay
    folder = catalog.claude_dir_setting(state_dir)
    env = {**proxyrelay.mask(platforms.current.owner_env(os.environ)), **catalog.user_env(folder)}
    env = {k: v for k, v in env.items() if k != "CLAUDECODE" and not k.startswith(
        ("HUB_", "CLAUDE_CODE_SESSION", "CLAUDE_CODE_MESSAGING_", "CLAUDE_CODE_CHILD_"))}
    if folder:
        env["CLAUDE_CONFIG_DIR"] = folder
    elif folder == "":
        env.pop("CLAUDE_CONFIG_DIR", None)
    return env


def _claude_key(state_dir):
    """What the list depends on, as one hash: the program (its file changes with a version), the sign-in folder and who is
    signed in there, the pool account, the login and the remaps of the environment. Another key — the list is read again."""
    if os.environ.get("HUB_NO_MODEL"):
        return ""
    from core import catalog, ownclaude
    cmd = ownclaude.command(state_dir)
    path = os.path.realpath(shutil.which(cmd[0]) or cmd[0]) if cmd else ""
    try:
        st = os.stat(path)
        exe = [path, st.st_mtime_ns, st.st_size]
    except OSError:
        exe = [path]
    env = _claude_env(state_dir)
    folder = env.get("CLAUDE_CONFIG_DIR") or ""
    try:
        with open(os.path.join(folder or os.path.expanduser("~"), ".claude.json"), encoding="utf-8") as f:
            who = json.load(f).get("oauthAccount") or {}
        who = [who.get("accountUuid"), who.get("organizationUuid")]
    except (OSError, ValueError, AttributeError):
        who = []
    named = {k: v for k, v in env.items() if catalog.model_remap(k) or k in (
        "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")}
    return hashlib.sha256(json.dumps([exe, cmd[1:], folder, who, ACCOUNT["active"], named], sort_keys=True)
                          .encode("utf-8", errors="surrogatepass")).hexdigest()[:32]


def _claude_label(row):
    """"Opus 5.6" from what the provider said: the full id the alias stands for, else the head of the description; the name
    as it is, when neither has a version. No version is ever guessed."""
    full = str(row.get("resolvedModel") or "")
    wide = " (1M)" if (full + str(row.get("value"))).lower().count("[1m]") else ""
    m = CLAUDE_FULL.fullmatch(re.sub(r"(?i)\[1m\]$", "", full))
    if m:
        return f"{m[1].capitalize()} {m[2]}" + (f".{m[3]}" if m[3] else "") + wide
    head = str(row.get("description") or "").split(" · ")[0].strip()
    if CLAUDE_SAID.fullmatch(head):
        return head + wide
    name = row.get("displayName")
    return name.strip() if isinstance(name, str) and name.strip() else str(row["value"])


def parse_claude(text):
    """Claude Code's answer to `initialize` -> (models, its version or None). The aliases the core knows (catalog.MODELS) keep
    their short id; a model the core has no alias for goes by its full claude-… id, which every version of the core takes (so
    a new model needs no change here, and a rollback keeps the sessions on it), with the provider's own word in `alias`.
    "default" is no model of its own: the one it stands for goes first, as the page takes the first of a list for a session
    that has chosen none and has not said what it runs; a second name of a listed model (opusplan) is left out. Nothing else of the answer
    (the account) is taken."""
    from core import catalog
    rows, version, usual = [], None, ""
    plain = lambda r: re.sub(r"(?i)\[1m\]$", "", str(r.get("resolvedModel") or ""))   # noqa: E731
    for line in text.splitlines():
        try:
            got = json.loads(line)["response"]["response"]
            listed = got["models"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(listed, list):
            rows = [r for r in listed if isinstance(r, dict) and isinstance(r.get("value"), str) and r["value"]]
            usual = next((plain(r) for r in rows if r["value"] == "default"), "")
            rows = [r for r in rows if r["value"] != "default"]
            rows.sort(key=lambda r: not usual or plain(r) != usual)   # stable: the provider's order otherwise
            version = got.get("claude_code_version") if isinstance(got.get("claude_code_version"), str) else None
    levels = engines.caps("claude").efforts
    short = {str(r.get("resolvedModel")) for r in rows if r["value"] in catalog.MODELS}
    out, seen = [], set()
    for r in rows:
        value, mid = r["value"], r["value"]
        if value not in catalog.MODELS:
            full = str(r.get("resolvedModel") or "")
            if not value.startswith("claude-"):
                mid = full + ("[1m]" if value.lower().endswith("[1m]") and not full.lower().endswith("[1m]") else "")
            if not CLAUDE_ID.fullmatch(mid) or mid in short:
                continue
        if mid in seen:
            continue
        seen.add(mid)
        said = r.get("supportedEffortLevels")
        efforts = [] if r.get("supportsEffort") is False else [e for e in levels if e in said] if isinstance(said, list) else list(levels)
        out.append({"id": mid, "label": _claude_label(r), "efforts": efforts, **({"alias": value} if value != mid else {})})
    return out, version


CLAUDE_ID = re.compile(r"claude-[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}(?:\[1[mM]\])?")


def _claude(state_dir, run):
    from core import ownclaude, profiles
    if os.environ.get("HUB_NO_MODEL"):   # tests: do not start the live claude
        return None, "Claude Code was not asked (HUB_NO_MODEL)"
    if os.environ.get("HUB_SESSION"):    # a session's environment is its own (its login, its remaps): only the hub asks
        return None, "the hub has not read Claude's models yet"
    cmd = ownclaude.command(state_dir)
    try:
        env = profiles.model_env({**_claude_env(state_dir), **{k: os.environ[k] for k in ownclaude.ENV if k in os.environ}},
                                 ACCOUNT["active"], state_dir)
        _, out = run([*cmd, *CLAUDE_ARGS], timeout=CLAUDE_TIMEOUT, input=CLAUDE_ASK, env=env)
    except subprocess.TimeoutExpired:
        return None, f"Claude Code did not list its models in {CLAUDE_TIMEOUT} s"
    except profiles.NoProfile:
        return None, "Claude Code has no sign-in to list its models with"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return None, f"Claude Code could not be started: {type(e).__name__}"
    models, _ = parse_claude(out)
    return (models, None) if models else (None, "this Claude Code did not list its models")


def _spare(provider):
    """The list to offer until the engine has answered once: Claude Code's standard aliases, with no version (nobody said
    which); an engine with no such aliases — nothing."""
    if provider not in KEYS:
        return []
    from core import catalog
    return [{"id": m, "label": m.capitalize(), "efforts": list(engines.caps(provider).efforts)} for m in catalog.MODELS]


def levels(state_dir, model):
    """The levels one model has, by its engine's list as kept on disk (never runs a program); None — not known."""
    choice = engines.parse(model)
    listed = _cached(state_dir, choice.provider)[0] if choice.model else None
    return next((list(m.get("efforts") or []) for m in listed or [] if isinstance(m, dict) and m.get("id") == choice.model), None)


def claude_models(state_dir):
    """(models, whether Claude Code itself listed them): its last good answer whatever its age, else the standard aliases.
    Reads the file only — for the snapshot, the settings and the commands; the page server keeps it fresh (keep)."""
    models, _ = _cached(state_dir, engines.DEFAULT_PROVIDER) if state_dir else (None, None)
    return (models, True) if models else (_spare(engines.DEFAULT_PROVIDER), False)


def claude_named(model, state_dir):
    """A model as typed -> the id the core takes: the provider's own word for a model the core has no alias for ("mythos")
    becomes its full id; anything else stays as typed."""
    return next((m["id"] for m in claude_models(state_dir)[0] if model and m.get("alias") == model), model)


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


KEYS = {"claude": _claude_key}   # engines whose list belongs to a version and a sign-in: another key — read it again
RETRY, RETRY_MAX = 300, 6 * 3600   # s: a failed reading of such an engine waits, doubling, unless its key changes
_failed = {}   # (provider, state folder) -> (key, how many in a row, until when, why)


def _kept_key(state_dir, provider):
    try:
        with open(_path(state_dir, provider), encoding="utf-8") as f:
            return json.load(f).get("key")
    except (OSError, ValueError, AttributeError):
        return None


def _cached(state_dir, provider):
    try:
        with open(_path(state_dir, provider), encoding="utf-8") as f:
            got = json.load(f)
        if provider in KEYS and "key" not in got:   # an earlier release's file: its constant list, not the engine's word
            return None, None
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


def read(provider, state_dir, now=None, run=_run, stale_ok=False, fresh=True):
    """The catalog of one engine (see the module doc). `now` and `run` are for tests. stale_ok: an expired list is given at
    once (with its age) and read again in the background — the page does not wait for an engine to answer. fresh False: ask
    the engine now, however young the list is. A failure never drops the last good list."""
    now = time.time() if now is None else now
    models, ts = _cached(state_dir, provider)
    key = KEYS[provider](state_dir) if provider in KEYS else None
    if fresh and models is not None and now - ts < TTL and (key is None or key == _kept_key(state_dir, provider)):
        return {"provider": provider, "models": models, "ok": True, "error": None, "age": int(now - ts)}
    if models is not None and stale_ok:
        with _refresh_lock:
            if (provider, state_dir) not in _refreshing:
                _refreshing.add((provider, state_dir))
                threading.Thread(target=_refresh, args=(provider, state_dir, now, run), daemon=True).start()
        return {"provider": provider, "models": models, "ok": True, "error": None, "age": int(now - ts)}
    held = _failed.get((provider, state_dir))
    if held and held[0] == key and now < held[2]:
        listed, error = None, held[3]
    else:
        listed, error = _from_engine(provider, state_dir, run)
        if key is not None and listed is None:
            fails = held[1] + 1 if held and held[0] == key else 1
            _failed[(provider, state_dir)] = (key, fails, now + min(RETRY * 2 ** (fails - 1), RETRY_MAX), error)
        else:
            _failed.pop((provider, state_dir), None)
    if listed is not None:
        try:
            os.makedirs(os.path.dirname(_path(state_dir, provider)), exist_ok=True)
            tmp = f"{_path(state_dir, provider)}.{os.getpid()}-{threading.get_ident()}.tmp"   # the page server and the CLI both write
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": now, "models": listed, **({} if key is None else {"key": key})}, f)
            os.replace(tmp, _path(state_dir, provider))
        except OSError:
            pass   # a list that is not kept is still a list
        return {"provider": provider, "models": listed, "ok": True, "error": None, "age": 0}
    return {"provider": provider, "models": models or _spare(provider), "ok": False, "error": error,
            "age": int(now - ts) if ts else None}


KEEP_EVERY = 30   # s between looks at the key


def keep(state_dir, stop, account=lambda: None, wanted=lambda: True, changed=lambda: None, run=_run):
    """The page server's thread: Claude's list is read at the hub's start and again when its key changes (a version, a
    sign-in) or its file is a quarter of a day old; a failure keeps the last good list and is retried later (read). changed()
    — the list is another one now, whoever read it: the open pages get it."""
    first, last = True, _cached(state_dir, "claude")[0]
    while not stop.is_set():
        try:
            if wanted():
                ACCOUNT["active"] = account()
                have, ts = _cached(state_dir, "claude")
                if first or have is None or time.time() - ts > RETRY_MAX or \
                        _kept_key(state_dir, "claude") != _claude_key(state_dir):
                    read("claude", state_dir, run=run, fresh=False)
                    first = False
                now = _cached(state_dir, "claude")[0]
                if now != last:
                    last = now
                    changed()
        except Exception as e:  # noqa: BLE001 — the page works on the last list
            print(f"web: Claude's models were not read: {type(e).__name__}", file=sys.stderr, flush=True)
        stop.wait(KEEP_EVERY)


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
