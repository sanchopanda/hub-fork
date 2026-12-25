"""The secret card on the page (modules/web/static/js/secretcard.js) in Chrome: a login and a value field of the card's own,
"Won't give it", no reply, no words field, no "more context"; Save and Enter put the value into the vault through the
page server and nothing of it stays in the page (message field, drafts, localStorage) — not even when the card closes
while it holds the typed login; where values do not travel there is no field; on a phone everything fits."""
import tests  # noqa: F401 — do not see the machine's settings
import json

from modules.web import secretsweb
from modules.secrets import vault
from tests.test_secrets import fake_keychain, needs_lib
from tests.test_web_e2e import PageInChrome
from unittest import mock

VALUE = "made-up-key-4815162342"
LOGIN = "someone@example.com"

CARD = "document.querySelector('.ask-card')"
PARTS = (f"(() => {{ const c = {CARD}; return {{ login: !!c.querySelector('input.sc-login'), value: c.querySelector('input.sc-value')?.type || '',"
         " save: c.querySelector('.sc-save')?.disabled, options: [...c.querySelectorAll('label.opt')].map((l) => l.textContent),"
         " words: !!c.querySelector('textarea'), reply: !!c.querySelector('.card-aim'), more: !!c.querySelector('.btn.more'),"
         " remote: c.querySelector('.sc-remote')?.textContent || '', text: c.textContent, focused: document.activeElement.className }; })()")
# every place of the page a value could stay in: the fields, the storage, the whole visible text
KEPT = ("JSON.stringify([ {...localStorage}, {...sessionStorage}, [...document.querySelectorAll('input, textarea')].map((x) => x.value),"
        " document.body.innerText ])")


def focus(sel):
    return {"eval": f"document.querySelector('.ask-card {sel}').focus(), 1"}


def paste(text):
    return {"eval": "(() => { const i = document.querySelector('.ask-card input.sc-value'), d = new DataTransfer(); "
                    f"d.setData('text', {json.dumps(text)}); i.focus(); "
                    "const ours = !i.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); "
                    "return [ours, i.value, document.querySelector('.ask-card .sc-note').textContent, "
                    "document.querySelector('.ask-card .secret-field .error-text').textContent]; })()"}


@needs_lib
class SecretCardPage(PageInChrome):
    def setUp(self):
        super().setUp()
        fake_keychain(self)
        self.ev("session.requested", "maps", session_id="s", cwd="/w", channel="cli", owner=True)
        self.ev("session.started", "maps", session_id="s")

    def ask(self, **extra):
        self.ev("secret.asked", "maps", item="gitlab-token", why="open a merge request", channel="session", owner=False,
                sender="maps", **extra)

    def open(self, *steps, **go):
        return self.page({"go": f"http://127.0.0.1:{self.port}/#/s/maps", **go},
                         {"until": f"!!{CARD}?.querySelector('.secret-field > :first-child')", "ms": 8000}, *steps)[2:]

    def core_takes(self):
        """hubd's part: the facts the page server put in the mailbox go into the journal."""
        facts = self.spooled()
        for e in facts:
            self.ev(e["type"], e["entity"], **e["data"])
        return facts

    def test_the_card_has_its_own_fields_and_one_button_and_save_puts_the_value_into_the_vault(self):
        self.ask()
        got = self.open({"eval": PARTS})[0]["eval"]
        self.assertEqual((got["login"], got["value"], got["save"]), (True, "password", True))
        self.assertEqual((got["words"], got["reply"], got["more"]), (False, False, False))
        (option,) = got["options"]
        self.assertTrue(option.startswith("Won't give it"), option)
        for part in ("maps asks for the secret gitlab-token: open a merge request", "Login (if there is one)", "Password or key"):
            self.assertIn(part, got["text"])
        self.assertEqual(got["focused"], "sc-value")
        got = self.open(focus("input.sc-login"), {"typed": LOGIN}, focus("input.sc-value"), {"typed": VALUE},
                        {"eval": "document.querySelector('.ask-card .sc-eye').click(), document.querySelector('.ask-card input.sc-value').type"},
                        {"eval": "document.querySelector('.ask-card .sc-save').click(), 1"},
                        {"until": f"!!{CARD}?.classList.contains('sent')"},
                        {"eval": f"{CARD}.innerText.trim()"}, {"eval": KEPT})
        self.assertEqual(got[4]["eval"], "text")
        self.assertEqual(got[-2]["eval"], "Saved to the hub's vault")
        for secret in (VALUE, LOGIN):
            self.assertNotIn(secret, got[-1]["eval"])
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), VALUE)
        self.assertEqual(vault.value(self.state, "gitlab-token", "username"), LOGIN)
        self.assertEqual([e["type"] for e in self.core_takes()], ["secret.saved"])
        got = self.open_closed()
        self.assertIn("you put the secret gitlab-token into the hub from the card", got)
        self.assertNotIn(VALUE, got)

    def open_closed(self):
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/maps"},
                        {"until": "document.querySelector('main .feed')?.innerText.includes('from the card') && !document.querySelector('.ask-card')", "ms": 8000},
                        {"eval": "document.querySelector('main').innerText"})
        self.assertTrue(got[1]["until"], got[-1]["eval"])
        return got[-1]["eval"]

    def test_enter_saves_and_a_known_name_is_replaced_with_its_login_kept(self):
        vault.save(self.state, "gitlab-token", password="the-old-value", login=LOGIN)
        self.ask(exists=True, rev=vault.rev(self.state, "gitlab-token"))
        got = self.open({"eval": PARTS}, focus("input.sc-value"), {"typed": VALUE}, {"key": "Enter"},
                        {"until": f"!!{CARD}?.classList.contains('sent')"})
        self.assertIn("maps asks to replace the secret gitlab-token", got[0]["eval"]["text"])
        self.assertIn("an empty login keeps the previous one", got[0]["eval"]["text"])
        self.assertTrue(got[-1]["until"])
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), VALUE)
        self.assertEqual(vault.value(self.state, "gitlab-token", "username"), LOGIN)
        self.assertEqual([e["type"] for e in self.core_takes()], ["secret.saved"])   # not the card's "Won't give it"

    def test_a_value_changed_meanwhile_is_written_over_only_by_a_second_press(self):
        vault.save(self.state, "gitlab-token", password="the-old-value")
        self.ask(exists=True, rev=vault.rev(self.state, "gitlab-token"))
        vault.save(self.state, "gitlab-token", password="a-newer-value")
        press = {"eval": "document.querySelector('.ask-card .sc-save').click(), 1"}
        refused = "document.querySelector('.ask-card .secret-field .error-text').textContent"
        got = self.open(focus("input.sc-value"), {"typed": VALUE}, press, {"until": refused},
                        {"eval": f"[{CARD}.classList.contains('sent'), document.querySelector('.ask-card input.sc-value').value]"})
        self.assertEqual(got[-1]["eval"], [False, VALUE])
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), "a-newer-value")
        got = self.page(press, {"until": f"!!{CARD}?.classList.contains('sent')"})
        self.assertTrue(got[-1]["until"])
        self.assertEqual(vault.value(self.state, "gitlab-token", "password"), VALUE)

    def test_a_pasted_json_becomes_one_line_and_other_several_lines_are_refused(self):
        self.ask()
        got = self.open(paste("one line\nand another\n"), paste('{\n  "key": "made up",\n  "n": 1\n}\n'), paste("plain-value\n"))
        ours, value, note, error = got[0]["eval"]
        self.assertEqual((ours, value, note), (True, "", ""))
        self.assertIn("one line of 4 to 4096 characters", error)
        self.assertEqual(got[1]["eval"], [True, '{"key":"made up","n":1}', "The JSON was squeezed into one line", ""])
        self.assertEqual(got[2]["eval"][0], False)   # one line: the browser pastes it itself

    def test_a_card_closed_from_elsewhere_leaves_nothing_of_what_was_typed(self):
        self.ask()
        self.open(focus("input.sc-login"), {"typed": LOGIN}, focus("input.sc-value"), {"typed": VALUE})
        # `hub secret add` in the owner's terminal
        self.ev("secret.saved", "maps", item="gitlab-token", changed=["new", "value"], by="terminal", channel="web", owner=False)
        got = self.page({"until": "!document.querySelector('.ask-card')", "ms": 8000},
                        {"eval": "[!!document.querySelector('.card.frozen'), document.getElementById('msg')?.value]"}, {"eval": KEPT})
        self.assertTrue(got[0]["until"], got[1])
        self.assertEqual(got[1]["eval"], [False, ""])
        for secret in (VALUE, LOGIN):
            self.assertNotIn(secret, got[2]["eval"])

    def test_wont_give_it_is_one_press(self):
        self.ask()
        self.open({"eval": "document.querySelector('.ask-card label.opt').click(), 1"},
                  {"until": f"!{CARD} || {CARD}.classList.contains('sent')"})
        (answer,) = [e for e in self.spooled() if e["type"] == "permission.answered"]
        self.assertEqual(list(answer["data"]["answers"].values()), ["Won't give it"])

    def test_no_field_where_values_do_not_travel(self):
        self.ask()
        with mock.patch.object(secretsweb, "via", lambda web, handler: "cloudflare"):
            got = self.open({"eval": PARTS})[0]["eval"]
        self.assertEqual((got["login"], got["value"]), (False, ""))
        self.assertIn("open the page on this computer or over the tailnet", got["remote"])
        self.assertTrue(got["options"][0].startswith("Won't give it"))

    def test_on_a_phone_everything_fits_and_the_labels_stand_above_the_fields(self):
        self.ask()
        fit = (f"(() => {{ try {{ const c = {CARD}, r = c.getBoundingClientRect(); const out = [...c.querySelectorAll('input, button, label.opt')]"
               ".filter((e) => e.offsetParent && !e.matches('[type=radio]')).filter((e) => { const b = e.getBoundingClientRect(); "
               "return b.left < r.left - 1 || b.right > r.right + 1; }).length; const row = c.querySelector('.sc-row'); "
               "return [out, c.scrollWidth <= c.clientWidth + 1, row.children[1].getBoundingClientRect().top >= row.children[0].getBoundingClientRect().bottom, "
               "c.querySelector('.sc-value').getBoundingClientRect().width > 150, document.documentElement.scrollWidth <= innerWidth, "
               "document.documentElement.classList.contains('th-clean')]; } catch (e) { return String(e); } })()")
        classic = "['hub.theme', 'files.theme'].forEach((k) => localStorage.setItem(k, '{\"id\":\"core:classic\"}'))"
        clean = "['hub.theme', 'files.theme'].forEach((k) => localStorage.removeItem(k))"   # no theme chosen: Clean
        for is_clean, init in ((False, classic), (True, clean)):
            got = self.page({"size": [390, 741]}, {"go": "about:blank", "look": None},   # the next go loads the page anew
                            {"go": f"http://127.0.0.1:{self.port}/#/s/maps", "look": None, "init": init},
                            {"until": f"!!{CARD}?.querySelector('input.sc-value')", "ms": 8000}, {"sleep": 300}, {"eval": fit})
            self.assertEqual(got[-1]["eval"], [0, True, True, True, True, is_clean])


def load_tests(loader, standard, pattern):   # only its own tests, not the inherited ones of the page
    import unittest
    return unittest.TestSuite(SecretCardPage(n) for n in SecretCardPage.__dict__ if n.startswith("test_"))
