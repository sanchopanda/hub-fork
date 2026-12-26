"""The fold of the journal's tail for a reader that has just parsed the state file (journal.load_state, state_at) or copied
its state (modules/files/server.py): in place, the last event too.

reducer.fold gives the last event a copy of the state, for its refusal is not known yet: hubd's core.rejected would be the
next line. That was 0.16 s of a 64 MB state in every `hub` command, and the refusal hardly ever came: hubd writes it in one
record with its event, whose first line says so (reducer.verdicts). A state just read is nobody else's: when the fold does
refuse the last event, the caller drops the state and reads the file again, for reducer.fold."""


def step(state, e, known):
    """One event of a fold with its verdict (reducer.verdicts): (state, why it was refused); a snapshot is restored from."""
    from core import reducer   # it imports journal, which imports this module
    if e["type"] == "core.snapshot" and (e.get("data") or {}).get("state"):
        return reducer.restore(e), None
    state, _, why = reducer.reduce(state, e, known)
    return state, why


def in_place(state, events):
    """reducer.fold(state, events) without the copy; None - the last event was refused by the fold itself: the state given
    may be half changed, the caller takes it anew."""
    from core import reducer
    known = why = None
    for e, known in reducer.verdicts(events, "accepted"):
        state, why = step(state, e, known)
    return state if why is None or known == "rejected" else None


def on_copy(state, events):
    """reducer.fold(state, events) of a state others are reading: it stays as it was. One copy, not a second one for the last
    event; more only when the fold refuses that event."""
    from core import reducer
    copied = in_place(reducer.copy_state(state), events)
    return reducer.fold(reducer.copy_state(state), events) if copied is None else copied
