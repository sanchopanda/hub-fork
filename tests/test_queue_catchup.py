"""A session that is written to about as fast as it runs turns catches up with its queue. Before, the core typed one
queued message per turn (the oldest): with letters coming at the rate of turns, the queue never shrank (a colleague's
hub: 226 queued, the oldest 25 h old, ~45 in and ~45 turns an hour). Now the messages that share the head's routing
ride in the same input, each with its own mark at a line start: the hook reports them (`also`), and the turn takes them
all. What decides a turn's routing keeps its own turn: the owner's words, a task, a card answer, a command, a schedule
job, a letter of an executor's raiser, a letter in another chain, a reply to a subtask of another task."""
import tests  # noqa: F401 — keeps the machine's settings out
import json
import unittest

from core import executors, forms, queuebatch, reducer
from hooks import hub_hook
from hosts import agy

OWNER = {"channel": "cli", "owner": True}


def by(name):
    return {"channel": "session", "owner": False, "sender": name}


class Catchup(unittest.TestCase):
    def setUp(self):
        self.st, self.seq, self.acts, self.used = reducer.empty(), 0, [], 0
        self.ev("session.requested", "hub", cwd="/home/x/hub", session_id="s-hub", kind="hub", **OWNER)
        for n in ("maps", "geo", "tiles"):
            self.ev("session.requested", n, cwd=f"/home/x/{n}", session_id=f"s-{n}", role="agent", about=n, **OWNER)
        for n in ("hub", "maps", "geo", "tiles"):
            self.ev("session.started", n)

    def ev(self, type, entity=None, **data):
        self.seq += 1
        self.st, acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": 1000 + self.seq, "type": type,
                                                      "entity": entity, "data": data})
        self.acts += acts
        return why

    def letter(self, text, sender="geo", to="maps", **extra):
        self.assertIsNone(self.ev("message.received", None, to=to, text=text, **(OWNER if sender == "owner" else
                                                                                  by(sender)), **extra))
        return f"m{self.seq}"

    def typed(self, name="maps"):
        """The inputs typed to the session since the last turn this test ran."""
        return [a for a in self.acts[self.used:] if a.get("do") == "type" and a["session"] == name]

    def turn(self, name="maps", text="done"):
        """The session reads what was typed last (the hook reads the prompt as Claude Code gives it) and ends its turn."""
        (typed,) = self.typed(name)[-1:]
        self.used = len(self.acts)
        kind, data = hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": typed["text"]})
        self.ev(kind, name, **data)
        self.ev("turn.result", name, text=text)
        self.ev("turn.stopped", name)
        return typed

    def queue(self, name="maps"):
        return [m["id"] for m in self.st["messages"].values() if m["session"] == name and m["state"] in ("queued",
                                                                                                          "typing")]

    def state(self, mid):
        return self.st["messages"][mid]["state"]

    def busy_with_backlog(self, n):
        self.ev("turn.started", "maps", marker=None, prompt_head="long work")
        sent = [self.letter(f"letter {i}", sender=("geo", "tiles")[i % 2]) for i in range(n)]
        self.ev("turn.result", "maps", text="long work done")
        self.ev("turn.stopped", "maps")
        return sent

    def test_a_session_written_to_as_fast_as_it_turns_catches_up(self):
        sent = self.busy_with_backlog(6)
        for i in range(6):   # one new letter per turn: the rate of turns
            self.turn()
            sent.append(self.letter(f"later {i}", sender="tiles"))
        self.turn()
        self.assertLessEqual(len(self.queue()), 1)
        self.assertEqual([m for m in sent if self.state(m) not in ("delivered", "typing", "queued")], [])
        self.assertEqual(len([m for m in sent if self.state(m) == "delivered"]), len(sent) - len(self.queue()))

    def test_each_rider_keeps_its_own_mark_and_its_asker_gets_the_result(self):
        sent = self.busy_with_backlog(3)
        self.ev("session.waiting", "tiles", text="an answer from maps", **by("tiles"))
        (typed,) = self.typed()
        for mid in sent:   # the mark of each at a line start, as the core types one alone
            self.assertIn("\n" + reducer.MARKER.format(id=mid, origin=self.st["messages"][mid]["origin"])
                          if mid != sent[0] else reducer.MARKER.format(id=mid, origin=self.st["messages"][mid]["origin"]),
                          typed["text"])
        self.assertTrue(typed["text"].startswith(reducer.MARKER.format(id=sent[0], origin=" from geo")))
        self.turn(text="all three are sorted out: the tiles render again, the cache is warm, the geocoder answers")
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * 3)
        self.assertEqual(self.st["sessions"]["maps"].get("turn_also"), sent[1:])
        # tiles wrote sent[1] and waits: the turn's result is relayed to it, on its own message
        (relay,) = [m for m in self.st["messages"].values() if m["session"] == "tiles" and m.get("relay")]
        self.assertIn(f"turn result on your {sent[1]}", relay["origin"])
        self.assertEqual([m for m in self.st["messages"].values() if m["session"] == "geo" and m.get("relay")], [])

    def test_a_rider_goes_back_to_the_queue_with_its_carrier(self):
        sent = self.busy_with_backlog(3)
        self.assertEqual([self.state(m) for m in sent], ["typing"] * 3)
        self.ev("session.exited", "maps")          # the process left before the turn began: all of it is typed again
        self.assertEqual([self.state(m) for m in sent], ["queued"] * 3)
        self.ev("session.started", "maps")
        self.used = 0
        (again,) = self.typed()[-1:]
        self.assertEqual(again["message"], sent[0])
        self.turn()
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * 3)

    def test_a_rider_back_in_the_queue_is_its_own_again(self):
        # the carrier and its rider went back to the queue, and the owner removed the carrier: the rider is typed once,
        # as the head, and stays typed (it is no longer tied to the removed carrier)
        sent = self.busy_with_backlog(2)
        self.ev("session.exited", "maps")
        self.assertNotIn("batch_of", self.st["messages"][sent[1]])
        self.assertIsNone(self.ev("message.cancel", sent[0], **OWNER))
        self.ev("session.started", "maps")
        self.ev("session.said", "maps", text="…")      # any later event runs the queue again
        typed = [a for a in self.acts if a.get("do") == "type" and a["message"] == sent[1]]
        self.assertEqual(len(typed), 1)
        self.assertEqual(self.state(sent[1]), "typing")

    def test_a_batch_read_after_it_went_back_to_the_queue_is_not_typed_again(self):
        # a release for a new tool set puts the typed lines back to the queue, but the old process had read them
        sent = self.busy_with_backlog(3)
        (typed,) = self.typed()
        self.ev("session.exited", "maps")
        self.assertEqual([self.state(m) for m in sent], ["queued"] * 3)
        kind, data = hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": typed["text"]})
        self.ev("session.started", "maps")
        self.used = len(self.acts)
        self.ev(kind, "maps", **data)                   # the old input's turn is reported after all
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * 3)

    def test_riders_the_hook_did_not_name_are_taken_by_the_turn(self):
        sent = self.busy_with_backlog(2)
        self.ev("session.waiting", "tiles", text="an answer from maps", **by("tiles"))
        self.ev("turn.started", "maps", marker=sent[0], prompt_head="…")   # no also
        self.assertEqual(self.st["sessions"]["maps"].get("turn_also"), [sent[1]])
        self.ev("turn.result", "maps", text="both are sorted out: the tiles render again and the cache is warm")
        self.ev("turn.stopped", "maps")
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * 2)
        self.assertEqual(len([m for m in self.st["messages"].values() if m["session"] == "tiles" and m.get("relay")]), 1)

    def test_riders_follow_a_carrier_that_failed(self):
        sent = self.busy_with_backlog(2)
        for _ in range(reducer.MAX_ATTEMPTS):
            m = self.st["messages"][sent[0]]
            self.ev("timer.fired", sent[0], attempt=m["attempt"], channel="core")
        self.assertEqual(self.state(sent[0]), "failed")
        self.assertIn(self.state(sent[1]), ("queued", "typing"))
        self.assertNotEqual(self.st["messages"][sent[1]].get("batch_of"), sent[0])

    def test_a_carrier_retyped_carries_its_riders_again(self):
        sent = self.busy_with_backlog(2)
        m = self.st["messages"][sent[0]]
        self.ev("timer.fired", sent[0], attempt=m["attempt"], channel="core")
        (retyped,) = self.typed()[-1:]
        self.assertEqual(retyped["attempt"], 2)
        self.assertIn(f"[hub:{sent[1]} from tiles]", retyped["text"])

    def test_the_owner_a_task_and_a_card_answer_keep_their_own_turn(self):
        self.ev("turn.started", "maps", marker=None, prompt_head="long work")
        a = self.letter("letter a")
        own = self.letter("the owner asks: what broke?", sender="owner")
        b = self.letter("letter b", sender="tiles")
        self.ev("turn.result", "maps", text="x")
        self.ev("turn.stopped", "maps")
        (first,) = self.typed()
        self.assertNotIn(f"[hub:{own}", first["text"])     # a letter does not carry the owner's words
        self.assertNotIn(f"[hub:{b}", first["text"])       # nor a letter after them: the order of a conversation holds
        self.turn()
        (second,) = self.typed()
        self.assertEqual(second["message"], own)
        self.assertNotIn(f"[hub:{b}", second["text"])      # the owner's words take no riders
        self.turn()
        self.assertEqual(self.typed()[-1]["message"], b)
        self.assertEqual(self.state(a), "delivered")

    def test_a_task_rides_with_nobody(self):
        self.ev("turn.started", "maps", marker=None, prompt_head="long work")
        a = self.letter("letter a")
        self.ev("delegation.created", None, session="maps", for_session="geo", context="redraw the tiles", **by("geo"))
        task = f"m{self.seq}"
        b = self.letter("letter b", sender="tiles")
        self.ev("turn.result", "maps", text="x")
        self.ev("turn.stopped", "maps")
        self.assertNotIn(f"[hub:{task}", self.typed()[0]["text"])
        self.turn()
        self.assertEqual(self.typed()[0]["message"], task)
        self.assertNotIn(f"[hub:{b}", self.typed()[0]["text"])
        self.assertEqual(self.state(a), "delivered")

    def test_a_letter_in_another_chain_waits_for_its_own_turn(self):
        own = self.letter("tiles, ask maps why zone 3 is empty", sender="owner", to="tiles")
        self.used = len(self.acts)
        self.ev("turn.started", "tiles", marker=own, prompt_head="x")   # tiles writes in a turn on the owner's words
        self.ev("turn.started", "maps", marker=None, prompt_head="long work")
        a = self.letter("letter a")
        b = self.letter("letter b", sender="tiles")
        self.assertEqual(reducer.chain.root(self.st, b), own)
        c = self.letter("letter c")
        self.ev("turn.result", "maps", text="x")
        self.ev("turn.stopped", "maps")
        (first,) = self.typed()
        self.assertIn(f"[hub:{c} from geo]", first["text"])
        self.assertNotIn(f"[hub:{b}", first["text"])
        self.turn()
        self.assertEqual(self.typed()[0]["message"], b)
        self.assertEqual(self.state(a), "delivered")

    def test_a_letter_behind_an_unread_insertion_keeps_its_own_turn(self):
        # review 07.12: the turn ended with an insertion it had not read; Claude Code starts the next turn on it and
        # glues the line the core typed meanwhile. A carrier read along is no turn's head (as any letter read along),
        # so its riders' askers waited for nothing: tiles waited, and its letter was read with no answer to it
        self.ev("turn.started", "maps", marker=None, prompt_head="long work")
        sent = [self.letter("why is zone 7 empty?"), self.letter("is the zone 7 cache warm?", sender="tiles")]
        self.ev("session.waiting", "tiles", text="an answer from maps", **by("tiles"))
        self.assertIsNone(self.ev("message.received", None, to="maps", text="the zone 7 deploy is paused", now=True,
                                  **by("hub")))
        ins = f"m{self.seq}"
        self.assertTrue(self.st["messages"][ins].get("injected"))
        (inserted,) = self.typed()
        self.used = len(self.acts)
        self.ev("turn.result", "maps", text="long work done")
        self.ev("turn.stopped", "maps")
        (typed,) = self.typed()
        self.used = len(self.acts)
        kind, data = hub_hook.translate({"hook_event_name": "UserPromptSubmit",
                                         "prompt": inserted["text"] + "\n\n" + typed["text"]})
        self.assertEqual(data["marker"], ins)
        self.ev(kind, "maps", **data)
        self.ev("turn.result", "maps", text="noted: the deploy is paused, zone 7 waits for it")
        self.ev("turn.stopped", "maps")
        self.assertEqual(self.queue(), [sent[1]])   # tiles' letter was not in that input: it waits for its own turn
        self.turn(text="the zone 7 cache is cold: the deploy that warms it is paused, it warms after the deploy")
        (relay,) = [m for m in self.st["messages"].values() if m["session"] == "tiles" and m.get("relay")]
        self.assertIn(f"turn result on your {sent[1]}", relay["origin"])

    def test_a_line_put_back_mid_turn_holds_the_batch_until_a_marked_turn(self):
        # the line typed to a free session was not read before a turn of its own began (a background helper woke it):
        # the core put it back to the queue and the owner removed it, but it is still in stdin, read with the next input
        a = self.letter("letter a")
        self.ev("turn.started", "maps", marker=None, prompt_head="a background helper finished")
        b, c = self.letter("letter b", sender="tiles"), self.letter("letter c")
        self.ev("timer.fired", a, attempt=self.st["messages"][a]["attempt"], channel="core")
        self.assertEqual(self.state(a), "queued")
        self.assertIsNone(self.ev("message.cancel", a, **OWNER))
        self.used = len(self.acts)
        self.ev("turn.result", "maps", text="x")
        self.ev("turn.stopped", "maps")
        (typed,) = self.typed()
        self.assertEqual(typed["message"], b)
        self.assertNotIn(f"[hub:{c}", typed["text"])   # c is not glued behind a's line: it waits for its own turn
        self.turn()
        self.assertEqual(self.typed()[0]["message"], c)

    def test_a_line_given_up_holds_the_batch_until_a_marked_turn(self):
        a = self.letter("letter a")
        b, c = self.letter("letter b", sender="tiles"), self.letter("letter c")
        for _ in range(reducer.MAX_ATTEMPTS):
            self.ev("timer.fired", a, attempt=self.st["messages"][a]["attempt"], channel="core")
        self.assertEqual(self.state(a), "failed")
        (typed,) = self.typed()[-1:]
        self.assertEqual(typed["message"], b)
        self.assertNotIn(f"[hub:{c}", typed["text"])

    def test_a_long_queue_goes_in_parts(self):
        sent = self.busy_with_backlog(queuebatch.MAX + 5)
        self.turn()
        self.assertEqual(sum(self.state(m) == "delivered" for m in sent), queuebatch.MAX)
        self.turn()
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * len(sent))

    def test_the_whole_input_stays_under_what_every_engine_takes(self):
        # agy cuts one message at 192000 bytes without a word, and the riders stand at the end (hosts/agy.py)
        for head, part in ((90_000, 9_000), (60_000, 9_000), (93_000, 900), (10, 15_000)):   # Cyrillic: 2 bytes each
            with self.subTest(head=head, part=part):
                self.setUp()
                self.ev("turn.started", "maps", marker=None, prompt_head="long work")
                sent = [self.letter("\u0436" * head)] + [self.letter("\u0436" * part, sender="tiles") for _ in range(4)]
                self.ev("turn.stopped", "maps")
                while self.queue():
                    self.assertLess(len(self.typed()[-1]["text"].encode()), agy.MESSAGE_ROOM)
                    self.turn()
                self.assertEqual([self.state(m) for m in sent], ["delivered"] * 5)   # nothing lost, whatever the size

    def test_the_owners_words_that_come_while_a_batch_is_typed_go_next_and_alone(self):
        sent = self.busy_with_backlog(12)
        own = self.letter("stop that, look at zone 9", sender="owner")
        (typed,) = self.typed()
        self.assertNotIn(own, typed["text"])
        self.turn()
        (second,) = self.typed()                         # the two older letters: one input, not one turn each
        self.assertEqual(second["message"], sent[10])
        self.assertNotIn(own, second["text"])
        late = self.letter("one more letter")
        self.turn()
        (third,) = self.typed()
        self.assertEqual(third["message"], own)
        self.assertNotIn(late, third["text"])
        self.assertNotIn("batch", self.st["messages"][own])

    def test_a_core_restart_between_the_record_and_the_delivery_keeps_the_batch(self):
        sent = self.busy_with_backlog(4)
        self.st = json.loads(json.dumps(self.st))       # what the core reads back from state.json
        self.turn()
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * 4)
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.typed(), [])               # none is typed a second time

    def test_a_cut_turn_does_not_type_its_riders_again(self):
        sent = self.busy_with_backlog(3)
        (typed,) = self.typed()
        self.used = len(self.acts)
        kind, data = hub_hook.translate({"hook_event_name": "UserPromptSubmit", "prompt": typed["text"]})
        self.ev(kind, "maps", **data)
        self.ev("session.exited", "maps", code=1)       # the process died in the turn: it had read all of the input
        self.ev("session.started", "maps")
        self.assertEqual([self.state(m) for m in sent], ["delivered"] * 3)
        self.assertEqual([t["message"] for t in self.typed() if t["message"] in sent], [])

    def test_every_engine_types_the_batch_and_reads_it_back_whole(self):
        for model in ("opus", "codex/gpt-6.2-sol", "claude-agy", "opencode/zen/kimi"):
            with self.subTest(model=model):
                self.setUp()
                self.st["sessions"]["maps"]["model"] = model
                sent = self.busy_with_backlog(5)
                self.turn()
                self.assertEqual([self.state(m) for m in sent], ["delivered"] * 5)
                self.assertEqual(self.queue(), [])

    def test_the_hub_still_reads_one_at_a_time(self):
        self.ev("turn.started", "hub", marker=None, prompt_head="long work")
        sent = [self.letter(f"note {i}", to="hub") for i in range(3)]
        self.ev("turn.result", "hub", text="x")
        self.ev("turn.stopped", "hub")
        (typed,) = self.typed("hub")
        self.assertEqual(typed["message"], sent[0])
        self.assertNotIn(f"[hub:{sent[1]}", typed["text"])


class Executors(unittest.TestCase):
    """Replies of executors and the core's lessons notes: the stream a mini-hub gets."""
    setUp, ev, letter, typed, turn, queue, state = (Catchup.setUp, Catchup.ev, Catchup.letter, Catchup.typed,
                                                    Catchup.turn, Catchup.queue, Catchup.state)

    def executor(self, name, raiser="maps"):
        self.assertIsNone(self.ev("task.run_requested", name, task=f"part of the job: {name}", **by(raiser)))
        run = self.st["runs"][name]
        for type, entity, data in executors.events_for(self.st, name, run, cwd=f"/home/x/maps/{name}", worktree=None):
            self.assertIsNone(self.ev(type, entity, **data), (type, data))
        (d,) = [d for d in self.st["delegations"].values() if d["session"] == name]
        self.ev("session.started", name)
        return d

    def reply(self, d, text):
        """The executor's turn on its task: the result goes to maps as a "reply to task"."""
        self.ev("turn.started", d["session"], marker=d["message"], prompt_head="x")
        self.ev("turn.result", d["session"], text=text)
        self.ev("turn.stopped", d["session"])
        (mid,) = [k for k, m in self.st["messages"].items() if m.get("task") == d["id"] and m["session"] == "maps"]
        return mid

    def test_replies_of_one_task_ride_together_and_continue_it(self):
        self.ev("delegation.created", None, session="maps", for_session="geo", context="redraw the tiles", **by("geo"))
        parent = f"d{self.seq}"
        self.used = len(self.acts)
        self.ev("turn.started", "maps", marker=self.st["delegations"][parent]["message"], prompt_head="the task")
        kids = [self.executor(f"maps-{i}") for i in (1, 2)]   # subtasks of the task it is on
        self.ev("turn.result", "maps", text="two executors on it")
        self.ev("turn.stopped", "maps")
        while self.typed():   # the core's own notes after a closed task
            self.turn(text="noted")
        self.ev("turn.started", "maps", marker=None, prompt_head="a check of its own")
        replies = [self.reply(d, f"part {i} is done: the tiles of zone {i} are redrawn") for i, d in enumerate(kids)]
        self.ev("turn.result", "maps", text="x")
        self.ev("turn.stopped", "maps")
        self.used = 0
        (typed,) = self.typed()[-1:]
        self.assertEqual(typed["message"], replies[0])
        self.assertIn(f"\n[hub:{replies[1]}", typed["text"])
        before = len([m for m in self.st["messages"].values() if m["session"] == "geo" and m.get("task") == parent])
        self.turn(text="both parts are in: the tiles are redrawn in every zone")
        self.assertEqual([self.state(m) for m in replies], ["delivered"] * 2)
        # the turn continued the parent task: its result went to whoever set it
        after = [m for m in self.st["messages"].values() if m["session"] == "geo" and m.get("task") == parent]
        self.assertEqual(len(after), before + 1)

    def test_lessons_notes_ride_with_a_letter(self):
        self.ev("turn.started", "maps", marker=None, prompt_head="long work")
        a = self.letter("letter a")
        for n in ("maps-1", "maps-2"):
            reducer.new_message(self.st, f"m{self.seq}x5{n}", "maps", f"Executor {n} handed in its task and fell asleep.",
                                1000 + self.seq, origin=forms.ORIGIN_CORE, lessons_of=n)
        self.ev("turn.result", "maps", text="x")
        self.ev("turn.stopped", "maps")
        (typed,) = self.typed()
        self.assertEqual(typed["message"], a)
        self.turn()
        self.assertEqual(self.queue(), [])

    def test_a_letter_from_the_raiser_of_an_executor_keeps_its_own_turn(self):
        d = self.executor("maps-1")
        self.turn("maps-1", text="the first part is done, the tiles are redrawn")
        self.ev("turn.started", "maps-1", marker=None, prompt_head="long work")
        a = self.letter("a note from a neighbour", sender="geo", to="maps-1")
        b = self.letter("redo the second part too", sender="maps", to="maps-1")   # continues its task (_followup)
        self.ev("turn.result", "maps-1", text="x")
        self.ev("turn.stopped", "maps-1")
        (typed,) = self.typed("maps-1")
        self.assertEqual(typed["message"], a)
        self.assertNotIn(f"[hub:{b}", typed["text"])
        self.turn("maps-1", text="the note is read")
        self.turn("maps-1", text="the second part is redone as well, the tiles of zone 2")
        self.assertEqual(self.st["delegations"][d["id"]].get("reply"), "the second part is redone as well, the tiles of zone 2")


if __name__ == "__main__":
    unittest.main()
