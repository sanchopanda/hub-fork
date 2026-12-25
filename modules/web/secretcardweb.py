"""POST /api/secrets/card: the owner's value for a session's secret card (core/secretcard.py) goes from the page straight
into the vault (modules/secrets/vault.py) — the only way a card's value travels. The fact secret.saved then closes the
card; it carries the card's number and the changed parts, never the value or the login.

The order of the checks: the page's gates (the caller has passed them); a way that carries values (secretsweb.VALUES_VIA:
this machine — the home network through a gate included —, the tailnet; not Cloudflare); "Secrets" on; the card open on
its session (the name comes from the card, never from the request); the value as the vault takes it. Then one write under
the vault's lock, on the condition the card showed: a new name only while it is not there, a replace only of the version
it named. Changed meanwhile — 409 with the version there is now; the owner presses Save again to write over it (rev).

A repeat (the page did not get the answer, a second client, the server fell between the write and the fact) is told by
the card's number the vault keeps with the version (by.card): the fact is put again, nothing is written twice (the fold
drops the second fact). The body of this request is not logged, as no /api/secrets/* body is."""
import json

from core import secretcard
from modules.secrets import engine, vault
from modules.web import secretsweb

ABSENT = "-"   # vault.save's condition: no secret of this name


def _answer(code, out):
    return code, json.dumps(out, ensure_ascii=False)


def _open_card(web, session, rid):
    """The card rid, open on session in the page's snapshot, or None."""
    sess = next((s for s in web.tail.snapshot.get("sessions") or [] if s.get("name") == session), None)
    return next((a for a in (sess or {}).get("pending") or [] if a.get("request_id") == rid and secretcard.is_card(a)),
                None)


def kept(items, rid=None):
    """The request ids of the cards whose value is in the vault (by.card); with rid — the name it went to, or None."""
    if rid is None:
        return [m["by"]["card"] for m in items.values() if (m.get("by") or {}).get("card")]
    return next((name for name, m in items.items() if (m.get("by") or {}).get("card") == rid), None)


def _fact(web, session, rid, name, changed, path):
    """secret.saved with the card's number and the changed parts (names, never values)."""
    web.put("secret.saved", session, {"item": name, "changed": changed, "card": rid, "session": session, "via": path})
    return _answer(200, {"ok": True, "changed": changed})


def card(web, handler, body):
    """-> (code, body as a JSON string)."""
    path = secretsweb.via(web, handler)
    if path not in secretsweb.VALUES_VIA:
        return _answer(403, {"error": web.t("web.secrets.no_values_remote")})
    if not engine.enabled(web.config()):
        return _answer(403, {"error": web.t("cli.secrets.off"), "key": "cli.secrets.off"})
    session, rid = body.get("session"), body.get("request_id")
    if not (isinstance(rid, str) and secretcard.CARD.match(rid) and rid.split(":")[1] == session):
        return _answer(400, {"error": web.t("web.secrets.card_gone"), "code": "gone"})
    try:
        return _save(web, body, session, rid, path)
    except vault.Error as e:
        return _answer(502 if e.key in secretsweb.BROKEN else 400, secretsweb._err(web, e))
    except OSError as e:   # the disk (full, rights): the reason's kind, never a value
        return _answer(502, {"error": web.t("cli.secrets.disk", error=type(e).__name__)})


def _save(web, body, session, rid, path):
    name = kept(vault.items(web.state_dir), rid)
    if name is not None:   # this card's value is in the vault already: only the fact again
        return _fact(web, session, rid, name, [], path)
    ask = _open_card(web, session, rid)
    if ask is None:
        return _answer(409, {"error": web.t("web.secrets.card_gone"), "code": "gone"})
    block = ask["input"]["questions"][0].get("secret") or {}
    name, value, login, rev = ask["hubbus"]["item"], body.get("value"), body.get("login"), body.get("rev")
    if not isinstance(value, str) or not isinstance(login, (str, type(None))):
        return _answer(400, {"error": web.t("cli.secrets.bad_value", min=vault.VALUE_MIN, max=vault.VALUE_MAX)})
    if rev is None:   # the state the card was asked about
        rev = block.get("rev") or "" if block.get("exists") else ABSENT
    if not (rev == ABSENT or isinstance(rev, str) and secretcard.REV.match(rev)):
        return _answer(400, {"error": web.t("web.secrets.card_changed", name=name), "code": "changed"})
    new = rev == ABSENT
    try:   # an empty login keeps the one there is
        changed = vault.save(web.state_dir, name, password=value, login=login or None, expect=rev,
                             note=(block.get("why") or None) if new else None, by={"who": "", "card": rid})
    except vault.Error as e:
        if e.key != "cli.secrets.changed_meanwhile":
            raise
        now = vault.items(web.state_dir).get(name)
        return _answer(409, {"error": web.t("web.secrets.card_exists" if new else "web.secrets.card_changed", name=name),
                             "code": "exists" if new else "changed",
                             "rev": ABSENT if now is None else vault.rev(web.state_dir, name)})
    return _fact(web, session, rid, name, changed, path)
