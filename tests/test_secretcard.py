"""The card "a secret from the owner" (core/secretcard.py) on the fold: a session asks with `hub secret ask`, the card is
the session's own ask of the core (buttons only), the owner's value comes back as secret.saved with the card's number —
no value anywhere — and the session gets the core's message; "Won't give it", the close button, a repeat, two sessions on
one name, a save after a "No", a save of the same name another way, the liaison and a mini-hub's executor, the hub and a
deputy in away, a card gone stale."""
import tests  # noqa: F401 — do not see the machine's settings
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from core import askexpired, busstate, journal, owner, reducer, secretcard, views
from modules.secrets import askcli, cli, vault
from tests.test_minihub import OWNER, Delegating, by
from tests.test_secrets import Folders, fake_keychain, needs_lib

VALUE = "zq" + "9" * 30   # a made-up value: it must show up nowhere in the fold
WEB = {"channel": "web", "owner": True}
NO = "Won't give it"


class Card(Delegating):
    def ask(self, name="notes", item="gitlab-token", **extra):
        data = {"item": item, "why": "open a merge request", **extra}
        return self.ev("secret.asked", name, **data, **by(name))

    def card(self, name="notes", item="gitlab-token"):
        got = [a for a in self.st["sessions"][name].get("asks") or [] if secretcard.is_card(a)
               and a["hubbus"]["item"] == item]
        return got[0] if got else None

    def save(self, card, item="gitlab-token", changed=("new", "value"), **extra):
        name = card.split(":")[1]
        return self.ev("secret.saved", name, item=item, changed=list(changed), card=card, session=name, via="local",
                       **WEB, **extra)

    def told(self, name="notes", since=0):
        return [m["text"] for m in self.to(name, since)]

    def answer(self, a, label, **data):
        q = a["input"]["questions"][0]["question"]
        return self.ev("permission.answered", a["hubbus"]["session"], request_id=a["request_id"], behavior="allow",
                       answers={q: label}, **(data or WEB))


class Asking(Card):
    def test_the_card_is_the_sessions_own_buttons_only_card(self):
        self.assertIsNone(self.ask())
        a = self.card()
        self.assertEqual(a["id"], f"q{self.seq}")
        self.assertEqual(a["request_id"], f"secret:notes:{self.seq}")
        q = a["input"]["questions"][0]
        self.assertTrue(q["options_only"])
        self.assertEqual([o["label"] for o in q["options"]], [NO])
        self.assertIn("gitlab-token", q["question"])
        self.assertIn("open a merge request", q["question"])
        self.assertIn("never as an answer in words", q["question"])   # an older page or Telegram says where it goes
        self.assertEqual(q["secret"], {"item": "gitlab-token", "exists": False, "rev": "",
                                       "why": "open a merge request"})
        self.assertEqual(a["hubbus"], {"kind": "secret", "labels": {"no": NO}, "session": "notes",
                                       "item": "gitlab-token"})

    def test_a_replace_card_says_it_replaces(self):
        self.assertIsNone(self.ask(exists=True, rev="0a1b2c3d"))
        q = self.card()["input"]["questions"][0]
        self.assertIn("Replace", q["header"])
        self.assertEqual((q["secret"]["exists"], q["secret"]["rev"]), (True, "0a1b2c3d"))

    def test_asked_again_names_the_open_card(self):
        self.ask()
        first = self.card()["id"]
        why = self.ask()
        self.assertIn(f"card {first} for gitlab-token is already open", why)
        self.assertEqual(len([a for a in self.st["sessions"]["notes"]["asks"] if secretcard.is_card(a)]), 1)
        self.assertIsNone(self.ask(item="npm-token"))   # another name: its own card

    def test_who_may_not_ask(self):
        self.assertIn("a session", self.ev("secret.asked", "notes", item="x-1", why="w", **OWNER))
        self.assertIn("a session", self.ev("secret.asked", "notes", item="x-1", why="w", **by("api-x")))
        self.assertIn("--why", self.ask(why=""))
        self.assertIn("--why", self.ask(why="w" * 201))
        self.assertIn("--why", self.ask(why="two\nlines"))
        self.assertIn("the name", self.ask(item="no/slash"))
        self.assertIn("exists", self.ask(exists="yes"))
        self.assertIn("rev", self.ask(rev="zz"))
        self.assertIsNone(self.card())

    def test_the_liaison_asks_for_no_secret(self):
        state = tempfile.mkdtemp()   # spec makes the liaison's folder in the state folder: never the root of the disk
        self.addCleanup(__import__("shutil").rmtree, state, True)
        name, data = reducer.liaison.spec(state)
        self.ev("session.requested", name, session_id="s-l", **data)
        self.ev("session.started", name)
        self.assertTrue(reducer.liaison.is_liaison(self.st, name))
        self.assertTrue(self.ask(name))
        self.assertIsNone(self.card(name))

    def test_the_task_waits_for_the_owner_and_goes_on_after(self):
        did, mid = self.task()
        self.ev("turn.started", "notes", marker=mid)
        self.ask()
        self.ev("turn.result", "notes", text="waiting for the key")
        self.ev("turn.stopped", "notes")
        self.assertEqual(self.card()["delegation"], did)
        self.assertEqual(self.st["delegations"][did]["state"], "waiting-owner")
        self.save(self.card()["request_id"])
        self.assertNotEqual(self.st["delegations"][did]["state"], "waiting-owner")

    def test_the_card_is_a_line_of_the_feed_and_hub_show_tells_it(self):
        self.ask()
        rid = self.card()["request_id"]
        rows = dict(views._items(self.st, self.events[-1]))
        self.assertEqual((rows["notes"]["kind"], rows["notes"]["request_id"]), ("ask", rid))
        self.save(rid)
        rows = dict(views._items(self.st, self.events[-1]))
        self.assertIn("gitlab-token", rows["notes"]["text"])
        state = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, state, True)
        with open(f"{state}/journal.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e, separators=(",", ":")) + "\n" for e in self.events)
        reader = type("R", (), {"state": self.st})()
        asked = next(e for e in self.events if e["type"] == "secret.asked")
        text = "\n".join(views.entry(state, f"q{asked['seq']}", reader=reader))
        self.assertIn("gitlab-token", text)
        self.assertIn("open a merge request", text)
        self.assertIn("answered", text)


class Executor(Card):
    def test_a_mini_hubs_executor_asks_its_lead_in_words(self):
        self.minihub(3)
        self.assertIsNone(self.run_task("notes-a"))
        self.start("notes-a")
        why = self.ask("notes-a")
        self.assertIn("executor of the mini-hub notes", why)
        self.assertIn("hub send notes", why)
        self.assertIsNone(self.card("notes-a"))


class Answering(Card):
    def test_the_save_closes_the_card_and_tells_the_session_without_the_value(self):
        self.ask()
        a = self.card()
        since = self.seq
        self.assertIsNone(self.save(a["request_id"]))
        self.assertIsNone(self.card())
        (text,) = self.told(since=since)
        self.assertIn("put the secret gitlab-token", text)
        self.assertIn(f"card {a['id']}", text)
        self.assertIn("hub secret fill gitlab-token", text)
        self.assertIn("hub secret exec --env VAR=gitlab-token", text)
        self.assertIn("gitlab-token:login", text)
        rec = self.st["sessions"]["notes"]["answered"][-1]
        self.assertEqual((rec["request_id"], rec["how"], rec["by"]), (a["request_id"], "answered", "owner"))
        self.assertNotIn(VALUE, json.dumps(self.st) + json.dumps(self.events))

    def test_a_repeat_of_the_save_tells_nothing_more(self):
        self.ask()
        rid = self.card()["request_id"]
        self.save(rid)
        since = self.seq
        self.assertIsNone(self.save(rid))
        self.assertEqual(self.told(since=since), [])

    def test_the_button_and_the_close_tell_the_session(self):
        self.ask()
        since = self.seq
        self.assertIsNone(self.answer(self.card(), NO))
        self.assertIsNone(self.card())
        self.assertIn("declined the secret gitlab-token", self.told(since=since)[0])
        self.ask(item="npm-token")
        b = self.card(item="npm-token")
        since = self.seq
        self.assertIsNone(self.ev("question.dismissed", "notes", request_id=b["request_id"], **WEB))
        self.assertIn("closed the card for npm-token", self.told(since=since)[0])

    def test_a_deny_is_a_no(self):
        self.ask()
        since = self.seq
        self.assertIsNone(self.ev("permission.answered", "notes", request_id=self.card()["request_id"],
                                  behavior="deny", **WEB))
        self.assertIsNone(self.card())
        self.assertIn("declined the secret gitlab-token", self.told(since=since)[0])

    def test_words_never_answer_it(self):
        self.ask()
        a = self.card()
        self.assertTrue(self.answer(a, "here it is " + VALUE, **by("notes")))   # only the owner answers a core card
        self.assertIsNotNone(self.card())
        since = self.seq
        why = self.answer(a, "here it is " + VALUE)   # the owner's own words neither: the card stays
        self.assertIn("never by words", why)
        self.assertIsNotNone(self.card())
        self.assertEqual(self.told(since=since), [])

    def test_the_owners_message_does_not_answer_it(self):
        self.ask()
        self.ev("message.received", None, session="notes", text="ok, in a minute", channel="web", owner=True,
                from_owner=True)
        self.assertIsNotNone(self.card())

    def test_the_session_withdraws_its_own_card_silently_the_hub_cannot(self):
        self.ask()
        a = self.card()
        why = self.ev("question.withdrawn", "notes", id=a["id"], **by("hub"))
        self.assertIn("only the session that asked", why)
        self.assertIsNotNone(self.card())
        since = self.seq
        self.assertIsNone(self.ev("question.withdrawn", "notes", id=a["id"], **by("notes")))
        self.assertIsNone(self.card())
        self.assertEqual(self.told(since=since), [])

    def test_a_save_after_the_no_says_after_all(self):
        self.ask()
        a = self.card()
        self.ev("question.dismissed", "notes", request_id=a["request_id"], **WEB)
        since = self.seq
        self.save(a["request_id"])
        (text,) = self.told(since=since)
        self.assertIn("after all", text)
        since = self.seq
        self.save(a["request_id"])   # and its repeat: nothing
        self.assertEqual(self.told(since=since), [])

    def test_one_save_closes_the_cards_of_two_sessions(self):
        self.ask()
        self.ask("api-x")
        mine, theirs = self.card(), self.card("api-x")
        since = self.seq
        self.save(mine["request_id"])
        self.assertIsNone(self.card("api-x"))
        self.assertIn(f"card {theirs['id']}", self.told("api-x", since)[0])
        self.assertIn("put the secret gitlab-token", self.told("api-x", since)[0])

    def test_a_save_another_way_closes_only_with_the_owners_new_value(self):
        self.ask()
        self.ev("secret.saved", None, item="gitlab-token", changed=["note"], **WEB)
        self.assertIsNotNone(self.card())   # a note is no key
        self.ev("secret.saved", "api-x", item="gitlab-token", changed=["value"], by="session", source="stdin",
                channel="web", owner=False)
        self.assertIsNotNone(self.card())   # another session's `hub secret add`: the owner still decides
        since = self.seq
        self.ev("secret.saved", None, item="gitlab-token", changed=["value"], **WEB)   # the owner on the tab
        self.assertIsNone(self.card())
        self.assertIn("hub secret list", self.told(since=since)[0])
        self.ask()   # the owner's own `hub secret add` in the terminal closes it too
        self.ev("secret.saved", None, item="gitlab-token", changed=["value"], by="terminal", source="stdin",
                channel="web", owner=False)
        self.assertIsNone(self.card())

    def test_a_card_number_of_someone_else_is_not_a_save_of_this_card(self):
        self.ask()
        a = self.card()
        self.save(a["request_id"], item="npm-token")   # the card is for gitlab-token
        self.assertIsNotNone(self.card())
        self.assertIsNone(self.ev("secret.saved", "notes", item="gitlab-token", changed=["value"],
                                  card=a["request_id"], **by("notes")))
        self.assertIsNotNone(self.card(), "a session's save with the card's number is no owner's answer")

    def test_a_session_gone_gets_no_message(self):
        self.ask()
        rid = self.card()["request_id"]
        self.st["sessions"]["notes"]["state"] = "failed"
        since = self.seq
        self.assertIsNone(self.save(rid))
        self.assertEqual(self.told(since=since), [])


class OwnersOwn(Card):
    def test_the_hub_in_away_and_a_deputy_do_not_take_it(self):
        self.ask()
        a = self.card()
        self.assertIsNone(self.ev("owner.away", None, hours=None, **OWNER))
        why = self.ev("permission.answered", "notes", request_id=a["request_id"], behavior="allow",
                      why="the owner is away", answers={a["input"]["questions"][0]["question"]: NO}, **by("hub"))
        self.assertTrue(why)   # the hub does not answer it for the owner
        self.assertIsNotNone(self.card())
        self.assertNotIn("to_hub", self.card())
        self.assertTrue(busstate.is_card(a))   # deputyroute.bus_gate: no deputy

    def test_stale_it_is_raised_with_its_own_row_and_asked_again_replaces_it(self):
        self.ask()
        a = self.card()
        later = a["since"] + owner.ASK_TTL + 5
        self.assertEqual([c["id"] for c, _ in askexpired.stale(self.st["sessions"]["notes"], later,
                                                               self.st["delegations"])], [a["id"]])
        since = self.seq
        self.assertIsNone(self.ev("ask.expired", "notes", ts=later, asks=[a["id"]], channel="core"))
        (text,) = self.told(since=since)
        self.assertIn("hub secret ask gitlab-token", text)
        self.assertIn("never with a form", text)
        old_key = f"q:notes:{a['request_id']}"
        self.st["owner"]["reminders"][old_key] = 1
        self.assertIsNone(self.ev("secret.asked", "notes", ts=later, item="gitlab-token", why="again", **by("notes")))
        cards = [x for x in self.st["sessions"]["notes"]["asks"] if secretcard.is_card(x)]
        self.assertEqual([c["id"] for c in cards], [f"q{self.seq}"])
        self.assertNotIn(old_key, self.st["owner"]["reminders"])


@needs_lib
class VaultCard(Folders):
    """The vault's side of a card: a write only over the value it was asked about; the card remembered in `by`."""

    CARD = "secret:maps:7"

    def setUp(self):
        super().setUp()
        fake_keychain(self)

    def test_a_write_is_only_for_the_state_the_card_was_asked_about(self):
        self.assertEqual(vault.rev(self.state, "x-1"), "")
        vault.save(self.state, "x-1", password="first-1", expect="-")
        seen = vault.rev(self.state, "x-1")
        self.assertRegex(seen, r"^[0-9a-f]{8}$")
        with self.assertRaises(vault.Error) as e:
            vault.save(self.state, "x-1", password="other-1", expect="-")   # the name appeared meanwhile
        self.assertEqual(e.exception.key, "cli.secrets.changed_meanwhile")
        vault.save(self.state, "x-1", password="second-1")
        with self.assertRaises(vault.Error):
            vault.save(self.state, "x-1", password="third-1", expect=seen)   # the value changed meanwhile
        self.assertEqual(vault.value(self.state, "x-1", "password"), "second-1")
        with self.assertRaises(vault.Error):
            vault.save(self.state, "y-1", password="value-1", expect=seen)   # the secret is gone meanwhile

    def test_the_card_is_remembered_also_when_the_value_is_the_same(self):
        vault.save(self.state, "x-1", password="first-1", login="a@example.com", by={"who": "maps"})
        changed = vault.save(self.state, "x-1", password="first-1", by={"who": "", "card": self.CARD},
                             expect=vault.rev(self.state, "x-1"))
        self.assertEqual(changed, [])
        it = vault.items(self.state)["x-1"]
        self.assertEqual((it["by"]["card"], it["by"]["who"]), (self.CARD, ""))
        self.assertEqual(vault.value(self.state, "x-1", "username"), "a@example.com")   # no login given: kept
        self.assertNotIn("card", vault._by({"who": "", "card": "not a card id"}))


class Command(unittest.TestCase):
    """`hub secret ask` (modules/secrets/askcli.py): a session's fact with the vault's metadata, never a value."""

    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.state, True)
        self.spool = os.path.join(self.state, "spool")

    def run_ask(self, argv, session="maps", rev="", status="ok", on=True):
        out = io.StringIO()
        held = {argv[0]: {}} if rev and argv else {}
        with mock.patch.object(vault, "status", lambda s: status), mock.patch.object(vault, "rev", lambda s, n: rev), \
                mock.patch.object(vault, "items", lambda s: held), mock.patch.object(askcli, "WAIT", 0), \
                contextlib.redirect_stdout(out):
            code = cli.main(["ask", *argv], {"secrets": {"enabled": on}}, session, None, state=self.state)
        return code, out.getvalue()

    def facts(self):
        if not os.path.isdir(self.spool):
            return []
        out = []
        for n in sorted(os.listdir(self.spool)):
            with open(os.path.join(self.spool, n), encoding="utf-8") as f:
                out.append(json.load(f))
        return out

    def test_the_fact_names_the_request_and_what_is_there(self):
        code, out = self.run_ask(["gitlab-token", "--why", "open a MR"], rev="0a1b2c3d")
        self.assertEqual(code, 0)
        self.assertIn("the core has not answered yet", out)
        (f,) = self.facts()
        self.assertEqual((f["type"], f["entity"], f["src"]), ("secret.asked", "maps", "session"))
        d = f["data"]
        self.assertEqual((d["item"], d["why"], d["exists"], d["rev"]), ("gitlab-token", "open a MR", True, "0a1b2c3d"))
        self.assertEqual((d["channel"], d["owner"], d["sender"]), ("session", False, "maps"))
        self.assertTrue(d["req"])
        self.assertEqual(set(d), {"item", "why", "exists", "rev", "channel", "owner", "sender", "req"})

    def test_refusals_before_any_fact(self):
        self.assertEqual(self.run_ask(["x-1"])[0], 2)                               # no --why
        self.assertEqual(self.run_ask(["x-1", "--why", " "])[0], 2)
        self.assertEqual(self.run_ask(["no/slash", "--why", "w"])[0], 2)
        for flag in (["--site", "https://a.example.com"], ["--commands"], ["--login"]):
            self.assertEqual(self.run_ask(["x-1", "--why", "w", *flag])[0], 2, flag)   # no such limits here
        code, out = self.run_ask(["x-1", "--why", "w"], session=None)               # the terminal, a plugin
        self.assertEqual(code, 2)
        self.assertIn("Settings → Secrets", out)
        self.assertEqual(self.run_ask(["x-1", "--why", "w"], on=False)[0], 2)
        for status in ("lost", "no_lib", "key_inside"):
            code, out = self.run_ask(["x-1", "--why", "w"], status=status)
            self.assertEqual(code, 2)
            self.assertIn(status, out)
        self.assertEqual(self.facts(), [])

    def test_a_key_store_the_session_cannot_read_does_not_stop_the_card(self):
        # the page's process writes the value and says if it cannot; a sandboxed session may not reach the key store
        self.assertEqual(self.run_ask(["x-1", "--why", "w"], status="broken")[0], 0)
        self.assertEqual(len(self.facts()), 1)

    def test_it_prints_the_card_or_the_refusal_of_the_core(self):
        with mock.patch.object(journal, "decided", lambda *a, **k: (41, None)):
            code, out = self.run_ask(["x-1", "--why", "w"])
        self.assertEqual(code, 0)
        self.assertIn("q41", out)
        with mock.patch.object(journal, "decided", lambda *a, **k: (42, "card q7 for x-1 is already open")):
            code, out = self.run_ask(["x-1", "--why", "w"])
        self.assertEqual(code, 2)
        self.assertIn("card q7 for x-1 is already open", out)


class OldJournal(unittest.TestCase):
    def test_the_old_secret_facts_fold_as_before(self):
        st, seq = reducer.empty(), 0
        evs = [("secret.requested", "maps", {"item": "aws", "origin": "https://a.example.com"}),
               ("secret.filled", "maps", {"item": "aws", "origin": "https://a.example.com"}),
               ("secret.saved", None, {"item": "aws", "changed": ["note"], **WEB}),
               ("secret.removed", None, {"item": "gone", **WEB})]
        for kind, ent, data in evs:
            seq += 1
            st, _, why = reducer.reduce(st, {"seq": seq, "ts": 1000 + seq, "type": kind, "entity": ent, "data": data})
            self.assertIsNone(why, kind)
        self.assertEqual(st["secrets_last"]["aws"]["outcome"], "ok")


if __name__ == "__main__":
    unittest.main()
