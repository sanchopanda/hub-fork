"""The list of session rows the loops of every event and tick go over (core/sessionrows.py): it holds every session a
whole pass would act on, whatever an event does to the records — a removed one that comes back included."""
import tests  # noqa: F401 — hide the machine's settings
import json
import unittest
from unittest import mock

from core import machines, mcpwatch, reducer, sessionrows


def state(**sessions):
    st = reducer.empty()
    st["sessions"] = {n: {"name": n, "state": s, "tools": [], "requests": [], "pending": []} for n, s in sessions.items()}
    return st


def names(st):
    return [n for n, _ in sessionrows.listed(st)]


class Listed(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(sessionrows, "SMALL", 0), mock.patch.object(sessionrows, "_kept", ())):
            p.start()
            self.addCleanup(p.stop)

    def follow(self, st, name="maps", type="turn.tool"):
        sessionrows.follow(st, {"seq": 1, "ts": 1, "type": type, "entity": name, "data": {}})

    def test_removed_sessions_are_left_out_and_the_order_stays(self):
        st = state(old="removed", maps="idle", gone="removed", site="asleep")
        self.follow(st)
        self.assertEqual(names(st), ["maps", "site"])

    def test_before_an_event_and_on_a_small_hub_it_is_the_whole(self):
        st = state(old="removed", maps="idle")
        self.assertEqual(names(st), ["old", "maps"])
        with mock.patch.object(sessionrows, "SMALL", 3):
            self.follow(st)
            self.assertEqual(names(st), ["old", "maps"])

    def test_a_removed_session_that_comes_back_is_seen_in_the_same_event_and_after(self):
        st = state(old="removed", maps="idle")
        self.follow(st)
        self.follow(st, "old", "session.requested")
        st["sessions"]["old"]["state"] = "busy"
        self.assertEqual(names(st), ["old", "maps"])
        self.follow(st)
        self.assertEqual(names(st), ["old", "maps"])

    def test_one_brought_back_by_an_event_about_another_is_seen(self):
        # the session machine reads the state of whoever it moves (reducer._session_event): that read drops the list
        st = state(old="removed", maps="idle")
        self.follow(st)
        self.assertEqual(sessionrows.state_of(st, "old", "absent"), "removed")
        st["sessions"]["old"]["state"] = "idle"
        self.assertEqual(names(st), ["old", "maps"])
        self.assertEqual(sessionrows.state_of(st, "nobody", "absent"), "absent")

    def test_an_added_and_a_renamed_session_are_seen(self):
        st = state(old="removed", maps="idle")
        self.follow(st)
        st["sessions"]["site"] = {"name": "site", "state": "idle"}
        self.assertIn("site", names(st))
        self.follow(st)
        st["sessions"]["atlas"] = st["sessions"].pop("maps")   # the number of the records is the same
        self.assertIn("atlas", names(st))
        self.assertNotIn("maps", names(st))
        self.follow(st, "atlas")
        self.assertEqual(names(st), ["site", "atlas"])

    def test_a_failed_session_opened_again_gets_its_message(self):
        # code review 12-23: session.requested puts a new record under the name; a list of the records kept the old one,
        # and the session's messages stayed queued for good
        owner = {"channel": "web", "owner": True}
        st, seq = state(old="removed"), 0

        def ev(type, entity=None, **data):
            nonlocal st, seq
            seq += 1
            st, _, why = reducer.reduce(st, {"seq": seq, "ts": 1000.0 + seq, "src": "t", "type": type, "entity": entity,
                                             "data": data}, "accepted")
            self.assertIsNone(why)
        ev("session.requested", "maps", cwd="/w", session_id="s-1", **owner)
        st["sessions"]["maps"]["state"] = "failed"
        self.follow(st)
        self.assertEqual(names(st), ["maps"])
        ev("session.requested", "maps", cwd="/w", session_id="s-1", **owner)
        ev("session.started", "maps", session_id="s-1")
        self.assertIs(dict(sessionrows.listed(st))["maps"], st["sessions"]["maps"])
        ev("message.received", None, to="maps", text="hello", **owner)
        self.assertEqual([m["state"] for m in st["messages"].values()], ["typing"])

    def test_the_messages_still_on_their_way(self):
        ends = machines.MESSAGE["transitions"].values()
        every = {s for t in ends for s in (*t, *(to for to, _ in t.values()))} - {"absent"}
        self.assertEqual(every - set(sessionrows.UNSETTLED), {"delivered", "failed"})   # a new state: decide it there
        st = state(maps="idle")
        st["messages"] = {f"m{i}": {"id": f"m{i}", "state": s} for i, s in
                          enumerate(["delivered", "typing", "failed", "queued", ["odd"], "aside", "delivered"])}
        self.assertEqual([m["id"] for m in sessionrows.pending(st)], ["m1", "m3", "m5"])

    def test_an_odd_record_refuses_no_event(self):
        # code review 12-23: a module's edit may leave any shape there; the list is made for every event
        st = state(old="removed", maps="idle")
        st["sessions"]["old"]["mcp_watch"] = {"fix": {"docs": None}}
        _, _, why = reducer.reduce(st, {"seq": 5, "ts": 5.0, "src": "t", "type": "session.interrupt_requested",
                                        "entity": "maps", "data": {"channel": "web", "owner": True}}, "accepted")
        self.assertNotIn("TypeError", str(why))
        self.assertEqual(names(st), ["old", "maps"])

    def test_a_module_s_edit_of_any_record_drops_the_list(self):
        st = state(old="removed", maps="idle")
        self.follow(st)
        st["sessions"]["old"]["state"] = "idle"
        sessionrows.forget(st)
        self.assertEqual(names(st), ["old", "maps"])

    def test_a_removed_session_with_a_mark_the_loops_read_stays(self):
        st = state(granted="removed", refused="removed", old="removed", maps="idle")
        st["sessions"]["granted"]["mcp_live"] = True
        st["sessions"]["refused"]["mcp_watch"] = {"fix": {"docs": {"final": 5, "tried": 5}}}
        self.follow(st)
        self.assertEqual(names(st), ["granted", "refused", "maps"])
        mcpwatch.signed_in(st, "docs")   # as before: the sign-in lifts the refusal from a removed session too
        self.assertFalse(mcpwatch.refused(st["sessions"]["refused"], "docs"))

    def test_the_states_do_not_take_each_other_s_list(self):
        a, b = state(old="removed", maps="idle"), state(old="removed", maps="idle", site="idle")
        for st in (a, b, a):
            self.follow(st)
        self.assertEqual((names(a), names(b)), (["maps"], ["maps", "site"]))
        self.assertIs(sessionrows.listed(a)[0][1], a["sessions"]["maps"])
        for n in range(sessionrows.KEEP + 2):   # and no more than KEEP of them are held
            self.follow(state(maps="idle"))
        self.assertLessEqual(len(sessionrows._kept), sessionrows.KEEP)


class PerEvent(unittest.TestCase):
    def test_built_once_per_event_and_again_after_a_failure_or_another_state(self):
        class Box:
            state = {"seq": 1}
        box, built = Box(), []
        for _ in range(3):
            sessionrows.per_event(box, "at", built.append)
        self.assertEqual(len(built), 1)
        box.state["seq"] = 2

        def fails(_):
            raise OSError("disk full")
        with self.assertRaises(OSError):
            sessionrows.per_event(box, "at", fails)
        sessionrows.per_event(box, "at", built.append)   # the failed one is tried again with no new event
        self.assertEqual(len(built), 2)
        box.state = {"seq": 2}   # the same number in another state: a rolled back fold
        sessionrows.per_event(box, "at", built.append)
        sessionrows.per_event(box, "at", built.append, again=True)
        self.assertEqual(len(built), 4)


class ReopenedOnEveryEngine(unittest.TestCase):
    """A session removed and opened again (hub session revive) stays in the walk on each of the four engines: its queued
    message is typed, and the state and the actions are those of a whole walk, event by event."""
    MODELS = ("opus", "codex/gpt-6.2-sol", "agy/gemini-4-hydrogen", "opencode/deepseek/deepseek-flash")

    def play(self, model, small):
        """(state, actions, rejections) after each event, the lists kept from `small` records on; the last two checks."""
        owner = {"channel": "web", "owner": True}
        with mock.patch.object(sessionrows, "SMALL", small), mock.patch.object(sessionrows, "_kept", ()):
            st = reducer.empty()
            st["codex"] = {"host": True}
            seq, trace = 0, []

            def ev(type, entity=None, **data):
                nonlocal st, seq
                seq += 1
                st, acts, why = reducer.reduce(st, {"seq": seq, "ts": 1000.0 + seq, "src": "t", "type": type,
                                                    "entity": entity, "data": data}, "accepted")
                trace.append((type, entity, why, json.dumps(acts, sort_keys=True, default=str),
                              json.dumps(st, sort_keys=True, default=str)))
                return why
            for name in ("hub", "w", "other"):
                ev("session.requested", name, cwd="/" + name, session_id="s-" + name,
                   **({"kind": "hub"} if name == "hub" else {}), **owner)
                ev("session.started", name, session_id="s-" + name)
            ev("session.model_set", "w", model=model, **owner)
            ev("session.exited", "w")   # the restart the new model asks for
            ev("session.started", "w", session_id="s-w")
            self.assertEqual(st["sessions"]["w"]["state"], "idle")
            ev("session.parked", "w", channel="core", why="idle")
            ev("session.exited", "w")
            ev("session.remove_requested", "w", **owner)
            self.assertEqual(st["sessions"]["w"]["state"], "removed")
            ev("session.requested", "later", cwd="/later", session_id="s-later", **owner)
            ev("turn.tool", "other")   # one session more: the list is made anew, without the removed one
            if small == 1:
                self.assertNotIn("w", names(st))
            self.assertIsNone(ev("session.requested", "w", cwd="/w", session_id="s-w", revive=True, **owner))
            ev("session.model_set", "w", model=model, **owner)
            ev("session.started", "w", session_id="s-w")
            if st["sessions"]["w"]["state"] != "idle":   # the restart the model asks for
                ev("session.exited", "w")
                ev("session.started", "w", session_id="s-w")
            self.assertIn("w", names(st))
            ev("message.received", None, to="w", text="hello", **owner)
            typed = [m["state"] for m in st["messages"].values() if m["session"] == "w"]
            ev("turn.tool", "other")
            self.assertIn("w", names(st))
            return trace, typed, st["sessions"]["w"]

    def test_a_reopened_session_is_walked_and_gets_its_message(self):
        for model in self.MODELS:
            with self.subTest(model=model):
                trace, typed, sess = self.play(model, 1)
                self.assertEqual((sess["model"], typed), (model, ["typing"]))
                self.assertEqual(trace, self.play(model, 10 ** 9)[0])


if __name__ == "__main__":
    unittest.main()
