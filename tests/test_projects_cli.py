"""`hub project …` and `hub direction move` (core/projectcli.py, bin/hub): the words become the facts, the read commands print."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import subprocess
import sys
import tempfile
import unittest

import platforms
from core import journal, projectcli, spool

BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "hub")
OWN = {"channel": "cli", "owner": True}


class Cli(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="proj-cli-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.cfg = os.path.join(self.state, "hub.json")
        self.j = journal.Journal(os.path.join(self.state, "journal.jsonl"))
        self.j.append("session.requested", "hub", {"cwd": "/h", "session_id": "s-h", "kind": "hub", **OWN})
        self.j.append("session.requested", "dir-a", {"cwd": "/w", "session_id": "s-a", **OWN})
        self.j.append("task.backlog", "dir-a", {"slug": "dir-a", **OWN})

    def hub(self, *args, me=None):
        env = {k: v for k, v in os.environ.items() if k != "HUB_SESSION"}
        env.update(HUB_STATE_DIR=self.state, HUB_CLI_WAIT="0", HUB_CONFIG=self.cfg)
        if me:
            env["HUB_SESSION"] = me
        r = subprocess.run([sys.executable, BIN, *args], env=env, capture_output=True, text=True)
        taken = spool.take(os.path.join(self.state, "spool"))
        for path, _ in taken:   # only what was taken: the next command's mailbox starts empty
            os.unlink(path)
        return r, [ev for _, ev in taken]

    def fact(self, *args):
        r, evs = self.hub(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (ev,) = evs
        return ev

    def test_new_sends_the_fact_with_name_and_repositories(self):
        ev = self.fact("project", "new", "paper", "--name", "Paper trading", "--repo", "/code/a", "--repo", "/code/b")
        self.assertEqual((ev["type"], ev["data"]["slug"], ev["data"]["name"], ev["data"]["repos"]),
                         ("project.created", "paper", "Paper trading", ["/code/a", "/code/b"]))
        ev = self.fact("project", "new", "bare")
        self.assertNotIn("name", ev["data"])
        self.assertNotIn("repos", ev["data"])

    def test_rename_sends_the_whole_rest_as_the_name(self):
        ev = self.fact("project", "rename", "paper", "Paper", "trading")
        self.assertEqual((ev["type"], ev["data"]["slug"], ev["data"]["name"]), ("project.renamed", "paper", "Paper trading"))

    def test_archive_and_back_send_the_facts(self):
        for sub, kind in (("archive", "project.archived"), ("unarchive", "project.unarchived")):
            ev = self.fact("project", sub, "paper")
            self.assertEqual((ev["type"], ev["data"]["slug"]), (kind, "paper"))

    def test_move_into_a_project_and_out(self):
        ev = self.fact("direction", "move", "dir-a", "--project", "paper")
        self.assertEqual((ev["type"], ev["data"]["direction"], ev["data"]["project"]), ("direction.moved", "dir-a", "paper"))
        ev = self.fact("direction", "move", "dir-a", "--none")
        self.assertIsNone(ev["data"]["project"])
        for bad in (("direction", "move", "dir-a"), ("direction", "move", "dir-a", "--none", "--project", "x")):
            r, evs = self.hub(*bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertEqual(evs, [], bad)

    def test_model_sends_the_cascade_fact(self):
        ev = self.fact("project", "model", "paper", "agy/gemini-4-neon", "--effort", "low", "--pinned", "keep")
        self.assertEqual((ev["type"], ev["data"]["slug"], ev["data"]["model"], ev["data"]["effort"], ev["data"]["decisions"]),
                         ("project.switch_requested", "paper", "agy/gemini-4-neon", "low", {"*": "keep"}))
        r, evs = self.hub("project", "model", "paper")
        self.assertNotEqual(r.returncode, 0)
        r, evs = self.hub("project", "model", "paper", "opus", "--pinned", "maybe")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(evs, [])

    def test_the_slug_move_is_not_a_direction_name(self):
        from modules.directions import direction
        self.assertIn("move", direction.RESERVED)

    def make(self):
        for etype, data in (("project.created", {"slug": "paper", "name": "Paper", "repos": ["/code/a"]}),
                            ("project.created", {"slug": "gone", "name": "Gone"}),
                            ("project.archived", {"slug": "gone"}),
                            ("direction.moved", {"direction": "dir-a", "project": "paper"})):
            self.j.append(etype, None, {**data, **OWN})

    def test_list_show_rules(self):
        self.make()
        r, _ = self.hub("project", "list")
        self.assertIn("paper", r.stdout)
        self.assertIn("Paper", r.stdout)
        self.assertNotIn("gone", r.stdout)                      # archived: only with --all
        r, _ = self.hub("project", "list", "--all")
        self.assertIn("gone", r.stdout)
        self.assertIn("[archived]", r.stdout)
        r, _ = self.hub("project", "show", "paper")
        self.assertIn("/code/a", r.stdout)
        self.assertIn("dir-a", r.stdout)
        r, _ = self.hub("project", "rules", "paper")
        self.assertIn(os.path.join("projects", "paper", "rules.md"), r.stdout)
        r, _ = self.hub("project", "show", "ghost")
        self.assertIn("no project", r.stdout)
        self.assertNotEqual(r.returncode, 0)

    def test_the_old_command_prints_the_same(self):
        self.make()
        self.assertEqual(self.hub("projects")[0].stdout, self.hub("project", "list")[0].stdout)

    def test_list_json_has_the_tree(self):
        self.make()
        r, _ = self.hub("project", "list", "--json")
        got = json.loads(r.stdout)
        self.assertEqual([(p["slug"], p["directions"]) for p in got["projects"]], [("paper", ["dir-a"]), ("gone", [])])
        self.assertEqual(got["without_project"], [])

    def test_a_flag_it_does_not_know_is_refused(self):
        r, evs = self.hub("project", "new", "paper", "--colour", "red")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(evs, [])

    def test_import_makes_projects_of_the_old_settings_once(self):
        with open(self.cfg, "w") as f:
            json.dump({"projects": {"Paper": {"path": "/code/paper", "about": "x"}, "bad name!!": {"path": "/x"},
                                    "nopath": {"about": "y"}, "trader": {"path": "/code/trader"}}}, f)
        r, evs = self.hub("project", "import")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([(e["data"]["slug"], e["data"]["repos"]) for e in evs],
                         [("paper", ["/code/paper"]), ("bad-name", ["/x"]), ("trader", ["/code/trader"])])
        for e in evs:   # the core takes them; the second import skips what exists
            self.j.append("project.created", None, {**e["data"], **OWN})
        r, evs = self.hub("project", "import")
        self.assertEqual(evs, [])
        self.assertIn("skipped (exist already): 3", r.stdout)

    def test_legacy_names_become_slugs(self):
        self.assertEqual(projectcli.legacy({"projects": {"My Proj": {"path": "/p"}, "x": {"path": "/q"}}}),
                         [("my-proj", "My Proj", ["/p"])])   # "x" is too short for a slug


if __name__ == "__main__":
    unittest.main()
