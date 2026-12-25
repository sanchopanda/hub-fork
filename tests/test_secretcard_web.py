"""POST /api/secrets/card (modules/web/secretcardweb.py) through the page server: the owner's value for an open secret card
goes into the vault and only the fact secret.saved with the card's number comes out — no value in the fact, the answer,
the snapshot, the feed or the journal; only on a way that carries values; a repeat or a fall between the write and the
fact puts the fact again and writes nothing twice. The leak test looks for both values in every form on disk."""
import tests  # noqa: F401 — do not see the machine's settings
import base64
import json
import os
import tempfile
import unittest
import urllib.parse
from unittest import mock

import platforms
from modules.secrets import vault
from tests.test_secrets import fake_keychain, needs_lib

VALUE = 'zq"8' + "8" * 24 + " &=\\"       # made-up values, with what JSON and URLs escape
LOGIN = "kw+7" + "7" * 24 + "@example.com"


def shapes(value):
    """The forms a value could slip out in: as it is, JSON-escaped, URL-encoded, base64 (with and without padding)."""
    b64 = base64.b64encode(value.encode()).decode()
    return {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1], urllib.parse.quote(value, safe=""),
            urllib.parse.quote_plus(value), b64, b64.rstrip("=")}


@needs_lib
class CardSave(unittest.TestCase):
    def setUp(self):
        from tests import test_web
        self.conf = tempfile.mkdtemp(prefix="secretcard-conf-")
        self.addCleanup(platforms.current.rmtree, self.conf)
        p = mock.patch.dict(os.environ, {"HUB_CONFIG_DIR": self.conf})
        p.start()
        self.addCleanup(p.stop)
        fake_keychain(self)
        self.h = test_web.WebTest("test_page_and_snapshot")
        self.h.setUp()
        self.addCleanup(self.h.tearDown)
        self.state = self.h.state
        self.h.j.append("session.requested", "maps", {"session_id": "s", "cwd": "/w", "channel": "cli", "owner": True})
        self.h.j.append("session.started", "maps", {"session_id": "s"})

    def ask(self, item="gitlab-token", **extra):
        ev = self.h.j.append("secret.asked", "maps", {"item": item, "why": "open a merge request", "channel": "session",
                                                      "owner": False, "sender": "maps", **extra})
        self.h.settle()
        return f"secret:maps:{ev['seq']}"

    def post(self, rid, **body):
        code, data = self.h.req("POST", "/api/secrets/card", {"session": "maps", "request_id": rid, **body})
        return code, json.loads(data or b"{}")

    def facts(self):
        return [(e["type"], e["entity"], e.get("data") or {}) for e in self.h.spooled()]

    def test_a_new_secret_goes_into_the_vault_and_only_its_name_comes_out(self):
        rid = self.ask()
        code, out = self.post(rid, value=VALUE, login=LOGIN)
        self.assertEqual((code, out), (200, {"ok": True, "changed": ["new", "value", "login", "note"]}))
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), VALUE)
        self.assertEqual(vault.value(self.state, "gitlab-token", "username"), LOGIN)
        m = vault.items(self.state)["gitlab-token"]
        self.assertEqual((m["note"], m["by"].get("card"), m["by"]["who"]), ("open a merge request", rid, ""))
        (fact,) = self.facts()
        self.assertEqual((fact[0], fact[1]), ("secret.saved", "maps"))
        self.assertEqual(fact[2], {"item": "gitlab-token", "changed": ["new", "value", "login", "note"], "card": rid,
                                   "session": "maps", "via": "local", "channel": "web", "owner": True})

    def test_nothing_on_disk_or_in_an_answer_holds_the_value_or_the_login(self):
        rid = self.ask()
        answers = [json.dumps(self.post(rid, value=VALUE, login=LOGIN))]
        for type_, entity, data in self.facts():   # the core takes the fact, as hubd does
            self.h.j.append(type_, entity, data)
        self.h.settle()
        answers += [json.dumps(self.post(rid, value=VALUE, login=LOGIN))]   # a repeat after the card closed
        answers += [self.h.req("GET", path)[1].decode("utf-8", "replace")
                    for path in ("/api/timeline?session=maps", "/api/history?session=maps", "/api/snapshot", "/api/secrets")]
        self.assertIn("gitlab-token", answers[-4])   # the card's line is there to be looked into
        files = []
        for top in (self.state, self.conf):
            for folder, _, names in os.walk(top):
                for name in names:
                    with open(os.path.join(folder, name), "rb") as f:
                        files.append((os.path.join(folder, name), f.read()))
        self.assertTrue(any(p.endswith("vault.json") for p, _ in files))
        for shape in shapes(VALUE) | shapes(LOGIN):
            for i, text in enumerate(answers):
                self.assertNotIn(shape, text, i)
            for path, raw in files:
                self.assertNotIn(shape.encode(), raw, path)

    def test_a_refused_value_is_not_echoed(self):
        rid = self.ask()
        for bad in ("ab", "line one\nline two", "x" * (vault.VALUE_MAX + 1)):
            code, out = self.post(rid, value=bad)
            self.assertEqual(code, 400)
            self.assertNotIn(bad, json.dumps(out))
        code, out = self.post(rid, value=VALUE, login="two\nlines")
        self.assertEqual(code, 400)
        self.assertNotIn("two\nlines", json.dumps(out))
        self.assertEqual(self.post(rid, value=42)[0], 400)
        self.assertEqual(self.facts(), [])
        self.assertEqual(self.post(rid, value=" spaced value ")[0], 200)
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), " spaced value ")   # kept as typed

    def test_no_value_through_cloudflare_or_another_way(self):
        from modules.web import secretsweb
        rid = self.ask()
        for way in ("cloudflare", "remote"):
            with mock.patch.object(secretsweb, "via", lambda web, handler, way=way: way):
                code, out = self.post(rid, value=VALUE)
            self.assertEqual(code, 403, way)
        self.assertNotIn("gitlab-token", vault.items(self.state))
        self.assertEqual(self.facts(), [])

    def test_the_name_comes_from_the_card_and_a_closed_card_takes_nothing(self):
        rid = self.ask()
        self.assertEqual(self.post(rid, value=VALUE, item="other", name="other")[0], 200)
        self.assertEqual(sorted(vault.items(self.state)), ["gitlab-token"])
        self.facts()
        code, out = self.post("secret:maps:999", value=VALUE)   # no such card
        self.assertEqual((code, out["code"]), (409, "gone"))
        self.assertEqual(self.post("secret:docs:5", value=VALUE)[0], 400)   # another session's number
        self.assertEqual(self.post(rid.replace("maps", "maps2"), value=VALUE)[0], 400)
        self.assertEqual(self.facts(), [])

    def test_a_repeat_puts_the_fact_again_and_writes_nothing_twice(self):
        rid = self.ask()
        self.post(rid, value=VALUE)
        self.facts()
        code, out = self.post(rid, value="another-value-1")   # the page did not get the answer and sent again
        self.assertEqual((code, out["changed"]), (200, []))
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), VALUE)
        self.assertEqual([f[0] for f in self.facts()], ["secret.saved"])
        self.assertEqual(self.post(rid)[0], 200)   # the card finishing itself after a fall (cards_done): no value at all
        self.assertIn(rid, json.loads(self.h.req("GET", "/api/secrets")[1])["cards_done"])

    def test_a_name_that_came_meanwhile_is_not_overwritten_until_said(self):
        rid = self.ask()
        vault.save(self.state, "gitlab-token", password="from-the-tab-1", login="tab@example.com")
        code, out = self.post(rid, value=VALUE)
        self.assertEqual((code, out["code"]), (409, "exists"))
        self.assertEqual(out["rev"], vault.rev(self.state, "gitlab-token"))
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), "from-the-tab-1")
        code, out = self.post(rid, value=VALUE, rev=out["rev"])   # the owner pressed Save again, over that version
        self.assertEqual(code, 200, out)
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), VALUE)
        self.assertEqual(vault.value(self.state, "gitlab-token", "username"), "tab@example.com")

    def test_a_replace_keeps_the_login_and_the_note_and_the_old_value(self):
        vault.save(self.state, "gitlab-token", password="old-value-1", login="me@example.com", note="mine")
        rid = self.ask(exists=True, rev=vault.rev(self.state, "gitlab-token"))
        code, out = self.post(rid, value=VALUE, login="")
        self.assertEqual((code, out["changed"]), (200, ["value"]))
        m = vault.items(self.state)["gitlab-token"]
        self.assertEqual((vault.value(self.state, "gitlab-token", "username"), m["note"]), ("me@example.com", "mine"))
        data = vault.load(self.state)["items"]["gitlab-token"]
        self.assertEqual(len(data["history"]), 1)   # the old value can be returned on the tab

    def test_a_replace_of_a_value_changed_meanwhile_is_refused_with_the_new_version(self):
        vault.save(self.state, "gitlab-token", password="old-value-1")
        rev = vault.rev(self.state, "gitlab-token")
        rid = self.ask(exists=True, rev=rev)
        vault.save(self.state, "gitlab-token", password="third-value-1")
        code, out = self.post(rid, value=VALUE)
        self.assertEqual((code, out["code"]), (409, "changed"))
        self.assertNotEqual(out["rev"], rev)
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), "third-value-1")
        self.assertEqual(self.facts(), [])

    def test_off_and_a_bad_request(self):
        rid = self.ask()
        with mock.patch("modules.secrets.engine.enabled", lambda cfg: False):
            self.assertEqual(self.post(rid, value=VALUE)[0], 403)
        self.assertEqual(self.post("not-a-card", value=VALUE)[0], 400)
        self.assertEqual(self.post(rid, value=VALUE, rev="zz")[0], 400)
        self.assertEqual(self.facts(), [])


if __name__ == "__main__":
    unittest.main()
