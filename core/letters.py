"""Letters between sessions (hub.json `letters`, fork): a plain `hub send` of one session to another wakes nobody.

It lies aside at the recipient, as `--fyi` does, and rides with its next turn (reducer._ride): a week of one hub's
journal had 3090 of 4318 turns begun by another session's letter, half of them with one tool call or none. A turn is
woken only when asked:
- `hub send --ask` — "I need your answer or an action, my work stops": once per direction of a pair until it is answered
  (ASK_OPEN at most), and no more than letters.pair_limit (4; 0 — no limit) asks of a pair within an hour. The first
  answer, a letter or the turn's result (delegations), wakes whoever asked;
- `hub send --when <event>` — the letter is held and goes at its moment, once, waking the recipient;
- as before: the owner's words, a task, a rework (`--about`, a wake), `--now`, a raiser to its executor, a letter to a
  session that waits for the owner, the answer to an executor's question, the first hand-in and the one after a rework,
  failures, `hub run` outcomes, the schedule, the liaison and the bus.
letters.wake "all" keeps the earlier behaviour (every letter wakes).

The state: msg["letter"] — a session's letter; msg["quiet"] ("plain", "open", "limit") — why it wakes nobody;
msg["ask"] — an ask that woke; msg["when"] — the condition of a held one (st["held_letters"] lists them); the session
asked carries `owes` {asker: {msg, ts}}; st["letter_pairs"] holds the times of a pair's asks of the last hour. Without
the owner.settings fact with `letters` (a journal from before it) letters are as before; `--when` works anyway."""
import re

from core import forms, parking, schedule
from core.coretext import T
from core.machines import SLEEP

WAKE_ASKED, WAKE_ALL = "asked", "all"
PAIR_LIMIT = 4
HOUR = 3600
ASK_OPEN = 24 * 3600   # an ask unanswered this long blocks no more: the next one wakes, a late answer does not
TIMER = "w:"   # timer.fired w:<mN>: the time of a `--when` letter (reducer.pending_timers)
GONE = ("removed", "closed", "failed")

TASK = re.compile(r"(d\d+)(?::(done|failed))?")
RUN = re.compile(r"run\d+")
IDLE = re.compile(r"(.+):idle")

WHEN_FORMS = T("core.letters.when_forms",
               "--when {when}: not an event — dN (the task is handed in; dN:done — closed; dN:failed), runN (a hub run "
               "ended), <session>:idle (it is free), HH:MM or \"YYYY-MM-DD HH:MM\"")
WHEN_NO_TASK = T("core.letters.when_no_task", "--when {when}: there is no task {id} (hub task list)")
WHEN_NO_RUN = T("core.letters.when_no_run", "--when {when}: there is no hub run {id} (hub run list)")
WHEN_NO_SESSION = T("core.letters.when_no_session", "--when {when}: there is no session {name} (hub status)")


def config(cfg):
    """hub.json `letters` as the core keeps it: {wake, pair_limit}. A wrong value is the default, a negative limit
    is 0 (none)."""
    return clean((cfg or {}).get("letters"))


def clean(data):
    data = data if isinstance(data, dict) else {}
    return {"wake": WAKE_ALL if data.get("wake") == WAKE_ALL else WAKE_ASKED,
            "pair_limit": max(0, int(parking.number(data.get("pair_limit"), PAIR_LIMIT)))}


def quiet_on(st):
    return ((st.get("owner") or {}).get("letters") or {}).get("wake") == WAKE_ASKED


def sender(msg):
    """The session a message is from: its own `hub send` or the core passing on its words (a turn result, a reply to a
    task); None for the core, the owner and the outside."""
    f = forms.sender(msg)
    if f:
        if f["kind"] == "hub":   # the label " from hub" has no name; the core's own note as the hub has no sender
            return msg.get("sender")
        return f["name"] if f["kind"] == "session" else None
    return None if forms.is_core(msg) else msg.get("sender")


def arrived(st, msg, sess, letter, ts):
    """A message has just come to session sess (reducer.new_message); letter — {"ask": bool} for a session's letter
    that may lie aside, None for anything else. Any message of a session that owes an answer answers it. True: the
    message wakes nobody and starts no turn (msg["quiet"] says why)."""
    if not quiet_on(st):
        return False
    who = sender(msg)
    if not who or who == sess["name"]:
        return False
    answer = _answers(st, who, sess["name"], ts)
    if letter is None:
        return False
    msg["letter"] = True
    forced = answer or bool(sess.get("attention")) or who in (sess.get("questions") or {}) \
        or (sess.get("role") == "executor" and sess.get("raised_by") == who)
    why = "plain"
    if letter.get("ask") is True:
        why = ask(st, msg, sess, who, ts)
        if why is None:
            return False
    if forced:
        return False
    msg["quiet"] = why
    return True


def ask(st, msg, sess, who, ts):
    """who asks sess with msg. None: the ask wakes and sess owes the answer; else why it does not: "open" (the earlier
    one is not answered), "limit" (the pair's asks of the hour)."""
    open_ = (sess.get("owes") or {}).get(who)
    if open_ and ts - open_["ts"] < ASK_OPEN:
        return "open"
    limit = ((st.get("owner") or {}).get("letters") or {}).get("pair_limit") or 0
    key = _pair(who, sess["name"])
    row = [t for t in (st.get("letter_pairs") or {}).get(key, ()) if ts - t < HOUR]
    if limit and len(row) >= limit:
        return "limit"
    st.setdefault("letter_pairs", {})[key] = [*row, ts]
    sess.setdefault("owes", {})[who] = {"msg": msg["id"], "ts": ts}
    msg["ask"] = True
    return None


def _answers(st, who, to, ts):
    """Does who owe to an answer? This message of it is one, and the ask is closed."""
    sess = st["sessions"].get(who) or {}
    entry = (sess.get("owes") or {}).get(to)
    if not entry:
        return False
    _close(sess, to)
    return ts - entry["ts"] < ASK_OPEN


def _close(sess, asker):
    owes = sess.get("owes")
    if owes and owes.pop(asker, None) is not None and not owes:
        sess.pop("owes")


def asked_by(st, sess, took):
    """[{"to": asker, "msg": mN}]: whose open ask this session's turn read (took — the ids of the messages it took):
    the turn's result answers it (delegations._turn_answers)."""
    return [{"to": who, "msg": e["msg"]} for who, e in (sess.get("owes") or {}).items()
            if e["msg"] in took and (st["sessions"].get(who) or {}).get("state", "removed") not in GONE]


def left(st, name):
    """Session name is gone. {asker: mN} who waited for its answer (they are told); no record of its asks stays."""
    sess = st["sessions"].get(name) or {}
    waiting = {who: e["msg"] for who, e in sorted((sess.pop("owes", None) or {}).items())}
    for other in st["sessions"].values():
        _close(other, name)
    return waiting


def rename(st, old, new):
    for sess in st["sessions"].values():
        owes = sess.get("owes")
        if owes and old in owes:
            owes[new] = owes.pop(old)
    pairs = st.get("letter_pairs") or {}
    for key in [k for k in pairs if old in k.split(" ")]:
        pairs[_pair(*(new if x == old else x for x in key.split(" ")))] = pairs.pop(key)
    for m in st["messages"].values():   # who a waiting letter is from, and whom its condition watches
        if m.get("state") not in ("aside", "queued"):
            continue
        if m.get("sender") == old:
            m["sender"] = new
        if m.get("letter") and (m.get("from") or {}).get("name") == old:
            m["from"] = {**m["from"], "name": new}
        if (m.get("when") or {}).get("session") == old:
            m["when"] = {**m["when"], "session": new}


def _pair(a, b):
    return " ".join(sorted((a, b)))


def prune(st, before):
    pairs = st.get("letter_pairs")
    if pairs is None:
        return
    for key in [k for k, row in pairs.items() if not row or row[-1] < before]:
        del pairs[key]
    if not pairs:
        del st["letter_pairs"]


# --- `hub send --when` --------------------------------------------------------------------------------------------

class Bad(ValueError):
    """A condition the core does not take; the text says what it takes."""


def condition(st, text, ts, address):
    """The condition of `--when text` as the message keeps it. address(name) — the session by that address, or None."""
    text = str(text or "").strip()
    if m := TASK.fullmatch(text):
        if m[1] not in st["delegations"]:
            raise Bad(WHEN_NO_TASK.format(when=text, id=m[1]))
        return {"kind": "task", "task": m[1], "want": m[2] or "handed", "text": text}
    if RUN.fullmatch(text):
        if text not in (st.get("hub_runs") or {}):
            raise Bad(WHEN_NO_RUN.format(when=text, id=text))
        return {"kind": "run", "run": text, "text": text}
    if m := IDLE.fullmatch(text):
        name = address(m[1].strip())
        if not name or st["sessions"][name]["state"] in GONE:
            raise Bad(WHEN_NO_SESSION.format(when=text, name=m[1].strip()))
        return {"kind": "idle", "session": name, "text": text}
    try:
        at = schedule.parse_time(text, (st.get("owner") or {}).get("tz") or "UTC", ts)
    except schedule.Invalid:
        raise Bad(WHEN_FORMS.format(when=text)) from None
    return {"kind": "at", "at": at, "text": text}


def verdict(st, cond, ts, busy):
    """"met" — the letter goes now; "never" — its event cannot happen any more; None — not yet. busy(name): messages
    wait in the queue of that session."""
    kind = cond["kind"]
    if kind == "at":
        return "met" if ts >= cond["at"] else None
    if kind == "run":
        run = (st.get("hub_runs") or {}).get(cond["run"])
        return "met" if run is None or run["state"] == "ended" else None   # none: ended and pruned
    if kind == "idle":
        sess = st["sessions"].get(cond["session"])
        if not sess or sess["state"] in GONE:
            return "never"
        return "met" if (sess["state"] == "idle" or sess["state"] in SLEEP) and not busy(cond["session"]) else None
    d = st["delegations"].get(cond["task"])
    if d is None:
        return "never"
    want = cond["want"]
    if d["state"] in {"handed": ("replied", "done", "archived"), "done": ("done",), "failed": ("stopped",)}[want]:
        return "met"
    if want == "handed" and d["state"] == "stopped" and (st["sessions"].get(d.get("session") or "") or {}).get("state") in GONE:
        return "never"
    return "never" if want == "failed" and d["state"] in ("done", "archived") else None


def timers(st):
    """[(time, "w:<mN>", 0)] of the held letters that wait for a time."""
    out = []
    for mid in st.get("held_letters") or ():
        cond = (st["messages"].get(mid) or {}).get("when") or {}
        if cond.get("kind") == "at":
            out.append((cond["at"], TIMER + mid, 0))
    return out
