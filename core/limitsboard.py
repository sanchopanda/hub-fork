"""What each engine's limits are, for showing (fork stage 3). Nothing here decides anything: accounts, the executors' economy
and the budget keep their own numbers; this is the board the page, `hub limits` and the model window read.

A row per provider: `{"provider", "windows": [{"key", "label", "used", "resets"}], "spend", "ts", "error"}`.
- window: `used` is a share 0…1, `resets` seconds since the epoch or None (no reset known); `key` is the engine's window
  (five_hour, seven_day, …; agy: `gemini_five_hour`…), `label` a plain English name the page translates by key;
- spend: engines billed by tokens (OpenCode) have no window — `{"day": {"in", "out"}, "week": {…}}`;
- ts: when the engine last said it; error: one line when the last read failed (the windows of the read before stay).
Sources are facts in the journal: `account.limits` (Claude Code's and Codex's own events), `limits.read` (a poll of an engine
that has a command for it) and the turns of an engine billed by tokens. State lives in `st["provider_limits"]`.
"""
import calendar
import re
import time

from core import engines

WINDOW_LABELS = {"five_hour": "5 hours", "seven_day": "week", "seven_day_opus": "week Opus", "seven_day_sonnet": "week Sonnet"}
AGY_GROUPS = {"gemini models": "gemini", "claude and gpt models": "3p"}   # the groups `agy usage` prints
AGY_WINDOWS = {"five hour limit remaining": "five_hour", "weekly limit remaining": "seven_day"}
EPOCH = 86400   # a reset before this is "no reset" (agy prints 1970-01-01 for a window that has not been touched)


def _share(value):
    return min(1.0, max(0.0, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def window(key, used, resets, label=None):
    return {"key": key, "label": label or WINDOW_LABELS.get(key) or key, "used": _share(used),
            "resets": resets if isinstance(resets, (int, float)) and resets > EPOCH else None}


def row(provider, windows, ts, *, spend=None, error=None):
    """One provider's row; an unknown provider is an error (core/engines.caps)."""
    engines.caps(provider)
    return {"provider": provider, "windows": [w for w in windows if w["used"] is not None], "spend": spend, "ts": ts,
            "error": error}


def provider_of_fact(data):
    """Whose limits a fact is: its `engine` (Codex says so) or `provider` (a poll says so), otherwise Claude Code's."""
    engine = data.get("engine") or data.get("provider")
    return engine if engine in engines.PROVIDERS else engines.DEFAULT_PROVIDER


def from_account_limits(data):
    """The windows of an `account.limits` fact (Claude Code's rate_limit_event, Codex's rate limits)."""
    out = []
    for key, w in (data.get("windows") or {}).items():
        if isinstance(w, dict) and key != "suspended":   # a model suspension is not a limit window
            out.append(window(key, w.get("used"), w.get("resets"), None if key in WINDOW_LABELS else key))
    order = list(WINDOW_LABELS)
    return sorted(out, key=lambda w: order.index(w["key"]) if w["key"] in order else len(order))


def _iso(text):
    """`2026-12-13T07:18:53Z` -> seconds since the epoch; None when it does not read."""
    try:
        return calendar.timegm(time.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, AttributeError, OverflowError):
        return None


def from_agy_usage(text):
    """The windows of `agy usage`: lines `<group>\\t<window> Remaining\\t<N>%\\t<reset ISO time>`. Antigravity shares a weekly
    and a five-hour limit inside each of its two model groups (Gemini; Claude and GPT)."""
    out = []
    for line in str(text).splitlines():
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) < 3:
            continue
        group, win = AGY_GROUPS.get(parts[0].lower()), AGY_WINDOWS.get(parts[1].lower())
        hit = re.match(r"(\d{1,3})\s*%", parts[2])
        if not (group and win and hit):
            continue
        resets = _iso(parts[3]) if len(parts) > 3 else None
        out.append(window(f"{group}_{win}", 1 - int(hit.group(1)) / 100, resets,
                          f"{parts[0]} · {WINDOW_LABELS[win]}"))
    return out


def note(st, provider, windows, ts, *, spend=None, error=None):
    """Put a provider's row into the state. A failed read (error, no windows) keeps the windows of the read before."""
    board = st.setdefault("provider_limits", {})
    before = board.get(provider) or {}
    new = row(provider, windows, ts, spend=spend, error=error)
    if error and not new["windows"]:
        new["windows"], new["ts"] = before.get("windows") or [], before.get("ts") or ts
    if spend is None:
        new["spend"] = before.get("spend")
    board[provider] = new
    return new


SPEND_KEEP = 14   # days of daily totals kept


def note_spend(st, sess, data, ts):
    """A turn's tokens into the spend of an engine billed by tokens (its passport: limits_source token-spend); any other
    session's turn is not counted here. The day is the owner's local day."""
    host = ((sess or {}).get("info") or {}).get("host")
    if host not in engines.PROVIDERS or engines.caps(host).limits_source != "token-spend" or not data.get("turns"):
        return
    from core import owner
    day = owner._local(ts, (st.get("owner") or {}).get("tz") or "UTC").strftime("%Y-%m-%d")
    spent = st.setdefault("provider_spend", {}).setdefault(host, {})
    tin, tout = spent.get(day, [0, 0])
    spent[day] = [tin + int(data.get("tokens_in") or 0), tout + int(data.get("tokens_out") or 0)]
    for old in sorted(spent)[:-SPEND_KEEP]:
        del spent[old]
    note(st, host, (st.get("provider_limits") or {}).get(host, {}).get("windows") or [], ts)   # the row's ts: it said something


def exhausted_reset(st, provider, ts, prefix=""):
    """When the used-up window of the provider resets (the latest one ahead of ts), or None: none is used up, or no reset is
    known. prefix: only the windows of one group (agy: `gemini_…` or `3p_…`)."""
    row = (st.get("provider_limits") or {}).get(provider) or {}
    ahead = [w["resets"] for w in row.get("windows") or [] if (w.get("used") or 0) >= 0.999 and str(w.get("key") or "").startswith(prefix)
             and isinstance(w.get("resets"), (int, float)) and w["resets"] > ts]
    return max(ahead) if ahead else None


def spend_of(st, provider, now):
    """{"day": {"in","out"}, "week": {…}} of a provider billed by tokens: the owner's local today and the last seven local
    days, today included; None for an engine that is not billed by tokens or has nothing counted."""
    spent = (st.get("provider_spend") or {}).get(provider)
    if not spent:
        return None
    from core import owner
    import datetime
    tz = (st.get("owner") or {}).get("tz") or "UTC"
    today = owner._local(now, tz).date()
    out = {"day": {"in": 0, "out": 0}, "week": {"in": 0, "out": 0}}
    for day, (tin, tout) in spent.items():
        try:
            age = (today - datetime.date.fromisoformat(day)).days
        except ValueError:
            continue
        for key, span in (("day", 0), ("week", 6)):
            if 0 <= age <= span:
                out[key]["in"] += tin
                out[key]["out"] += tout
    return out


def view(st, now, age=True):
    """The four providers' rows: a provider with nothing yet has an empty row; `age` is seconds since the engine last said it
    (None — never). The page's snapshot leaves it out (age=False): the page counts it on its own clock, so the snapshot
    does not change by itself."""
    board = (st or {}).get("provider_limits") or {}
    out = {}
    for provider in engines.PROVIDERS:
        r = board.get(provider) or row(provider, [], None)
        out[provider] = {**r, "spend": spend_of(st, provider, now) or r.get("spend"),
                         **({"age": int(now - r["ts"]) if r.get("ts") else None} if age else {})}
    return out


# --- engines read by a command of their own ------------------------------------------------------------------------------
POLL_EVERY = 300   # s between two reads of one engine
POLL_TIMEOUT = 40  # s a read may take
POLLED = {"agy": ("usage", from_agy_usage)}   # provider -> (the engine's subcommand, its parser)


def poll(provider, run=None):
    """Read an engine's limits by its own command: (windows, error). No binary — (None, None): nothing to show, no error."""
    import subprocess
    from core import enginecatalog
    sub, parse = POLLED[provider]
    exe = enginecatalog.binary(provider)
    if not exe:
        return None, None
    try:
        done = (run or subprocess.run)([exe, sub], capture_output=True, text=True, timeout=POLL_TIMEOUT,
                                       stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [], f"{provider} {sub} did not answer in {POLL_TIMEOUT} s"
    except OSError as e:
        return [], f"{provider} {sub} could not be started: {type(e).__name__}"
    if done.returncode != 0:
        return [], f"{provider} {sub} exited with {done.returncode}"
    windows = parse(done.stdout)
    return (windows, None) if windows else ([], f"{provider} {sub} printed no limits (is it signed in?)")
