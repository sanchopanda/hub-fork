"""A free session's queue catches up (reducer._pump): the messages that route like the queue's head ride in its input.

A colleague's hub: letters came at the rate of turns, one per turn kept 226 queued, the oldest 25 h. So behind the
oldest message go those a turn would route the same (key), each with its own mark at a line start: the hook reports them
(`also`) and the turn takes them as one it read together with the head (Claude Code glues stdin lines the same way):
delivered at its start, each asker that waits gets its result (delegations.on_turn).

The hub's queue is given the same way since 26.12 (the owner: "send all of this in one batch, not wait for each turn":
hand-ins, a kept folder and letters held by a restart took a turn each). Most of it is the core's notes about other
sessions (reducer._notify_hub), which another session does not get: such a note carries NOTE and rides. One that
decides its turn has no NOTE and goes alone: the economy card (budget.card_of: a turn exactly on it) and the cards of an
owner who is away (taken back while still queued when he returns, reducer._away_cards_back). What read the head alone reads the batch: whose answer the turn retells
(mixed), who asked for a restart (restart.asker), whether it is on another matter (brings_work), whether it promised
something to a session (the watchdog's own_turn). By a core that says so in core.started (MARK): a journal of an earlier
core typed the hub's messages one at a time, and folds so.
The liaison reads one at a time: its turns are on whose words went out (busstate.turn_marks)."""
from core import chain, delegations, forms, liaison

MARK = "hub_batch"   # core.started and the state: this core gives the hub its queue in batches
NOTE = "hub_note"    # on a core message to the hub: about other sessions, it does not decide whose turn it is
MAX = 10             # messages in one input, the head included
CHARS = 20000        # and the riders' texts together no longer than this
# eval queue-batch: "answer each as it asks" made the session answer a neighbour inside its result text (1/8 by
# `hub send`, 8/8 with no line at all): the line names the way a session's message is answered
HEAD = ("More messages waited in your queue behind this one. Answer each as if it came alone: a session's message "
        "— with `hub send <session>`.")
# a message with one of these decides the turn by itself (key)
ALONE = ("urgent", "held", "handover", "builtin", "delegation", "for_delegation", "answers_question", "worded", "re",
         "from_owner", "hubbus", "about", "attachments", "attach_failed")
ANY = "any"   # a core note about another session's hand-in (lessons): it rides with any head (key)


def started(st, data):
    """core.started: the hub's queue goes in batches from here on. Kept with the seq of this start: an earlier core
    after a rollback leaves the field in its snapshots, but moves started_seq on (as core/taskabout.started)."""
    if data.get(MARK):
        st[MARK] = st["started_seq"]
    else:
        st.pop(MARK, None)


def on(st):
    return MARK in st and st[MARK] == st.get("started_seq")


def noted(st, extra, alone):
    """The fields of a core note to the hub (reducer._notify_hub): NOTE when it may share a turn; none on an earlier
    core's journal. alone: the turn has to be exactly on it (the economy card)."""
    return {NOTE: True} if on(st) and not alone and "away_card" not in extra else {}


def _is_hub(sess):
    return sess.get("kind") == "hub"


def _core_key(st, sess, m):
    """A core note's key without its chain: ANY, None (alone), or "" — read its chain as a letter's."""
    if delegations._service(m):
        return ANY
    if _is_hub(sess) and m.get(NOTE):   # a verdict on a task is of the task's chain; any other note is of none
        return "" if m.get("task") else ANY
    # the core's other notes are about the session's own turns (continue a cut one, a tool connected, a promise):
    # read alone, as before (a cut background's notice restarted the CI waits in 6 of 8 cases)
    return None


def _parent(st, sess, m):
    """The session's own task that a reply to its subtask continues (delegations.on_turn), or None."""
    sub = st["delegations"].get(m.get("task") or "") or {}
    up = st["delegations"].get(sub.get("parent") or "") or {}
    return up["id"] if up.get("session") == sess["name"] and sub.get("for_session") == sess["name"] \
        and up.get("state") in ("working", "replied", "stopped") else None


def _of_its_task(sess, sender):
    """A letter of sender makes the turn a task's (delegations._asked_neighbour, _followup): only as the head."""
    return bool(sender) and (sender in (sess.get("questions") or {})
                             or sess.get("role") == "executor" and sender == sess.get("raised_by"))


def key(st, sess, m, injectable):
    """What the routing of a turn reads from message m when m starts it (delegations.on_turn, chain.of_turn): the
    parent task its reply continues and the chain it is in. Messages with the same key can share a turn: the turn routes
    the same for each. None: m decides the turn by itself (the owner's words, a task, a card answer, a command, a job, a
    bus item, `--about`, a letter of an executor's raiser, the answer an executor waits for, the continuation of a cut
    turn, attachments, a core note that is not a NOTE) and goes alone. A core note about a hand-in waits for no answer
    and routes nothing: ANY. The hub's key also tells a chain that went through a schedule firing from the live one: the
    limit economy reads it from the turn (turn_sched)."""
    if any(m.get(k) for k in ALONE) or not injectable(m) or m["id"] == sess.get("resume"):
        return None
    if forms.is_core(m):
        got = _core_key(st, sess, m)
        if got != "":
            return got
    if _of_its_task(sess, delegations._letter_from(m)):
        return None
    route = _parent(st, sess, m), chain.root(st, m["id"])
    return (*route, chain.scheduled(st, m["id"])) if _is_hub(sess) else route


def _block(m, marker):
    """The rider's part of the carrier's input: as the core types one alone — its mark at a line start, its words, the
    core's note on its routing."""
    return "\n\n" + marker.format(id=m["id"], origin=m.get("origin", "")) + forms.quote_labels(
        m["text"] + ("\n\nThe core's service note:\n" + m["routing_note"] if m.get("routing_note") else ""))


def _apart(want, got):
    """Two messages of different turns: another chain or another task; a reply continuing a task goes as the head
    (on_turn reads its parent there, not in also)."""
    return got != ANY and (got[0] is not None if want == ANY else got != want)


def _riders(st, sess, msg, waiting, marker, injectable, room):
    """[(message, its block)] that go with msg, in the queue's order. A sender whose message cannot ride sends none past
    it (the order of a conversation holds); in the hub's queue nothing passes it: the core's notes are about the very
    sessions whose letters wait."""
    want = key(st, sess, msg, injectable)
    riders, size, stopped = [], 0, set()
    for m in waiting if want is not None else ():
        got = key(st, sess, m, injectable)
        if got is None or len(riders) + 1 >= MAX:
            break   # the owner's words, a task…: what comes after it may be about it, so it waits behind it
        who = (forms.sender(m) or {}).get("name") or m.get("origin")
        if got != ANY and who in stopped or _apart(want, got):
            if _is_hub(sess):
                break
            stopped.add(who)
            continue
        block = _block(m, marker)
        size, room = size + len(block), room - len(block.encode("utf-8", "surrogatepass"))
        if size > CHARS or room < 0:
            break
        want = got if want == ANY else want
        riders.append((m, block))
    return riders


def fill(st, sess, msg, queued, ts, order, marker, injectable, move, room):
    """msg, the head about to be typed, takes the riders among queued (what may be typed to the session now). Riders are
    typed with no attempts of their own: they follow the carrier (reducer._pump).
    None while the session's stdin may still hold a line it has not read (stdin_unread: an insertion the ended turn did
    not take, a typed line given up or put back mid-turn): Claude Code would start the next turn on that line and glue
    the head to it, and a head read along is no turn's head (delegations.on_turn), so its riders' askers would wait for
    nothing (review 07.12). The head goes alone, as before the batch; the next marked turn ends the wait. The core
    cannot tell an insertion read inside the turn from one still unread, so a turn with an insertion costs one batch.
    order, marker, injectable, move: the reducer's (this module does not import it). room: the bytes the whole input
    may still take beside the head's words and notes (reducer.BATCH_INPUT): an engine may cut a longer one."""
    if msg.get("command") or sess.get("stdin_unread") or liaison.is_liaison(st, sess["name"]) \
            or _is_hub(sess) and not on(st):
        return
    riders = _riders(st, sess, msg, sorted((m for m in queued if m is not msg), key=order), marker, injectable, room)
    if not riders:
        return
    for m, _ in riders:
        move(m, "_pump", ts)
        m["deadline"] = None   # no attempts of its own: the carrier's timer retypes it with the carrier
        m["batch_of"] = msg["id"]
    msg["batch"] = [m["id"] for m, _ in riders]
    msg["batch_note"] = "\n\n" + HEAD + "".join(block for _, block in riders)   # reducer._typed, a retry too


def with_head(st, mid):
    """mid and what rode in its input: the messages that together are the turn's beginning."""
    return [mid, *((st["messages"].get(mid or "") or {}).get("batch") or ())]


def brings_work(st, msg):
    """Does the turn that msg began bring the session another matter: a message that is not the core's own
    (delegations.on_turn). Behind a core note the batch may hold letters."""
    return any(not forms.is_core(st["messages"].get(m) or {}) for m in with_head(st, msg.get("id"))) if on(st) \
        else not forms.is_core(msg)


def _he_heard(st, m):
    """A core note on a task whose answer has reached the owner."""
    d = st["delegations"].get(m.get("task") or "") or {}
    who = st["sessions"].get(d.get("session") or "") or {}
    return bool(forms.is_core(m) and d.get("replied_seq")) and d["state"] in ("replied", "done") \
        and who.get("state", "removed") not in ("removed", "closed", "failed") \
        and (who.get("owner_out") or 0) >= d["replied_seq"]


def mixed(st, sess, head):
    """The hub's turn began with a batch in which something is not the note on a task's answer the owner has: its result
    is not only a retelling (reducer._merged_into), it may be the only word on the rest."""
    batch = with_head(st, head)
    return _is_hub(sess) and len(batch) > 1 and not all(_he_heard(st, st["messages"].get(m) or {}) for m in batch)
