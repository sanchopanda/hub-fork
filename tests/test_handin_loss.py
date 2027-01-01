"""An executor's last result must reach whoever set the task (journal 30.12-31.12).

Six hand-ins were lost in one day, the executor asleep and the raiser never told:
- the turn started by the end of the executor's own `hub run` was in no task, so its result was nobody's answer; while the
  run went, the line "waiting for the run" had already left as the reply;
- a restart of the hub cut a background wait, the continuation was in no task;
- a letter started a turn, a background started there ended later: the final turn was in no task;
- the reply had left (BG_HOLD), a long run ended after it and the real result went as a quiet follow-up;
- the raiser closed the task, then wrote again: the answer to that was in no task.

Now: a `hub run` keeps its task the way the session's background does, and before an executor sleeps the core checks that
the raiser has its last substantive result, and hands it over if not."""
import tests  # noqa: F401 — do not see the machine's settings
import unittest

from core import delegations, restart
from tests.test_minihub import Delegating, by

WAIT = {"id": "bw1", "kind": "bash", "title": "wait for the full suite"}
FINAL = "done: branch task/x, 1200 tests green"


class Handed(Delegating):
    def setUp(self):
        super().setUp()
        self.minihub()
        # as on a hub by default: a plain letter wakes nobody, so a handed-over result must be louder than one
        self.assertIsNone(self.ev("owner.settings", timezone="UTC", letters={"wake": "asked", "pair_limit": 4}))
        self.did, mid = self.task()                       # docs set notes a task
        self.turn("notes", mid, "handed it to notes-ci", runs=["notes-ci"])
        self.start("notes-ci")
        (self.sub,) = [d for d in self.st["delegations"].values() if d["session"] == "notes-ci"]

    # --- the executor's steps ----------------------------------------------------------------------------------------

    def begin(self, marker=None, notice=None):
        self.assertIsNone(self.ev("turn.started", "notes-ci", marker=marker, **({"notice": notice} if notice else {})))

    def result(self, text):
        self.ev("turn.result", "notes-ci", text=text)
        res = self.seq
        self.ev("turn.stopped", "notes-ci")
        return res

    def start_run(self, command="tools/test.py"):
        """Inside a turn: `hub run`, and the daemon starts it."""
        self.assertIsNone(self.ev("run.requested", "notes-ci", command=command, cwd="/x/repo",
                                  until_at=1000 + self.seq + 20000, **by("notes-ci")))
        rid = f"run{self.seq}"
        self.ev("core.run_started", rid, how="unit", unit=f"hub-run-x-{rid}", channel="core")
        return rid

    def end_run(self, rid, ts=None):
        """The run ends; the id of the outcome message."""
        self.assertIsNone(self.ev("core.run_ended", rid, ts=ts, code=0, reason="exit", channel="core"))
        (mid,) = [m["id"] for m in self.st["messages"].values() if m.get("hub_run") == rid]
        return mid

    def letter(self, text="look at this", who="api-x", **extra):
        self.assertIsNone(self.ev("message.received", None, to="notes-ci", text=text, **by(who), **extra))
        return f"m{self.seq}"

    def retire(self):
        return self.ev("session.close_requested", "notes-ci", retire=True, channel="core")

    def task_done(self):
        """The raiser closes the task: the executor hands over its work and sleeps."""
        self.assertIsNone(self.ev("delegation.done", self.sub["id"], **by("notes")))
        (ask,) = [m for m in self.st["messages"].values() if m["session"] == "notes-ci" and m["state"] != "delivered"
                  and str(m["text"]).startswith("HANDOFF-REQUEST")]
        self.begin(ask["id"])
        self.result("HANDOFF-DONE\nDone: everything")
        self.assertEqual(self.st["sessions"]["notes-ci"]["state"], "asleep")

    def wake(self, text):
        """The raiser writes to the sleeping executor; the id of the message, its turn may start."""
        mid = self.letter(text, who="notes", wake=True, about=self.sub["id"])
        self.assertIsNone(self.ev("session.started", "notes-ci"))
        return mid

    # --- what the raiser got -----------------------------------------------------------------------------------------

    def got(self, text=None):
        """The messages to the raiser that carry a result of the executor's task."""
        return [m for m in self.st["messages"].values() if m["session"] == "notes" and m.get("task") == self.sub["id"]
                and (text is None or m["text"] == text)]

    def loud(self, msg):
        return not msg.get("quiet") and msg["state"] != "aside"


class RunHoldsTheTask(Handed):
    def test_the_line_before_a_run_is_interim(self):
        """up121-small: "waiting for the run" left as the reply; the run had failed in a second."""
        self.begin(self.sub["message"])
        rid = self.start_run()
        self.result("waiting for the run")
        self.assertEqual(self.st["delegations"][self.sub["id"]]["state"], "working")
        self.assertEqual(self.got(), [])
        mid = self.end_run(rid)
        self.assertEqual(self.st["messages"][mid].get("for_delegation"), self.sub["id"])

    def test_a_run_started_again_from_the_runs_own_turn_hands_in(self):
        """up121-small: run -> ends -> run again from that turn -> ends -> the real result."""
        self.begin(self.sub["message"])
        rid = self.start_run()
        self.result("waiting for the run")
        mid = self.end_run(rid)
        self.begin(mid)
        rid = self.start_run()
        self.result("it failed at once, started again")
        mid = self.end_run(rid)
        self.begin(mid)
        res = self.result(FINAL)
        sub = self.st["delegations"][self.sub["id"]]
        self.assertEqual((sub["state"], sub["replied_seq"], sub["reply"]), ("replied", res, FINAL))
        self.assertEqual([m["text"] for m in self.got()], [FINAL])      # once, and nothing interim
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 1)                            # the sleep adds nothing

    def test_the_result_of_the_turn_the_run_ended_during(self):
        """The run ends while the turn still goes: its outcome waits in the queue, the line of this turn is interim."""
        self.begin(self.sub["message"])
        rid = self.start_run()
        mid = self.end_run(rid)
        self.result("started the run")
        self.assertEqual(self.got(), [])
        self.begin(mid)
        self.result(FINAL)
        self.assertEqual([m["text"] for m in self.got()], [FINAL])

    def test_a_service_run_does_not_hold_for_good(self):
        self.begin(self.sub["message"])
        rid = self.start_run("python3 -m http.server 3000")
        self.st["hub_runs"][rid]["ts"] -= restart.SERVICE_AFTER + 60
        self.result("the stand is up: http://127.0.0.1:3000")
        self.assertEqual(len(self.got()), 1)

    def test_a_run_longer_than_the_hold_releases_and_its_result_wakes(self):
        """release-3101: the line before a 47-minute run left after BG_HOLD; the real result must not be a quiet one."""
        self.begin(self.sub["message"])
        rid = self.start_run()
        self.result("waiting for the full suite")
        held = self.st["delegations"][self.sub["id"]]["bg_held"]
        self.ev("timer.fired", self.sub["id"], ts=held["ts"] + delegations.BG_HOLD, src="core", channel="core")
        self.assertEqual([m["text"] for m in self.got()], ["waiting for the full suite"])
        mid = self.end_run(rid, ts=held["ts"] + delegations.BG_HOLD + 1000)
        self.begin(mid)
        self.result(FINAL)
        (late,) = self.got(FINAL)
        self.assertTrue(self.loud(late), late)
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 2)

    # --- a bare dash while the run goes (release-11420, 01.01): the raiser was woken by "—", the result was lost -------

    def hold_ran_out(self):
        held = self.st["delegations"][self.sub["id"]]["bg_held"]
        at = held["ts"] + delegations.BG_HOLD
        self.ev("timer.fired", self.sub["id"], ts=at, src="core", channel="core")
        return at

    def sent_to_the_raiser(self):
        """Every message the core put to the raiser: any of them may wake it."""
        return sorted(m["id"] for m in self.st["messages"].values() if m["session"] == "notes")

    def test_a_dash_does_not_replace_the_held_result(self):
        self.begin(self.sub["message"])
        rid = self.start_run()
        interim = self.result("5 failures found and fixed, the full run is going")
        self.begin()
        self.result("—")
        self.assertEqual(self.got(), [])
        at = self.hold_ran_out()
        self.assertEqual([m["text"] for m in self.got()], ["5 failures found and fixed, the full run is going"])
        self.assertEqual(self.st["delegations"][self.sub["id"]]["replied_seq"], interim)
        self.begin(self.end_run(rid, ts=at + 100))
        self.result(FINAL)
        (late,) = self.got(FINAL)
        self.assertTrue(self.loud(late), late)
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 2, self.got())                   # the held one and the final, once each

    def test_a_dash_alone_is_not_handed_over_when_the_hold_runs_out(self):
        self.begin(self.sub["message"])
        rid = self.start_run()
        self.result("—")
        before = self.sent_to_the_raiser()
        at = self.hold_ran_out()
        self.assertEqual(self.sent_to_the_raiser(), before)
        sub = self.st["delegations"][self.sub["id"]]
        self.assertEqual((sub["state"], sub.get("bg_held")), ("replied", None))
        self.assertEqual([p for p in delegations.pending(self.st, now=at) if p[1] == sub["id"] and p[0] <= at], [])
        self.begin(self.end_run(rid, ts=at + 100))
        res = self.result(FINAL)
        (late,) = self.got()
        self.assertEqual((late["text"], self.st["delegations"][self.sub["id"]]["replied_seq"]), (FINAL, res))
        self.assertTrue(self.loud(late), late)
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 1)

    def test_the_raisers_word_after_a_silent_hold_continues_the_task(self):
        """v2-both-sides, 01.01: only a dash was held; the raiser wrote later and the long answer reached nobody."""
        self.begin(self.sub["message"])
        rid = self.start_run()
        self.result("—")
        at = self.hold_ran_out()
        self.begin(self.letter("where are you?", who="notes"))
        res = self.result(FINAL)
        (late,) = self.got()
        self.assertEqual((late["text"], self.st["delegations"][self.sub["id"]]["replied_seq"]), (FINAL, res))
        self.assertTrue(self.loud(late), late)
        self.begin(self.end_run(rid, ts=at + 100))
        self.result("—")
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 1, self.got())

    def test_a_dash_at_the_end_of_the_run_hands_in_the_held_result(self):
        self.begin(self.sub["message"])
        rid = self.start_run()
        interim = self.result("branch task/x is pushed, the full run only confirms it")
        self.begin(self.end_run(rid))
        self.result("—")
        self.assertEqual([m["text"] for m in self.got()], ["branch task/x is pushed, the full run only confirms it"])
        sub = self.st["delegations"][self.sub["id"]]
        self.assertEqual((sub["state"], sub["replied_seq"]), ("replied", interim))
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 1, self.got())

    def test_a_run_of_a_turn_outside_the_task_holds_nothing(self):
        self.begin(self.sub["message"])
        self.result(FINAL)
        since = len(self.got())
        self.begin(self.letter())
        rid = self.start_run()
        self.result("—")
        self.end_run(rid)
        self.assertEqual(len(self.got()), since)


    def test_an_empty_line_after_the_reply_is_not_sent(self):
        """A day of a journal: turns on a run's end now belong to the task, their "—" must not reach the raiser."""
        self.begin(self.sub["message"])
        self.result(FINAL)
        self.begin(self.letter("run it once more", who="notes", about=self.sub["id"]))
        rid = self.start_run()
        self.result("started it again")
        since = len(self.got())
        self.begin(self.end_run(rid))
        self.result("—")
        self.assertEqual(len(self.got()), since, self.got())


class RestartCutsTheWait(Handed):
    def test_an_empty_continuation_after_the_reply_is_not_sent(self):
        self.begin(self.sub["message"])
        self.result(FINAL)
        self.begin(self.letter("watch the stand", who="notes", about=self.sub["id"]))
        self.ev("session.background", "notes-ci", **WAIT)
        self.result("watching")
        since, seq = len(self.got()), self.seq
        self.ev("session.exited", "notes-ci", why="reconcile")
        self.assertIsNone(self.ev("session.started", "notes-ci"))
        (cut,) = [m for m in self.to("notes-ci", seq)]
        self.begin(cut["id"])
        self.result("—")
        self.assertEqual(len(self.got()), since, self.got())

    def test_the_continuation_of_a_cut_background_is_of_its_task(self):
        """integrate-1231: the hub restarted under a background wait; the continuation was in no task."""
        self.begin(self.sub["message"])
        self.ev("session.background", "notes-ci", **WAIT)
        self.result("—")
        self.ev("session.exited", "notes-ci", why="reconcile")
        since = self.seq
        self.assertIsNone(self.ev("session.started", "notes-ci"))
        (cut,) = [m for m in self.to("notes-ci", since)]
        self.assertEqual(cut.get("for_delegation"), self.sub["id"])
        self.begin(cut["id"])
        self.result(FINAL)
        self.assertEqual([m["text"] for m in self.got()], [FINAL])


class BeforeSleep(Handed):
    def test_a_result_after_a_letters_background_is_handed_over(self):
        """v3-sections: replied, a letter's turn started a background wait, the final turn after it was nobody's."""
        self.begin(self.sub["message"])
        self.result("first part is in")
        self.begin(self.letter("one more thing"))
        self.ev("session.background", "notes-ci", **WAIT)
        self.result("—")
        self.ev("session.background", "notes-ci", tasks=[])
        self.begin(notice={"ended": ["bw1"]})
        self.result(FINAL)
        self.assertEqual(self.got(FINAL), [])                   # the turn is in no task
        self.assertIsNone(self.retire())
        (late,) = self.got(FINAL)
        self.assertTrue(self.loud(late), late)

    def test_an_answer_after_the_task_was_closed_is_handed_over(self):
        """release-0101: replied, closed, then the raiser wrote again and the answer stayed with the executor."""
        self.begin(self.sub["message"])
        self.result("released")
        self.task_done()
        self.begin(self.wake("is the tag right?"))
        self.result("no: moved it, now it is right")
        self.assertEqual(self.got("no: moved it, now it is right"), [])
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got("no: moved it, now it is right")), 1)

    def test_the_last_substantive_result_is_handed_over_once(self):
        self.begin(self.sub["message"])
        self.result("first part is in")
        self.begin(self.letter())
        self.result(FINAL)
        self.begin(self.letter())
        self.result("—")                                        # not a result: the one before it is
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got(FINAL)), 1)
        self.ev("session.close_requested", "notes-ci", retire=True, channel="core")
        self.assertEqual(len(self.got(FINAL)), 1)

    def test_nothing_after_a_delivered_result(self):
        self.begin(self.sub["message"])
        self.result(FINAL)
        self.begin(self.letter())
        self.result("—")
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 1)

    def test_nothing_after_the_raiser_closed_the_task_with_that_result_pending(self):
        """tests-1023: the raiser closed the task after the result it had not been given: it knows."""
        self.begin(self.sub["message"])
        self.result("first part is in")
        self.begin(self.letter())
        self.result(FINAL)
        self.task_done()
        self.begin(self.wake("thanks"))
        self.result("—")
        self.assertIsNone(self.retire())
        self.assertEqual(self.got(FINAL), [])

    def test_nothing_the_executor_sent_itself(self):
        self.begin(self.sub["message"])
        self.result("first part is in")
        self.begin(self.letter())
        self.assertIsNone(self.ev("message.received", None, to="notes", text=FINAL, ask=True, **by("notes-ci")))
        self.result(FINAL)
        self.assertIsNone(self.retire())
        sent = [m for m in self.st["messages"].values() if m["session"] == "notes" and FINAL in str(m["text"])]
        self.assertEqual(len(sent), 1)

    def test_a_result_held_under_a_background_is_not_sent_twice(self):
        """The result lies held (a background wait) at the moment the executor is put to sleep: it goes once, and
        the hold's own timer does not send it again."""
        self.begin(self.sub["message"])
        self.result("first part is in")
        self.begin(self.letter())
        self.ev("session.background", "notes-ci", **WAIT)
        self.result(FINAL)
        self.ev("session.background", "notes-ci", tasks=[])    # it ended with no turn of its own
        self.assertIsNone(self.retire())
        self.ev("core.tick", None, ts=1000 + self.seq + 4000, channel="core")
        self.assertEqual(len(self.got(FINAL)), 1)

    def test_an_answer_about_lessons_is_not_a_result(self):
        self.begin(self.sub["message"])
        self.result("first part is in")
        self.begin(self.letter())
        self.result("Lessons\n- the tag moves with the commit, check it after the push")
        self.assertIsNone(self.retire())
        self.assertEqual([m["text"] for m in self.got()], ["first part is in"])

    def test_nothing_for_the_handoff_answer(self):
        self.begin(self.sub["message"])
        self.result(FINAL)
        self.task_done()
        self.begin(self.wake("thanks"))
        self.result("—")
        self.assertIsNone(self.retire())
        self.assertEqual(len(self.got()), 1)


if __name__ == "__main__":
    unittest.main()
