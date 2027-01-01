"""`hub session wake <name> --about <number>`: which task of that session the number names.

A task has three numbers a session can see: its own (dN), the message that put it and the message of the owner it is
for (mN). The core takes a task back to work only by dN, so any of the three is turned into dN here, before the wake is
sent; the core then acts exactly as for dN. A number that names no task is refused instead of going to the session as
words of the text: the binding was lost silently, and the result went to nobody."""
import re

from core import coretext, delegations, i18n, identity, reducer

OPEN = ("working", "waiting-owner")


def wake_ref(state, to, words, me):
    """words: what follows --about. -> (dN, the rest of the words, a line for the caller or None); exits with the reason
    when the number names no task. state is a function: a dN needs no state and stays as typed (the core answers it)."""
    ref = words[0] if words else ""
    if re.fullmatch(r"d\d+", ref):
        return ref, words[1:], None
    st = state()
    name = _woken(st, to)
    own, others = _wakeable(st, name, me)
    named = [d for d in own if _matches(d, ref)] or [d for d in others if _matches(d, ref)]
    if not named:
        raise SystemExit(_no_such(st, name, me, ref[:40], own or others))
    # one owner message can stand behind several tasks of one session: the one still open, else the latest
    did = ([d for d in named if d["state"] != "done"] or named)[-1]["id"]
    return did, words[1:], i18n.t("cli.session.wake_about_found", name=name, ref=ref, task=did)


def _matches(task, about):
    return bool(about) and about in (task["id"], task.get("message"), task.get("for"))


def _wakeable(st, name, me):
    """-> (the caller's own tasks of session name, the others it may name), each the latest last. Own: what the caller
    may rework (reducer.reworkable) and what it put that is still open. The hub and the owner may name anyone's open
    task, not a handed-in or closed one of another raiser: the core ties such a turn to the task only for the one who
    set it (delegations._followup), so the result would reach nobody."""
    mine = set(reducer.reworkable(st, name, me))
    tasks = sorted((d for d in st["delegations"].values() if d["session"] == name), key=delegations.born)
    own = [d for d in tasks if d["id"] in mine
           or d["state"] in OPEN and me in (d.get("for_session"), d.get("by"))]
    if me and (st["sessions"].get(me) or {}).get("kind") != "hub":
        return own, []
    return own, [d for d in tasks if d not in own and d["state"] in OPEN]


def _woken(st, to):
    # a removed executor resolves to whoever raised it, as for a message; a wake must name the session itself
    if (st["sessions"].get(to) or {}).get("state") == "removed":
        raise SystemExit(i18n.t("cli.send.to_removed", name=to))
    return identity.resolve(st, to) or _exit(identity.unknown(st, to))


def _exit(words):
    raise SystemExit(words)


def _no_such(st, name, me, ref, tasks):
    if tasks:
        return i18n.t("cli.session.wake_about_which", name=name, ref=ref, ids="|".join(d["id"] for d in tasks[-3:]))
    if me and st["sessions"][name].get("role") == "executor":
        return coretext.human(reducer.WAKE_NO_TASK.format(name=name))
    return i18n.t("cli.session.wake_about_none", name=name, ref=ref)
