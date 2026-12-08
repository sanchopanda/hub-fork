"""Import the whole live hub into an isolated fork copy without touching the live hub."""
import tests  # noqa: F401 — keeps the machine's settings out
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import platforms
from core import journal
from hosts import worktree
from tools import fork_copy

OWNER = {"channel": "cli", "owner": True}


def tree_digest(root):
    out = {}
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            full = os.path.join(base, f)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as fh:
                out[rel] = hashlib.sha256(fh.read()).hexdigest()
    return out


class ForkCopy(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="fork-copy-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.live = os.path.join(self.dir, "live")
        self.live_cfg = os.path.join(self.dir, "live-cfg")
        self.copy = os.path.join(self.dir, "copy")
        self.copy_cfg = os.path.join(self.dir, "copy-cfg")
        self.claude_projects = os.path.join(self.dir, "claude-projects")
        self._build_live()
        self.before_state = tree_digest(self.live)
        self.before_cfg = tree_digest(self.live_cfg)
        self.report = fork_copy.main(self.live, self.live_cfg, self.copy, self.copy_cfg,
                                     claude_projects=self.claude_projects, now=5000.0)
        self.st = journal.load_state(self.copy)

    def _build_live(self):
        os.makedirs(os.path.join(self.live, "agents", "s-dev"))
        with open(os.path.join(self.live, "agents", "s-dev", "CLAUDE.md"), "w", encoding="utf-8") as f:
            f.write("# devops\n")
        for rel, body in (("tasks/d000001.md", "# task\n"),
                          ("attachments/a.png", "PNG"),
                          ("boards.json", '{"boards": []}'),
                          ("direction-repos/kvm/x", "code\n"),
                          ("hub-home/CLAUDE.md", "# hub\n"),
                          ("ext/antigravity/sweep.py", "# ext\n")):
            full = os.path.join(self.live, *rel.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(body)
        os.makedirs(os.path.join(self.live, "directions", "kvm"), exist_ok=True)
        with open(os.path.join(self.live, "directions", "kvm", "direction.json"), "w", encoding="utf-8") as f:
            json.dump({"slug": "kvm", "repo": os.path.join(self.live, "direction-repos", "kvm")}, f)

        os.makedirs(os.path.join(self.live, "journal-archive"), exist_ok=True)
        arch = os.path.join(self.live, "journal-archive", "journal-1-3.jsonl")
        aj = journal.Journal(arch)
        aj.append("core.started", data={})
        aj.append("core.started", data={})
        aj.append("core.started", data={})

        jpath = os.path.join(self.live, "journal.jsonl")
        j = journal.Journal(jpath)
        j.seq = 2
        j.append("core.snapshot", None, {"why": "rotate-start", "archive": "journal-1-3.jsonl", "state": {}}, ts=100.0)
        self.live_ids = {"11111111-aaaa-1111-aaaa-111111111111", "22222222-bbbb-2222-bbbb-222222222222"}
        j.append("session.requested", "hub", {"cwd": os.path.join(self.live, "hub-home"),
                                              "session_id": "11111111-aaaa-1111-aaaa-111111111111",
                                              "kind": "hub", **OWNER}, ts=101.0)
        j.append("session.requested", "devops", {"cwd": "/k",
                                                 "session_id": "22222222-bbbb-2222-bbbb-222222222222",
                                                 "role": "agent", "about": "DevOps", **OWNER}, ts=102.0)
        j.append("session.started", "hub", {}, ts=103.0)
        j.append("session.started", "devops", {}, ts=104.0)
        j.append("schedule.set", "antigravity-sweep",
                 {"every": "10m", "command": os.path.join(self.live, "ext", "antigravity", "sweep.py"), **OWNER},
                 ts=105.0)
        j.append("schedule.set", "site-watch",
                 {"every": "5m", "command": os.path.join(self.live, "project-a", "deploy", "site-watch.sh"), **OWNER},
                 ts=106.0)
        j.append("schedule.due", "site-watch", {"slot": 300.0}, ts=300.0)   # a launch decided, not finished
        with open(jpath, "ab") as f:
            f.write(b'{"seq":999,"type":"TORN')

        os.makedirs(self.live_cfg, exist_ok=True)
        with open(os.path.join(self.live_cfg, "hub.json"), "w", encoding="utf-8") as f:
            json.dump({
                "host": "codex", "model": "codex/gpt-6.2-sol",
                "hub": {"enabled": True, "name": "hub", "cwd": os.path.join(self.live, "hub-home")},
                "extensions": {"lan-gate": {"path": "/x", "run": ["python3", "g.py"]}},
                "modules": {"sources": ["git"], "enabled": ["antigravity"], "paths": ["/m"]},
                "mcp": {"telegram-send": {"cmd": "a"}, "gmail": {"cmd": "b"}, "framelink-figma": {"cmd": "c"}},
                "antigravity": {"models": ["x"]},
                "daybudget": {"on": True},
                "tailnet": {"enabled": True},
                "push": {"enabled": True},
                "update": {"enabled": True, "report": True},
                "browsers": {"mac": {"port": 9223, "risk": ["owner-data"], "profile": "/live/chrome"}},
            }, f)
        for secret in ("telegram.json", "accounts.json"):
            with open(os.path.join(self.live_cfg, secret), "w", encoding="utf-8") as f:
                f.write('{"secret": true}\n')

        mem_dir = os.path.join(self.claude_projects, worktree.slug(os.path.join(self.live, "hub-home")), "memory")
        os.makedirs(mem_dir, exist_ok=True)
        with open(os.path.join(mem_dir, "MEMORY.md"), "w", encoding="utf-8") as f:
            f.write("# memory\n")

    def test_live_tree_is_byte_identical_after_copy(self):
        self.assertEqual(tree_digest(self.live), self.before_state)
        self.assertEqual(tree_digest(self.live_cfg), self.before_cfg)

    def test_all_storage_is_copied(self):
        for p in ("tasks/d000001.md", "attachments/a.png", "boards.json", "direction-repos/kvm/x",
                  "journal-archive/journal-1-3.jsonl", "agents/s-dev/CLAUDE.md"):
            self.assertTrue(os.path.exists(os.path.join(self.copy, p)), p)

    def test_torn_last_journal_line_is_dropped(self):
        with open(os.path.join(self.copy, "journal.jsonl"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("TORN", text)

    def test_active_jobs_stay_active_and_copy_is_marked(self):
        self.assertEqual(self.st["schedule"]["site-watch"]["state"], "active")
        self.assertEqual(self.st["copy"]["dry_schedule"], True)
        self.assertEqual(self.st["copy"]["of"], os.path.realpath(self.live))

    def test_the_copy_is_not_entirely_on_codex_but_keeps_the_hubs_model(self):
        with open(os.path.join(self.copy_cfg, "hub.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertNotIn("host", cfg)                             # the copy drives four engines (hosts/router.py)
        self.assertEqual(cfg["model"], "codex/gpt-6.2-sol")       # which engine a session with no model runs on

    def test_no_launch_is_in_flight_in_the_copy(self):
        job = self.st["schedule"]["site-watch"]
        self.assertTrue(job["run_slot"])
        self.assertEqual(job["ran_slot"], job["run_slot"])

    def test_extension_jobs_are_removed(self):
        self.assertEqual(self.st["schedule"]["antigravity-sweep"]["state"], "removed")
        self.assertIn("antigravity-sweep", self.report["removed_jobs"])

    def test_sessions_get_new_ids_and_only_the_hub_is_awake(self):
        self.assertFalse({s["session_id"] for s in self.st["sessions"].values()} & self.live_ids)
        self.assertEqual(self.report["awake"], ["hub"])

    def test_import_mark_moves_state_paths(self):
        with open(os.path.join(self.copy, "import.json"), encoding="utf-8") as f:
            mark = json.load(f)
        self.assertEqual(mark, {"paths": [[os.path.realpath(self.live), os.path.realpath(self.copy)]]})
        journal.Journal(os.path.join(self.copy, "journal.jsonl")).append("core.imported", data=mark)
        st = journal.load_state(self.copy)
        self.assertTrue(st["sessions"]["hub"]["cwd"].startswith(os.path.realpath(self.copy)))
        self.assertIn(os.path.realpath(self.copy), st["schedule"]["site-watch"]["command"])

    def test_direction_repo_inside_live_folder_is_rewritten(self):
        with open(os.path.join(self.copy, "directions", "kvm", "direction.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["repo"], os.path.join(os.path.realpath(self.copy), "direction-repos", "kvm"))

    def test_missing_targets_are_reported(self):
        self.assertIn(os.path.join(os.path.realpath(self.copy), "project-a", "deploy", "site-watch.sh"),
                      " ".join(self.report["missing_paths"]))

    def test_config_is_isolated(self):
        with open(os.path.join(self.copy_cfg, "hub.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual(cfg["extensions"], {})
        self.assertEqual(cfg["modules"], {"sources": [], "enabled": [], "paths": []})
        self.assertNotIn("antigravity", cfg)
        self.assertNotIn("daybudget", cfg)
        self.assertEqual(sorted(cfg["mcp"]), ["framelink-figma"])
        self.assertEqual(cfg["tailnet"], {"enabled": False})
        self.assertEqual(cfg["update"], {"enabled": False, "report": False})
        self.assertEqual(cfg["title"], "Fork copy")
        self.assertEqual(sorted(os.listdir(self.copy_cfg)), ["hub.json"])

    def test_claude_memory_follows_moved_cwd(self):
        new = worktree.slug(os.path.join(os.path.realpath(self.copy), "hub-home"))
        self.assertTrue(os.path.exists(os.path.join(self.claude_projects, new, "memory", "MEMORY.md")))

    def test_rotation_during_copy_is_retried(self):
        copy2 = os.path.join(self.dir, "copy2")
        cfg2 = os.path.join(self.dir, "cfg2")
        real_clone = fork_copy.clone_tree
        calls = [0]

        def skip_first_archive(src, dst):
            if os.path.basename(src) == "journal-archive":
                calls[0] += 1
                if calls[0] == 1:
                    os.makedirs(dst, exist_ok=True)
                    return
            real_clone(src, dst)

        with mock.patch.object(fork_copy, "clone_tree", side_effect=skip_first_archive):
            rep = fork_copy.main(self.live, self.live_cfg, copy2, cfg2, claude_projects=self.claude_projects, now=5000.0)
        self.assertEqual(rep["retries"], 1)
        self.assertTrue(os.path.exists(os.path.join(copy2, "journal-archive", "journal-1-3.jsonl")))
        self.assertEqual(journal.load_state(copy2)["copy"]["dry_schedule"], True)

    def test_clone_tree_falls_back_to_plain_copy(self):
        src = os.path.join(self.dir, "plain-src")
        dst = os.path.join(self.dir, "plain-dst")
        os.makedirs(os.path.join(src, "sub"))
        with open(os.path.join(src, "sub", "f.txt"), "w", encoding="utf-8") as f:
            f.write("hello")
        fake_res = subprocess.CompletedProcess(["cp"], 1, "", "clone not supported")
        with mock.patch.object(fork_copy.subprocess, "run", return_value=fake_res):
            fork_copy.clone_tree(src, dst)
        with open(os.path.join(dst, "sub", "f.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "hello")

    def test_refuses_existing_copy(self):
        with self.assertRaises(SystemExit):
            fork_copy.main(self.live, self.live_cfg, self.copy, self.copy_cfg, claude_projects=self.claude_projects)


if __name__ == "__main__":
    unittest.main()
