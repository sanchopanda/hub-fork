"""OpenCode's providers: which of them are connected, and what is left on their accounts.

OpenCode has no limits of its own: it bills by the tokens of each provider's account. The page shows what is left on
the account of every provider that has a balance API and a key in OpenCode's `auth.json` (DeepSeek, OpenRouter), and the
model lists show only the providers that are connected:

- a sign-in in `auth.json` (a key or OAuth), or one of OpenCode's own lists (`opencode auth list`: its credentials and the
  providers it finds in the environment) — the id of a provider and its name there match when both are lowercased and
  stripped of everything but letters and digits ("github-copilot" and "GitHub Copilot");
- the free models of OpenCode itself (`opencode/…`);
- a provider of the owner's `opencode.json` with its own key, or one whose server answers now (LM Studio and the like).

Everything else (the hundreds of models of providers with no account here) is hidden. A key is read from `auth.json` when
it is asked for, goes only to its own provider's host, and is never written, logged or returned.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

TTL = 300         # s: a balance is asked again after five minutes
RETRY = 60        # s: a failed one is asked again sooner
PROBE_TIMEOUT = 2
ASK_TIMEOUT = 8
FREE = "opencode"   # the provider of OpenCode's own free models
NAMES = {"deepseek": "DeepSeek", "openrouter": "OpenRouter"}
HOSTS = {"deepseek": "https://api.deepseek.com", "openrouter": "https://openrouter.ai/api/v1"}


def _folder(env, home_sub):
    base = os.environ.get(env) or os.path.expanduser(home_sub)
    return os.path.join(base, "opencode")


def auth_file():
    return os.environ.get("HUB_OPENCODE_AUTH") or os.path.join(_folder("XDG_DATA_HOME", os.path.join("~", ".local", "share")), "auth.json")


def config_file():
    own = os.environ.get("HUB_OPENCODE_CONFIG")
    if own:
        return own
    folder = _folder("XDG_CONFIG_HOME", os.path.join("~", ".config"))
    for name in ("opencode.json", "opencode.jsonc"):
        if os.path.isfile(os.path.join(folder, name)):
            return os.path.join(folder, name)
    return os.path.join(folder, "opencode.json")


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {}
    for attempt in (text, re.sub(r"(?m)^\s*//.*$", "", text)):   # opencode.jsonc may carry whole-line comments
        try:
            got = json.loads(attempt)
            return got if isinstance(got, dict) else {}
        except ValueError:
            continue
    return {}


def credentials():
    """{provider: entry} of OpenCode's sign-in file; an entry is read here only to see its kind and to take its key."""
    return {k: v for k, v in _json(auth_file()).items() if isinstance(v, dict)}


# --- which providers are connected ---

def answers(url):
    """Whether a server answers now: any HTTP answer counts, an error page too; a refused or timed-out connection does not.
    Straight to the address (these are the owner's own servers, local or on the network), not through a proxy."""
    import http.client
    import urllib.parse
    try:
        parts = urllib.parse.urlsplit(url)
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        conn = cls(parts.hostname, parts.port, timeout=PROBE_TIMEOUT)
        try:
            conn.request("GET", parts.path or "/")
            conn.getresponse().read(1)
            return True
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 — a malformed address, a refused or a timed-out connection: nobody answers
        return False


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _listed_names(run, exe):
    """The names OpenCode's `auth list` prints, normalized: its credentials and the providers it found in the environment."""
    try:
        code, out = run([exe, "auth", "list"])
    except Exception:   # noqa: BLE001 — a command that cannot run only means one source less
        return set()
    if code != 0:
        return set()
    names = set()
    for line in re.sub(r"\x1b\[[0-9;]*m", "", out or "").splitlines():
        if line.lstrip().startswith("●"):
            words = line.split("●", 1)[1].split()
            if len(words) >= 2:   # "<name…> <kind or variable>"
                names.add(_norm("".join(words[:-1])))
    return names


def only_connected(models, run, exe="opencode", probe=None):
    """The models of the providers that are connected (see the module doc). An empty result gives the list back as it was:
    a machine whose sign-in cannot be read must not lose every model."""
    probe = probe or answers
    seen = {m["id"].split("/", 1)[0] for m in models if "/" in m["id"]}
    signed = set(credentials())
    named = _listed_names(run, exe)
    config = (_json(config_file()).get("provider") or {})
    config = config if isinstance(config, dict) else {}
    keep = {FREE} | (seen & signed) | {p for p in seen if _norm(p) in named}
    asked = {}
    for p in seen - keep:
        opts = (config.get(p) or {}).get("options") if isinstance(config.get(p), dict) else None
        opts = opts if isinstance(opts, dict) else {}
        if opts.get("apiKey"):
            keep.add(p)
        elif isinstance(opts.get("baseURL"), str) and opts["baseURL"]:
            if opts["baseURL"] not in asked:
                asked[opts["baseURL"]] = probe(opts["baseURL"])
            if asked[opts["baseURL"]]:
                keep.add(p)
    got = [m for m in models if m["id"].split("/", 1)[0] in keep]
    return got or models


# --- what is left on the accounts ---

def _get(url, key):
    """GET with the key as a Bearer header, through the owner's proxy the way the hub's other outside asks go (core/net); a
    status of 400 or more is an HTTPError, as urllib's."""
    import urllib.parse
    from core import net
    parts = urllib.parse.urlsplit(url)
    conn = net.connection(parts.scheme, parts.hostname, parts.port or 443, ASK_TIMEOUT)
    try:
        conn.request("GET", parts.path + (f"?{parts.query}" if parts.query else ""),
                     headers={"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "hub"})
        resp = conn.getresponse()
        body = resp.read(1 << 20)
        if resp.status >= 400:
            raise urllib.error.HTTPError(url, resp.status, "error", {}, None)
        return json.loads(body.decode("utf-8", "replace"))
    finally:
        conn.close()


def _number(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float("inf") else None


def _deepseek(key, get):
    infos = (get(HOSTS["deepseek"] + "/user/balance", key) or {}).get("balance_infos") or []
    first = next((i for i in infos if isinstance(i, dict) and _number(i.get("total_balance")) is not None), None)
    if not first:
        return None
    return {"left": _number(first["total_balance"]), "total": None, "currency": str(first.get("currency") or "")}


def _openrouter(key, get):
    try:
        data = (get(HOSTS["openrouter"] + "/credits", key) or {}).get("data") or {}
        total, used = _number(data.get("total_credits")), _number(data.get("total_usage"))
        if total is not None and used is not None:
            return {"left": round(total - used, 4), "total": total, "currency": "USD"}
        return None
    except urllib.error.HTTPError as e:
        if e.code not in (401, 403):
            raise
    data = (get(HOSTS["openrouter"] + "/key", key) or {}).get("data") or {}   # a key that cannot read the credits: its own limit
    left, limit = _number(data.get("limit_remaining")), _number(data.get("limit"))
    return {"left": left, "total": limit, "currency": "USD"} if left is not None else None


FETCH = {"deepseek": _deepseek, "openrouter": _openrouter}

_lock = threading.Lock()
_cache = {}          # provider -> entry
_running = set()     # state dirs with a refresh going now


def forget():
    with _lock:
        _cache.clear()
        _running.clear()
        _checked.clear()


def _keys():
    return {p: e["key"] for p, e in credentials().items() if p in FETCH and isinstance(e.get("key"), str) and e["key"]}


def _stale(entry, now):
    return entry is None or now - entry["ts"] >= (TTL if entry["ok"] else RETRY)


def balances(state_dir, now=None, get=_get):
    """{provider: entry} for the providers that have a key here and a balance API. An entry is
    {"ok": True, "label", "left", "total", "currency", "ts"} or {"ok": False, "label", "error", "ts"} — no data is
    never a zero. A fresh one is kept five minutes (a failed one, a minute)."""
    now = time.time() if now is None else now
    keys = _keys()
    with _lock:
        for p in [p for p in _cache if p not in keys]:
            del _cache[p]
        todo = [p for p in keys if _stale(_cache.get(p), now)]
    for p in todo:
        label = NAMES.get(p, p)
        try:
            got = FETCH[p](keys[p], get)
            entry = {"ok": True, "label": label, **got, "ts": now} if got else {"ok": False, "label": label, "error": "no balance in the answer", "ts": now}
        except Exception as e:   # noqa: BLE001 — a failed ask is "no data"; only the kind of the error is kept: its text may hold a header
            entry = {"ok": False, "label": label, "error": type(e).__name__, "ts": now}
        with _lock:
            _cache[p] = entry
    with _lock:
        return {p: dict(e) for p, e in _cache.items() if p in keys}


_checked = {}        # state dir -> when peek last looked whether anything is stale


def peek(state_dir, now=None):
    """What is known now, at once; the cache is brought up to date in the background, looked at most every half a minute (the
    snapshot is built on every change and must not wait for a provider or read the sign-in file each time)."""
    now = time.time() if now is None else now
    with _lock:
        have = {p: dict(e) for p, e in _cache.items()}
        go = state_dir not in _running and now - _checked.get(state_dir, 0) >= 30
        if go:
            _running.add(state_dir)
            _checked[state_dir] = now
    if go:
        def work():
            try:
                balances(state_dir)
            finally:
                with _lock:
                    _running.discard(state_dir)
        threading.Thread(target=work, daemon=True).start()
    return have
