"""A session's letter wakes nobody (core/letters.py).

Measured on a week of one hub: most turns were started by a plain letter of another session, half of them with one tool
call or none. Now such a letter lies at the recipient and rides with its next turn. A turn is woken by `hub send --ask`
(and by the first answer to it) and by `hub send --when <event>`; the owner's words, tasks, hand-ins and a raiser's
letters to its executor go as before. Nothing is lost or delivered twice.

Without the setting (a journal from before it, hub.json letters.wake "all") delivery is as before."""
import tests  # noqa: F401 — keeps the machine's settings out
import json
import os
import subprocess
import sys
import tempfile
import unittest

from core import journal, parking, reducer, spool
from hooks import hub_hook

BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "hub")
OWNER = {"channel": "cli", "owner": True}
MIN = 60


def by(name):
    return {"channel": "session", "owner": False, "sender": name}


class World(unittest.TestCase):
    WAKE = "asked"
    PAIR = 4

    def setUp(self):
        self.st, self.seq, self.now, self.acts, self.used = reducer.empty(), 0, 1000.0, [], 0
        self.log = []
        if self.WAKE is not None:
            self.settings(self.WAKE, self.PAIR)
        self.ev("session.requested", "hub", cwd="/home/x/hub", session_id="s-hub", kind="hub", **OWNER)
        for n in ("maps", "geo", "tiles", "roads"):
            self.ev("session.requested", n, cwd=f"/home/x/{n}", session_id=f"s-{n}", role="agent", about=n, **OWNER)
        for n in ("hub", "maps", "geo", "tiles", "roads"):
            self.ev("session.started", n)

    # --- the harness -------------------------------------------------------------------------------------------------

    def ev(self, type, entity=None, **data):
        self.seq += 1
        self.now += 1
        e = {"seq": self.seq, "ts": self.now, "type": type, "entity": entity, "data": data}
        self.log.append(e)
        self.st, acts, why = reducer.reduce(self.st, e)
        self.acts += acts
        return why

    def settings(self, wake, pair=4):
        self.assertIsNone(self.ev("owner.settings", timezone="UTC", letters={"wake": wake, "pair_limit": pair}))

    def wait(self, seconds):
        """The clock moves on; the core's timers that came due fire, as hubd fires them."""
        self.now += seconds
        for _ in range(5):
            due = [t for t in reducer.pending_timers(self.st, self.now) if t[0] <= self.now]
            if not due:
                return
            for _, mid, attempt in due:
                self.ev("timer.fired", mid, attempt=attempt, n=attempt)

    def put(self, text, sender="geo", to="maps", **extra):
        who = OWNER if sender == "owner" else by(sender)
        return self.ev("message.received", None, to=to, text=text, **who, **extra)

    def send(self, text, sender="geo", to="maps", **extra):
        self.assertIsNone(self.put(text, sender, to, **extra))
        return f"m{self.seq}"

    def ask(self, text, sender="geo", to="maps", **extra):
        return self.send(text, sender, to, ask=True, **extra)

    def msg(self, mid):
        return self.st["messages"][mid]

    def typed(self, name="maps"):
        return [a for a in self.acts[self.used:] if a.get("do") == "type" and a["session"] == name]

    def spawns(self, name="maps"):
        return len([x for x in self.acts if x.get("do") == "spawn" and x["session"] == name])

    def read(self, name="maps"):
        """The session reads what was typed last (the hook reads the prompt as Claude Code gives it) and starts a turn."""
        (typed,) = self.typed(name)[-1:]
        self.used = len(self.acts)
        kind, data = hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": typed["text"]})
        self.ev(kind, name, **data)
        return typed

    def end(self, name="maps", text="done"):
        self.ev("turn.result", name, text=text)
        self.ev("turn.stopped", name)

    def turn(self, name="maps", text="done"):
        typed = self.read(name)
        self.end(name, text)
        return typed

    def busy(self, name="maps"):
        self.ev("turn.started", name, marker=None, prompt_head="long work")

    def start(self, name="maps"):
        self.ev("session.started", name)

    def park(self, name="maps"):
        self.ev("session.parked", name, channel="core", why="idle")

    def remove(self, name="maps"):
        self.park(name)
        self.assertIsNone(self.ev("session.remove_requested", name, channel="cli", owner=True))

    def delivered(self, *mids):
        for mid in mids:
            self.assertEqual(self.msg(mid)["state"], "delivered", self.msg(mid))

    def quiet(self, mid, why="plain"):
        self.assertEqual((self.msg(mid)["state"], self.msg(mid).get("quiet")), ("aside", why), self.msg(mid))

    def to(self, name, part):
        return [m for m in self.st["messages"].values() if m["session"] == name and part in m["text"]]


class Quiet(World):
    def test_ten_letters_to_a_sleeping_session_start_no_turn_and_all_ride_the_next_one_in_order(self):
        self.park()
        spawns = self.spawns()
        letters = [self.send(f"note {i}", sender=("geo", "roads")[i % 2]) for i in range(10)]
        self.wait(48 * 3600)
        self.assertEqual((self.typed(), self.spawns(), self.st["sessions"]["maps"]["state"]), ([], spawns, "parked"))
        for a in letters:
            self.quiet(a)
        self.send("show me the map", sender="owner")
        self.start()
        typed = self.turn()
        places = [typed["text"].index(f"note {i}") for i in range(10)]
        self.assertEqual(places, sorted(places))
        self.delivered(*letters)

    def test_an_idle_session_is_not_typed_to(self):
        self.quiet(self.send("tiles are ready"))
        self.assertEqual(self.typed(), [])

    def test_a_busy_session_reads_it_with_the_next_turn_not_mid_turn(self):
        self.busy()
        a = self.send("tiles are ready")
        self.send("urgent", sender="owner", now=True)
        self.assertNotIn("tiles are ready", self.typed()[-1]["text"])
        self.read()
        self.end()
        self.quiet(a)
        self.send("and now", sender="owner")
        self.assertIn("tiles are ready", self.turn()["text"])
        self.delivered(a)

    def test_the_owner_sends_a_waiting_letter_now(self):
        a = self.send("tiles are ready")
        self.assertIsNone(self.ev("message.inject", a, channel="web", owner=True))
        self.turn()
        self.delivered(a)

    def test_the_owner_sends_it_now_to_a_sleeping_session(self):
        self.park()
        a = self.send("tiles are ready")
        spawns = self.spawns()
        self.assertIsNone(self.ev("message.inject", a, channel="web", owner=True))
        self.assertEqual(self.spawns(), spawns + 1)
        self.start()
        self.turn()
        self.delivered(a)

    def test_wake_all_is_as_before(self):
        self.settings("all")
        self.send("tiles are ready")
        self.assertEqual(len(self.typed()), 1)

    def test_switching_to_all_releases_what_waits(self):
        a = self.send("tiles are ready")
        self.settings("all")
        self.turn()
        self.delivered(a)

    def test_the_letter_does_not_overtake_an_earlier_queued_one_of_its_sender(self):
        self.busy()
        self.send("first of the owner", sender="owner")
        q = self.ask("which zoom?")
        later = self.send("never mind the roads")
        self.end()
        first = self.read()
        self.assertNotIn("never mind", first["text"])
        self.end()
        second = self.turn()
        self.assertIn("never mind", second["text"])
        self.delivered(q, later)

    def test_a_big_backlog_is_split_between_turns(self):
        letters = [self.send(str(i) + " " + "x" * 30000) for i in range(5)]
        self.send("go", sender="owner")
        typed = self.turn()
        self.assertLess(len(typed["text"].encode()), 100 * 1024)
        self.assertEqual(self.msg(letters[0])["state"], "delivered")
        self.assertEqual(self.msg(letters[-1])["state"], "aside")
        self.send("go on", sender="owner")
        self.turn()
        self.delivered(*letters)

    def test_a_replay_from_a_snapshot_keeps_the_letter_and_delivers_once(self):
        a = self.send("tiles are ready")
        snap = {"seq": self.seq, "ts": self.now, "type": "core.snapshot", "entity": None,
                "data": {"state": json.loads(json.dumps(self.st))}}
        again = reducer.replay(self.log + [snap])
        self.assertEqual(again["messages"][a], self.st["messages"][a])
        self.st = again
        self.ev("core.pruned", None, before=self.now + 30 * 3600)   # a letter waiting a day is not pruned
        self.send("go", sender="owner")
        self.assertEqual(self.turn()["text"].count("tiles are ready"), 1)
        self.delivered(a)


class Asks(World):
    def test_an_ask_wakes_a_sleeping_session_once_and_takes_the_waiting_letters(self):
        self.park()
        spawns = self.spawns()
        a = self.send("the tiles moved")
        q = self.ask("which zoom do you need?")
        self.assertEqual(self.spawns(), spawns + 1)
        self.start()
        typed = self.turn()
        self.assertIn("tiles moved", typed["text"])
        self.delivered(a, q)

    def test_the_answer_wakes_the_asker_and_only_the_first_one(self):
        self.ask("which zoom?")
        self.turn(text="—")
        r = self.send("zoom 12", sender="maps", to="geo")
        self.assertEqual(self.msg(r)["state"], "typing")
        self.turn("geo")
        self.quiet(self.send("and the roads", sender="maps", to="geo"))

    def test_a_second_ask_before_the_answer_does_not_wake(self):
        self.ask("which zoom?")
        self.turn(text="—")
        self.quiet(self.ask("which zoom, please?"), "open")
        self.send("zoom 12", sender="maps", to="geo")
        self.assertIsNone(self.msg(self.ask("and the style?")).get("quiet"))

    def test_an_ask_each_way_is_open_at_the_same_time(self):
        self.ask("which zoom?")
        self.turn(text="—")
        back = self.ask("which layer do you mean?", sender="maps", to="geo")
        self.assertEqual(self.msg(back)["state"], "typing")
        self.turn("geo", text="—")
        self.assertEqual(self.msg(self.send("the roads layer"))["state"], "typing")

    def test_the_fifth_ask_of_an_hour_does_not_wake(self):
        for i in range(4):
            self.assertIsNone(self.msg(self.ask(f"q{i}")).get("quiet"))
            self.turn(text="—")
            self.send("yes", sender="maps", to="geo")
            self.turn("geo")
        self.quiet(self.ask("q4"), "limit")
        self.wait(3600)
        self.assertIsNone(self.msg(self.ask("q5")).get("quiet"))

    def test_pair_limit_zero_is_no_limit(self):
        self.settings("asked", 0)
        for i in range(8):
            self.assertIsNone(self.msg(self.ask(f"q{i}")).get("quiet"))
            self.turn(text="—")
            self.send("yes", sender="maps", to="geo")
            self.turn("geo")

    def test_the_turn_result_answers_the_ask_without_hub_waiting(self):
        self.ask("which zoom?")
        self.turn(text="12")
        (relay,) = [m for m in self.st["messages"].values() if m.get("relay") and m["session"] == "geo"]
        self.assertEqual((relay["text"], relay["state"]), ("12", "typing"))
        self.quiet(self.send("more", sender="maps", to="geo"))

    def test_the_hub_that_asked_gets_the_turn_result_too(self):
        self.ask("which zoom?", sender="hub")
        self.turn(text="zoom 12")
        self.assertEqual([m["state"] for m in self.st["messages"].values() if m.get("relay")], ["typing"])

    def test_a_silent_turn_is_no_answer_and_the_later_letter_is(self):
        self.ask("which zoom?")
        self.turn(text="—")
        self.assertEqual([m for m in self.st["messages"].values() if m.get("relay")], [])
        self.assertEqual(self.msg(self.send("zoom 12", sender="maps", to="geo"))["state"], "typing")

    def test_an_answer_sent_by_the_session_is_not_relayed_again(self):
        self.ask("which zoom?")
        self.read()
        self.send("zoom 12, the usual one for this layer", sender="maps", to="geo")
        self.end(text="zoom 12, the usual one for this layer")
        self.assertEqual([m for m in self.st["messages"].values() if m.get("relay")], [])

    def test_a_removed_debtor_wakes_the_asker(self):
        self.ask("which zoom?")
        self.turn(text="—")
        self.remove()
        (note,) = self.to("geo", "maps")
        self.assertEqual(note["state"], "typing")


class AsHub(World):
    """The core's own messages labelled " from hub": the label has no session name, and they are no letters."""

    def from_hub(self, name="maps"):
        (note,) = [m for m in self.st["messages"].values() if m["session"] == name and m.get("origin") == " from hub"]
        self.assertNotIn("letter", note)
        self.assertNotIn("quiet", note)
        return note

    def test_a_session_put_to_sleep_is_asked_to_hand_over(self):
        self.ev("session.requested", "scout", cwd="/home/x/scout", session_id="s-scout", **OWNER)
        self.ev("session.started", "scout")
        self.busy("scout")
        self.end("scout")
        self.assertIsNone(self.ev("session.close_requested", "scout", **OWNER))
        self.assertEqual(self.from_hub("scout")["state"], "typing")

    def test_the_hub_withdraws_a_question_of_a_session(self):
        self.busy()
        self.assertIsNone(self.ev("permission.requested", "maps", request_id="r1", tool="AskUserQuestion", interactive=True,
                                  input={"questions": [{"question": "Which zoom?", "options": [{"label": "12"}]}]}))
        self.end(text="asked")
        card = self.st["sessions"]["maps"]["asks"][-1]["id"]
        self.assertIsNone(self.ev("question.withdrawn", "maps", id=card, why="asked twice", **by("hub")))
        self.assertEqual(self.from_hub()["state"], "typing")


class AtOnce(World):
    def test_a_letter_to_a_session_that_waits_for_the_owner_goes_at_once(self):
        self.st["sessions"]["maps"]["attention"] = True
        self.send("the owner logged in, go on")
        self.assertEqual(len(self.typed()), 1)

    def test_an_answer_to_the_executors_question_goes_at_once(self):
        self.st["sessions"]["maps"]["questions"] = {"geo": {"task": "d1", "ts": self.now}}
        self.assertEqual(self.msg(self.send("zoom 12"))["state"], "typing")

    def test_urgent_goes_as_before(self):
        self.send("now!", sender="hub", now=True)
        self.assertEqual(len(self.typed()), 1)

    def test_the_liaison_is_as_before(self):
        self.ev("session.requested", "liaison", cwd="/home/x/liaison", session_id="s-liaison", role="agent",
                about="liaison", **OWNER)
        self.st["sessions"]["liaison"]["liaison"] = True
        self.st["bus"] = {"enabled": True}
        self.start("liaison")
        a = self.send("ask them about the tiles", to="liaison")
        self.assertEqual(self.msg(a)["state"], "typing")

    def test_an_old_module_sending_with_a_session_name_still_works(self):
        self.assertIsNone(self.ev("message.received", None, to="maps", text="module event",
                                  channel="mod:legacy", owner=False, sender="geo"))
        self.assertEqual(self.msg(f"m{self.seq}")["state"], "typing")


class Executors(World):
    """A raiser and its executor: the task, the first hand-in and a rework wake; repeated hand-ins and the executor's
    plain letters wait."""

    def setUp(self):
        super().setUp()
        self.assertIsNone(self.ev("delegation.created", None, session="maps", context="draw the map",
                                  for_session="geo", channel="session", sender="geo"))
        self.did = f"d{self.seq}"
        self.st["sessions"]["maps"].update(role="executor", raised_by="geo")

    def reply(self, text="the map is drawn", **extra):
        self.ev("turn.result", "maps", text=text, **extra)
        self.ev("turn.stopped", "maps")
        return [m for m in self.st["messages"].values() if m["session"] == "geo" and m.get("task") == self.did][-1]

    def handed_in(self):
        self.read()
        self.reply()
        self.turn("geo")

    def test_the_task_and_the_first_hand_in_go_at_once(self):
        self.assertEqual(len(self.typed()), 1)
        self.read()
        self.assertEqual(self.reply()["state"], "typing")

    def test_the_raisers_letter_goes_at_once_and_the_executors_waits(self):
        self.read()
        self.quiet(self.send("half way there", sender="maps", to="geo"))
        self.reply()
        self.turn("geo")
        self.assertEqual(self.msg(self.send("rebase on main", sender="geo"))["state"], "typing")

    def test_a_report_sent_as_a_letter_does_not_swallow_the_hand_in(self):
        self.read()
        report = "the map is drawn and the legend is in the corner of it"
        a = self.send(report, sender="maps", to="geo")
        self.assertEqual(self.reply(report)["state"], "typing")
        self.turn("geo")
        self.delivered(a)

    def test_a_repeated_hand_in_waits(self):
        self.handed_in()
        self.busy()
        second = self.reply("one more detail about the map")
        self.assertEqual((second["state"], second.get("quiet")), ("aside", "plain"))
        self.assertEqual(self.typed("geo"), [])

    def test_the_hand_in_after_a_rework_goes_at_once(self):
        self.handed_in()
        self.send("add the legend", sender="geo", about=self.did)
        self.read()
        self.assertEqual(self.reply("the legend is there")["state"], "typing")

    def test_a_retired_executor_passes_the_letter_to_its_raiser(self):
        self.st["sessions"]["maps"].update(raised_by="tiles")
        a = self.send("tiles are ready", sender="roads")
        self.st["sessions"]["maps"]["state"] = "retired"
        self.settings("asked")   # any event: the core looks at what lies aside
        self.assertEqual(self.msg(a)["session"], "tiles")
        self.quiet(a)


class Leaving(World):
    def test_a_removed_recipient_is_told_to_the_sender_with_its_next_turn(self):
        a = self.send("tiles are ready")
        self.remove()
        self.assertEqual(self.msg(a)["state"], "failed")
        (note,) = self.to("geo", "tiles are ready")
        self.assertEqual(note["state"], "aside")

    def test_two_senders_both_hear_when_recipient_is_removed(self):
        self.send("from geo", sender="geo")
        self.send("from roads", sender="roads")
        self.remove()
        (n1,) = self.to("geo", "from geo")
        (n2,) = self.to("roads", "from roads")
        self.assertNotEqual(n1["id"], n2["id"])
        self.assertEqual((n1["state"], n2["state"]), ("aside", "aside"))

    def test_a_rename_keeps_the_letters_and_the_ask(self):
        self.ask("which zoom?")
        self.turn(text="—")
        a = self.send("tiles are ready", sender="roads")
        self.park()
        self.assertIsNone(self.ev("session.renamed", "maps", to="atlas", channel="cli", owner=True))
        self.assertEqual(self.msg(a)["session"], "atlas")
        self.assertEqual(self.msg(self.send("zoom 12", sender="atlas", to="geo"))["state"], "typing")

class When(World):
    def held(self, when, **extra):
        a = self.send("deploy the tiles", when=when, **extra)
        self.assertEqual(self.msg(a)["state"], "aside", self.msg(a))
        self.assertEqual(self.typed(), [])
        return a

    def fires(self, a):
        self.assertEqual(self.msg(a)["state"], "typing", self.msg(a))
        self.assertNotIn("when", self.msg(a))
        self.turn()
        self.delivered(a)
        self.assertEqual(self.st.get("held_letters", []), [])

    def task(self, session="roads"):
        self.assertIsNone(self.ev("delegation.created", None, session=session, context="build the roads",
                                  for_session="tiles", channel="session", sender="tiles"))
        return f"d{self.seq}"

    def test_a_held_letter_does_not_ride(self):
        a = self.held("23:00")
        self.send("go", sender="owner")
        self.assertNotIn("deploy the tiles", self.turn()["text"])
        self.assertEqual(self.msg(a)["state"], "aside")

    def test_a_task_handed_in(self):
        did = self.task()
        a = self.held(did)
        self.turn("roads", text="the roads are built")
        self.fires(a)

    def test_a_task_closed(self):
        did = self.task()
        a = self.held(f"{did}:done")
        self.turn("roads", text="the roads are built")
        self.assertEqual(self.msg(a)["state"], "aside")
        self.assertIsNone(self.ev("delegation.done", did, **OWNER))
        self.fires(a)

    def test_a_task_failed(self):
        did = self.task()
        a = self.held(f"{did}:failed")
        self.read("roads")
        self.ev("turn.result", "roads", text="API Error", is_error=True)
        self.ev("turn.stopped", "roads")
        self.fires(a)

    def test_a_failure_that_cannot_come_any_more_is_told_once(self):
        did = self.task()
        a = self.held(f"{did}:failed")
        self.turn("roads", text="the roads are built")
        self.assertIsNone(self.ev("delegation.done", did, **OWNER))
        self.assertEqual(self.msg(a)["state"], "failed")
        (note,) = self.to("geo", "deploy the tiles")
        self.assertEqual(note["state"], "aside")

    def test_a_stopped_task_of_a_gone_executor_cannot_be_handed_in(self):
        did = self.task()
        a = self.held(did)
        self.read("roads")
        self.ev("turn.result", "roads", text="API Error", is_error=True)
        self.ev("turn.stopped", "roads")
        self.remove("roads")
        self.assertEqual(self.msg(a)["state"], "failed")
        (note,) = self.to("geo", "deploy the tiles")
        self.assertEqual(note["state"], "aside")

    def test_a_run_ended(self):
        self.busy("roads")
        self.assertIsNone(self.ev("run.requested", "roads", command="make tiles", cwd="/home/x/roads",
                                  until_at=self.now + 3600, **by("roads")))
        run = f"run{self.seq}"
        self.end("roads")
        a = self.held(run)
        self.ev("core.run_started", run, how="child", channel="core")
        self.ev("core.run_ended", run, code=0, reason="exit", channel="core")
        self.fires(a)

    def test_a_session_becomes_free(self):
        self.busy("roads")
        a = self.held("roads:idle")
        self.end("roads")
        self.fires(a)

    def test_the_watched_session_is_removed(self):
        self.busy("roads")
        a = self.held("roads:idle")
        self.end("roads")
        self.assertEqual(self.msg(a)["state"], "typing")

    def test_the_watched_session_is_removed_first(self):
        self.busy("roads")
        a = self.held("roads:idle")
        self.st["sessions"]["roads"]["state"] = "failed"
        self.settings("asked")
        self.assertEqual(self.msg(a)["state"], "failed")

    def test_an_event_that_already_happened_delivers_at_once(self):
        a = self.send("deploy the tiles", when="roads:idle")
        self.fires(a)

    def test_a_time_wakes_a_sleeping_session(self):
        self.park()
        spawns = self.spawns()
        a = self.send("deploy the tiles", when="23:00")
        self.wait(20 * 3600)
        self.assertEqual(self.spawns(), spawns)
        self.wait(4 * 3600)
        self.assertEqual(self.spawns(), spawns + 1)
        self.start()
        self.fires(a)

    def test_after_a_restart_and_a_sleep_of_the_mac_it_goes_once(self):
        a = self.held("23:00")
        snap = {"seq": self.seq, "ts": self.now, "type": "core.snapshot", "entity": None,
                "data": {"state": json.loads(json.dumps(self.st))}}
        self.st = reducer.replay(self.log + [snap])
        self.ev("core.dark", on=True)
        self.now += 24 * 3600
        self.assertEqual([t for t in reducer.pending_timers(self.st, self.now) if t[1] == f"w:{a}"], [])
        self.ev("core.slept", seconds=60)
        self.ev("core.dark", on=False)
        self.wait(0)
        self.fires(a)

    def test_the_sender_cancels_and_another_session_cannot(self):
        a = self.held("23:00")
        self.assertIsNotNone(self.ev("message.cancel", a, **by("roads")))
        self.assertIsNone(self.ev("message.cancel", a, **by("geo")))
        self.wait(24 * 3600)
        self.assertEqual((self.msg(a)["state"], self.typed()), ("failed", []))

    def test_the_owner_sets_one(self):
        a = self.send("deploy the tiles", sender="owner", when="23:00")
        self.assertEqual(self.msg(a)["state"], "aside")
        self.wait(24 * 3600)
        self.fires(a)

    def test_it_works_with_wake_all_too(self):
        self.settings("all")
        self.held("23:00")

    def test_an_unknown_event_is_refused(self):
        for bad in ("soon", "d999", "run999", "nobody:idle"):
            self.assertIn("--when", str(self.put("x", when=bad)), bad)

    def test_when_refuses_now_and_fyi(self):
        self.assertIsNotNone(self.put("x", when="23:00", fyi=True))
        self.assertIsNotNone(self.put("x", when="23:00", now=True, sender="hub"))


class Old(World):
    """A journal without the setting: nothing changes, not even the message's fields."""
    WAKE = None

    def test_delivery_is_as_before(self):
        a = self.send("tiles are ready", ask=True)
        self.assertEqual(len(self.typed()), 1)
        self.assertNotIn("letter", self.msg(a))
        self.assertNotIn("ask", self.msg(a))
        self.assertNotIn("letter_pairs", self.st)
        self.assertNotIn("owes", self.st["sessions"]["maps"])


class Parking(World):
    def test_a_waiting_letter_does_not_keep_the_process(self):
        self.send("tiles are ready")
        self.send("later", when="23:00")
        self.assertTrue(parking.parkable(self.st, self.st["sessions"]["maps"]))


class Cli(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="letters-")
        j = journal.Journal(os.path.join(self.state, "journal.jsonl"))
        for n in ("maps", "devops"):
            j.append("session.requested", n, {"cwd": "/w", "session_id": f"s-{n}", "channel": "cli", "owner": True})

    def hub(self, *args, ok=True):
        env = {**os.environ, "HUB_STATE_DIR": self.state, "HUB_CLI_WAIT": "0", "HUB_SESSION": "maps"}
        r = subprocess.run([sys.executable, BIN, *args], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, r.stderr + r.stdout)
        got = spool.take(os.path.join(self.state, "spool"))
        for path, _ in got:
            os.remove(path)
        return r, [ev for _, ev in got]

    def test_ask(self):
        r, (ev,) = self.hub("send", "devops", "--ask", "which", "zoom?")
        self.assertEqual((ev["data"]["text"], ev["data"].get("ask")), ("which zoom?", True))
        r, (ev,) = self.hub("send", "devops", "--ask", "--about", "d12", "x")
        self.assertEqual(ev["data"]["text"], "x")
        r, evs = self.hub("send", "devops", "--fyi", "--ask", "x", ok=False)
        self.assertEqual(evs, [])

    def test_when(self):
        r, (ev,) = self.hub("send", "devops", "--when", "d12:done", "check", "it")
        self.assertEqual((ev["data"]["text"], ev["data"]["when"]), ("check it", "d12:done"))
        r, (ev,) = self.hub("send", "--when", "--cancel", "m5")
        self.assertEqual((ev["type"], ev["entity"]), ("message.cancel", "m5"))
        r, evs = self.hub("send", "--when", "--list")
        self.assertEqual(evs, [])

    def test_status_show_and_task_show_expose_work_state_and_waiting_letters(self):
        from core import tail, views
        jpath = os.path.join(self.state, "journal.jsonl")
        st = reducer.replay(journal.read(jpath))
        seq, ts = st["seq"], 1000.0
        j = journal.Journal(jpath)
        def add(typ, ent, data):
            nonlocal seq, ts, st
            ts += 1
            ev = j.append(typ, ent, data)
            seq = ev["seq"]
            st, _, why = reducer.reduce(st, ev)
            self.assertIsNone(why, (typ, why))
            return ev
        add("owner.settings", None, {"timezone": "UTC", "letters": {"wake": "asked", "pair_limit": 4}})
        add("session.started", "maps", {})
        add("session.started", "devops", {})
        add("delegation.created", None, {"session": "devops", "context": "deploy tiles", "for_session": "maps",
                                         "channel": "session", "owner": False, "sender": "maps"})
        did = f"d{seq}"
        add("session.waiting", "devops", {"text": "CI build on main", "channel": "session", "owner": False, "sender": "devops"})
        add("message.received", None, {"to": "devops", "text": "check cache too", "channel": "session", "owner": False, "sender": "maps"})
        add("message.received", None, {"to": "devops", "text": "run smoke", "when": did, "channel": "session", "owner": False, "sender": "maps"})
        r, _ = self.hub("status")
        self.assertIn("CI build on main", r.stdout)
        self.assertIn("2", r.stdout)
        r_task, _ = self.hub("task", "show", did)
        self.assertIn("working", r_task.stdout)
        self.assertIn("CI build on main", r_task.stdout)
        reader = tail.cached(self.state)
        lines = "\n".join(views.show(reader, "devops"))
        self.assertIn("CI build on main", lines)
        self.assertIn("check cache too", lines)
        self.assertIn("run smoke", lines)
        self.assertIn(did, lines)


if __name__ == "__main__":
    unittest.main()
