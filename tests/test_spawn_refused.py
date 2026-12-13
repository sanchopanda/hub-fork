"""The host refused to start a session: its spawn raised (an engine that cannot take the session's set, a working copy
that cannot come back). No process ever existed, yet the observer saw none and wrote «process gone», and the core raised
it again; the hub's own session is raised without a limit, so it went on once a minute, and the page showed «process
gone, raising it again» with no reason. Now a refused spawn counts in the same MAX_RESTARTS for every session, the
hub's too: after it the session is failed with the host's words, said once in its feed. A new model or level, or an
explicit wake, tries the start once more."""
import tests  # noqa: F401
import os
import tempfile
import unittest

import platforms
from core import i18n, journal, views
from core.daemon import Hub
from core.machines import MAX_RESTARTS
from hosts.streamjson import StreamHost
from tests.fakes import exe

VERSION = "print('2.1.300 (Claude Code)')\n"
WHY = "Antigravity: session-specific MCP is not supported safely"


class SpawnRefused(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="refused-")
        self.addCleanup(platforms.current.rmtree, self.root)
        self.state = os.path.join(self.root, "state")
        os.makedirs(self.state)
        claude = os.path.join(self.root, "bin", "claude")
        os.makedirs(os.path.dirname(claude))
        if os.name == "nt":
            open(claude + ".exe", "w").close()
            claude += ".exe"
        else:
            exe.script(claude, VERSION)
        self.now = [1_000_000.0]
        self.host = StreamHost(self.state, claude=(claude,))
        self.refuse = True
        self.tries = []

        def spawn(name, **kw):
            self.tries.append(name)
            if self.refuse:
                if self.refuse is not True:
                    self.refuse -= 1
                raise RuntimeError(WHY)
            return "spawned"
        self.host.spawn = spawn
        self.host.info = lambda name: None     # never a process: the refusal left none, and the stand-in starts none
        self.host.alive = lambda name: False
        self.hub = Hub(self.state, self.host, registry_dir=os.path.join(self.root, "reg"), clock=lambda: self.now[0])

    def events(self, kind):
        return [e for e in journal.read(self.hub.journal.path) if e["type"] == kind]

    def passes(self, n, step=5):
        for _ in range(n):
            self.now[0] += step
            self.hub.observe()
            self.hub.run_delayed()

    def request(self, name, **extra):
        self.hub.record("session.requested", name, {"cwd": self.root, "session_id": f"s-{name}", "channel": "cli",
                                                    "owner": True, **extra})

    def check_stops(self, name):
        self.request(name, **({"kind": "hub"} if name == "hub-core" else {}))
        self.passes(120)   # ten minutes of ticks
        sess = self.hub.state["sessions"][name]
        self.assertEqual(sess["state"], "failed")
        self.assertLessEqual(len(self.tries), MAX_RESTARTS + 1)
        self.assertIn(WHY, sess["spawn_error"]["error"])
        self.assertEqual({e["data"]["why"] for e in self.events("session.exited")}, {"spawn refused"})
        return sess

    def test_the_hubs_own_session_stops_after_its_restarts(self):
        self.check_stops("hub-core")

    def test_the_core_does_not_open_a_refused_hub_anew(self):
        # a failed hub is opened anew with a new conversation (ensure_hub): not one the host refused to start — that would
        # drop the owner's model and the work, and with a host that refuses any launch it would loop again
        sess = self.check_stops("hub-core")
        self.hub.config["hub"] = {"enabled": True, "name": "hub-core", "cwd": self.root}
        self.hub.settings_known = True
        self.hub.ensure_hub()
        self.assertEqual(self.hub.state["sessions"]["hub-core"]["session_id"], sess["session_id"])
        self.assertEqual(self.hub.state["sessions"]["hub-core"]["state"], "failed")

    def test_a_work_session_stops_with_the_reason(self):
        self.check_stops("w")

    def test_the_reason_is_said_once_in_the_feed(self):
        self.check_stops("hub-core")
        r = views.Reader()
        r.feed_all(journal.read(self.hub.journal.path))
        rows = [it["text"] for it in r.timeline("hub-core")["items"] if it["kind"] == "sys"]
        said = [t for t in rows if WHY in t]
        self.assertEqual(len(said), 1, rows)
        self.assertNotIn(i18n.t("core.views.sys.exited"), rows)   # no «process gone» for a process that never was

    def test_a_new_model_tries_again(self):
        self.check_stops("hub-core")
        self.tries.clear()
        self.refuse = False
        self.hub.record("session.model_set", "hub-core", {"model": "sonnet", "channel": "web", "owner": True})
        self.passes(3)
        sess = self.hub.state["sessions"]["hub-core"]
        self.assertEqual(self.tries, ["hub-core"])
        self.assertEqual(sess["state"], "starting")
        self.assertNotIn("spawn_error", sess)

    def test_a_wake_tries_once_more_and_a_new_refusal_stops_again(self):
        self.check_stops("w")
        self.tries.clear()
        self.hub.record("session.wake_requested", "w", {"channel": "web", "owner": True})
        self.passes(60)
        self.assertEqual(self.tries, ["w"])   # one try: the host still refuses
        self.assertEqual(self.hub.state["sessions"]["w"]["state"], "failed")

    def test_another_session_does_not_wake_it(self):
        self.check_stops("w")
        self.request("other")
        self.tries.clear()
        rejected = len(self.events("core.rejected"))
        self.hub.record("session.wake_requested", "w", {"channel": "session", "sender": "other", "owner": False})
        self.assertEqual(len(self.events("core.rejected")), rejected + 1)
        self.assertEqual(self.hub.state["sessions"]["w"]["state"], "failed")

    def test_a_started_session_forgets_the_refusal(self):
        self.refuse = 1   # only the first start is refused
        self.request("w")
        self.passes(3)
        self.hub.record("session.started", "w", {"session_id": "s-w"})
        sess = self.hub.state["sessions"]["w"]
        self.assertEqual(sess["state"], "idle")
        self.assertNotIn("spawn_error", sess)


if __name__ == "__main__":
    unittest.main()
