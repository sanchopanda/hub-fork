"""A clean fork copy for development: the old state is archived whole, the new one has nothing of the personal hub."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import tempfile
import time
import unittest

import platforms
from core import journal
from tools import fork_new


class Clean(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="fork-new-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.state = os.path.join(self.dir, "state")
        self.config = os.path.join(self.dir, "config")
        os.makedirs(os.path.join(self.state, "tasks"))
        os.makedirs(os.path.join(self.state, "directions", "kvm"))
        os.makedirs(os.path.join(self.state, "proof"))
        os.makedirs(self.config)
        for rel, body in (("journal.jsonl", '{"seq":1}\n'), ("tasks/d1.md", "# task\n"), ("directions/kvm/x", "x"),
                          ("proof/shot.png", "PNG"), ("state.json", "{}")):
            with open(os.path.join(self.state, rel), "w", encoding="utf-8") as f:
                f.write(body)
        with open(os.path.join(self.config, "hub.json"), "w", encoding="utf-8") as f:
            json.dump({"projects": {"x": {"path": "/owner/code/x"}}, "mcp": {"figma": {}}, "title": "old"}, f)
        self.got = fork_new.build(self.state, self.config, now=1000.0)

    def test_the_old_state_is_kept_whole_in_the_archive(self):
        archive = self.got["archive"]
        self.assertTrue(archive.startswith(os.path.join(self.state, "archive") + os.sep))
        for rel in ("journal.jsonl", "tasks/d1.md", "directions/kvm/x", "state.json"):
            self.assertTrue(os.path.exists(os.path.join(archive, rel)), rel)
        with open(os.path.join(archive, "settings-hub.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["title"], "old")

    def test_the_screenshots_stay_where_they_were(self):
        self.assertTrue(os.path.exists(os.path.join(self.state, "proof", "shot.png")))

    def test_the_new_state_has_no_tasks_sessions_schedule_or_directions(self):
        self.assertFalse(os.path.exists(os.path.join(self.state, "tasks", "d1.md")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "directions")))
        st = journal.load_state(self.state)
        self.assertEqual((st["sessions"], st["schedule"], st.get("delegations")), ({}, {}, {}))
        self.assertTrue(st["copy"]["dry_schedule"])   # the schedule runs dry, the core starts no work of its own

    def test_the_new_settings_have_nothing_personal(self):
        with open(os.path.join(self.config, "hub.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual((cfg["mcp"], cfg["extensions"], cfg["connectors"]), ({}, {}, False))
        for key in ("projects", "browsers", "browser", "sets", "files", "voice", "rules"):
            self.assertNotIn(key, cfg)
        self.assertEqual(cfg["hub"]["cwd"], os.path.join(self.state, "hub-home"))   # its own folder is inside the state
        self.assertTrue(os.path.isdir(cfg["hub"]["cwd"]))
        self.assertFalse(cfg["update"]["enabled"] or cfg["tailnet"]["enabled"] or cfg["push"]["enabled"])

    def test_a_clean_copy_is_left_alone_and_force_archives_it_again(self):
        again = fork_new.build(self.state, self.config, now=2000.0)
        self.assertIsNone(again["archive"])
        forced = fork_new.build(self.state, self.config, now=3000.0, force=True)
        self.assertTrue(os.path.isdir(forced["archive"]))
        self.assertEqual(sorted(os.listdir(os.path.join(self.state, "archive")))[0][:9], "imported-")

    def test_a_running_copy_is_refused(self):
        with open(os.path.join(self.state, "hubd.alive"), "w") as f:
            f.write("")
        with self.assertRaises(RuntimeError):
            fork_new.build(self.state, self.config, force=True)

    def test_an_empty_folder_makes_no_archive(self):
        empty = os.path.join(self.dir, "empty")
        got = fork_new.build(empty, os.path.join(self.dir, "cfg2"), now=5.0)
        self.assertIsNone(got["archive"])
        self.assertTrue(os.path.isfile(os.path.join(empty, "journal.jsonl")))

    def test_the_zone_is_a_name(self):
        self.assertIsInstance(fork_new.zone_name(), str)


if __name__ == "__main__":
    unittest.main()
