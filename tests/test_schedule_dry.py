"""Dry schedule runs in an imported fork copy: slots count once, neither commands nor pre-checks nor session wakes run."""
import tests  # noqa: F401 — hide the machine's settings
import os
import tempfile
import unittest
from unittest import mock

import platforms
from core import daemon, journal, reducer, schedule, views
from modules.scheduler.clock import Clock

OWNER = {"channel": "cli", "owner": True}


class DrySchedule(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="sched-dry-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.now = 10_000.0
        self.j = journal.Journal(os.path.join(self.dir, "journal.jsonl"))
        self.j.append("session.requested", "hub", {"cwd": "/h", "session_id": "s-hub", "kind": "hub", **OWNER}, ts=self.now)
        self.j.append("session.requested", "devops", {"cwd": "/k", "session_id": "s-dev", "role": "agent", **OWNER}, ts=self.now)
        self.j.append("session.started", "hub", {}, ts=self.now)
        self.j.append("session.started", "devops", {}, ts=self.now)
        self.j.append("schedule.set", "cmd", {"every": "5m", "command": "echo hi", **OWNER}, ts=self.now)
        self.j.append("schedule.set", "ask", {"session": "devops", "every": "5m", "prompt": "check CI",
                                              "check": "exit 3", **OWNER}, ts=self.now)

    def _mark_copy(self):
        st = journal.load_state(self.dir)
        st["copy"] = {"of": "/live", "made": self.now, "dry_schedule": True}
        ev = self.j.append(
            "core.snapshot", None,
            {"why": "fork-copy", "state": {k: v for k, v in st.items() if not k.startswith("_") and k != "seq"}},
            ts=self.now + 1,
        )
        st["seq"] = ev["seq"]
        journal.save_state(self.dir, st)

    def _fold(self, kind, entity, data, ts):
        st = journal.load_state(self.dir)
        ev = self.j.event(kind, entity, data, ts=ts)
        st, _, why = reducer.reduce(st, ev)
        if why is not None:
            rej = self.j.event("core.rejected", entity, {"of": ev["seq"], "type": kind, "why": str(why)}, ts=ts)
            self.j.write(ev, rej)
            return st, why
        self.j.write(ev)
        journal.save_state(self.dir, st)
        return st, None

    def test_due_in_dry_copy_neither_runs_command_nor_wakes_session(self):
        self._mark_copy()
        slot = self.now + 300
        self._fold("schedule.due", "cmd", {"slot": slot}, slot + 1)
        st, why = self._fold("schedule.due", "ask", {"slot": slot}, slot + 2)
        self.assertIsNone(why)
        self.assertIsNone(st["schedule"]["cmd"].get("run_slot"))
        self.assertEqual(st["schedule"]["cmd"].get("runs", 0), 0)
        self.assertEqual(st["schedule"]["cmd"]["dry_runs"], 1)
        self.assertEqual(st["schedule"]["ask"]["dry_runs"], 1)
        self.assertFalse([m for m in st["messages"].values() if m.get("schedule") == "ask"])

    def test_dry_slot_counts_once(self):
        self._mark_copy()
        slot = self.now + 300
        self._fold("schedule.due", "cmd", {"slot": slot}, slot + 1)
        st, why = self._fold("schedule.due", "cmd", {"slot": slot}, slot + 2)
        self.assertIsNotNone(why)
        self.assertEqual(st["schedule"]["cmd"]["dry_runs"], 1)

    def test_without_copy_mark_due_fires_as_before(self):
        slot = self.now + 300
        self._fold("schedule.due", "cmd", {"slot": slot}, slot + 1)
        st, why = self._fold("schedule.due", "ask", {"slot": slot}, slot + 2)
        self.assertIsNone(why)
        self.assertEqual(st["schedule"]["cmd"]["run_slot"], slot)
        self.assertEqual(st["schedule"]["cmd"]["runs"], 1)
        self.assertEqual(len([m for m in st["messages"].values() if m.get("schedule") == "ask"]), 1)

    def test_state_text_shows_dry_runs(self):
        self._mark_copy()
        slot = self.now + 300
        st, _ = self._fold("schedule.due", "cmd", {"slot": slot}, slot + 1)
        job = st["schedule"]["cmd"]
        self.assertIn("dry runs: 1", schedule.state_text(job, slot + 10, "UTC", lang="en"))
        self.assertIn("1", schedule.state_text(job, slot + 10, "UTC", lang="ru"))

    def test_schedule_view_carries_dry_fields(self):
        self._mark_copy()
        slot = self.now + 300
        st, _ = self._fold("schedule.due", "cmd", {"slot": slot}, slot + 1)
        job = st["schedule"]["cmd"]
        row = next(r for r in views.schedule_view(st, now=slot + 10) if r["id"] == "cmd")
        self.assertEqual((row["dry_runs"], row["dry_last"]), (1, job["dry_last"]))

    def test_clock_in_dry_copy_skips_the_precheck(self):
        self._mark_copy()
        slot = self.now + 300
        alive = os.path.join(self.dir, daemon.ALIVE)
        with open(alive, "w", encoding="utf-8") as f:
            f.write("ok")
        os.utime(alive, (slot + 1, slot + 1))
        clk = Clock(self.dir, clock=lambda: slot + 1)
        with mock.patch.object(clk, "check") as mocked_check, mock.patch.object(clk, "put") as mocked_put:
            clk.step()
        mocked_check.assert_not_called()
        calls = [c.args for c in mocked_put.call_args_list if c.args[:2] == ("schedule.due", "ask")]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][2], {"slot": slot})


if __name__ == "__main__":
    unittest.main()
