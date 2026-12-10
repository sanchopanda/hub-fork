"""The fork as the real hub of a state folder (tools/fork_live.py): the settings without the extensions that are not carried, the
service that is no sandbox and no copy, the wrappers, the refusal of a copy."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import json
import os
import plistlib
import sys
import tempfile
import unittest

import platforms

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import fork_live  # noqa: E402

CFG = {
    "model": "codex/gpt-6.2-sol", "host": "codex", "timezone": "Europe/Moscow",
    "mcp": {"chrome-live": {"command": "x"}, "gmail": {"command": "y"}},
    "browsers": {"laptop": {"port": 9231}},
    "antigravity": {"models": {}}, "daybudget": {"account": "work"}, "engines": {"qwen": {}}, "kitchen-events": {"enabled": True},
    "model_menu": {"agy": {}},
    "modules": {"sources": [], "enabled": ["engines", "models"], "paths": ["/p/ext/engines", "/p/ext/models"], "core_write": []},
    "extensions": {"lan-gate": {"path": "~/hub-ext/lan-gate"}, "open-external": {"path": "~/hub-ext/open-external"}},
}


class Config(unittest.TestCase):
    def test_the_extensions_go_and_the_core_settings_stay(self):
        new, gone = fork_live.prepare_config(CFG)
        for key in ("antigravity", "daybudget", "engines", "kitchen-events", "model_menu"):
            self.assertNotIn(key, new)
        self.assertEqual(new["modules"], {"sources": [], "enabled": [], "paths": [], "core_write": []})
        self.assertEqual(new["extensions"], {})
        for key in ("model", "host", "timezone", "mcp", "browsers"):
            self.assertEqual(new[key], CFG[key], key)
        self.assertTrue(any("engines, models" in g for g in gone))
        self.assertTrue(any("lan-gate" in g for g in gone))
        self.assertEqual(CFG["modules"]["enabled"], ["engines", "models"])        # the argument is not changed

    def test_nothing_updates_or_reports_the_fork(self):
        new, _ = fork_live.prepare_config({"update": {"enabled": True, "channel": "stable"}})
        self.assertEqual(new["update"], {"enabled": False, "report": False, "channel": "stable"})
        self.assertEqual(fork_live.prepare_config({})[0]["update"], {"enabled": False, "report": False})

    def test_a_second_pass_changes_nothing(self):
        once, _ = fork_live.prepare_config(CFG)
        twice, gone = fork_live.prepare_config(once)
        self.assertEqual(once, twice)
        self.assertEqual(gone, [])

    def test_the_file_is_written_whole_with_the_old_one_kept_once(self):
        d = tempfile.mkdtemp(prefix="fork-live-")
        self.addCleanup(platforms.current.rmtree, d)
        path = os.path.join(d, "hub.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(CFG, f)
        fork_live.write_config(path, fork_live.prepare_config(CFG)[0])
        fork_live.write_config(path, {"model": "later"})
        with open(path + ".bak-pre-fork", encoding="utf-8") as f:
            self.assertEqual(json.load(f), CFG)                                       # the first one, not the later
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"model": "later"})


class Jobs(unittest.TestCase):
    def test_only_the_jobs_of_the_modules_that_are_not_carried(self):
        st = {"schedule": {
            "sweep": {"id": "sweep", "state": "active", "command": "python3 ~/.hub-personal/ext/antigravity/sweep.py"},
            "follow": {"id": "follow", "state": "paused", "command": "python3 /h/ext/executor-follow/follow.py --apply"},
            "watch": {"id": "watch", "state": "active", "command": "python3 -I /h/board-watch/watch.py"},
            "old": {"id": "old", "state": "removed", "command": "python3 /h/ext/engines/x.py"},
            "ask": {"id": "ask", "state": "active", "command": "", "prompt": "see /ext/models/ here"}}}
        self.assertEqual([i for i, _ in fork_live.extension_jobs(st)], ["follow", "sweep"])


class Real(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="fork-live-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.state = os.path.join(self.dir, "state")
        self.config = os.path.join(self.dir, "config")
        os.makedirs(os.path.join(self.state, "app", "runtime", "node", "bin"))
        with open(os.path.join(self.state, "journal.jsonl"), "w"):
            pass

    def test_a_copy_is_refused_and_a_real_state_is_not(self):
        self.assertEqual(fork_live.check({"seq": 5}, self.state), [])
        why = fork_live.check({"copy": {"of": "", "dry_schedule": True}}, self.state)
        self.assertEqual(len(why), 1)
        self.assertIn("copy", why[0])
        self.assertTrue(fork_live.check({}, os.path.join(self.dir, "nothing")))

    def test_the_service_is_no_copy(self):
        d = plistlib.loads(fork_live.plist_bytes(self.state, self.config, "/code/fork", "/py/python"))
        env = d["EnvironmentVariables"]
        for key in ("HUB_ISOLATED", "HUB_CODEX", "HUB_CODEX_BIN", "HUB_CLAUDE", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"):
            self.assertNotIn(key, env, key)
        self.assertEqual((env["HUB_STATE_DIR"], env["HUB_CONFIG_DIR"], env["HUB_WEB_PORT"], env["HUB_FILES_PORT"]),
                         (self.state, self.config, "8797", "8798"))
        self.assertEqual((env["HUB_NO_REPORT"], env["HUB_NO_STATS"]), ("1", "1"))     # the fork reports to nobody
        self.assertNotIn("sandbox-exec", json.dumps(d))
        self.assertEqual(d["Label"], "com.hub-personal")
        self.assertTrue(d["KeepAlive"] and d["RunAtLoad"])

    def test_the_service_runs_the_forks_hub_up_through_the_bundle(self):
        d = plistlib.loads(fork_live.plist_bytes(self.state, self.config, "/code/fork", "/py/python"))
        launcher, python, flag, script = d["ProgramArguments"]
        self.assertTrue(launcher.endswith("Agents Hub.app/Contents/MacOS/Agents Hub"))
        self.assertEqual((python, script), ("/py/python", "/code/fork/bin/hub-up"))
        self.assertNotIn("--only", d["ProgramArguments"])                               # every part, not a stand's list
        self.assertEqual(d["AssociatedBundleIdentifiers"], ["com.hub-personal"])
        self.assertTrue(d["StandardOutPath"].endswith(os.path.join("logs", "hub-up.log")))

    def test_the_path_has_the_hubs_bin_and_the_environments_programs_first(self):
        path = fork_live.service_path(self.state, home="/home/x").split(os.pathsep)
        self.assertEqual(path[0], os.path.join(self.state, "bin"))
        self.assertEqual(path[1], os.path.join(self.state, "app", "runtime", "node", "bin"))   # only the folders that exist
        self.assertIn("/home/x/.local/bin", path)

    def test_the_wrappers_name_the_same_state_ports_and_the_forks_programs(self):
        hub = fork_live.wrapper("hub", self.state, self.config, "/code/fork", "/py/python")
        self.assertIn(f"HUB_STATE_DIR='{self.state}'", hub)
        self.assertIn("HUB_WEB_PORT=8797 HUB_FILES_PORT=8798", hub)
        self.assertIn("exec '/py/python' '/code/fork/bin/hub' \"$@\"", hub)
        tg = fork_live.wrapper("hub-telegram-personal", self.state, self.config, "/code/fork", "/py/python")
        self.assertIn("'/code/fork/bin/hub-telegram'", tg)
        self.assertEqual(fork_live.wrapper("hub-personal", self.state, self.config, "/c", "/p"),
                         fork_live.wrapper("hub", self.state, self.config, "/c", "/p"))

    def test_a_path_with_a_quote_is_quoted(self):
        text = fork_live.wrapper("hub", "/a'b", "/c", "/code", "/py")
        self.assertIn("'/a'\\''b'", text)

    def test_the_wrapper_keeps_the_old_one_once_and_is_executable(self):
        path = os.path.join(self.dir, "hub")
        with open(path, "w") as f:
            f.write("old\n")
        fork_live.write_wrapper(path, "first\n")
        fork_live.write_wrapper(path, "second\n")
        with open(path + ".bak-pre-fork") as f:
            self.assertEqual(f.read(), "old\n")
        self.assertTrue(os.access(path, os.X_OK))


if __name__ == "__main__":
    unittest.main()


HOOKS = {
    "orca-status": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "/bin/sh -c 'orca'", "timeout": 10}]}]},
    "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
        {"type": "command", "command": "/usr/bin/python3 /h/.hub-personal/ext/antigravity/agy_guard.py", "timeout": 10}]}]},
}


class AgyHooks(unittest.TestCase):
    """agy runs the hooks of ~/.gemini/config/hooks.json for every session of the machine. The guard of the old Antigravity
    extension is one of them: it knows only the extension's own conversations, so under the fork it denied every tool call of a
    hub session ("the conversation of the hub session is not recognised yet")."""

    def test_the_guard_of_the_extension_that_is_not_carried_goes_and_the_others_stay(self):
        new, gone = fork_live.drop_agy_guard(HOOKS)
        self.assertEqual(new, {"orca-status": HOOKS["orca-status"]})
        self.assertEqual(len(gone), 1)
        self.assertIn("agy_guard.py", gone[0])
        self.assertIn("hooks", HOOKS)                                             # the argument is not changed

    def test_a_group_with_other_hooks_keeps_them(self):
        mixed = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
            {"type": "command", "command": "python3 /x/agy_guard.py"}, {"type": "command", "command": "mine"}]}]}}
        new, gone = fork_live.drop_agy_guard(mixed)
        self.assertEqual(new["hooks"]["PreToolUse"][0]["hooks"], [{"type": "command", "command": "mine"}])
        self.assertEqual(len(gone), 1)

    def test_nothing_to_drop_changes_nothing(self):
        new, gone = fork_live.drop_agy_guard({"orca-status": HOOKS["orca-status"]})
        self.assertEqual((new, gone), ({"orca-status": HOOKS["orca-status"]}, []))
        self.assertEqual(fork_live.drop_agy_guard({}), ({}, []))
