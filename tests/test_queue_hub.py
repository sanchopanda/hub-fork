"""The hub gets what waited in its queue in one turn, not a turn per message (core/queuebatch.py): "session X is
asleep", two letters of sessions and "the working copy of Y is kept" took the hub four turns. What decides whose turn it
is still goes alone: the owner's words, a task, a card, a message of another chain; nothing overtakes anything in the
hub's queue."""
import tests  # noqa: F401 — keeps the machine's settings out
import unittest
from unittest import mock

from core import budget, daemon, forms, reducer, restart
from hosts import agy
from tests import test_queue_catchup as catchup

OWNER, by = catchup.OWNER, catchup.by
STARTED = daemon.Hub.started_data(mock.Mock(host=None, config={}, app_release=lambda: None))
MARK, NOTE = "hub_batch", "hub_note"   # core/queuebatch.py: what core.started says, what the core's note carries


class Stand(unittest.TestCase):
    ev, letter, typed, turn, queue, state = (catchup.Catchup.ev, catchup.Catchup.letter, catchup.Catchup.typed,
                                             catchup.Catchup.turn, catchup.Catchup.queue, catchup.Catchup.state)
    started = STARTED

    def setUp(self):
        catchup.Catchup.setUp(self)
        for n in ("zones", "bluebird"):
            self.ev("session.requested", n, cwd=f"/home/x/{n}", session_id=f"s-{n}", **OWNER)
            self.ev("session.started", n)
        self.asleep("bluebird")   # long ago: the hub has read of it
        self.turn("hub")
        self.ev("core.started", None, **self.started)

    def busy(self):
        self.ev("turn.started", "hub", marker=None, prompt_head="long work")
        self.used = len(self.acts)

    def free(self):
        self.ev("turn.result", "hub", text="long work done")
        self.ev("turn.stopped", "hub")

    def asleep(self, name):
        """The session hands over and is put to sleep: the core's HANDOFF-DONE note to the hub."""
        self.assertIsNone(self.ev("session.close_requested", name, **OWNER))
        used, self.used = self.used, 0
        self.turn(name, text="HANDOFF-DONE all is written down")
        self.used = used
        return self.last_note("HANDOFF-DONE")

    def kept(self, name):
        """The working copy of a removed session stays on the disk: the core's note to the hub."""
        self.st["sessions"][name]["worktree"] = {"path": f"/home/x/{name}", "repo": "/home/x/tiles"}
        self.assertIsNone(self.ev("session.remove_requested", name, **OWNER))
        self.assertIsNone(self.ev("session.worktree_removed", name, ok=False, why="uncommitted changes", channel="core"))
        return self.last_note("The working copy")

    def last_note(self, head):
        return [m["id"] for m in self.st["messages"].values() if m["session"] == "hub" and m["text"].startswith(head)][-1]

    def four(self):
        """The queue of the owner's screen."""
        return [self.asleep("zones"), self.letter("Done: the watch is stopped", to="hub", sender="geo"),
                self.letter("Done: nothing runs in the background", to="hub", sender="maps"), self.kept("bluebird")]

    def inputs(self):
        """Every input the hub is typed until its queue is empty, a turn on each: [[ids]]."""
        got = []
        while self.typed("hub"):
            head = self.typed("hub")[-1]["message"]
            got.append([head, *self.st["messages"][head].get("batch", ())])
            self.turn("hub", text="noted")
        return got


class HubQueue(Stand):
    def test_what_waited_comes_in_one_turn(self):
        self.busy()
        four = self.four()
        self.free()
        (typed,) = self.typed("hub")
        at = [typed["text"].index(f"[hub:{mid}") for mid in four]
        self.assertEqual(at, sorted(at))   # each with its own mark, in the queue's order
        self.assertEqual(self.inputs(), [four])
        self.assertEqual([self.state(m) for m in four], ["delivered"] * 4)

    def test_the_owners_words_among_them_go_alone_and_in_their_place(self):
        self.busy()
        a, b = self.asleep("zones"), self.letter("Done: a", to="hub", sender="geo")
        own = self.letter("what broke?", to="hub", sender="owner")
        c, d = self.letter("Done: c", to="hub", sender="geo"), self.letter("Done: d", to="hub", sender="maps")
        self.free()
        self.assertEqual(self.inputs(), [[a, b], [own], [c, d]])

    def test_a_task_among_them_goes_alone(self):
        self.busy()
        a, b = self.letter("Done: a", to="hub"), self.letter("Done: b", to="hub", sender="maps")
        self.assertIsNone(self.ev("delegation.created", None, session="hub", for_session="geo",
                                  context="put the fleet in order", **by("geo")))
        task = self.st["delegations"][f"d{self.seq}"]["message"]
        c, d = self.letter("Done: c", to="hub"), self.letter("Done: d", to="hub", sender="maps")
        self.free()
        self.assertEqual(self.inputs(), [[a, b], [task], [c, d]])

    def test_every_sender_that_waits_gets_the_answer(self):
        self.busy()
        note = self.asleep("zones")
        asked = {n: self.letter(f"may {n} restart the tile server?", to="hub", sender=n) for n in ("geo", "maps")}
        for n in asked:
            self.ev("session.waiting", n, text="the hub's answer", **by(n))
        self.free()
        self.assertEqual(self.typed("hub")[-1]["message"], note)
        self.turn("hub", text="both of you may restart the tile server, one after the other: geo goes first")
        for n, mid in asked.items():
            (relay,) = [m for m in self.st["messages"].values() if m["session"] == n and m.get("relay")]
            self.assertIn(f"turn result on your {mid}", relay["origin"])

    def test_another_chain_waits_for_its_own_turn_and_nothing_passes_it(self):
        own = self.letter("geo, look at zone 3", sender="owner", to="geo")
        self.ev("turn.started", "geo", marker=own, prompt_head="x")   # geo writes in a turn on the owner's words
        self.busy()
        a, b = self.letter("a", to="hub", sender="maps"), self.letter("b", to="hub", sender="geo")
        c, note = self.letter("c", to="hub", sender="maps"), self.asleep("zones")
        self.free()
        self.assertEqual(reducer.chain.root(self.st, b), own)
        self.assertEqual(self.inputs(), [[a], [b], [c, note]])

    def test_a_chain_from_a_schedule_firing_does_not_share_a_turn_with_the_live_one(self):
        self.busy()
        a, b = self.letter("a", to="hub"), self.letter("b", to="hub", sender="maps")
        self.st["messages"][b]["via_schedule"] = True
        self.free()
        self.assertEqual(self.inputs(), [[a], [b]])

    def test_an_addition_about_a_task_goes_alone(self):
        self.busy()
        a, b = self.letter("a", to="hub"), self.letter("about the task", to="hub", sender="maps")
        c = self.letter("c", to="hub")
        self.st["messages"][b]["about"] = "d1"   # `--about`: its own turn
        self.free()
        self.assertEqual(self.inputs(), [[a], [b], [c]])

    def test_the_economy_card_and_an_away_card_keep_their_own_turn(self):
        for extra, kw in (({}, {"alone": True}), ({"away_card": 7}, {})):
            self.busy()
            a = self.letter("a", to="hub")
            self.seq += 1
            card = reducer._notify_hub(self.st, {"seq": self.seq, "ts": 1000 + self.seq}, "a card", **extra, **kw)["id"]
            b = self.letter("b", to="hub")
            self.free()
            self.assertEqual(self.inputs(), [[a], [card], [b]])

    def test_the_economy_card_is_sent_as_one_that_goes_alone(self):
        self.busy()
        kw = {}
        ctx = {"notify": lambda ev, text, **k: kw.update(k) or {"id": "m1"}}
        with mock.patch.object(budget, "mode", return_value="economy"), \
                mock.patch.object(budget, "card", return_value="card"):
            self.st["budget"] = {"mode": "economy", "card_due": {"mode": "economy"}}
            self.st["runs"] = {"maps-1": {"state": "queued", "why": "", "why_code": forms.ECONOMY}}
            budget.queued_card(self.st, {"seq": 1, "ts": 2000}, ctx)
        self.assertEqual(kw, {"alone": True})

    def test_a_restart_in_the_middle_of_the_batch_loses_and_repeats_nothing(self):
        self.busy()
        four = self.four()
        self.free()
        (typed,) = self.typed("hub")
        self.used = len(self.acts)
        kind, data = catchup.hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": typed["text"]})
        self.ev(kind, "hub", **data)
        self.ev("session.exited", "hub")
        self.ev("core.started", None, **self.started)
        self.ev("session.started", "hub")
        (go,) = self.typed("hub")   # the word to continue alone: the conversation has all four
        self.assertNotIn(go["message"], four)
        self.assertEqual([self.state(m) for m in four], ["delivered"] * 4)
        self.assertEqual(len(self.inputs()), 1)

    def test_a_restart_before_the_batch_was_read_gives_it_again_whole(self):
        self.busy()
        four = self.four()
        self.free()
        self.ev("session.exited", "hub")
        self.assertEqual([self.state(m) for m in four], ["queued"] * 4)
        self.used = len(self.acts)
        self.ev("core.started", None, **self.started)
        self.ev("session.started", "hub")
        self.assertEqual(self.inputs(), [four])

    def test_a_batch_a_cut_codex_turn_did_not_read_is_typed_again_whole(self):
        # Codex drops an insertion of a turn that is interrupted before it reads it: the result names its carrier
        # ("unread", hosts/codex.py), and the carrier is typed again with everything that rode in it
        self.busy()
        four = self.four()
        self.free()
        self.assertEqual([self.state(m) for m in four], ["typing"] * 4)
        self.ev("turn.result", "hub", text="cut", subtype="error_interrupted", is_error=True, unread=[four[0]])
        self.assertEqual([self.state(m) for m in four], ["typing"] * 4)   # none counts as read
        self.used = len(self.acts)
        self.ev("timer.fired", four[0], attempt=self.st["messages"][four[0]]["attempt"], channel="core")
        (again,) = self.typed("hub")
        self.assertEqual([again["message"], *self.st["messages"][again["message"]]["batch"]], four)
        for mid in four:
            self.assertIn(f"[hub:{mid}", again["text"])
        self.assertEqual(self.inputs(), [four])
        self.assertEqual([self.state(m) for m in four], ["delivered"] * 4)

    def test_every_session_of_the_batch_may_have_asked_for_the_restart(self):
        self.busy()
        self.letter("a", to="hub", sender="geo")
        self.letter("restart the hub, please", to="hub", sender="maps")
        self.letter("Done: nothing runs here", to="hub", sender="tiles")   # asked for nothing: not told to continue
        self.ev("session.waiting", "maps", text="the restart", **by("maps"))
        self.free()
        head = self.typed("hub")[-1]
        kind, data = catchup.hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": head["text"]})
        self.ev(kind, "hub", **data)
        asked = restart.asker(self.st, by("hub"), 1000 + self.seq)
        self.assertEqual([(a["session"], bool(a.get("waits"))) for a in asked], [("geo", False), ("maps", True)])

    def test_a_session_behind_a_note_whose_task_is_open_is_told_to_continue_after_the_restart(self):
        # no `hub waiting` mark: its open task tells that it waits (restart.wake), as when its letter had a turn of its own
        self.assertIsNone(self.ev("delegation.created", None, session="maps", context="redraw", **OWNER))
        did = f"d{self.seq}"
        self.ev("turn.started", "maps", marker=self.st["delegations"][did]["message"], prompt_head="x")
        self.busy()
        self.asleep("zones")
        self.letter("restart the hub, please", to="hub", sender="maps")
        self.letter("Done: nothing runs here", to="hub", sender="geo")   # no task, no mark: not told to continue
        self.free()
        head = self.typed("hub")[-1]
        kind, data = catchup.hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": head["text"]})
        self.ev(kind, "hub", **data)
        self.assertEqual([a["session"] for a in restart.asker(self.st, by("hub"), 1000 + self.seq)], ["maps"])
        self.st["delegations"][did]["state"] = "waiting-owner"   # his answer wakes it, not the restart
        self.assertEqual(restart.asker(self.st, by("hub"), 1000 + self.seq), [])

    def test_letters_behind_a_note_are_another_matter_than_the_hubs_last_task(self):
        for letters in (False, True):
            self.st["sessions"]["hub"]["last_task"] = "d1"
            self.busy()
            self.asleep("zones") if not letters else self.kept("bluebird")
            if letters:
                self.letter("a", to="hub", sender="geo")
            self.free()
            self.st["sessions"]["hub"]["last_task"] = "d1"
            self.turn("hub", text="noted")
            self.assertEqual(self.st["sessions"]["hub"].get("last_task"), None if letters else "d1")

    def test_the_watchdog_checks_a_promise_of_a_turn_with_letters_behind_a_note(self):
        from modules.watch import watch
        self.busy()
        note = self.asleep("zones")
        look = mock.Mock(state=self.st)
        self.free()
        self.assertFalse(watch.Watcher.own_turn(look, {"data": {"marker": note}}))
        self.turn("hub")
        self.busy()
        note, _ = self.kept("bluebird"), self.letter("a", to="hub", sender="geo")
        self.free()
        look.state = self.st
        self.assertTrue(watch.Watcher.own_turn(look, {"data": {"marker": note}}))

    def test_two_answers_the_owner_has_are_retold_to_nobody(self):
        tasks = []
        for n in ("maps", "geo"):   # from his terminal: no chain
            self.assertIsNone(self.ev("delegation.created", None, session=n, context="redraw", **OWNER))
            tasks.append(self.st["delegations"][f"d{self.seq}"])
        self.busy()
        for d in tasks:
            self.ev("turn.started", d["session"], marker=d["message"], prompt_head="x")
            self.ev("turn.result", d["session"], text="the tiles are redrawn")
            self.ev("turn.stopped", d["session"])
        self.free()
        self.assertEqual(len(self.st["messages"][self.typed("hub")[-1]["message"]]["batch"]), 1)
        self.turn("hub", text="maps and geo are done")
        self.assertEqual(self.st["sessions"]["hub"]["merged"]["seq"], self.seq - 1)

    def test_a_result_on_more_than_a_tasks_answer_is_shown_as_the_hubs_own(self):
        own = self.letter("redraw the tiles", to="hub", sender="owner")
        self.turn("hub", text="passed to maps")
        self.assertIsNone(self.ev("delegation.created", None, session="maps", **{"for": own}, context="redraw",
                                  **by("hub")))
        did = f"d{self.seq}"
        for others, merged in ((0, "maps"), (1, None)):
            self.busy()
            self.ev("turn.started", "maps", marker=self.st["delegations"][did]["message"], prompt_head="x")
            self.ev("turn.result", "maps", text="the tiles are redrawn")
            self.ev("turn.stopped", "maps")
            self.assertEqual(self.st["delegations"][did]["state"], "replied")
            if not self.queue("hub"):   # a second result of the task is a continuation, the hub is not told of it
                self.seq += 1
                reducer._notify_hub(self.st, {"seq": self.seq, "ts": 1000 + self.seq}, "REPLIED again", task=did)
            if others:
                self.asleep("zones")
            self.free()
            self.turn("hub", text="maps redrew the tiles; nothing else is open")
            seq = self.seq - 1   # turn.result, before turn.stopped
            got = self.st["sessions"]["hub"].get("merged") or {}
            self.assertEqual(got.get("into") if got.get("seq") == seq else None, merged)

    def test_the_whole_input_of_the_hub_stays_under_what_every_engine_takes(self):
        # the fork's byte limit for a batch holds for the hub too: agy cuts a message at 192000 bytes
        self.busy()
        sent = [self.letter("\u0436" * 60_000, to="hub")] + [self.letter("\u0436" * 9_000, to="hub", sender="maps")
                                                             for _ in range(5)]
        self.free()
        while self.queue("hub"):
            self.assertLess(len(self.typed("hub")[-1]["text"].encode()), agy.MESSAGE_ROOM)
            self.turn("hub", text="noted")
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * len(sent))


class QuietLetters(Stand):
    """letters.wake "asked" (core/letters.py): a letter without --ask wakes nobody and rides as "FYI", not as a part of
    the queue's batch."""

    def setUp(self):
        super().setUp()
        self.assertIsNone(self.ev("owner.settings", timezone="UTC", letters={"wake": "asked", "pair_limit": 4}))

    def test_a_quiet_letter_neither_wakes_the_hub_nor_rides_in_the_batch(self):
        self.used = len(self.acts)
        quiet = self.letter("for your information only", to="hub", sender="geo")
        self.assertEqual(self.state(quiet), "aside")
        self.assertEqual(self.typed("hub"), [])
        self.busy()
        a = self.letter("may I restart?", to="hub", sender="maps", ask=True)
        note = self.asleep("zones")
        self.free()
        head = self.typed("hub")[-1]["message"]
        self.assertEqual([head, *self.st["messages"][head].get("batch", ())], [a, note])
        self.assertIn(f"— {quiet}", self.typed("hub")[-1]["text"])
        self.turn("hub", text="yes, restart it")
        self.assertEqual([self.state(m) for m in (quiet, a, note)], ["delivered"] * 3)


class EarlierCore(Stand):
    """The journal of a core that typed the hub's messages one at a time folds so: a message it never typed must not
    count as read."""
    started = {k: v for k, v in STARTED.items() if k != MARK}

    def test_what_waited_comes_one_at_a_time(self):
        self.busy()
        four = self.four()
        self.free()
        self.assertEqual(self.inputs(), [[m] for m in four])
        self.assertFalse(any(NOTE in m for m in self.st["messages"].values()))


class Rollback(unittest.TestCase):
    def test_a_mark_left_in_a_snapshot_of_an_earlier_core_is_no_mark(self):
        from core import queuebatch
        st = reducer.empty()
        st["started_seq"] = 5
        queuebatch.started(st, {queuebatch.MARK: 1})
        self.assertTrue(queuebatch.on(st))
        st["started_seq"] = 9   # an earlier core started on this state: it does not know the field
        self.assertFalse(queuebatch.on(st))


if __name__ == "__main__":
    unittest.main()
