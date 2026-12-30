"""The card "a secret from the owner": a session lacks a key or a password, `hub secret ask` puts a card into its feed,
the owner types the value right there, and the value goes into the hub's vault — never into the journal, an answer of the
card or the session's conversation. The session gets the core's message with the secret's name and uses it as any secret
(`hub secret fill`, `hub secret exec`).

- secret.asked (the session, modules/secrets/askcli.py): the card is an ask of the session itself with the mark
  hubbus.kind "secret", the way the core's other cards are (core/buscards.py): only its button "Won't give it" answers
  it, never words; the hub does not answer or withdraw it for the owner, and no deputy takes it (reducer._owners_own,
  deputyroute.bus_gate). One card per session and name at a time: asked again, the core names the open one. Not for the
  liaison (other hubs ask it, they get no keys of the owner) and not for a mini-hub's executor (it asks the owner nothing:
  its lead puts the card up).
- The value never comes here: the page sends it to its own process (POST /api/secrets/card, modules/web/
  secretcardweb.py), which writes the vault and then the fact secret.saved with the card's number — no value. That fact
  closes the card; the same fact again (the page repeated it) is dropped; a save after the owner's "No" or close tells the
  session "after all" (the journal's order is the outcome). A save of the same name another way (the tab, the owner's
  `hub secret add`) closes it only with a new value: a note edited is no key.
- "Won't give it" and the close button (busstate.card_answered) tell the session so; a withdrawal by the session itself
  says nothing.

The card's text carries the name and the reason only; the value field is drawn by the page
(modules/web/static/js/secretcard.js) from the `secret` block of the question."""
import re

from core import i18n, owner, questions
from core.coretext import T
from core.machines import DELEGATION, decide
from core.tools import Rejected, from_owner

KIND = "secret"
NO = "no"
WHY_MAX = 200       # the note of a new secret is the why: modules/secrets/vault.NOTE_MAX
ITEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")       # vault.NAME (the core does not import the module)
REV = re.compile(r"^([0-9a-f]{8})?$")
CARD = re.compile(r"^secret:[A-Za-z0-9][A-Za-z0-9._-]{0,79}:\d{1,15}$")   # the request id: secret:<session>:<seq>

NOT_SESSION = T("core.secretcard.not_session", "a secret card is asked by a session, for itself")
NO_LIAISON = T("core.secretcard.no_liaison", "the liaison does not ask for secrets: other hubs get no keys of the owner")
ASK_BOSS = T("core.secretcard.ask_boss",
             "you are an executor of the mini-hub {boss}: ask it in words — `hub send {boss} --ask \"I need the key … for …\"` — "
             "it puts the card up and passes you its answer")
ALREADY = T("core.secretcard.already", "card {id} for {item} is already open")
BAD = T("core.secretcard.bad", "hub secret ask: {what}")
GONE = T("core.secretcard.gone", "the session is not running")
NOT_YOURS = T("core.secretcard.not_yours", "only the session that asked or the owner withdraws a secret card")
USE = T("core.secretcard.use",
        "Use it without seeing it: `hub secret fill {item}` types it into the page field your browser's cursor is in, "
        "`hub secret exec --env VAR={item} -- <command>` gives it to a command; its login, if given, is `{item}:login`.")
SAVED = T("core.secretcard.saved", "The owner put the secret {item} into the hub (card {id}). {use}")
AFTER_ALL = T("core.secretcard.after_all", "The owner put the secret {item} into the hub after all (card {id}). {use}")
ELSEWHERE = T("core.secretcard.elsewhere",
              "The owner put a value of the secret {item} into the hub another way (card {id} is closed; `hub secret list` "
              "shows it). {use}")
DECLINED = T("core.secretcard.declined",
             "The owner declined the secret {item} (card {id}). Do not ask for it again in this task: tell the owner what "
             "you cannot do without it.")
DISMISSED = T("core.secretcard.dismissed", "The owner closed the card for {item} ({id}) without an answer.")
STALE_ROW = T("core.secretcard.stale_row",
              "the key {item} (a `hub secret ask` card): if it is still needed, ask again with `hub secret ask {item}`, "
              "never with a form")
WORDS = T("core.secretcard.words", "a secret card is answered by its value field or its button, never by words")


def is_card(ask):
    return ((ask or {}).get("hubbus") or {}).get("kind") == KIND


def clean(data):
    """The request's fields checked (Rejected with the first that does not hold): {item, why, exists, rev}."""
    item, why = data.get("item"), data.get("why")
    if not (isinstance(item, str) and ITEM.match(item)):
        raise Rejected(BAD.format(what="the name is Latin letters, digits, . _ -, up to 40 characters"))
    if not (isinstance(why, str) and why.strip() and len(why) <= WHY_MAX and why.isprintable()):
        raise Rejected(BAD.format(what=f"--why is one line of 1 to {WHY_MAX} characters"))
    if not isinstance(data.get("exists", False), bool):
        raise Rejected(BAD.format(what="exists"))
    rev = data.get("rev", "")
    if not (isinstance(rev, str) and REV.match(rev)):
        raise Rejected(BAD.format(what="rev"))
    return {"item": item, "why": " ".join(why.split()), "exists": data.get("exists", False), "rev": rev}


def asked(st, ev, data):
    """secret.asked: the session's request -> its card (or the reason it gets none)."""
    from core import delegations
    name = ev.get("entity")
    sess = _asker(st, name, data)
    req = clean(data)
    mine = [a for a in sess.get("asks") or [] if is_card(a) and a["hubbus"].get("item") == req["item"]]
    live = owner.open_asks({"asks": mine}, ev["ts"])
    if live:
        raise Rejected(ALREADY.format(id=live[0]["id"], item=req["item"]))
    for a in mine:   # a stale one of this name (askexpired told the session to ask again): the new card takes its place
        sess["asks"].remove(a)
        st["owner"]["reminders"].pop(f"q:{name}:{a['request_id']}", None)
    lang = i18n.state_lang(st) or i18n.SOURCE
    did, _ = delegations.open_task(st, name)
    qid = f"q{ev['seq']}"
    sess.setdefault("turn_asks", []).append(qid)
    sess.setdefault("asks", []).append({
        "id": qid, "request_id": f"secret:{name}:{ev['seq']}", "tool": "AskUserQuestion",
        "input": form(lang, name, req), "interactive": True, "since": ev["ts"],
        **({"delegation": did} if did else {}),
        "hubbus": {"kind": KIND, "labels": {NO: i18n.tr(lang, "core.secretcard.no")}, "session": name,
                   "item": req["item"]}})
    questions.asked(st, ev, sess, sess["asks"][-1])
    d = st["delegations"].get(did or "")
    if d and decide(DELEGATION, d["state"], "_asks_owner")[0] is not None:
        from core import reducer
        delegations.move(st, d, "_asks_owner", ev, {
            "new_message": reducer.new_message,
            "notify": lambda e, text, **kw: reducer._notify_hub(st, e, text, **kw)})


def asked_row(st, ev):
    """The question an accepted secret.asked put up, as the data of a form (the feed row and `hub show qN`), from the
    fact alone: the card itself may be gone by now."""
    name = ev.get("entity")
    return {"request_id": f"secret:{name}:{ev['seq']}", "tool": "AskUserQuestion", "interactive": True,
            "input": form(i18n.state_lang(st) or i18n.SOURCE, name, clean(ev.get("data") or {}))}


def _asker(st, name, data):
    """The session that may ask (its own request, running, not the liaison, not a mini-hub's executor), or Rejected."""
    from core import liaison, minihub
    sess = st["sessions"].get(name or "")
    if data.get("channel") != "session" or data.get("sender") != name or sess is None:
        raise Rejected(NOT_SESSION)
    if sess["state"] in minihub.GONE:
        raise Rejected(GONE)
    if liaison.is_liaison(st, name):
        raise Rejected(NO_LIAISON)
    boss = minihub.boss(st, sess)
    if boss:
        raise Rejected(ASK_BOSS.format(boss=boss))
    return sess


def form(lang, name, req):
    """The ask's input in the owner's language. The page draws the value field from the `secret` block of the question;
    Telegram and an older page show the question, which says where the value is typed, and the button."""
    t = lambda key, **p: i18n.tr(lang, key, **p)  # noqa: E731
    kind = "_replace" if req["exists"] else ""
    block = {"item": req["item"], "exists": req["exists"], "rev": req["rev"], "why": req["why"]}
    return {"questions": [{
        "question": t("core.secretcard.question" + kind, name=name, item=req["item"], why=req["why"]),
        "header": t("core.secretcard.header" + kind, item=req["item"]), "multiSelect": False, "options_only": True,
        "secret": block,
        "options": [{"label": t("core.secretcard.no"), "description": t("core.secretcard.no_why", name=name)}]}]}


def _tell(st, ev, name, text, did=None):
    """The core's message to the session that asked; with the card's task (did) its turn continues that task, as an
    answered form does. A session gone (removed, closed, failed) gets nothing. Two in one event get their own numbers
    (new_message)."""
    from core import forms, minihub, reducer
    sess = st["sessions"].get(name or "")
    if sess is None or sess["state"] in minihub.GONE:
        return
    reducer.new_message(st, f"m{ev['seq']}", name, text, ev["ts"], origin=forms.ORIGIN_CORE,
                        **({"for_delegation": did} if did else {}))


def _resume(st, sess, ask):
    """The card left the session: a task that waited only for it is in progress again (reducer._drop_ask)."""
    d = st["delegations"].get(ask.get("delegation") or "")
    if d and d["state"] == "waiting-owner" and not sess.get("pending") \
            and not any(a.get("delegation") == d["id"] for a in sess.get("asks") or []):
        d["state"] = decide(DELEGATION, d["state"], "_owner_answered")[0]


def answered(st, ev, data, sess, ask, pick):
    """"Won't give it", the close button or a withdrawal (busstate.card_answered has already taken the card off and
    written how it closed): the session learns which; its own withdrawal says nothing. Words are no answer (a value
    typed as one must not count as a "No"), and the hub does not withdraw the card: both refused, the card stays."""
    _resume(st, sess, ask)
    if ev["type"] == "question.withdrawn":
        if data.get("sender") == sess["name"]:
            return
        if not from_owner(data):
            raise Rejected(NOT_YOURS)
    elif ev["type"] == "permission.answered" and pick != NO and _worded(data):
        raise Rejected(WORDS)
    text = DISMISSED if ev["type"] != "permission.answered" else DECLINED
    _tell(st, ev, sess["name"], text.format(item=ask["hubbus"].get("item"), id=ask["id"]), ask.get("delegation"))


def _worded(data):
    """An answer with text of its own (not a deny, not empty)."""
    answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    return data.get("behavior") != "deny" and any(str(v).strip() for v in answers.values())


def saved(st, ev, data):
    """secret.saved: the card's own save (card) closes it; the same name saved another way by the owner with a new value
    closes the open cards of that name; a note or a field edited closes nothing."""
    item, card = data.get("item"), data.get("card")
    if not (isinstance(item, str) and ITEM.match(item)):
        return
    own = isinstance(card, str) and bool(CARD.match(card)) and from_owner(data) and data.get("channel") == "web"
    changed = data.get("changed") if isinstance(data.get("changed"), list) else []
    if own:
        _own(st, ev, card, item)
    elif not ((from_owner(data) or data.get("by") == "terminal") and {"value", "new"} & set(map(str, changed))):
        return   # a session's own `hub secret add` is no owner's answer (the terminal's is): the owner still decides
    while True:   # the other open cards of this name: the value is there now
        sess, ask = _find(st, lambda a: is_card(a) and a["hubbus"].get("item") == item)
        if ask is None:
            return
        _close(st, ev, sess, ask)
        text = SAVED if own else ELSEWHERE
        _tell(st, ev, sess["name"], text.format(item=item, id=ask["id"], use=USE.format(item=item)),
              ask.get("delegation"))


def _own(st, ev, card, item):
    """The card's own save: the card open — closed and the session told; closed already — a repeat of the same save
    (already answered by it) says nothing; a save after the owner's "No" or close says "after all"; a card withdrawn or
    of a session gone — nothing."""
    from core import delegations
    sess, ask = _find(st, lambda a: a.get("request_id") == card and is_card(a) and a["hubbus"].get("item") == item)
    if ask is not None:
        _close(st, ev, sess, ask)
        _tell(st, ev, sess["name"], SAVED.format(item=item, id=ask["id"], use=USE.format(item=item)),
              ask.get("delegation"))
        return
    sess, rec = next(((s, r) for s in st["sessions"].values() for r in s.get("answered") or []
                      if r.get("request_id") == card), (None, None))
    if rec is None or rec.get("secret") or rec.get("how") == "withdrawn":
        return
    rec["secret"] = True
    did, _ = delegations.open_task(st, sess["name"])
    _tell(st, ev, sess["name"], AFTER_ALL.format(item=item, id=rec.get("id") or card, use=USE.format(item=item)), did)


def _find(st, match):
    for sess in st["sessions"].values():
        for a in sess.get("asks") or []:
            if match(a):
                return sess, a
    return None, None


def _close(st, ev, sess, ask):
    """The card is answered by the value put in: off its session, the answer recorded without the value."""
    from core import reducer
    sess["asks"].remove(ask)
    st["owner"]["reminders"].pop(f"q:{sess['name']}:{ask['request_id']}", None)
    reducer._answered(sess, ev, {**(ev.get("data") or {}), "request_id": ask["request_id"]}, "allow", ask=ask)
    sess["answered"][-1].update(secret=True, item=ask["hubbus"].get("item"))   # Telegram's line names the key
    q = (st.get("questions") or {}).get(ask["id"])
    if q is not None and ask["id"] in (st.get("questions_open") or []):   # the registry (core/questions.py): answered,
        st["questions_open"].remove(ask["id"])                           # not closed — its settle sees no answers here
        q.update(state="answered", answer="🔑 " + ask["hubbus"].get("item", ""), closed_ts=ev["ts"])
    _resume(st, sess, ask)


def stale_row(ask):
    """The row of a stale card in the core's "your questions went stale" message: a secret card is asked again with
    `hub secret ask`, never with a form (a form would take the value through the journal); None for any other card."""
    return STALE_ROW.format(item=ask["hubbus"].get("item")) if is_card(ask) else None
