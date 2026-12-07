"""Manual run of one scheduled job (`hub schedule run <id> [--anyway]`), with live-hub path guarding in a fork copy."""
import tests  # noqa: F401 — hide the machine's settings
import os
import subprocess
import sys
import tempfile
import unittest

import platforms
from core import journal, reducer, schedule, spool
from modules.scheduler.clock import Clock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HUB = os.path.join(REPO, "bin", "hub")
OWNER = {"channel": "cli", "owner": True}


class ScheduleRunNow(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="sched-run-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.now = 20_000.0
        self.last_ts = self.now
        self.j = journal.Journal(os.path.join(self.dir, "journal.jsonl"))
        self.j.append("session.requested", "hub", {"cwd": "/h", "session_id": "s-hub", "kind": "hub", **OWNER}, ts=self.now)
        self.j.append("session.requested", "devops", {"cwd": "/k", "session_id": "s-dev", "role": "agent", **OWNER}, ts=self.now)
        self.j.append("session.started", "hub", {}, ts=self.now)
        self.j.append("session.started", "devops", {}, ts=self.now)
        self.j.append("schedule.set", "cmd", {"every": "5m", "command": "echo hi", **OWNER}, ts=self.now)
        self.j.append("schedule.set", "ask", {"session": "devops", "every": "5m", "prompt": "check CI", **OWNER}, ts=self.now)
        st = journal.load_state(self.dir)
        st["copy"] = {"of": "/live/.hub-personal", "made": self.now, "dry_schedule": True}
        ev = self.j.append(
            "core.snapshot", None,
            {"why": "fork-copy", "state": {k: v for k, v in st.items() if not k.startswith("_") and k != "seq"}},
            ts=self.now + 1,
        )
        st["seq"] = ev["seq"]
        journal.save_state(self.dir, st)

    def fold(self, kind, entity, data, ts=None):
        self.last_ts = (self.last_ts + 10.7) if ts is None else ts
        st = journal.load_state(self.dir)
        ev = self.j.event(kind, entity, data, ts=self.last_ts)
        st, _, why = reducer.reduce(st, ev)
        self.last_why = why
        if why is not None:
            rej = self.j.event("core.rejected", entity, {"of": ev["seq"], "type": kind, "why": str(why)}, ts=self.last_ts)
            self.j.write(ev, rej)
            return st
        self.j.write(ev)
        journal.save_state(self.dir, st)
        return st

    def test_run_now_command_sets_run_slot_even_in_dry_copy(self):
        st = self.fold("schedule.run_now", "cmd", OWNER)
        self.assertIsNone(self.last_why)
        self.assertEqual(st["schedule"]["cmd"]["run_slot"], int(self.last_ts))
        self.assertEqual(st["schedule"]["cmd"]["runs"], 1)

    def test_run_now_prompt_wakes_session_once(self):
        st = self.fold("schedule.run_now", "ask", OWNER)
        self.assertIsNone(self.last_why)
        self.assertEqual(len([m for m in st["messages"].values() if m.get("schedule") == "ask"]), 1)

    def test_run_now_keeps_last_slot(self):
        slot = self.now + 300
        st = self.fold("schedule.due", "cmd", {"slot": slot}, ts=slot + 1)
        self.assertEqual(st["schedule"]["cmd"]["last_slot"], slot)
        st = self.fold("schedule.run_now", "cmd", OWNER, ts=slot + 20)
        self.assertIsNone(self.last_why)
        self.assertEqual(st["schedule"]["cmd"]["last_slot"], slot)

    def test_run_now_refused_for_a_session(self):
        st = self.fold("schedule.run_now", "cmd", {"channel": "cli", "session": "devops"})
        self.assertIsNotNone(self.last_why)
        self.assertIsNone(st["schedule"]["cmd"].get("run_slot"))
        st = self.fold("schedule.run_now", "cmd", {"channel": "session", "owner": False, "sender": "devops"})
        self.assertIsNotNone(self.last_why)
        self.assertIsNone(st["schedule"]["cmd"].get("run_slot"))

    def test_run_now_refused_for_removed_job(self):
        self.fold("schedule.remove_requested", "cmd", OWNER)
        st = self.fold("schedule.run_now", "cmd", OWNER)
        self.assertIsNotNone(self.last_why)
        self.assertIsNone(st["schedule"]["cmd"].get("run_slot"))

    def test_live_refs_finds_all_three_forms(self):
        job = {"command": "$HOME/.hub-x/a.sh; ~/.hub-x/b.sh", "check": "/h/.hub-x/c.sh", "prompt": "see /tmp"}
        self.assertEqual(schedule.live_refs(job, "/h/.hub-x", "/h"),
                         ["$HOME/.hub-x/a.sh", "~/.hub-x/b.sh", "/h/.hub-x/c.sh"])

    def test_scheduled_command_env_points_hub_at_the_copy(self):
        st = journal.load_state(self.dir)
        job = st["schedule"]["cmd"]
        env = Clock(self.dir).env(job)
        self.assertEqual(env["HUB_STATE_DIR"], self.dir)
        self.assertTrue(env["PATH"].startswith(os.path.join(REPO, "bin") + os.pathsep))

    def test_cli_guards_live_paths_in_copy_unless_anyway(self):
        self.fold("schedule.set", "live-job", {"every": "5m", "command": "/live/.hub-personal/deploy/go.sh", **OWNER})
        env = {**os.environ, "HUB_STATE_DIR": self.dir, "HUB_CLI_WAIT": "0", "HUB_LANG": "en", "PYTHONUTF8": "1"}
        env.pop("HUB_SESSION", None)
        r = subprocess.run([sys.executable, HUB, "schedule", "run", "live-job"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("/live/.hub-personal/deploy/go.sh", r.stderr + r.stdout)
        self.assertEqual(spool.take(os.path.join(self.dir, "spool")), [])

        r2 = subprocess.run([sys.executable, HUB, "schedule", "run", "live-job", "--anyway"], env=env,
                            capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        evs = [ev for _, ev in spool.take(os.path.join(self.dir, "spool"))]
        self.assertEqual([e["type"] for e in evs], ["schedule.run_now"])
        self.assertEqual(evs[0]["entity"], "live-job")


if __name__ == "__main__":
    unittest.main()
