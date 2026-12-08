"""A fork copy starts no work of its own (incident 08.12: a due schedule slot told the hub its session was gone, the hub raised an
executor and the executor wrote a real file outside the copy). Only what the owner asks for runs."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import sys
import tempfile
import unittest
from unittest import mock

import platforms
from core import daemon, reducer, schedule
from core.daemon import Hub
from hosts.streamjson import StreamHost

OWNER = {"channel": "cli", "owner": True}
COPY = {"of": "/live", "made": 1.0, "dry_schedule": True}


class Fold:
    def __init__(self, copy):
        self.st, self.seq, self.ts = reducer.empty(), 0, 1000.0
        if copy:
            self.st["copy"] = dict(COPY)

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        self.ts += 1
        self.st, acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": self.ts, "type": etype, "entity": entity,
                                                      "data": data})
        return why

    def hub_messages(self):
        return [m for m in self.st["messages"].values() if m.get("to") == "hub" or m.get("session") == "hub"]


def orphaned(copy):
    """A recurring job whose session is gone; its slot comes due."""
    f = Fold(copy)
    f.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
    f.ev("session.started", "hub")
    f.ev("session.requested", "digest", cwd="/d", session_id="s-d", **OWNER)
    f.ev("schedule.set", "weekly", session="digest", every="1d", prompt="do the weekly thing", **OWNER)
    f.st["sessions"]["digest"]["state"] = "removed"   # gone, as when its executor was removed
    return f


class Schedule(unittest.TestCase):
    def due(self, f):
        job = f.st["schedule"]["weekly"]
        slot = schedule.slot_due(job, f.ts + 3 * 86400, f.st["owner"]["tz"])
        f.ts += 3 * 86400
        return f.ev("schedule.due", "weekly", slot=slot or f.ts, channel="core", owner=False)

    def messages(self, f):
        return [m for m in f.st["messages"].values() if "gone" in str(m.get("text", ""))]

    def test_a_live_hub_is_told_its_job_has_no_session(self):   # the control: the old behaviour stays outside a copy
        f = orphaned(copy=False)
        self.due(f)
        self.assertTrue(self.messages(f), "the hub should hear of an orphaned job")

    def test_a_copy_hears_nothing(self):
        f = orphaned(copy=True)
        self.due(f)
        self.assertEqual(self.messages(f), [])


class Tick(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="copy-quiet-")
        self.addCleanup(platforms.current.rmtree, self.state)

    def hub(self, copy):
        host = StreamHost(self.state, claude=(sys.executable, "-c", "pass"))
        hub = Hub(self.state, host, registry_dir=os.path.join(self.state, "registry"))
        hub.start()
        self.addCleanup(hub.host.kill_server)
        if copy:
            hub.state["copy"] = dict(COPY)
        return hub

    def test_the_skipped_steps_do_not_run_in_a_copy_and_run_elsewhere(self):
        for copy in (True, False):
            hub = self.hub(copy)
            calls = []
            for name in sorted(daemon.COPY_SKIPS):
                def step(name=name):
                    calls.append(name)
                step.__name__ = name   # the tick knows a step by its name
                patch = mock.patch.object(hub, name, new=step)
                patch.start()
                self.addCleanup(patch.stop)
            hub.tick()
            self.assertEqual(sorted(calls), [] if copy else sorted(daemon.COPY_SKIPS), f"copy={copy}")

    def test_the_owners_steps_still_run_in_a_copy(self):
        hub = self.hub(True)
        ran = []
        def run_tasks():
            ran.append("run_tasks")

        def runs_tick():
            ran.append("runs_tick")
        with mock.patch.object(hub, "run_tasks", new=run_tasks), mock.patch.object(hub, "runs_tick", new=runs_tick):
            hub.tick()
        self.assertEqual(sorted(ran), ["run_tasks", "runs_tick"])

    def test_reminders_of_imported_tasks_and_job_terms_do_not_fire_in_a_copy(self):
        timers = [(0.0, "d646102", 1), (0.0, schedule.TIMER + "weekly", 0), (0.0, "m5", 1)]
        for copy, want in ((True, ["m5"]), (False, ["d646102", schedule.TIMER + "weekly", "m5"])):
            hub = self.hub(copy)
            fired = []
            with mock.patch.object(reducer, "pending_timers", return_value=timers), \
                    mock.patch.object(hub, "record", side_effect=lambda t, m, d=None, **k: fired.append(m) if t == "timer.fired" else None):
                hub.fire_timers()
            self.assertEqual(fired, want, f"copy={copy}")


if __name__ == "__main__":
    unittest.main()
