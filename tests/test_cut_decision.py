"""The owner's choice for the sessions one limit cut: another provider (each session with its cascade and the hand-over), or wait;
and without a choice nothing changes (design §8.6 rules 8–9, criterion 7)."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import cutgroup, limitresume
from tests.test_cut_group import Fold, MODELS, NOW, OWNER


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Decision(unittest.TestCase):
    def setUp(self):
        self.f = Fold()
        f = self.f
        f.session("lead", "agy")
        f.session("e1", "agy", up="lead")        # an executor of the lead's: follows it
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000}], error=None)
        f.cut("lead", "agy")
        f.cut("e1", "agy")
        (self.group,) = cutgroup.groups(f.st, NOW)

    def decide(self, choice, **extra):
        return self.f.ev("cut.decided", None, group=self.group["key"], choice=choice, **OWNER, **extra)

    def models(self):
        return {n: self.f.sess(n).get("model") for n in ("lead", "e1")}

    def test_without_a_choice_nothing_changes_and_the_turns_wait_for_the_reset(self):
        self.assertEqual(self.models(), {"lead": "agy/gemini-4-neon", "e1": "agy/gemini-4-neon"})
        self.assertIsNotNone(self.f.sess("lead")["limit_cut"].get("resets"))
        self.assertEqual(limitresume.due(self.f.st, NOW + 100), [])           # not yet
        self.assertIn("lead", limitresume.due(self.f.st, NOW + 9000 + limitresume.RESET_GRACE + 1))   # then, on the same model

    def test_one_window_for_the_group(self):
        self.assertEqual((self.group["provider"], sorted(self.group["sessions"])), ("agy", ["e1", "lead"]))
        self.assertIn("codex", [o["provider"] for o in self.group["options"]])

    def test_the_choice_moves_the_group_down_the_cascade_and_continues_the_cut_turns(self):
        _, why = self.decide(MODELS["codex"], effort="high")
        self.assertIsNone(why)
        self.assertEqual(self.models(), {"lead": MODELS["codex"], "e1": MODELS["codex"]})
        for n in ("lead", "e1"):
            self.assertNotIn("limit_cut", self.f.sess(n))                       # continued
            self.assertTrue(self.f.sess(n).get("resume"))                       # a core message in its chain waits for it
            self.assertEqual(self.f.sess(n)["owes_handoff"]["to"], "Codex")
            self.assertTrue(self.f.sess(n)["owes_handoff"]["cut"])              # the account says the turn was cut
        text = self.f.st["messages"][self.f.sess("lead")["resume"]]["text"]
        self.assertIn("Antigravity", text)
        self.assertIn("Codex", text)
        self.assertEqual(cutgroup.groups(self.f.st, NOW), [])                    # decided: not asked again

    def test_wait_keeps_the_model_and_continues_at_the_reset(self):
        _, why = self.decide("wait")
        self.assertIsNone(why)
        self.assertEqual(self.models(), {"lead": "agy/gemini-4-neon", "e1": "agy/gemini-4-neon"})
        self.assertTrue(self.f.sess("lead")["limit_cut"]["wait"])
        self.assertEqual(cutgroup.groups(self.f.st, NOW), [])
        self.assertIn("lead", limitresume.due(self.f.st, NOW + 9000 + limitresume.RESET_GRACE + 1))

    def test_a_pinned_descendant_is_asked_not_moved(self):
        f = Fold()
        f.session("lead", "agy")
        f.session("p", "agy", up="lead")
        f.ev("session.model_set", "p", model="agy/gemini-4-neon", **OWNER)   # the owner chose it: a pin
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000}], error=None)
        f.cut("lead", "agy")
        (group,) = cutgroup.groups(f.st, NOW)
        f.ev("cut.decided", None, group=group["key"], choice=MODELS["codex"], **OWNER)
        self.assertEqual(f.st["sessions"]["p"]["model"], "agy/gemini-4-neon")
        self.assertEqual(f.st["switch_pending"]["p"]["model"], MODELS["codex"])
        f.ev("cut.decided", None, group="nothing", choice="wait", **OWNER)

    def test_another_provider_is_required(self):
        _, why = self.decide(MODELS["agy"])
        self.assertIn("another provider", why or "")
        _, why = self.decide("default")
        self.assertIsNotNone(why)
        self.assertEqual(self.models()["lead"], "agy/gemini-4-neon")

    def test_a_second_decision_for_the_same_group_is_refused(self):
        self.decide("wait")
        _, why = self.decide(MODELS["codex"])
        self.assertIn("no group", why or "")

    def test_an_agent_cannot_decide_without_the_owners_word(self):
        _, why = self.f.ev("cut.decided", None, group=self.group["key"], choice="wait", **by("hub"))
        self.assertIn("recommend", why or "")
        self.assertNotIn("decided", self.f.sess("lead")["limit_cut"])

    def test_a_group_that_changed_since_the_window_opened_is_not_decided_blind(self):
        self.f.sess("e1").pop("limit_cut")   # e1 continued by itself meanwhile
        _, why = self.decide(MODELS["codex"])
        self.assertIsNone(why)
        self.assertEqual(self.f.sess("e1")["model"], MODELS["codex"])           # it follows its lead's cascade all the same
        self.assertNotIn("resume", self.f.sess("e1"))                           # but nothing is continued twice

    def test_the_journal_replays_to_the_same_state(self):
        from core import reducer
        self.decide(MODELS["codex"])
        again = reducer.replay(self.f.events)
        self.assertEqual(again["sessions"]["lead"]["model"], MODELS["codex"])
        self.assertEqual(again["sessions"]["lead"]["resume"], self.f.sess("lead")["resume"])


class Cli(unittest.TestCase):
    """`hub cuts` and `hub cuts decide` (bin/hub): the same fact the page sends."""

    def setUp(self):
        import json
        import os
        import tempfile
        from core import journal
        self.state = tempfile.mkdtemp(prefix="cuts-cli-")
        self.addCleanup(__import__("platforms").current.rmtree, self.state)
        f = Fold()
        f.session("lead", "agy")
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000}], error=None)
        f.cut("lead", "agy")
        j = journal.Journal(os.path.join(self.state, "journal.jsonl"))
        for e in f.events:
            j.append(e["type"], e["entity"], e["data"], ts=e["ts"], **({"src": e["src"]} if e.get("src") else {}))
        self.key = cutgroup.groups(f.st, NOW)[0]["key"]
        self.json = json

    def hub(self, *args):
        import os
        import subprocess
        import sys
        from core import spool
        env = {k: v for k, v in os.environ.items() if k != "HUB_SESSION"}
        env.update(HUB_STATE_DIR=self.state, HUB_CLI_WAIT="0")
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "hub"),
                            *args], env=env, capture_output=True, text=True)
        return r, [ev for _, ev in spool.take(os.path.join(self.state, "spool"))]

    def test_the_list_names_the_group_and_the_options(self):
        r, _ = self.hub("cuts")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("lead", r.stdout)
        self.assertIn("Antigravity", r.stdout)
        self.assertIn("OpenCode", r.stdout)

    def test_decide_sends_the_fact(self):
        r, evs = self.hub("cuts", "decide", self.key, "codex/gpt-6.2-sol", "--effort", "high", "--pinned", "keep")
        self.assertEqual(r.returncode, 0, r.stderr)
        (ev,) = evs
        self.assertEqual((ev["type"], ev["data"]["group"], ev["data"]["choice"], ev["data"]["effort"], ev["data"]["decisions"]),
                         ("cut.decided", self.key, "codex/gpt-6.2-sol", "high", {"*": "keep"}))
        r, evs = self.hub("cuts", "decide", self.key, "wait")
        self.assertEqual(evs[-1]["data"]["choice"], "wait")


if __name__ == "__main__":
    unittest.main()
