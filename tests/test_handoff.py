"""The hand-over of work when a session changes provider (core/handoff.py; design §8.6 rule 3, criterion 4)."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import tempfile
import unittest

import platforms
from core import engines, handoff, reducer, views

OWNER = {"channel": "cli", "owner": True}
MODELS = {"claude": "opus", "codex": "codex/gpt-6.2-sol", "agy": "agy/gemini-4-neon", "opencode": "opencode/deepseek/deepseek-v4-pro"}


class Summary(unittest.TestCase):
    def test_the_sizes_of_the_design(self):
        items = [("Owner", "q" * 3000), ("Assistant", "a" * 3000)] * 20
        got = handoff.summarize(items)
        self.assertLessEqual(len(got), handoff.LIMIT)
        lines = got.split("\n")
        self.assertTrue(all(len(x) <= handoff.ITEM + 20 for x in lines))   # one turn whole is cut at 2000
        whole = [x for x in lines if len(x) > handoff.HEAD + 20]
        self.assertLessEqual(sum(len(x) for x in whole), handoff.WHOLE + 60)   # the last turns whole: 8000 at most
        self.assertTrue(any(len(x) <= handoff.HEAD + 20 for x in lines))        # the older ones by their beginnings

    def test_the_newest_turn_is_whole_and_the_oldest_is_a_beginning(self):
        items = [("Owner", "first " + "x" * 500), ("Assistant", "last " + "y" * 500)] * 8
        got = handoff.summarize(items)
        self.assertTrue(got.endswith("y" * 500))
        self.assertIn("first xxxx", got.split("\n")[0])
        self.assertTrue(got.split("\n")[0].endswith("…"))

    def test_nothing_in_nothing_out(self):
        self.assertEqual(handoff.summarize([]), "")
        self.assertEqual(handoff.block([], "Claude", "Codex"), "")


class Journal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="handoff-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.path = os.path.join(self.dir, "journal.jsonl")
        self.seq = 0

    def add(self, type, entity, ts, **data):
        self.seq += 1
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"seq": self.seq, "ts": ts, "type": type, "entity": entity, "data": data},
                               separators=(",", ":"), ensure_ascii=False) + "\n")

    def talk(self):
        self.add("message.received", None, 10, to="maps", text="one", owner=True, channel="web")
        self.add("session.said", "maps", 11, text="answer one")
        self.add("message.received", None, 12, to="other", text="not mine", owner=True)
        self.add("session.said", "other", 13, text="not mine either")
        self.add("message.received", None, 14, to="maps", text="two", owner=True)
        self.add("session.said", "maps", 15, text="answer two")
        self.add("message.received", None, 16, to="maps", text="a task", sender="hub")

    def test_only_this_sessions_words_oldest_first(self):
        self.talk()
        self.assertEqual(handoff.collect(self.path, "maps"),
                         [("Owner", "one"), ("Assistant", "answer one"), ("Owner", "two"), ("Assistant", "answer two"),
                          ("Request", "a task")])

    def test_slash_commands_are_not_conversation(self):
        self.talk()
        self.add("message.received", None, 17, to="maps", text="/effort max", owner=True)
        self.assertNotIn("/effort max", [t for _, t in handoff.collect(self.path, "maps")])

    def test_only_what_the_engine_has_not_seen(self):
        self.talk()
        self.assertEqual([t for _, t in handoff.collect(self.path, "maps", since=13)], ["two", "answer two", "a task"])

    def test_a_missing_or_big_journal_is_read_from_its_end(self):
        self.assertEqual(handoff.collect(os.path.join(self.dir, "none"), "maps"), [])
        self.add("session.said", "maps", 1, text="the oldest")
        for i in range(400):
            self.add("session.said", "maps", 2 + i, text=f"turn {i} " + "z" * 300)
        got = handoff.collect(self.path, "maps", limit=2000)
        self.assertTrue(got[-1][1].startswith("turn 399"))
        self.assertLess(len(got), 12)   # it stopped at its limit, not at the start of the file

    def test_a_cut_turn_is_named(self):
        text = handoff.block([("Owner", "do it")], "Claude", "Codex", cut=True)
        self.assertIn("cut by a limit", text)
        self.assertIn("Claude", text)
        self.assertIn("Codex", text)
        self.assertNotIn("cut by a limit", handoff.block([("Owner", "do it")], "Claude", "Codex"))


class Fold:
    def __init__(self):
        self.st, self.seq = reducer.empty(), 0
        self.events = []
        self.ev("codex.host", None, on=True, channel="core")   # the hub has the Codex host: codex/<model> is accepted
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ev("session.requested", "maps", cwd="/m", session_id="s-m", **OWNER)
        self.ev("session.started", "maps")

    def ev(self, etype, entity=None, src=None, **data):
        self.seq += 1
        event = {"seq": self.seq, "ts": 100 + self.seq, "type": etype, "entity": entity, "data": data, **({"src": src} if src else {})}
        self.st, acts, why = reducer.reduce(self.st, event)
        if why is None:
            self.events.append(event)
        return acts, why

    def turn(self):
        self.ev("turn.started", "maps", marker=None)
        self.ev("turn.result", "maps", text="done", turns=1, is_error=False)
        self.ev("turn.stopped", "maps")

    def sess(self):
        return self.st["sessions"]["maps"]


class Debt(unittest.TestCase):
    def test_a_change_of_provider_owes_a_hand_over_and_a_change_inside_one_does_not(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        self.assertNotIn("owes_handoff", f.sess())                      # no model -> claude (the hub's default): the same engine
        f.ev("session.model_set", "maps", model="sonnet", **OWNER)
        self.assertNotIn("owes_handoff", f.sess())                      # claude -> claude
        f.ev("session.model_set", "maps", model=MODELS["agy"], **OWNER)
        self.assertEqual((f.sess()["owes_handoff"]["from"], f.sess()["owes_handoff"]["to"]), ("Claude", "Antigravity"))
        f.ev("session.model_set", "maps", model="agy/gemini-pro", **OWNER)
        self.assertEqual(f.sess()["owes_handoff"]["to"], "Antigravity")  # agy -> agy: the debt stands, it is the same one

    def test_the_cascade_owes_it_too(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.ev("session.switch_requested", "maps", model=MODELS["opencode"], **OWNER)
        self.assertEqual(f.sess()["owes_handoff"]["to"], "OpenCode")

    def test_a_return_starts_where_that_engine_stopped(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.turn()
        seen = f.sess()["seen_by"]["claude"]
        f.ev("session.model_set", "maps", model=MODELS["agy"], **OWNER)
        f.turn()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        self.assertEqual(f.sess()["owes_handoff"]["since"], seen)       # what claude has not seen: after its own last turn

    def test_a_turn_running_while_the_model_changes_is_the_old_engines(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.ev("turn.started", "maps", marker=None)
        f.ev("session.model_set", "maps", model=MODELS["agy"], **OWNER)
        f.ev("turn.result", "maps", text="done", turns=1, is_error=False)
        self.assertIn("claude", f.sess()["seen_by"])
        self.assertNotIn("agy", f.sess()["seen_by"])

    def test_only_the_core_pays_the_debt(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.ev("session.model_set", "maps", model=MODELS["agy"], **OWNER)
        _, why = f.ev("session.handoff", "maps", turns=1, **OWNER)
        self.assertIn("core", why or "")
        f.ev("session.handoff", "maps", src="core", turns=1)
        self.assertNotIn("owes_handoff", f.sess())


class Chain(unittest.TestCase):
    """A session goes through every ordered pair of the four providers: the first message to the new engine carries the account
    once, and a second message does not."""

    def run_pair(self, src, dst):
        f = Fold()
        d = tempfile.mkdtemp(prefix="handoff-pair-")
        self.addCleanup(platforms.current.rmtree, d)
        path = os.path.join(d, "journal.jsonl")
        with open(path, "w", encoding="utf-8") as j:
            for ts, type_, ent, data in ((1, "message.received", None, {"to": "maps", "text": "build the tile cache", "owner": True}),
                                         (2, "session.said", "maps", {"text": "started with the index"})):
                j.write(json.dumps({"seq": ts, "ts": ts, "type": type_, "entity": ent, "data": data}, separators=(",", ":")) + "\n")
        f.ev("session.model_set", "maps", model=MODELS[src], **OWNER)
        f.turn()
        f.ev("session.model_set", "maps", model=MODELS[dst], **OWNER)
        f.ev("message.received", None, to="maps", text="go on", **OWNER)
        mid = f"m{f.seq}"
        action = {"do": "type", "session": "maps", "message": mid, "text": "[hub:%s] go on" % mid}
        new, fact = handoff.attach(f.st, "maps", action, path)
        return f, new, fact

    def test_every_ordered_pair(self):
        for src in MODELS:
            for dst in MODELS:
                if src == dst:
                    continue
                f, new, fact = self.run_pair(src, dst)
                self.assertTrue(new["text"].startswith("[hub:"), (src, dst))
                self.assertIn("build the tile cache", new["text"], (src, dst))
                self.assertIn(engines.NAMES[dst], new["text"], (src, dst))
                self.assertEqual(fact["turns"], 1, (src, dst))
                f.ev("session.handoff", "maps", src="core", **fact)
                again, none = handoff.attach(f.st, "maps", {"do": "type", "session": "maps", "message": "m99", "text": "next"},
                                             os.devnull)
                self.assertIsNone(none, (src, dst))
                self.assertEqual(again["text"], "next", (src, dst))

    def test_no_debt_no_block(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        action = {"do": "type", "session": "maps", "message": "m1", "text": "hello"}
        self.assertEqual(handoff.attach(f.st, "maps", action, os.devnull), (action, None))

    def test_an_empty_past_pays_the_debt_without_a_block(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.ev("session.model_set", "maps", model=MODELS["codex"], **OWNER)
        action = {"do": "type", "session": "maps", "message": "m1", "text": "hello"}
        new, fact = handoff.attach(f.st, "maps", action, os.devnull)
        self.assertEqual((new["text"], fact["turns"]), ("hello", 0))

    def test_a_built_in_command_waits_for_a_real_message(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.ev("session.model_set", "maps", model=MODELS["codex"], **OWNER)
        f.st["messages"]["m1"] = {"id": "m1", "builtin": True, "text": "/compact"}
        action = {"do": "type", "session": "maps", "message": "m1", "text": "/compact"}
        self.assertEqual(handoff.attach(f.st, "maps", action, os.devnull), (action, None))

    def test_a_cut_turn_is_part_of_the_account(self):
        f, new, fact = self.run_pair("claude", "codex")
        f.sess()["limit_cut"] = {"ts": 1}
        action = {"do": "type", "session": "maps", "message": "m5", "text": "go on"}
        # the journal of this pair holds the first words
        d = tempfile.mkdtemp(prefix="handoff-cut-")
        self.addCleanup(platforms.current.rmtree, d)
        path = os.path.join(d, "j.jsonl")
        with open(path, "w") as j:
            j.write(json.dumps({"seq": 1, "ts": 1, "type": "session.said", "entity": "maps", "data": {"text": "half"}}, separators=(",", ":")) + "\n")
        got, _ = handoff.attach(f.st, "maps", action, path)
        self.assertIn("cut by a limit", got["text"])


class Feed(unittest.TestCase):
    def test_the_line_of_the_change_tells_the_turns_handed_over(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="opus", **OWNER)
        f.ev("session.model_set", "maps", model=MODELS["codex"], effort="high", **OWNER)
        f.ev("session.handoff", "maps", src="core", **{"from": "Claude", "to": "Codex", "turns": 12, "chars": 500})
        r = views.Reader()
        r.feed_all([{**e, "src": e.get("src")} for e in f.events])
        rows = [i for i in r.timelines["maps"] if i.get("code") == "switch"]
        self.assertTrue(rows[-1]["text"].startswith("→ Codex · gpt-6.2-sol · high"))
        self.assertTrue(rows[-1]["text"].endswith("turns: 12"), rows[-1]["text"])
        self.assertNotIn("turns", rows[0]["text"])


if __name__ == "__main__":
    unittest.main()
