"""The Claude sign-in folder of the fork copy is a setting (hub.json `claude_config_dir`, Settings → Sessions): empty — the
machine's own Claude Code sign-in; a folder — the CLAUDE_CONFIG_DIR of every Claude session launched from then on, with no
restart of the copy. The copy's sandbox opens for writing only that folder (tools/fork_claude_dir.py, tools/fork_guard.py)."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import platforms
from core import catalog
from modules.web import settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="claude-folder-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.cfg = os.path.join(self.dir, "hub.json")
        env = mock.patch.dict(os.environ, {"HUB_CONFIG": self.cfg, "HOME": self.dir})
        env.start()
        self.addCleanup(env.stop)

    def write(self, **cfg):
        with open(self.cfg, "w", encoding="utf-8") as f:
            json.dump(cfg, f)


class Setting(Folder):
    def test_no_setting_leaves_the_process_environment(self):
        self.write()
        self.assertIsNone(catalog.claude_dir_setting(self.dir))
        self.write(claude_config_dir="")
        self.assertIsNone(catalog.claude_dir_setting(self.dir))

    def test_a_folder_is_expanded_and_a_relative_path_is_not_taken(self):
        self.write(claude_config_dir="~/.claude-x")
        self.assertEqual(catalog.claude_dir_setting(self.dir), os.path.join(self.dir, ".claude-x"))
        self.write(claude_config_dir="relative/dir")
        self.assertIsNone(catalog.claude_dir_setting(self.dir))

    def test_the_default_folder_means_no_variable(self):
        self.write(claude_config_dir="~/.claude")
        self.assertEqual(catalog.claude_dir_setting(self.dir), "")

    def test_a_broken_file_is_no_setting(self):
        with open(self.cfg, "w") as f:
            f.write("{nope")
        self.assertIsNone(catalog.claude_dir_setting(self.dir))

    def test_the_login_env_is_read_from_the_chosen_folder(self):
        folder = os.path.join(self.dir, "work")
        os.makedirs(folder)
        with open(os.path.join(folder, "settings.json"), "w") as f:
            json.dump({"env": {"ANTHROPIC_BASE_URL": "http://localhost:1", "OTHER": "x"}}, f)
        self.assertEqual(catalog.user_env(folder).get("ANTHROPIC_BASE_URL"), "http://localhost:1")
        self.assertNotIn("OTHER", catalog.user_env(folder))
        self.assertEqual(catalog.user_env(os.path.join(self.dir, "none")), {})


class Launch(Folder):
    """A Claude session's launch environment follows the setting on every launch: no restart of the copy."""

    def host(self):
        from hosts.streamjson import StreamHost
        return StreamHost(self.dir)

    def launch_env(self, host):
        return host._launch_env("maps", None, None, [])

    def test_the_folder_is_the_next_launchs_config_dir_without_a_restart(self):
        host = self.host()
        self.write()
        self.assertNotIn("CLAUDE_CONFIG_DIR", self.launch_env(host) if "CLAUDE_CONFIG_DIR" not in os.environ else {})
        folder = os.path.join(self.dir, "work")
        self.write(claude_config_dir=folder)
        self.assertEqual(self.launch_env(host)["CLAUDE_CONFIG_DIR"], folder)
        other = os.path.join(self.dir, "other")
        self.write(claude_config_dir=other)
        self.assertEqual(self.launch_env(host)["CLAUDE_CONFIG_DIR"], other)

    def test_emptying_it_goes_back_to_the_machines_own(self):
        host = self.host()
        self.write(claude_config_dir=os.path.join(self.dir, "work"))
        self.assertIn("CLAUDE_CONFIG_DIR", self.launch_env(host))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
            os.environ.pop("CLAUDE_CONFIG_DIR")
            self.write(claude_config_dir="")
            self.assertNotIn("CLAUDE_CONFIG_DIR", self.launch_env(host))

    def test_the_default_folder_unsets_the_variable(self):
        host = self.host()
        self.write(claude_config_dir="~/.claude")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "/elsewhere"}):
            self.assertNotIn("CLAUDE_CONFIG_DIR", self.launch_env(host))


class Page(Folder):
    def test_the_row_is_in_the_settings_and_empty_by_default(self):
        rows = {r["key"]: r for r in settings.view({}, {}, "en")}
        row = rows["claude_config_dir"]
        self.assertEqual((row["kind"], row["value"], row["place"]), ("folder", "", "main"))

    def test_a_folder_is_validated(self):
        os.makedirs(os.path.join(self.dir, "work"))
        ok = settings.validate("claude_config_dir", "~/work", "en", {})
        self.assertEqual(ok, ("~/work", None))
        self.assertEqual(settings.validate("claude_config_dir", "", "en", {}), ("", None))
        for bad in ("relative/x", "~/missing", "/nope/not/here", "a\nb"):
            self.assertIsNotNone(settings.validate("claude_config_dir", bad, "en", {})[1], bad)
        self.assertIsNotNone(settings.validate("claude_config_dir", 5, "en", {})[1])

    def test_it_says_when_the_sandbox_must_restart(self):
        os.makedirs(os.path.join(self.dir, "work"))
        cfg = {"claude_config_dir": "~/work"}
        with mock.patch.dict(os.environ, {"HUB_FORK_CLAUDE_OPEN": "@default"}):
            row = {r["key"]: r for r in settings.view(cfg, {}, "en")}["claude_config_dir"]
        self.assertIn("restart", row["hint"].lower())
        with mock.patch.dict(os.environ, {"HUB_FORK_CLAUDE_OPEN": os.path.join(self.dir, "work")}):
            row = {r["key"]: r for r in settings.view(cfg, {}, "en")}["claude_config_dir"]
        self.assertNotIn("restart the copy", row["hint"].lower())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HUB_FORK_CLAUDE_OPEN", None)
            row = {r["key"]: r for r in settings.view(cfg, {}, "en")}["claude_config_dir"]
        self.assertNotIn("restart the copy", row["hint"].lower())   # not a fork copy: no sandbox to restart


class Sandbox(Folder):
    def run_tool(self, config, **env):
        e = {k: v for k, v in os.environ.items() if k not in ("FORK_CLAUDE_CONFIG_DIR", "HUB_CONFIG")}
        done = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "fork_claude_dir.py"), config], env={**e, **env},
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def config(self, **cfg):
        config = os.path.join(self.dir, "config")
        os.makedirs(config, exist_ok=True)
        path = os.path.join(config, "hub.json")
        if cfg:
            with open(path, "w") as f:
                json.dump(cfg, f)
        return config, path

    def test_the_folder_the_sandbox_opens_is_the_one_in_the_settings(self):
        config, _ = self.config(claude_config_dir="~/.claude-work", title="keep")
        self.assertEqual(self.run_tool(config), os.path.join(self.dir, ".claude-work"))

    def test_no_setting_or_the_default_folder_opens_the_machines_own(self):
        config, _ = self.config()
        self.assertEqual(self.run_tool(config), "")
        config, _ = self.config(claude_config_dir="~/.claude")
        self.assertEqual(self.run_tool(config), "")

    def test_the_environment_variable_is_only_the_first_value(self):
        config, path = self.config()
        self.run_tool(config, FORK_CLAUDE_CONFIG_DIR="/seed/one")
        self.assertEqual(json.load(open(path))["claude_config_dir"], "/seed/one")
        self.config(claude_config_dir="/page/chose")
        self.assertEqual(self.run_tool(config, FORK_CLAUDE_CONFIG_DIR="/seed/one"), "/page/chose")
        self.config(claude_config_dir="")   # emptied on the page on purpose: stays empty
        self.assertEqual(self.run_tool(config, FORK_CLAUDE_CONFIG_DIR="/seed/one"), "")


if __name__ == "__main__":
    unittest.main()
