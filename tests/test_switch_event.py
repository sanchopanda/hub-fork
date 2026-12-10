"""A change of model goes down the cascade: the event, the pinned ones, the turn that is not interrupted, the feed line (design
§8.6 rules 5–7 and 9, criterion 6)."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import reducer, views

OWNER = {"channel": "cli", "owner": True}
NEW = "agy/gemini-4-neon"


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Fold:
    """hub -> lead -> (a, b, p pinned) ; b busy; done retired; loose has no parent."""

    def __init__(self):
        self.st, self.seq, self.events = reducer.empty(), 0, []
        self.ev("session.requested", "hub", cwd="/h", session_id="s-hub", kind="hub", **OWNER)
        self.ev("session.requested", "lead", cwd="/l", session_id="s-lead", role="agent", about="Lead", **OWNER)
        self.ev("session.started", "hub")
        self.ev("session.started", "lead")
        self.ev("session.model_set", "lead", model="opus", **OWNER)
        for n in ("a", "b", "p", "done"):
            self.executor(n)
        self.ev("session.model_set", "p", model="sonnet", **OWNER)   # the owner chose p himself: a pin
        self.ev("turn.started", "b", marker=None, prompt_head="working")
        self.ev("session.stop_requested", "done", **OWNER)
        self.ev("session.requested", "loose", cwd="/x", session_id="s-loose", **OWNER)
        self.ev("session.started", "loose")

    def executor(self, name):
        self.ev("task.run_requested", name, task="do it", **by("lead"))
        from core import executors
        for etype, entity, data in executors.events_for(self.st, name, self.st["runs"][name], cwd=f"/l/{name}",
                                                        worktree=None):
            self.ev(etype, entity, **data)
        self.ev("session.started", name)

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        event = {"seq": self.seq, "ts": 1000 + self.seq, "type": etype, "entity": entity, "data": data}
        self.st, acts, why = reducer.reduce(self.st, event)
        if why is None:
            self.events.append(event)
        return acts, why

    def model(self, name):
        return self.st["sessions"][name].get("model")


class Cascade(unittest.TestCase):
    def test_the_root_and_its_active_descendants_take_the_choice(self):
        f = Fold()
        self.assertEqual((f.model("a"), f.model("b")), ("opus", "opus"))   # inherited at their launch
        _, why = f.ev("session.switch_requested", "lead", model=NEW, effort="low", **OWNER)
        self.assertIsNone(why)
        for n in ("lead", "a", "b"):
            self.assertEqual((f.model(n), f.st["sessions"][n]["effort"]), (NEW, "low"), n)

    def test_only_the_root_is_a_pin(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        self.assertTrue(f.st["sessions"]["lead"]["model_pin"])
        self.assertNotIn("model_pin", f.st["sessions"]["a"])

    def test_a_finished_one_a_stranger_and_the_hub_keep_their_models(self):
        f = Fold()
        before = f.model("done"), f.model("loose"), f.model("hub")
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        self.assertEqual((f.model("done"), f.model("loose"), f.model("hub")), before)

    def test_the_hubs_own_change_goes_nowhere(self):
        f = Fold()
        f.ev("session.switch_requested", "hub", model=NEW, **OWNER)
        self.assertEqual(f.model("hub"), NEW)
        self.assertEqual((f.model("lead"), f.model("a")), ("opus", "opus"))

    def test_a_running_turn_is_not_interrupted_it_restarts_after(self):
        f = Fold()
        acts, why = f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        self.assertIsNone(why)
        self.assertEqual([a["do"] for a in acts if a.get("session") == "b"], [])    # busy b: no interrupt, no spawn now
        self.assertTrue(f.st["sessions"]["b"]["dirty"])                              # restarted when its turn ends
        self.assertEqual(f.st["sessions"]["b"]["state"], "busy")

    def test_the_general_default_of_the_hub_moves_nobody(self):
        f = Fold()
        f.ev("owner.settings", None, model="sonnet", **OWNER)
        self.assertEqual((f.model("lead"), f.model("a")), ("opus", "opus"))

    def test_a_session_may_change_it_only_on_the_owners_word(self):
        f = Fold()
        _, why = f.ev("session.switch_requested", "lead", model=NEW, **by("hub"))
        self.assertIn("recommend", why or "")

    def test_a_bad_model_changes_nobody(self):
        f = Fold()
        _, why = f.ev("session.switch_requested", "lead", model="gpt-9", **OWNER)
        self.assertIsNotNone(why)
        self.assertEqual((f.model("lead"), f.model("a")), ("opus", "opus"))

    def test_a_level_the_new_provider_lacks_is_dropped_from_followers(self):
        f = Fold()
        f.ev("session.effort_set", "a", level="max", **OWNER)
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)   # agy has no max
        self.assertNotIn("effort", f.st["sessions"]["a"])


class Pinned(unittest.TestCase):
    def test_a_pinned_one_without_an_answer_waits_and_keeps_its_model(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        self.assertEqual(f.model("p"), "sonnet")
        self.assertEqual(f.st["switch_pending"]["p"]["root"], "lead")
        self.assertEqual(f.st["switch_pending"]["p"]["model"], NEW)

    def test_keep_in_the_same_window(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, decisions={"p": "keep"}, **OWNER)
        self.assertEqual(f.model("p"), "sonnet")
        self.assertTrue(f.st["sessions"]["p"]["model_pin"])
        self.assertNotIn("switch_pending", f.st)

    def test_move_in_the_same_window_lifts_the_pin(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, decisions={"p": "move"}, **OWNER)
        self.assertEqual(f.model("p"), NEW)
        self.assertNotIn("model_pin", f.st["sessions"]["p"])
        self.assertNotIn("switch_pending", f.st)

    def test_the_answer_comes_later(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        _, why = f.ev("session.pin_answered", "p", answer="move", **OWNER)
        self.assertIsNone(why)
        self.assertEqual(f.model("p"), NEW)
        self.assertNotIn("switch_pending", f.st)

    def test_a_later_keep_answer_leaves_it(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        f.ev("session.pin_answered", "p", answer="keep", **OWNER)
        self.assertEqual(f.model("p"), "sonnet")
        self.assertNotIn("switch_pending", f.st)

    def test_an_answer_with_nothing_waiting_or_a_bad_answer_is_refused(self):
        f = Fold()
        _, why = f.ev("session.pin_answered", "p", answer="move", **OWNER)
        self.assertIn("nothing waits", why or "")
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        _, why = f.ev("session.pin_answered", "p", answer="maybe", **OWNER)
        self.assertIn("keep or move", why or "")

    def test_the_owner_choosing_the_pinned_one_again_closes_the_question(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        f.ev("session.model_set", "p", model="haiku", **OWNER)
        self.assertNotIn("switch_pending", f.st)

    def test_a_pinned_one_that_finished_is_not_asked(self):
        f = Fold()
        f.ev("session.stop_requested", "p", **OWNER)
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        self.assertNotIn("switch_pending", f.st)

    def test_a_second_change_replaces_the_question(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        f.ev("session.switch_requested", "lead", model="haiku", **OWNER)
        self.assertEqual(f.st["switch_pending"]["p"]["model"], "haiku")


class Replay(unittest.TestCase):
    def test_the_journal_replays_to_the_same_state(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, decisions={"p": "move"}, **OWNER)
        again = reducer.replay(f.events)
        self.assertEqual(again["sessions"]["a"]["model"], NEW)
        self.assertEqual(again["sessions"]["p"]["model"], NEW)

    def test_the_feed_of_each_session_shows_its_new_choice(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, effort="low", decisions={"p": "move"}, **OWNER)
        r = views.Reader()
        r.feed_all(f.events)
        last = f.seq
        for n in ("lead", "a", "b", "p"):
            rows = [i for i in r.timelines[n] if i.get("code") == "switch" and i["seq"] == last]
            self.assertEqual(len(rows), 1, n)
            self.assertIn("Antigravity", rows[0]["text"], n)
            self.assertIn("low", rows[0]["text"], n)
        self.assertFalse([i for i in r.timelines["done"] if i.get("code") == "switch" and i["seq"] == last])
        self.assertIn("the choice of lead", [i for i in r.timelines["a"] if i["seq"] == last][0]["text"])

    def test_the_snapshot_names_the_waiting_ones(self):
        f = Fold()
        f.ev("session.switch_requested", "lead", model=NEW, **OWNER)
        r = views.Reader()
        r.feed_all(f.events)
        snap = r.snapshot()
        self.assertEqual(snap["switch_pending"]["p"]["root"], "lead")


if __name__ == "__main__":
    unittest.main()


class ProviderChange(unittest.TestCase):
    """Codex -> Antigravity: what the engine of before said about its model is not the new engine's (the caption and the marked row
    read it), and the new one is started with no model of the old one."""

    def fold(self):
        f = Fold()
        f.ev("session.model_set", "loose", model="codex/gpt-old", **OWNER)
        f.ev("session.info", "loose", host="codex", model="gpt-old", effort="medium", cwd="/x")
        return f

    def test_the_old_engines_model_is_not_kept_in_the_info(self):
        f = self.fold()
        self.assertEqual(f.st["sessions"]["loose"]["info"]["model"], "gpt-old")
        _, why = f.ev("session.model_set", "loose", model="agy/", **OWNER)
        self.assertIsNone(why)
        info = f.st["sessions"]["loose"]["info"]
        self.assertNotIn("model", info)
        self.assertNotIn("effort", info)
        self.assertEqual(f.model("loose"), "agy/")

    def test_the_same_engine_keeps_what_it_said(self):
        f = self.fold()
        f.ev("session.model_set", "loose", model="codex/gpt-other", **OWNER)
        self.assertEqual(f.st["sessions"]["loose"]["info"]["model"], "gpt-old")   # not yet restarted: still its caption

    def test_the_new_engine_is_launched_with_no_model_of_the_old_one(self):
        from core import engines
        f = self.fold()
        f.ev("session.model_set", "loose", model="agy/", **OWNER)
        choice = engines.parse(f.model("loose"))
        self.assertEqual((choice.provider, choice.model), ("agy", ""))
        self.assertEqual(engines.agy_id(choice.model, ""), "")   # no --model: the engine's own
