"""The rules of a project go into the instructions of every session that works in it (core/projects.py; design §8.5)."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import tempfile
import unittest
from unittest import mock

import platforms
from core import executors, projects, reducer

OWNER = {"channel": "cli", "owner": True}


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Fold:
    def __init__(self):
        self.st, self.seq = reducer.empty(), 0
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        for name in ("dir-a", "dir-b"):
            self.ev("session.requested", name, cwd=f"/w/{name}", session_id=f"s-{name}", **OWNER)
            self.ev("session.started", name)
            self.ev("task.backlog", name, slug=name, **OWNER)
        self.ev("project.created", None, slug="paper", name="Paper trading", **OWNER)
        self.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER)

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        self.st, acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": 100 + self.seq, "type": etype, "entity": entity,
                                                      "data": data})
        self.acts = acts
        return why

    def executor(self, name, up):
        self.ev("task.run_requested", name, task="work", **by(up))
        for etype, entity, data in executors.events_for(self.st, name, self.st["runs"][name], cwd=f"/w/{name}", worktree=None):
            self.ev(etype, entity, **data)

    def spawn_of(self, name):
        return reducer.spawn_action(self.st["sessions"][name], st=self.st)


class Launch(unittest.TestCase):
    def test_a_direction_in_a_project_and_its_executor_launch_with_the_project(self):
        f = Fold()
        f.executor("ex1", "dir-a")
        self.assertEqual(f.spawn_of("dir-a")["in_project"], "paper")
        self.assertEqual(f.spawn_of("ex1")["in_project"], "paper")

    def test_nobody_else_does(self):
        f = Fold()
        f.executor("ex2", "dir-b")
        for name in ("dir-b", "ex2", "hub"):
            self.assertNotIn("in_project", f.spawn_of(name), name)

    def test_leaving_the_project_takes_the_rules_away_at_the_next_launch(self):
        f = Fold()
        f.ev("direction.moved", None, direction="dir-a", project=None, **OWNER)
        self.assertNotIn("in_project", f.spawn_of("dir-a"))


class Prompt(unittest.TestCase):
    """The host puts the text it is given into the suffix of the instructions."""

    def spawn(self, **kw):
        from core import catalog
        from hosts.streamjson import StreamHost
        state = tempfile.mkdtemp(prefix="projrules-host-")
        self.addCleanup(platforms.current.rmtree, state)
        h = StreamHost(state, claude=("claude",))
        h.fresh_prompt = False
        h.tool_flags = lambda **k: catalog.launch_flags(catalog={}, cfg=catalog.load_config(state), state_dir=state, **k)
        got = {}

        class P:
            stdout, stdin, pid = iter(()), None, 1

            def poll(self):
                return None

        def popen(cmd, **k):
            got["cmd"] = cmd
            return P()
        cwd = os.path.join(state, "w")
        os.makedirs(cwd)
        with mock.patch("subprocess.Popen", popen), mock.patch("platforms.current.session_tree", lambda p: None), \
                mock.patch("threading.Thread"):
            self.assertEqual(h.spawn("maps", "sid", cwd=cwd, **kw), "spawned")
        with open(got["cmd"][got["cmd"].index("--append-system-prompt-file") + 1], encoding="utf-8") as f:
            return f.read()

    def test_the_rules_are_in_the_instructions(self):
        text = projects.RULES_HEAD.format(name="Paper trading") + "Answer briefly."
        self.assertIn("The rules of the project Paper trading", self.spawn(project_rules=text))
        self.assertIn("Answer briefly.", self.spawn(project_rules=text))

    def test_no_rules_no_block(self):
        self.assertNotIn("The rules of the project", self.spawn())


class Daemon(unittest.TestCase):
    """hubd reads the file at every launch, so an edit reaches the next one without a restart."""

    def test_the_daemon_adds_the_file_text_with_the_projects_name(self):
        from core.daemon import Hub
        d = tempfile.mkdtemp(prefix="projrules-daemon-")
        self.addCleanup(platforms.current.rmtree, d)
        seen = []

        class Host:
            def spawn(self, name, **kw):
                seen.append(kw)
                return "spawned"

            def __getattr__(self, attr):
                return lambda *a, **k: None
        hub = Hub(d, Host())
        hub.state = reducer.empty()
        hub.state["projects"] = {"paper": {"slug": "paper", "name": "Paper trading"}}
        os.makedirs(os.path.dirname(projects.rules_path(d, "paper")))
        with open(projects.rules_path(d, "paper"), "w", encoding="utf-8") as f:
            f.write("Never touch main.")
        hub.execute({"do": "spawn", "session": "dir-a", "session_id": "s", "in_project": "paper", "cwd": d})
        self.assertIn("The rules of the project Paper trading", seen[-1]["project_rules"])
        self.assertIn("Never touch main.", seen[-1]["project_rules"])
        self.assertNotIn("in_project", seen[-1])
        with open(projects.rules_path(d, "paper"), "w", encoding="utf-8") as f:
            f.write("Changed.")
        hub.execute({"do": "spawn", "session": "dir-a", "session_id": "s", "in_project": "paper", "cwd": d})
        self.assertIn("Changed.", seen[-1]["project_rules"])
        os.unlink(projects.rules_path(d, "paper"))
        hub.execute({"do": "spawn", "session": "dir-a", "session_id": "s", "in_project": "paper", "cwd": d})
        self.assertNotIn("project_rules", seen[-1])


if __name__ == "__main__":
    unittest.main()
