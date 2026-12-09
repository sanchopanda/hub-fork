"""A model, a level or an executor's pair is chosen only by the owner's word (design §8.6 rule 1, criterion 10)."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import executors, reducer

OWNER = {"channel": "cli", "owner": True}


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Fold:
    def __init__(self):
        self.st, self.seq = reducer.empty(), 0
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ev("session.started", "hub")
        self.ev("session.requested", "maps", cwd="/m", session_id="s-m", **OWNER)
        self.ev("session.started", "maps")

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        self.st, acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": 100 + self.seq, "type": etype,
                                                      "entity": entity, "data": data})
        return acts, why

    def owner_turn(self, name, **extra):
        """A turn of `name` that began with the owner's own message."""
        _, why = self.ev("message.received", None, to=name, text="switch it", channel="web", owner=True, **extra)
        assert why is None, why
        self.ev("turn.started", name, marker=f"m{self.seq}")

    def agent_turn(self, name):
        """A turn that began with another session's message (not the owner's)."""
        self.ev("message.received", None, to=name, text="please", **by("hub"))
        self.ev("turn.started", name, marker=f"m{self.seq}")

    def sess(self, name="maps"):
        return self.st["sessions"][name]


class Who(unittest.TestCase):
    def test_the_owner_from_his_channel_may(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="opus", **OWNER)
        self.assertIsNone(why)
        self.assertEqual(f.sess()["model"], "opus")

    def test_a_session_on_its_own_may_not(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="opus", **by("maps"))
        self.assertIn("recommend", why or "")
        self.assertNotIn("model", f.sess())

    def test_a_session_on_the_owners_words_may(self):
        f = Fold()
        f.owner_turn("maps")
        _, why = f.ev("session.model_set", "maps", model="opus", **by("maps"))
        self.assertIsNone(why)
        self.assertEqual(f.sess()["model"], "opus")

    def test_the_hub_in_a_turn_the_owner_began_may_change_another_session(self):
        f = Fold()
        f.owner_turn("hub")
        _, why = f.ev("session.model_set", "maps", model="sonnet", **by("hub"))
        self.assertIsNone(why)

    def test_the_hub_in_a_turn_another_session_began_may_not(self):
        f = Fold()
        f.agent_turn("hub")
        _, why = f.ev("session.model_set", "maps", model="sonnet", **by("hub"))
        self.assertIn("recommend", why or "")

    def test_the_hub_with_no_turn_may_not(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="sonnet", **by("hub"))
        self.assertIn("recommend", why or "")

    def test_the_owners_words_passed_on_by_the_hub_count(self):
        f = Fold()
        f.owner_turn("hub")
        mid = f"m{f.seq - 1}"
        f.ev("message.received", None, to="maps", text="the owner wants opus", **{"for": mid}, **by("hub"))
        f.ev("turn.started", "maps", marker=f"m{f.seq}")
        _, why = f.ev("session.model_set", "maps", model="opus", **by("maps"))
        self.assertIsNone(why)

    def test_the_level_follows_the_same_rule(self):
        f = Fold()
        _, why = f.ev("session.effort_set", "maps", level="high", **by("maps"))
        self.assertIn("recommend", why or "")
        f.owner_turn("maps")
        _, why = f.ev("session.effort_set", "maps", level="high", **by("maps"))
        self.assertIsNone(why)
        self.assertEqual(f.sess()["effort"], "high")


class ExecutorPair(unittest.TestCase):
    def run_task(self, f, sender, **extra):
        return f.ev("task.run_requested", "e1", task="do it", **by(sender), **extra)

    def test_a_session_may_not_name_a_model_for_its_executor(self):
        f = Fold()
        _, why = self.run_task(f, "maps", model="opus")
        self.assertIn("recommend", why or "")
        _, why = self.run_task(f, "maps", effort="high")
        self.assertIn("recommend", why or "")
        _, why = self.run_task(f, "maps", economy={"model": "sonnet"})
        self.assertIn("recommend", why or "")

    def test_the_kind_of_work_is_not_a_model(self):
        f = Fold()
        _, why = self.run_task(f, "maps", work="normal")
        self.assertNotIn("recommend", why or "")


class Inherit(unittest.TestCase):
    def raise_executor(self, f, name="e1", **extra):
        sender = extra.pop("sender", "maps")
        _, why = f.ev("task.run_requested", name, task="do it", **(by(sender) if sender else OWNER), **extra)
        self.assertIsNone(why)
        for etype, entity, data in executors.events_for(f.st, name, f.st["runs"][name], cwd="/m/x", worktree=None):
            _, why = f.ev(etype, entity, **data)
            self.assertIsNone(why, (etype, data))
        return f.st["sessions"][name]

    def test_an_executor_inherits_the_choice_of_whoever_raised_it(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="agy/gemini-4-neon", effort="high", **OWNER)
        e = self.raise_executor(f)
        self.assertEqual((e["model"], e["effort"]), ("agy/gemini-4-neon", "high"))
        self.assertNotIn("model_pin", e)   # an inherited choice is not a pin

    def test_a_raiser_with_no_choice_leaves_the_executor_to_the_hub_default(self):
        f = Fold()
        e = self.raise_executor(f)
        self.assertNotIn("model", e)

    def test_the_owner_naming_a_model_for_an_executor_pins_it(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="agy/gemini-4-neon", **OWNER)
        e = self.raise_executor(f, sender=None, model="opus")
        self.assertEqual(e["model"], "opus")
        self.assertTrue(e["model_pin"])

    def test_the_owner_choosing_a_session_pins_it_and_default_unpins(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        self.assertTrue(f.sess()["model_pin"])
        f.ev("session.model_set", "maps", model="default", **OWNER)
        self.assertNotIn("model_pin", f.sess())


if __name__ == "__main__":
    unittest.main()
