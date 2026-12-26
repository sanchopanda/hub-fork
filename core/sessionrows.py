"""The session rows worth a look on every event and every tick: all but the removed ones.

The state keeps a record of every session there ever was (its name, copy, results are looked up for weeks), and on a hub
of months they are nearly all removed: 7,752 of 8,076. The loops that run on every event of the fold and on every tick of
the core passed over all of them to act on a few hundred: 5 ms of an event's 8.5 ms, in hubd twice (the live state and
the spare one), in every reader of the journal, and in every `hub` command, which folds the journal's tail.

listed(st) is those loops' list: (name, record) in the state's order, without the removed sessions that carry nothing
the loops ask about (quiet). It may hold more than that, never less: a caller filters by itself, as it did over the whole.

The list is kept between events, outside the state (the state is compared, copied and saved whole). It is taken only at
an event's start (follow), and dropped the moment an event turns to a removed session's record (follow, state_of): until
the next event the callers then get the whole state, as before this module. A session added or renamed shows by the
number of the records and the last name; what is kept is the names, the records are read anew (a failed session opened
again gets a new record under its name). A small hub (SMALL) always gets the whole."""
import threading

SMALL = 500   # records: under it a whole pass costs less than a list is worth
KEEP = 3      # states whose lists are kept: hubd folds two (the live one and the spare), a page's reader one and the core's

# the states of a message (machines.MESSAGE) a delivery may still move; a tuple - a module may write a state of any shape
UNSETTLED = ("queued", "typing", "aside")

_kept = ()    # ((the sessions dictionary itself, its size, its last name, the names), …), the newest first
_lock = threading.Lock()


def quiet(sess):
    """A removed session with no mark of a grant (mcp_live) and no server that refused it for good (mcpwatch.refused). A
    record of an odd shape (a module may write any, core.write) is not: the loops judge it, as before."""
    if sess.get("state") != "removed" or "mcp_live" in sess:
        return False
    try:
        return not any("final" in f for f in ((sess.get("mcp_watch") or {}).get("fix") or {}).values())
    except (AttributeError, TypeError):
        return False


def _found(have):
    for row in _kept:
        if row[0] is have:
            return row if row[1] == len(have) and row[2] == next(reversed(have), None) else None
    return None


def _put(have, row=None):
    """The list of these sessions in place of the earlier one; without row — none."""
    global _kept
    with _lock:
        rest = tuple(r for r in _kept if r[0] is not have)
        _kept = ((row, *rest) if row else rest)[:KEEP]


def listed(st):
    """[(name, record)] of the sessions a pass on every event or tick may act on, in the state's order. Read only."""
    have = st["sessions"]
    row = _found(have) if len(have) >= SMALL else None
    return [(n, have[n]) for n in row[3] if n in have] if row else list(have.items())


def follow(st, event):
    """At an event's start, before it is folded: the list for this state — or none, when the event is about a removed
    session (it may come back, or its record may get a mark)."""
    have = st["sessions"]
    if len(have) < SMALL:
        return
    if state_of(st, event.get("entity")) != "removed" and not _found(have):
        _put(have, (have, len(have), next(reversed(have)), [n for n, s in have.items() if not quiet(s)]))


def state_of(st, name, none=None):
    """The state of session name (none — no such record); a removed one is about to be changed: the list is dropped."""
    sess = st["sessions"].get(name) if isinstance(name, str) else None
    if sess is None:
        return none
    if sess["state"] == "removed" and len(st["sessions"]) >= SMALL:
        _put(st["sessions"])
    return sess["state"]


def pumped(st, states):
    """The sessions reducer._pump (and _closing_after_turn) may act on, in the state's order: in one of states (free or
    busy), or with an MCP grant mark. The list may be taken before those loops: no branch of theirs turns another session
    free or busy or gives it the mark (a state moves by the session's own events; the mark — by a grant, tools._grant),
    and each branch reads the state again."""
    return [(n, s) for n, s in listed(st) if s["state"] in states or "mcp_live" in s]


def pending(st):
    """[messages] still on their way (UNSETTLED), in the state's order: what a pass over the messages on every event may act
    on. Nearly all of the thousands kept are delivered; picked out here at once, they cost such a loop half its time."""
    return [m for m in st["messages"].values() if m["state"] in UNSETTLED]


def forget(st):
    """Any record may have changed (a module's edits, corewrite.folded): the list is dropped, as for a removed one."""
    if len(st["sessions"]) >= SMALL:
        _put(st["sessions"])


def per_event(box, key, build, again=False):
    """build(box) for a thing made of box.state alone — once per folded event, not once per call (again — anyway). What
    it was built at is kept as box.<key> after it: a build that failed is tried again by the next call."""
    was, st = getattr(box, key, None), box.state
    if again or was is None or was[0] is not st or was[1] != st.get("seq"):
        build(box)
        setattr(box, key, (st, st.get("seq")))
