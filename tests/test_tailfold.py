"""A reader of the state file folds the journal's tail without a copy of the whole state (core/tailfold.py): each `hub`
command copied it for the last event alone, whose refusal the next line does not tell yet (0.16 s of a 64 MB state). When
the fold does refuse that event, the state it left half changed is dropped and the file is read again, with a copy, as
before: the state comes out the same either way."""
import tests  # noqa: F401 — ignore this machine's settings
import json
import os
import tempfile
import unittest
from unittest import mock

import platforms
from core import journal, reducer

OWN = {"channel": "cli", "owner": True}


class TailFold(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tailfold-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.path = os.path.join(self.dir, "journal.jsonl")
        self.j = journal.Journal(self.path)
        for name in ("maps", "tiles"):
            self.j.append("session.requested", name, {"cwd": "/home/x/" + name, "session_id": "s-" + name, **OWN})
            self.j.append("session.started", name, {"session_id": "s-" + name})
        journal.save_state(self.dir, reducer.replay(journal.read(self.path)))
        self.message("maps", "hello")

    def message(self, to, text):
        return self.j.append("message.received", None, {"to": to, "text": text, "sender": "tiles", "channel": "cli"})

    def load(self):
        """load_state, how many times it copied the whole state and how many times it read the state file."""
        copies, reads = [0], [0]
        copy_state, read_state_file = reducer.copy_state, journal.read_state_file

        def counted(o):
            copies[0] += type(o) is dict and "sessions" in o and "seq" in o
            return copy_state(o)

        def read(state_dir):
            reads[0] += 1
            return read_state_file(state_dir)
        with mock.patch.object(reducer, "copy_state", counted), mock.patch.object(journal, "read_state_file", read):
            state = journal.load_state(self.dir)
        return state, copies[0], reads[0]

    def before(self):
        """The state as the earlier load_state made it: every event of the tail, the last one on a copy."""
        snap = journal.read_state_file(self.dir)
        state = reducer.loaded({**reducer.empty(), **snap["state"]})
        state["seq"] = snap["seq"]
        with open(self.path, "rb") as f:
            f.seek(snap["offset"])
            tail = [json.loads(x) for x in f.read().split(b"\n") if x.strip()]
        return reducer.fold(state, tail)

    def same(self, copies, reads):
        """The state is the earlier one, made with so many copies and reads; -> the state."""
        want = self.before()
        state, n, r = self.load()
        self.assertEqual(state, want)
        self.assertEqual((n, r), (copies, reads))
        return state

    def failing(self, err):
        """The fold changes the state and then fails, on a "bad" message."""
        real = reducer._apply

        def apply(st, ev, actions):
            if (ev.get("data") or {}).get("text") != "bad":
                return real(st, ev, actions)
            st["sessions"]["maps"]["state"] = "busy"
            st["messages"].clear()
            st["junk"] = 1
            raise err
        return mock.patch.object(reducer, "_apply", apply)

    def test_an_accepted_last_event_is_folded_without_a_copy(self):
        ev = self.message("tiles", "again")
        state = self.same(copies=0, reads=1)
        self.assertEqual(state["seq"], ev["seq"])
        self.assertEqual([m["text"] for m in state["messages"].values()], ["hello", "again"])

    def test_nothing_after_the_state_file(self):
        with open(self.path, "rb+") as f:
            f.truncate(journal.read_state_file(self.dir)["offset"])
        self.same(copies=0, reads=1)

    def test_a_refused_last_event_leaves_no_trace(self):
        ev = self.message("maps", "bad")
        for err in (reducer.Rejected("no"), KeyError("broken")):
            with self.subTest(err=err), self.failing(err):
                state = self.same(copies=2, reads=2)
                self.assertEqual(state["seq"], ev["seq"])
                self.assertNotIn("junk", state)
                self.assertEqual([m["text"] for m in state["messages"].values()], ["hello"])
                self.assertNotEqual(state["sessions"]["maps"]["state"], "busy")

    def test_a_real_refusal(self):
        self.j.append("session.requested", "maps", {"cwd": "/home/x/m", "session_id": "s-2", **OWN})   # the name is taken
        self.same(copies=2, reads=2)

    def test_a_refusal_known_from_the_journal_reads_the_file_once(self):
        ev = self.j.event("message.received", None, {"to": "maps", "text": "bad", **OWN})
        rej = {**self.j.event("core.rejected", None, {"of": ev["seq"], "why": "no"}), "seq": ev["seq"] + 1}
        self.j.write(ev, rej)
        self.same(copies=0, reads=1)
        with open(self.path, "rb") as f:
            whole = f.read()
        with open(self.path, "wb") as f:   # the reader came between the two lines of the record
            f.write(whole[:whole[:-1].rindex(b"\n") + 1])
        state = self.same(copies=0, reads=1)
        self.assertEqual(state["seq"], ev["seq"])

    def test_a_refusal_inside_the_tail_reads_the_file_once(self):
        self.message("maps", "bad")
        self.message("maps", "after")
        with self.failing(reducer.Rejected("no")):
            self.same(copies=0, reads=1)

    def test_the_state_file_gone_between_the_two_loads(self):
        # the refused load reads again, the file is gone: the whole journal is folded, as before
        self.message("maps", "bad")
        real, reads = journal.read_state_file, [0]

        def once(state_dir):
            reads[0] += 1
            if reads[0] > 1:
                raise FileNotFoundError(state_dir)
            return real(state_dir)
        with self.failing(reducer.Rejected("no")):
            want = reducer.replay(journal.read(self.path))
            with mock.patch.object(journal, "read_state_file", once):
                self.assertEqual(journal.load_state(self.dir), want)
        self.assertEqual(reads[0], 2)

    def test_the_state_at_a_place_folds_without_a_copy_too(self):
        ev = self.message("tiles", "again")
        with mock.patch.object(reducer, "copy_state", side_effect=AssertionError("a copy of the state")):
            self.assertEqual(journal.state_at(self.dir, ev["seq"])["seq"], ev["seq"])
        self.message("maps", "bad")
        with self.failing(reducer.Rejected("no")):
            self.assertEqual(journal.state_at(self.dir, None), self.before())

    def test_the_state_file_is_read_as_utf8(self):
        name = "".join(map(chr, (0x3B1, 0x3B2, 0x2028, 0x1F5FA)))
        self.message("maps", name)
        journal.save_state(self.dir, reducer.replay(journal.read(self.path)))
        self.assertIn(name, [m["text"] for m in journal.read_state_file(self.dir)["state"]["messages"].values()])
        with open(os.path.join(self.dir, journal.STATE_FILE), "ab") as f:
            f.write(b"\xff")
        with self.assertRaises(ValueError):
            journal.read_state_file(self.dir)
        self.assertIn(name, [m["text"] for m in journal.load_state(self.dir)["messages"].values()])   # the whole journal


if __name__ == "__main__":
    unittest.main()
