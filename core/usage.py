"""Spending and limits from the journal (owner request 2026-10-05: a plugin with limits and statistics) - for the
preinstalled "Spending" plugin (/api/usage).

Spending is the increments of cost_usd in turn.result. claude counts it cumulatively over the whole conversation: a
process restart with --resume does not reset it (05.10: one session went 614 -> 619 -> 626 across a dozen restarts), a
fork (old journals: there have been no forks since 04.10, but their turns still occur in archives) started from the
parent's accumulated total (474.99), sometimes from an earlier point of it (553.18 with the parent at 571.04). So a turn
costs the difference from this session's previous total; for a fork's first turn the previous one is the parent's nearest
total not above its own. A total below the previous one means the process came up from a saved point (02.10: 215.83 ->
207.98) or a new conversation began: the base is likewise the session's nearest previous total not above the new one,
and if there is none the turn costs the whole total. Missed events (rotation carries over only the tail) do not lose
money: their cost goes into the next turn.

Limits are account.limits (the window's share and its reset time). A window starts its own length before the reset or at
an early reset (the share dropped noticeably: 04.10 18:41 weekly 0.99 -> 0; a percent of jitter from parallel
sessions is not a reset). The forecast uses the pace over the last hours of the window, not minutes. Prices are those
claude gives (at API rates), not the subscription bill.

Journals are read lightly: only the needed lines, an archive once (its facts go to a file next to it, <archive>.usage.json),
the current journal - what was appended since last time.
"""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
import platforms
from core import archivefile, journal
from core.executors import reset_passed   # one "reset has passed" boundary shared with the executor queue
from core.zones import zone

TYPES = tuple(f'"type":"{t}"'.encode() for t in ("turn.result", "session.requested", "session.renamed", "account.limits",
                                                  "core.rejected", "module.model", "codex.spent"))
CODEX = "codex"   # the engine of Codex facts — account.limits and turns in tokens
MOD = "mod:"   # a module's spending (a model call through the core, module.model) - key mod:<name> next to session names
LENGTH = {"five_hour": 5 * 3600, "seven_day": 7 * 86400, "seven_day_opus": 7 * 86400, "seven_day_sonnet": 7 * 86400}
HORIZON = {"five_hour": 5 * 3600}      # the pace for the forecast is over the last hours of the window; weekly - over a day
MIN_SPAN = 15 * 60                     # a pace over less than a quarter of an hour is not a pace
RESET_DROP = 0.05                      # the share dropped by this much - an early reset; less is jitter
DAYS = 7
TOP = 12
HEAD = 200            # the type mark is at the start of the line: {"seq":...,"ts":...,"src":...,"type":...
CHUNK = 1 << 20       # an archive is read in chunks: a chunk in memory, not the file
# archive facts go to a file next to it (an archive does not change): a restarted page does not reread archives (25.10: the
# first /api/usage after a restart read 19 GB of archives for minutes); another file format or archive size - read the archive
SIDECAR = ".usage.json"
# what _fact takes changed - FORMAT + 1 (2: Codex turns in tokens, 3: the engine of limits, the Codex host);
# the set of types (TYPES) is checked by the file itself
FORMAT = 3
KINDS = [t.decode() for t in TYPES]   # the set of fact types - in the file next to the archive
# the file of the version before Codex turns: a Claude hub's archive holds no Codex facts, so
# its facts there are the same — kept, not reread (a reread of every archive took minutes, 25.10)
BEFORE_CODEX = (1, [k for k in KINDS if k != "codex.spent"])

_files = {}   # the current journal: path -> {"ino", "pos", "facts"} - read on from where we stopped
# archives: state folder -> {"read": archives read, "facts": {seq: fact}, "reader": the reading thread}. Each archive is
# read once; session tails that rotation repeats in every next journal are stored once (15.10: 70 thousand
# facts instead of 19 thousand, 58 MB in page memory - and growing with every archive)
_archives = {}
_lock = threading.Lock()   # the page asks from several threads; held for a moment: archives are read by a separate thread


class Busy(Exception):
    """The archives are still being read (the first time after an update - minutes): ask later."""


def reset():
    _files.clear()
    _archives.clear()


def _tokens(d):
    return (d.get("tokens_in") or 0) + (d.get("tokens_out") or 0)


def _fact(e):
    t, d = e["type"], e.get("data") or {}
    f = {"seq": e["seq"], "ts": e["ts"], "type": t, "entity": e.get("entity")}
    # Codex (experimental): Codex gives no money — a turn and a call of the core's model (codex.spent: the watcher…)
    # in tokens (per turn or call, not cumulative)
    if t == "codex.spent":
        f.update(tokens=_tokens(d), text=str(d.get("model") or ""), turns=None, ms=None)
        return f
    if t == "turn.result":
        if d.get("cost_usd") is None and d.get("engine") == "codex" and _tokens(d):
            f.update(tokens=_tokens(d), text=(d.get("text") or "").strip()[:200], turns=d.get("turns"),
                     ms=d.get("duration_ms"))
            return f
        if d.get("cost_usd") is None:
            return None
        f.update(cost=d["cost_usd"], text=(d.get("text") or "").strip()[:200], turns=d.get("turns"),
                 ms=d.get("duration_ms"))
    elif t == "session.requested":
        parent = d.get("fork_of") or (d.get("raised_by") if d.get("executor") else None)
        if not parent:
            return None
        f.update(parent=parent, fork=bool(d.get("fork_of")))
    elif t == "session.renamed":
        f["to"] = d.get("to")
    elif t == "core.rejected":  # what the core rejected did not happen (01.10: a rename to a taken name)
        f["of"] = d.get("of")
    elif t == "module.model":
        # written by the page (core/modelcall.py); the same type from the module itself (hubmod.fact: the mailbox sets channel
        # plugin) is not spending
        if d.get("channel") == "plugin" or not isinstance(e.get("entity"), str):
            return None
        usd = d.get("cost_usd")
        f.update(cost=usd if isinstance(usd, (int, float)) and not isinstance(usd, bool) and usd >= 0 else None,
                 ms=d.get("ms"), model=d.get("model"), ok=bool(d.get("ok")))
    else:
        f.update(windows=d.get("windows") or {}, status=d.get("status"), account=d.get("account"), gen=d.get("gen"))
        if d.get("engine") == CODEX:   # experiment: Codex limits are another series (a Claude fact stays as it was)
            f["engine"] = CODEX
    return f


def _scan(f, out, types=TYPES, fact=None):
    """Facts from the lines of file f (from its current position) go to out; returns how many bytes were read as whole
    lines. The needed lines are found in file chunks by searching for type marks (bytes.find), not by looping over
    lines: an archive has 120 thousand lines, only a few percent are needed (25.10: line-by-line parsing of 19 GB of
    archives took minutes, /api/usage did not answer)."""
    pos, buf, skipped = 0, b"", None   # read as whole lines; a half-written line; the length of the line being skipped
    while True:
        block = f.read(CHUNK)
        if not block:
            return pos
        if skipped is not None:   # the end of a long unneeded line (a state snapshot) - do not hold it in memory
            nl = block.find(b"\n")
            if nl < 0:
                skipped += len(block)
                continue
            pos += skipped + nl + 1
            skipped, block = None, block[nl + 1:]
        buf += block
        end = buf.rfind(b"\n") + 1
        for line in _lines(buf, end, types):
            try:
                got = (fact or _fact)(json.loads(line))
            except (ValueError, KeyError) + ((TypeError, AttributeError) if fact else ()):
                continue   # usage's own facts: a broken one is a bug to see, not to skip
            if got:
                out(got)
        pos += end
        buf = buf[end:]
        if len(buf) > HEAD and not any(t in buf[:HEAD] for t in types):
            skipped, buf = len(buf), b""


def _lines(buf, end, types=TYPES):
    """Lines of buf[:end] with a needed type mark in the first HEAD bytes - in file order."""
    hits = []
    for t in types:
        i = buf.find(t, 0, end)
        while i >= 0:
            start = buf.rfind(b"\n", 0, i) + 1
            stop = buf.find(b"\n", i, end) + 1
            if i + len(t) - start <= HEAD:
                hits.append((start, stop))
            i = buf.find(t, stop, end)
    for start, stop in sorted(set(hits)):
        yield buf[start:stop]


def _read(path):
    try:
        st = os.stat(path)
    except FileNotFoundError:
        _files.pop(path, None)
        return []
    c = _files.get(path)
    if not c or c["ino"] != st.st_ino or st.st_size < c["pos"]:  # a new file, or the journal was replaced by rotation
        c = _files[path] = {"ino": st.st_ino, "pos": 0, "facts": []}
    if st.st_size > c["pos"]:
        with open(path, "rb") as f:
            f.seek(c["pos"])
            c["pos"] += _scan(f, c["facts"].append)
    return c["facts"]


def _take(state_dir, paths):
    """The thread that reads the archives paths: each one's facts go into the shared ones by seq, without repeats."""
    a = _archives[state_dir]
    current = os.path.join(state_dir, "journal.jsonl")
    for p in paths:
        try:
            st = archivefile.stat(p)   # kept compressed: another file, read whole
            with _lock:   # the archive is the former current journal (rotation): take what was read from it, read the rest
                c = _files.get(current)
                same = c and c["ino"] and c["ino"] == st.st_ino   # without a file number (0) it cannot be matched - read whole
                known = (list(c["facts"]), c["pos"]) if same and c["pos"] <= st.st_size else None
            got = _archive(p, known) or []
        except FileNotFoundError:   # the archive was removed while we were looking
            got = []
        except Exception as e:   # noqa: BLE001 - an unreadable archive must not hold up the others nor repeat endlessly
            print(f"usage: archive {os.path.basename(p)} not read: {e!r}", file=sys.stderr, flush=True)
            got = []
        with _lock:
            a["read"].add(p)   # counted as read even if it failed below: otherwise facts() would keep starting a thread on it forever
            for fact in got:
                a["facts"].setdefault(fact["seq"], fact)


def _archive(path, known=None):
    """The facts of one archive: from the file next to it (<archive>.usage.json), if there is none - by reading the archive,
    and the file next to it is written for later. known - (facts, up to which byte) already read from this same file while
    it was the current journal: only the rest is read. No archive - None."""
    try:
        size = archivefile.size(path)   # of the content: the file next to it stays valid when the archive is compressed
    except FileNotFoundError:
        return None
    try:
        with open(path + SIDECAR, encoding="utf-8") as f:
            saved = json.load(f)
        got = saved.get("facts")
        if (saved.get("format"), saved.get("types")) in ((FORMAT, KINDS), BEFORE_CODEX) and saved.get("size") == size \
                and isinstance(got, list) and all(isinstance(x, dict) and isinstance(x.get("seq"), int)
                                                and isinstance(x.get("ts"), (int, float)) and isinstance(x.get("type"), str)
                                                for x in got):
            return got
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    got, pos = known or ([], 0)
    try:
        with archivefile.open_archive(path) as f:
            f.seek(pos)
            _scan(f, got.append)
    except FileNotFoundError:
        return None
    tmp = f"{path}{SIDECAR}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"format": FORMAT, "types": KINDS, "size": size, "facts": got}, f, ensure_ascii=False,
                      separators=(",", ":"))
        platforms.current.replace(tmp, path + SIDECAR)
    except (OSError, ValueError, TypeError):   # a read-only folder, text that cannot be written - read again next time
        try:
            os.remove(tmp)
        except OSError:
            pass
    return got


def facts(state_dir, wait=None):
    """The needed events of all journals by seq, without repeats (rotation carries session tails into the new journal).
    Unread archives are read by a separate thread; wait - how many seconds to wait for it (None - as long as needed), if
    it did not finish - Busy."""
    end = None if wait is None else time.monotonic() + wait
    while True:
        with _lock:
            a = _archives.setdefault(state_dir, {"read": set(), "facts": {}, "reader": None})
            pending = [p for p in journal.archives(state_dir) if p not in a["read"]]
            if not pending:
                by = dict(a["facts"])
                for f in _read(os.path.join(state_dir, "journal.jsonl")):
                    by.setdefault(f["seq"], f)
                break
            reader = a["reader"]
            if not reader or not reader.is_alive():
                reader = a["reader"] = threading.Thread(target=_take, args=(state_dir, pending), daemon=True,
                                                        name="usage-archives")
                reader.start()
        reader.join(None if end is None else max(0.0, end - time.monotonic()))
        if reader.is_alive():
            raise Busy()
    rejected = {f["of"] for f in by.values() if f["type"] == "core.rejected"}
    return [by[s] for s in sorted(by) if s not in rejected and by[s]["type"] != "core.rejected"]


def spends(items):
    """Turns with a price: [{session, ts, usd, text, turns, ms}] and session parents {fork or executor: parent}. A model
    call by a module is a separate item with key mod:<name> (the price is per call, not cumulative); without a price - usd None."""
    last, seen, forks, parents, out = {}, {}, {}, {}, []
    for f in items:
        n, t = f["entity"], f["type"]
        if t == "module.model" and f["cost"] != 0:
            out.append({"session": MOD + n, "ts": f["ts"], "usd": f["cost"], "text": f.get("model") or "",
                        "turns": None, "ms": f["ms"]})
        elif t == "session.requested":
            parents[n] = f["parent"]
            if f["fork"]:
                forks[n] = list(seen.get(f["parent"]) or [])
        elif t == "session.renamed" and f.get("to"):
            for box in (last, seen, forks, parents):  # a copy: events under the old name also occur afterwards (05.10)
                if n in box:
                    box[f["to"]] = list(box[n]) if isinstance(box[n], list) else box[n]
        elif t in ("turn.result", "codex.spent") and "tokens" in f:   # a Codex turn or core model call: "usd" holds tokens
            if f["tokens"] > 0:
                out.append({"session": n, "ts": f["ts"], "usd": f["tokens"], "text": f["text"], "turns": f["turns"],
                            "ms": f["ms"], "tokens": True})
        elif t == "turn.result":
            if n in forks:  # a fork's first turn: the base is the parent's nearest total not above its own
                prev = max((v for v in forks.pop(n) if v <= f["cost"]), default=0)
            else:
                prev = last.get(n, 0)
                if f["cost"] < prev:  # came up from an earlier point, or a new conversation
                    prev = max((v for v in seen[n] if v <= f["cost"]), default=0)
            seen.setdefault(n, []).append(f["cost"])
            usd = f["cost"] - prev
            last[n] = f["cost"]
            if usd > 0:
                out.append({"session": n, "ts": f["ts"], "usd": usd, "text": f["text"], "turns": f["turns"], "ms": f["ms"]})
    return out, parents


def _sum(items):
    by = {}
    for x in items:
        by[x["session"]] = by.get(x["session"], 0) + x["usd"]
    return {k: round(v, 4) for k, v in sorted(by.items(), key=lambda kv: -kv[1])}


def codex_length(name):
    """A Codex window of another length (experiment, hosts/codex_limits: codex_<N>m) - its length, seconds; otherwise None.
    One rule for "Usage" and the economy (core/budget)."""
    m = re.fullmatch(r"codex_([1-9][0-9]{0,6})m", name) if isinstance(name, str) else None
    return int(m.group(1)) * 60 if m else None


def _length(name):
    """A window's length, seconds: Claude's by name; Codex's unknown one by its minutes; otherwise None."""
    return LENGTH.get(name) or codex_length(name)


def windows(items, paid, now, account=None, engine=None):
    """Limit windows from the active account's latest account.limits: share, reset, start, spending in the window, the
    price of a percent, pace and forecast. account - the core's st["account"]: an account pool - the active one's series
    (different accounts' shares of the same window are different series, even with a reset at the same hour; an old
    process of another account writes after the switch too), without the limits of an old token if the active account
    took a fresh one (as reducer: account.limits). engine "codex" (experiment) - the series of Codex limits: one sign-in
    of the hub, no account name, never the Claude pool's; otherwise Claude's facts only."""
    account = account or {}
    active = account.get("active")
    fresh = (account.get("refreshed") or {}).get(active) or 0
    if engine == CODEX:
        points = [f for f in items if f["type"] == "account.limits" and f.get("engine") == CODEX]
    else:
        points = [f for f in items if f["type"] == "account.limits" and f.get("engine") != CODEX
                  and f.get("account") == active and (f.get("gen") or 0) >= fresh]
        # without a pool, the series of the machine's current login (reducer._current_login) with the unnamed readings
        # (an earlier core's, a process whose login is not known: the fold counts them as its); another login's is not
        login = account.get("login")
        if login:
            points = [f for f in points if f.get("login") in (None, login)]
    if not points:
        return [], None
    latest = points[-1]
    out = []
    for name, w in latest["windows"].items():
        length = _length(name) if isinstance(w, dict) else None
        if not length or not isinstance(w.get("used"), (int, float)):
            continue
        resets = w.get("resets") or 0
        start = resets - length if resets else latest["ts"] - length
        series = [(p["ts"], p["windows"][name]["used"]) for p in points
                  if isinstance((p["windows"].get(name) or {}).get("used"), (int, float))
                  and (p["windows"][name].get("resets") or 0) == resets]
        for (_, a), (ts, b) in zip(series, series[1:]):   # early reset: the share dropped, the deadline is the same
            if b <= a - RESET_DROP and ts > start:
                start = ts
        series = [(ts, u) for ts, u in series if ts >= start]
        gone = reset_passed(w, now)
        used = 0 if gone else w["used"]
        inside = [x for x in paid if x["ts"] >= start] if not gone else []
        total = round(sum(x["usd"] for x in inside), 4)
        rate = eta = at_reset = None
        if not gone and series:
            ts1, u1 = series[-1]
            ref = next(((ts, u) for ts, u in series if ts >= max(start, now - HORIZON.get(name, 86400))), None)
            if not ref or ref[0] >= ts1:
                ref = (start, 0)
            if ts1 - ref[0] >= MIN_SPAN and u1 > ref[1]:
                rate = (u1 - ref[1]) / (ts1 - ref[0])      # share per second
                eta = ts1 + (1 - u1) / rate
                at_reset = min(u1 + rate * (resets - ts1), 9.99) if resets else None
        out.append({"name": name, "used": used, "resets": resets or None, "start": start, "total": total,
                    "by": _sum(inside), "per_pct": round(total / (used * 100), 4) if used >= 0.01 else None,
                    "rate_h": rate * 100 * 3600 if rate else None, "eta": eta, "at_reset": at_reset,
                    "seen": series[-1][0] if series else None,
                    "gone": gone})   # the reset has passed: `used` is 0 not by a measurement - the page says "limit reset, no fresh reading"
    order = list(LENGTH)
    out.sort(key=lambda w: (order.index(w["name"]) if w["name"] in order else len(order), _length(w["name"])))
    return out, latest.get("status")


def report(state_dir, now=None, tz="UTC", account=None, wait=None):
    """The "Spending" report; wait - how long to wait for the archives to be read (facts), if not in time - Busy.
    Codex (experimental): Codex gives tokens, not dollars - the two never go into one sum. The main part is in
    dollars or in tokens (unit) - of the engine heard from last in the shown days (turns, limits); a hub with both gets
    the other one's part next to it, under "other", of the same form."""
    now = time.time() if now is None else now
    tzone = zone(tz)   # an unknown zone or no zone database - core/zones decides itself
    items = facts(state_dir, wait)
    paid, parents = spends(items)
    unpriced = [x for x in paid if x["usd"] is None]   # a module's model call without a price (timed out) is not zero
    paid = [x for x in paid if x["usd"] is not None]
    today = datetime.fromtimestamp(now, tzone).date()
    first = today - timedelta(days=DAYS - 1)
    shown = datetime(first.year, first.month, first.day, tzinfo=tzone).timestamp()
    usd = [x for x in paid if not x.get("tokens")]
    tokens = [x for x in paid if x.get("tokens")]
    # an engine is on the page when the shown days have its turns or its limits (a Codex trial a month ago - not). The
    # main part: dollars while Claude has turns in the shown days (the page does not jump on a hub with both); without
    # them - the engine heard from last (a hub moved to Codex: Codex on top, Claude's last reading under it)
    limits = [f for f in items if f["type"] == "account.limits" and f["ts"] >= shown]
    last = {"tokens": max([x["ts"] for x in tokens if x["ts"] >= shown] +
                          [f["ts"] for f in limits if f.get("engine") == CODEX], default=None),
            "usd": max([x["ts"] for x in usd if x["ts"] >= shown] +
                       [f["ts"] for f in limits if f.get("engine") != CODEX], default=None)}
    turns = any(x["ts"] >= shown for x in usd)
    main = "tokens" if last["tokens"] is not None and not turns and (last["usd"] or 0) < last["tokens"] else "usd"
    other = "usd" if main == "tokens" else "tokens"

    def part(paid, engine):
        days = []
        for i in range(DAYS - 1, -1, -1):
            day = today - timedelta(days=i)
            a = datetime(day.year, day.month, day.day, tzinfo=tzone).timestamp()
            b = (datetime(day.year, day.month, day.day, tzinfo=tzone) + timedelta(days=1)).timestamp()
            inside = [x for x in paid if a <= x["ts"] < b]
            days.append({"day": day.isoformat(), "start": a, "total": round(sum(x["usd"] for x in inside), 4),
                         "by": _sum(inside)})
        wins, status = windows(items, paid, now, account, engine)
        since = days[0]["start"]
        # the costliest turns are the sessions': short model calls by modules (hundreds at a cent) would crowd them out on
        # a quiet hub; codex:<who> - the core's Codex model (experiment), like a module
        top = sorted((x for x in paid if x["ts"] >= since and not x["session"].startswith((MOD, "codex:"))),
                     key=lambda x: -x["usd"])[:TOP]
        return {"days": days, "windows": wins, "status": status,
                "top": [{**x, "usd": round(x["usd"], 4)} for x in top]}

    of = {"tokens": lambda: part(tokens, CODEX), "usd": lambda: part(usd, None)}
    out = {"now": now, "tz": str(tzone), "unit": main, **of[main](), "parents": parents,
           "unpriced": _count(x for x in unpriced if x["ts"] >= shown)}
    if last[other] is not None:
        out["other"] = {"unit": other, **of[other]()}
    return out


def _count(items):
    by = {}
    for x in items:
        by[x["session"]] = by.get(x["session"], 0) + 1
    return by


# --- `hub spend`: read-only journal and archive token breakdown (no sidecar files, no message texts) ---
SPEND_BY = ("cause", "session", "task", "pair")
SPEND_LOOKBACK = 7200   # seconds before `since` scanned so turns finishing inside the window find their start/source
SPEND_TYPES = tuple(f'"type":"{t}"'.encode() for t in (
    "message.received", "turn.started", "turn.tool", "turn.result",
    "delegation.created", "delegation.done", "task.run_requested", "task.run_failed",
    "session.requested", "session.close_requested", "session.started",
    "schedule.due", "core.run_ended", "timer.fired",
    "permission.answered", "ask.answered", "question.answered", "secret.answered",
    "watch.alert", "cut.decided", "core.profile_size", "owner.notify", "core.rejected",
))
_SINCE_DUR = re.compile(r"^([1-9][0-9]{0,5})([mhd])$")
_SINCE_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_MARKER_RE = re.compile(r"^m(\d+)(x.*)?$")
_HEAD_SESSION = re.compile(r"\[hub:m\d+\s+from\s+session\s+([^\s\]]+)")
_HEAD_TASK = re.compile(r"\b(?:Task|REPLIED|STOPPED|TIMEOUT)\s+(d\d+)\b")


def parse_since(spec, now=None, tz="UTC"):
    """Parse --since value: relative duration (24h, 7d, 30m) or calendar date/datetime (YYYY-MM-DD[THH:MM[:SS]])."""
    now = time.time() if now is None else now
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("empty --since")
    s = spec.strip()
    m = _SINCE_DUR.fullmatch(s)
    if m:
        unit = {"m": 60, "h": 3600, "d": 86400}[m.group(2)]
        return now - int(m.group(1)) * unit
    tzone = zone(tz)
    m = _SINCE_DAY.fullmatch(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return datetime(y, mo, d, tzinfo=tzone).timestamp()
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as e:
        raise ValueError(f"invalid --since: {s}") from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tzone)
    return dt.timestamp()


def _head_hint(head):
    """Fallback cause/sender/task derived only from the structured [hub:...] header when the source event is outside the
    read window. The raw prompt_head text is never kept or returned."""
    if not isinstance(head, str) or not head:
        return None, None, None
    h = head[:400]
    task_m = _HEAD_TASK.search(h)
    task_id = task_m.group(1) if task_m else None
    sess_m = _HEAD_SESSION.search(h)
    sender = sess_m.group(1) if sess_m else None
    if not h.startswith("[hub:"):
        return None, sender, task_id
    if "from user" in h:
        return "owner", None, task_id
    if "from schedule" in h:
        return "schedule", None, task_id
    if "from core" in h:
        if "CLAUDE.md" in h or "Lessons" in h or "Reread" in h:
            return "core:lessons", None, task_id
        if "hub run run" in h:
            return "core:run", None, task_id
        if "is open, and you" in h or "hub wait" in h or "TIMEOUT" in h:
            return "core:reminder", None, task_id
        if "Could not raise" in h:
            return "core:task_failed", None, task_id
        return "core:other", None, task_id
    if "reply to task" in h or "REPLIED " in h:
        return "session:reply", sender, task_id
    if task_id or "Task from" in h:
        return "session:task", sender, task_id
    if sender:
        return "session:message", sender, task_id
    return "core:other", None, task_id


def _int_or_none(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _spend_fact(e):
    """Extract only safe numeric/structural fields from an event for `hub spend`. Never stores message texts."""
    t, d = e.get("type"), e.get("data") or {}
    seq, ts = e.get("seq"), e.get("ts")
    if not isinstance(seq, int) or not isinstance(ts, (int, float)):
        return None
    f = {"seq": seq, "ts": ts, "type": t, "entity": e.get("entity")}
    if t == "turn.started":
        mk = d.get("marker")
        f["marker"] = str(mk) if mk else ""
        hc, hs, ht = _head_hint(d.get("prompt_head"))
        if hc:
            f["hc"] = hc
        if hs:
            f["hs"] = hs
        if ht:
            f["ht"] = ht
    elif t == "turn.tool":
        pass
    elif t == "turn.result":
        f["tin"] = _int_or_none(d.get("tokens_in")) or 0
        f["tout"] = _int_or_none(d.get("tokens_out")) or 0
        f["ctx"] = _int_or_none(d.get("context")) or 0
        cr = (_int_or_none(d.get("cache_read_input_tokens"))
              or _int_or_none(d.get("cache_read"))
              or _int_or_none(d.get("tokens_cache_read"))
              or _int_or_none(d.get("tokens_cache"))
              or _int_or_none(d.get("cache_tokens")))
        cw = (_int_or_none(d.get("cache_creation_input_tokens"))
              or _int_or_none(d.get("cache_write"))
              or _int_or_none(d.get("tokens_cache_write")))
        if cr is not None:
            f["cr"] = cr
        if cw is not None:
            f["cw"] = cw
    elif t == "message.received":
        f["to"] = d.get("to")
        f["sender"] = d.get("sender")
        f["channel"] = d.get("channel")
        f["owner"] = d.get("owner") is True or d.get("owner") == "True"
        if d.get("about"):
            f["about"] = str(d.get("about"))
    elif t == "delegation.created":
        f["session"] = d.get("session")
        f["sender"] = d.get("sender")
        f["for_session"] = d.get("for_session")
        f["channel"] = d.get("channel")
        f["owner"] = d.get("owner") is True
    elif t == "delegation.done":
        f["did"] = e.get("entity") or d.get("id")
    elif t == "task.run_requested":
        f["sender"] = d.get("sender")
        f["owner"] = d.get("owner") is True
    elif t == "session.requested":
        f["raised_by"] = d.get("raised_by")
        f["executor"] = bool(d.get("executor"))
    elif t == "core.rejected":
        f["of"] = d.get("of")
    return f


def _spend_events(state_dir, since, until):
    """Read-only scan of relevant archives (.jsonl and .jsonl.gz) plus journal.jsonl, deduplicated by seq."""
    cutoff = since - SPEND_LOOKBACK
    by_seq = {}

    def keep(fact):
        # Keep delegation.created from any scanned archive so open tasks started earlier remain mapped.
        if fact["ts"] < cutoff and fact["type"] not in ("delegation.created", "core.rejected"):
            return
        if fact["ts"] >= until:
            return
        by_seq.setdefault(fact["seq"], fact)

    for p in journal.archives(state_dir):
        try:
            st = archivefile.stat(p)
        except FileNotFoundError:
            continue
        if st.st_mtime < cutoff:
            continue
        try:
            with archivefile.open_archive(p) as f:
                _scan(f, keep, types=SPEND_TYPES, fact=_spend_fact)
        except OSError:
            continue

    live = os.path.join(state_dir, "journal.jsonl")
    if os.path.exists(live):
        try:
            with open(live, "rb") as f:
                _scan(f, keep, types=SPEND_TYPES, fact=_spend_fact)
        except OSError:
            pass

    rejected = {f["of"] for f in by_seq.values() if f["type"] == "core.rejected"}
    return [by_seq[s] for s in sorted(by_seq) if s not in rejected and by_seq[s]["type"] != "core.rejected"]


def _classify_turn(ev, by_seq, tasks, active_task, last_task):
    """Determine (cause, task_id, task_role, pair_sender) for a turn.started event using event fields first."""
    name = ev.get("entity")
    mk = ev.get("marker") or ""
    m = _MARKER_RE.match(mk)
    cause = "other"
    task_id = None
    task_role = None
    pair_sender = None

    if m:
        base_seq = int(m.group(1))
        suf = m.group(2) or ""
        src = by_seq.get(base_seq)
        if src:
            st = src["type"]
            if st == "message.received":
                if src.get("owner"):
                    cause = "owner"
                elif src.get("channel") == "session" and src.get("sender"):
                    cause = "session:message"
                    pair_sender = src["sender"]
                elif src.get("channel") == "core":
                    cause = "core:other"
                elif src.get("channel") in ("web", "telegram", "cli"):
                    cause = "owner"
                else:
                    cause = "core:other"
                about = src.get("about") or ""
                if about.startswith("d"):
                    task_id = about
                    info = tasks.get(about) or {}
                    task_role = "executor" if info.get("executor") == name else "raiser"
            elif st == "delegation.created":
                cause = "session:task"
                task_id = f"d{base_seq}"
                task_role = "executor"
                if src.get("channel") == "session" and src.get("sender"):
                    pair_sender = src["sender"]
            elif st == "task.run_requested":
                cause = "session:task"
                if src.get("sender"):
                    pair_sender = src["sender"]
            elif st == "turn.result":
                if suf.startswith(("x1", "x2")):
                    cause = "session:reply"
                    who = src.get("entity")
                    if who and who != name:
                        pair_sender = who
                    did = active_task.get(who) or last_task.get(who)
                    if did:
                        task_id = did
                        task_role = "raiser"
                elif suf.startswith(("x5", "x7")):
                    cause = "core:lessons"
                else:
                    cause = "core:other"
            elif st == "session.close_requested":
                cause = "core:lessons" if suf.startswith("x5") else "core:other"
            elif st == "schedule.due":
                cause = "schedule"
            elif st == "core.run_ended":
                cause = "core:run"
            elif st == "timer.fired":
                cause = "core:reminder"
            elif st == "task.run_failed":
                cause = "core:task_failed"
            elif st in ("permission.answered", "ask.answered", "question.answered", "secret.answered"):
                cause = "owner"
            else:
                cause = "core:other"
        else:
            cause = ev.get("hc") or (
                "session:reply" if suf.startswith(("x1", "x2"))
                else "core:lessons" if suf.startswith(("x5", "x7"))
                else "core:other"
            )
            pair_sender = ev.get("hs")
            if ev.get("ht"):
                task_id = ev["ht"]
                task_role = "raiser" if cause == "session:reply" else "executor"

    if not task_id and name in active_task:
        task_id = active_task[name]
        task_role = "executor"

    return cause, task_id, task_role, pair_sender


def _bucket():
    return {"turns": 0, "tokens_in": 0, "tokens_out": 0, "ctx_sum": 0, "ctx_n": 0,
            "thin_turns": 0, "thin_tokens_in": 0, "cache_read": 0, "cache_write": 0,
            "has_cache_read": False, "has_cache_write": False}


def _add_turn(b, t):
    b["turns"] += 1
    b["tokens_in"] += t["tin"]
    b["tokens_out"] += t["tout"]
    if t["ctx"] > 0:
        b["ctx_sum"] += t["ctx"]
        b["ctx_n"] += 1
    if t["tools"] <= 1:
        b["thin_turns"] += 1
        b["thin_tokens_in"] += t["tin"]
    if t["cr"] is not None:
        b["cache_read"] += t["cr"]
        b["has_cache_read"] = True
    if t["cw"] is not None:
        b["cache_write"] += t["cw"]
        b["has_cache_write"] = True


def _finish_bucket(b):
    turns = b["turns"]
    out = {
        "turns": turns,
        "tokens_in": b["tokens_in"],
        "tokens_out": b["tokens_out"],
        "avg_context": round(b["ctx_sum"] / b["ctx_n"]) if b["ctx_n"] else 0,
        "thin_turns": b["thin_turns"],
        "thin_share": round(b["thin_turns"] / turns, 4) if turns else 0.0,
        "thin_tokens_in": b["thin_tokens_in"],
    }
    if b["has_cache_read"]:
        out["cache_read"] = b["cache_read"]
    if b["has_cache_write"]:
        out["cache_write"] = b["cache_write"]
    return out


def spend(state_dir, since=None, now=None, by="cause", tz="UTC"):
    """Read-only token/turn spending report over journals and compressed archives. Never returns message texts."""
    if by not in SPEND_BY:
        raise ValueError(f"invalid --by: {by}")
    now = time.time() if now is None else now
    if since is None:
        since = now - 86400
    events = _spend_events(state_dir, since, now)
    by_seq = {e["seq"]: e for e in events}

    tasks = {}          # dN -> {"task": dN, "executor": str, "raiser": str}
    active_task = {}    # session -> dN
    last_task = {}      # session -> dN
    cur = {}            # session -> active turn dict
    turns = []
    pair_letters = {}   # (sender, to) -> count

    for e in events:
        t = e["type"]
        n = e.get("entity")
        if t == "delegation.created":
            did = f"d{e['seq']}"
            sess = e.get("session")
            raiser = e.get("for_session") or e.get("sender") or ("owner" if e.get("owner") else "hub")
            tasks[did] = {"task": did, "executor": sess or "", "raiser": raiser}
            if sess:
                active_task[sess] = did
                last_task[sess] = did
        elif t == "delegation.done":
            did = e.get("did")
            info = tasks.get(did)
            if info and active_task.get(info["executor"]) == did:
                active_task.pop(info["executor"], None)
        elif t == "message.received":
            if e["ts"] >= since and e.get("channel") == "session" and e.get("sender") and e.get("to"):
                k = (e["sender"], e["to"])
                pair_letters[k] = pair_letters.get(k, 0) + 1
        elif t == "turn.started" and n:
            cause, task_id, task_role, pair_sender = _classify_turn(e, by_seq, tasks, active_task, last_task)
            cur[n] = {"session": n, "ts": e["ts"], "cause": cause, "task": task_id, "task_role": task_role,
                      "pair_sender": pair_sender, "tools": 0}
        elif t == "turn.tool" and n in cur:
            cur[n]["tools"] += 1
        elif t == "turn.result" and n:
            info = cur.pop(n, {"session": n, "ts": e["ts"], "cause": "other",
                               "task": active_task.get(n), "task_role": "executor" if n in active_task else None,
                               "pair_sender": None, "tools": 0})
            if e["ts"] >= since:
                info.update(tin=e.get("tin") or 0, tout=e.get("tout") or 0, ctx=e.get("ctx") or 0,
                            cr=e.get("cr"), cw=e.get("cw"))
                turns.append(info)

    total_b = _bucket()
    for tr in turns:
        _add_turn(total_b, tr)
    total = _finish_bucket(total_b)
    tot_in = total["tokens_in"] or 1

    rows = []
    if by in ("cause", "session"):
        groups = {}
        for tr in turns:
            key = tr["cause"] if by == "cause" else tr["session"]
            _add_turn(groups.setdefault(key, _bucket()), tr)
        for key, b in sorted(groups.items(), key=lambda kv: (-kv[1]["tokens_in"], -kv[1]["turns"], kv[0])):
            row = _finish_bucket(b)
            row["key"] = key
            row["share"] = round(row["tokens_in"] / tot_in, 4) if total["tokens_in"] else 0.0
            rows.append(row)
    elif by == "task":
        groups = {}
        roles = {}
        for tr in turns:
            did = tr.get("task")
            if not did:
                continue
            _add_turn(groups.setdefault(did, _bucket()), tr)
            rc = roles.setdefault(did, {"executor": 0, "raiser": 0})
            if tr.get("task_role") == "raiser":
                rc["raiser"] += 1
            else:
                rc["executor"] += 1
        for did, b in sorted(groups.items(), key=lambda kv: (-kv[1]["tokens_in"], -kv[1]["turns"], kv[0])):
            meta = tasks.get(did) or {"task": did, "executor": "", "raiser": ""}
            rc = roles[did]
            row = _finish_bucket(b)
            row.update(task=did, executor=meta["executor"], raiser=meta["raiser"],
                       executor_turns=rc["executor"], raiser_turns=rc["raiser"],
                       share=round(row["tokens_in"] / tot_in, 4) if total["tokens_in"] else 0.0)
            rows.append(row)
    elif by == "pair":
        groups = {}
        for k in pair_letters:
            groups.setdefault(k, _bucket())
        for tr in turns:
            snd = tr.get("pair_sender")
            if snd and tr["session"]:
                _add_turn(groups.setdefault((snd, tr["session"]), _bucket()), tr)
        for (snd, dst), b in sorted(groups.items(),
                                    key=lambda kv: (-kv[1]["tokens_in"], -pair_letters.get(kv[0], 0), -kv[1]["turns"], kv[0])):
            row = _finish_bucket(b)
            row.update({"from": snd, "to": dst, "letters": pair_letters.get((snd, dst), 0),
                        "share": round(row["tokens_in"] / tot_in, 4) if total["tokens_in"] else 0.0})
            rows.append(row)

    return {"since": since, "until": now, "tz": str(zone(tz)), "by": by, "total": total, "rows": rows}


def _fmt_tok(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def format_spend(rep, tz=None):
    """Format spend() result as a compact table for a terminal (no message texts)."""
    tzone = zone(tz or rep.get("tz") or "UTC")
    since_s = datetime.fromtimestamp(rep["since"], tzone).strftime("%Y-%m-%d %H:%M")
    tot = rep["total"]
    has_cache = "cache_read" in tot
    head = (f"Spend since {since_s} ({rep['by']}): {tot['turns']} turns, {_fmt_tok(tot['tokens_in'])} in"
            + (f", {_fmt_tok(tot['cache_read'])} cache" if has_cache else "")
            + f", avg ctx {_fmt_tok(tot['avg_context'])}, 0-1 tools {round(tot['thin_share'] * 100)}% ({tot['thin_turns']})")
    lines = [head]
    rows = rep["rows"]
    if not rows:
        lines.append("  (no data)")
        return "\n".join(lines)
    by = rep["by"]
    if by in ("cause", "session"):
        w = max(len(by), *(len(r["key"]) for r in rows))
        w = min(max(w, 12), 40)
        hdr = f"{by:<{w}}  {'turns':>5}  {'in':>8}  {'%':>4}" + (f"  {'cache':>8}" if has_cache else "") + f"  {'avg ctx':>7}  {'0-1 tools':>10}"
        lines.append(hdr)
        for r in rows:
            c = f"  {_fmt_tok(r.get('cache_read', 0)):>8}" if has_cache else ""
            thin = f"{round(r['thin_share'] * 100):>3}% ({r['thin_turns']})"
            lines.append(f"{r['key'][:w]:<{w}}  {r['turns']:>5}  {_fmt_tok(r['tokens_in']):>8}  {round(r['share'] * 100):>3}%{c}  {_fmt_tok(r['avg_context']):>7}  {thin:>10}")
    elif by == "task":
        w_t = max(4, *(len(r["task"]) for r in rows))
        w_e = min(24, max(8, *(len(r["executor"] or "-") for r in rows)))
        w_r = min(20, max(6, *(len(r["raiser"] or "-") for r in rows)))
        hdr = f"{'task':<{w_t}}  {'executor':<{w_e}}  {'raiser':<{w_r}}  {'turns':>5}  {'in':>8}" + (f"  {'cache':>8}" if has_cache else "") + f"  {'avg ctx':>7}  {'0-1 tools':>10}"
        lines.append(hdr)
        for r in rows:
            c = f"  {_fmt_tok(r.get('cache_read', 0)):>8}" if has_cache else ""
            thin = f"{round(r['thin_share'] * 100):>3}% ({r['thin_turns']})"
            lines.append(f"{r['task']:<{w_t}}  {(r['executor'] or '-')[:w_e]:<{w_e}}  {(r['raiser'] or '-')[:w_r]:<{w_r}}  {r['turns']:>5}  {_fmt_tok(r['tokens_in']):>8}{c}  {_fmt_tok(r['avg_context']):>7}  {thin:>10}")
    elif by == "pair":
        labels = [f"{r['from']} -> {r['to']}" for r in rows]
        w = min(44, max(12, *(len(x) for x in labels)))
        hdr = f"{'pair':<{w}}  {'letters':>7}  {'turns':>5}  {'in':>8}" + (f"  {'cache':>8}" if has_cache else "") + f"  {'avg ctx':>7}  {'0-1 tools':>10}"
        lines.append(hdr)
        for r, lab in zip(rows, labels):
            c = f"  {_fmt_tok(r.get('cache_read', 0)):>8}" if has_cache else ""
            thin = f"{round(r['thin_share'] * 100):>3}% ({r['thin_turns']})"
            lines.append(f"{lab[:w]:<{w}}  {r['letters']:>7}  {r['turns']:>5}  {_fmt_tok(r['tokens_in']):>8}{c}  {_fmt_tok(r['avg_context']):>7}  {thin:>10}")
    return "\n".join(lines)
