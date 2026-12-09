"""The model of a project: its default for directions with no model of their own, and a cascade down the project's directions and the
executors below them (core/switch.plan_project; design §8.4, §8.6, criterion 9)."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import executors, projects, reducer

OWNER = {"channel": "cli", "owner": True}
NEW = "agy/gemini-4-neon"


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Fold:
    """hub; project paper: dir-a (an executor ex-a1 under it, one more ex-a2 chosen by the owner, a finished ex-a3); dir-p (pinned by
    the owner); outside: dir-out; second project other: dir-o."""

    def __init__(self):
        self.st, self.seq, self.events = reducer.empty(), 0, []
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ev("session.started", "hub")
        for name in ("dir-a", "dir-p", "dir-out", "dir-o"):
            self.ev("session.requested", name, cwd=f"/w/{name}", session_id=f"s-{name}", **OWNER)
            self.ev("session.started", name)
            self.ev("task.backlog", name, slug=name, **OWNER)
        self.ev("session.model_set", "dir-p", model="sonnet", **OWNER)   # the owner chose this one himself: a pin
        self.ev("project.created", None, slug="paper", name="Paper", **OWNER)
        self.ev("project.created", None, slug="other", name="Other", **OWNER)
        for d, p in (("dir-a", "paper"), ("dir-p", "paper"), ("dir-o", "other")):
            self.ev("direction.moved", None, direction=d, project=p, **OWNER)
        for n in ("ex-a1", "ex-a2", "ex-a3"):
            self.executor(n, "dir-a")
        self.ev("session.model_set", "ex-a2", model="haiku", **OWNER)
        self.ev("session.stop_requested", "ex-a3", **OWNER)

    def executor(self, name, up):
        self.ev("task.run_requested", name, task="work", **by(up))
        for etype, entity, data in executors.events_for(self.st, name, self.st["runs"][name], cwd=f"/w/{name}", worktree=None):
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
    def test_active_directions_and_their_executors_follow_and_nobody_else(self):
        f = Fold()
        _, why = f.ev("project.switch_requested", None, slug="paper", model=NEW, effort="low", **OWNER)
        self.assertIsNone(why)
        self.assertEqual((f.model("dir-a"), f.model("ex-a1")), (NEW, NEW))
        self.assertEqual(f.st["sessions"]["dir-a"]["effort"], "low")
        for n in ("dir-out", "dir-o", "hub"):                                 # not in the project
            self.assertNotEqual(f.model(n), NEW, n)
        self.assertNotEqual(f.model("ex-a3"), NEW)                             # finished: keeps its model
        self.assertEqual(f.st["projects"]["paper"]["model"], NEW)
        self.assertNotIn("model_pin", f.st["sessions"]["dir-a"])               # followers, not pins

    def test_what_the_owner_chose_himself_is_asked_not_moved(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        self.assertEqual((f.model("dir-p"), f.model("ex-a2")), ("sonnet", "haiku"))
        self.assertEqual(sorted(f.st["switch_pending"]), ["dir-p", "ex-a2"])
        self.assertEqual(f.st["switch_pending"]["dir-p"]["root"], "paper")

    def test_the_answers_in_the_same_choice(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, decisions={"dir-p": "move", "ex-a2": "keep"}, **OWNER)
        self.assertEqual((f.model("dir-p"), f.model("ex-a2")), (NEW, "haiku"))
        self.assertNotIn("switch_pending", f.st)
        f2 = Fold()
        f2.ev("project.switch_requested", None, slug="paper", model=NEW, decisions={"*": "move"}, **OWNER)
        self.assertEqual((f2.model("dir-p"), f2.model("ex-a2")), (NEW, NEW))

    def test_the_answer_comes_later_by_the_same_command_as_for_a_session(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        _, why = f.ev("session.pin_answered", "dir-p", answer="move", **OWNER)
        self.assertIsNone(why)
        self.assertEqual(f.model("dir-p"), NEW)

    def test_a_running_turn_is_not_interrupted(self):
        f = Fold()
        f.ev("turn.started", "dir-a", marker=None)
        acts, why = f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        self.assertIsNone(why)
        self.assertEqual(f.st["sessions"]["dir-a"]["state"], "busy")
        self.assertTrue(f.st["sessions"]["dir-a"]["dirty"])
        self.assertEqual([a["do"] for a in acts if a.get("session") == "dir-a"], [])

    def test_only_the_owners_word(self):
        f = Fold()
        _, why = f.ev("project.switch_requested", None, slug="paper", model=NEW, **by("hub"))
        self.assertIn("recommend", why or "")
        _, why = f.ev("project.switch_requested", None, slug="ghost", model=NEW, **OWNER)
        self.assertIn("no project", why or "")
        _, why = f.ev("project.switch_requested", None, slug="paper", model="gpt-9", **OWNER)
        self.assertIsNotNone(why)
        self.assertIsNone(f.st["projects"]["paper"]["model"])

    def test_a_project_without_directions_keeps_its_choice_for_later(self):
        f = Fold()
        f.ev("project.created", None, slug="empty", **OWNER)
        _, why = f.ev("project.switch_requested", None, slug="empty", model=NEW, **OWNER)
        self.assertIsNone(why)
        self.assertEqual(f.st["projects"]["empty"]["model"], NEW)

    def test_default_clears_the_project_choice_and_moves_the_followers_back(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        f.ev("project.switch_requested", None, slug="paper", model="default", decisions={"*": "keep"}, **OWNER)
        self.assertIsNone(f.st["projects"]["paper"]["model"])
        self.assertIsNone(f.model("dir-a"))


class Inherit(unittest.TestCase):
    def test_a_direction_moved_into_a_project_with_a_model_and_none_of_its_own_takes_it(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        f.ev("direction.moved", None, direction="dir-out", project="paper", **OWNER)
        self.assertEqual(f.model("dir-out"), NEW)
        self.assertNotIn("model_pin", f.st["sessions"]["dir-out"])

    def test_one_with_a_model_of_its_own_keeps_it(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        f.ev("session.model_set", "dir-out", model="opus", **OWNER)
        f.ev("direction.moved", None, direction="dir-out", project="paper", **OWNER)
        self.assertEqual(f.model("dir-out"), "opus")

    def test_a_new_executor_takes_the_choice_of_its_direction(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, **OWNER)
        f.executor("ex-new", "dir-a")
        self.assertEqual(f.model("ex-new"), NEW)

    def test_the_journal_replays(self):
        f = Fold()
        f.ev("project.switch_requested", None, slug="paper", model=NEW, decisions={"dir-p": "move"}, **OWNER)
        again = reducer.replay(f.events)
        self.assertEqual((again["sessions"]["dir-p"]["model"], again["projects"]["paper"]["model"]), (NEW, NEW))


if __name__ == "__main__":
    unittest.main()
