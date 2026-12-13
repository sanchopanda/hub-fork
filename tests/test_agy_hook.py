"""The bans of a hub session on Antigravity: agy runs a PreToolUse hook (hooks/agy_hook.py) that holds the same rules as the Claude
and Codex sessions (hooks/deny_hint.reason — one source), and the Antigravity host puts it into agy's hooks file itself."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import json
import os
import subprocess
import sys
import tempfile
import unittest

import platforms

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "agy_hook.py")


def call(name, args, session="s1", **env):
    """The hook's answer (stdout, parsed or None) to a tool call of agy's form."""
    body = {"toolCall": {"name": name, "args": args}, "conversationId": "c-1"}
    run_env = {k: v for k, v in os.environ.items() if k not in ("HUB_SESSION", "HUB_ON_CODEX")}
    if session:
        run_env["HUB_SESSION"] = session
    run_env.update(env)
    done = subprocess.run([sys.executable, HOOK], input=json.dumps(body), capture_output=True, text=True, env=run_env, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout) if done.stdout.strip() else None


class Hook(unittest.TestCase):
    def test_pkill_of_a_hub_session_is_refused_with_the_reason(self):
        for command in ("pkill -f node", "killall node", "/usr/bin/pkill -x foo", "cd /tmp && pkill -9 foo"):
            got = call("run_command", {"CommandLine": command})
            self.assertEqual(got["decision"], "deny", command)
            self.assertIn("kill", got["reason"], command)
            self.assertEqual(got["reason"], platforms.current.KILL_HINT, command)   # the words Claude sessions get

    def test_an_ordinary_command_passes(self):
        for command in ("echo probe-ok", "hub schedule list", "git commit -m 'about pkill'"):
            self.assertIsNone(call("run_command", {"CommandLine": command}), command)

    def test_a_session_without_the_hub_is_not_touched(self):
        self.assertIsNone(call("run_command", {"CommandLine": "pkill -f node"}, session=None))

    def test_other_tools_are_not_commands(self):
        self.assertIsNone(call("write_to_file", {"TargetFile": "/tmp/x", "CodeContent": "pkill -f node"}))

    def test_the_rules_are_the_ones_of_the_other_engines(self):
        # the same source as Claude's and Codex's sessions: a backtick in hub send's double quotes gets its hint here
        # too, and a long foreground sleep passes there as here
        got = call("run_command", {"CommandLine": "hub send maps \"run `hub status`\""})
        self.assertEqual(got["decision"], "deny")
        self.assertIn("backticks", got["reason"])
        self.assertIsNone(call("run_command", {"CommandLine": "sleep 120"}))

    def test_garbage_input_passes(self):
        done = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True,
                              env={**os.environ, "HUB_SESSION": "s1"}, timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, ""))


class Connected(unittest.TestCase):
    """The host puts the hook into agy's hooks file (~/.gemini/config/hooks.json: agy reads it for every session of the machine)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="agy-hook-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.path = os.path.join(self.dir, "hooks.json")

    def commands(self):
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        return data, [h["command"] for g in data.get("agents-hub", {}).get("PreToolUse", []) for h in g["hooks"]]

    def test_a_missing_file_is_made_with_the_hook(self):
        from hosts import agy
        self.assertTrue(agy.connect_hook(self.path))
        data, commands = self.commands()
        self.assertEqual(len(commands), 1)
        self.assertIn(HOOK, commands[0])
        self.assertEqual(data["agents-hub"]["PreToolUse"][0]["matcher"], "*")

    def test_the_other_hooks_stay_and_a_second_call_changes_nothing(self):
        from hosts import agy
        other = {"orca-status": {"Stop": [{"type": "command", "command": "orca", "timeout": 10}]}}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(other, f)
        self.assertTrue(agy.connect_hook(self.path))
        data, _ = self.commands()
        self.assertEqual(data["orca-status"], other["orca-status"])
        before = open(self.path, encoding="utf-8").read()
        self.assertTrue(agy.connect_hook(self.path))
        self.assertEqual(open(self.path, encoding="utf-8").read(), before)
        self.assertTrue(os.path.exists(self.path + ".bak-hub"))                    # the owner's file, kept once

    def test_a_stale_path_of_the_hook_is_put_right(self):
        from hosts import agy
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"agents-hub": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /old/agy_hook.py"}]}]}}, f)
        agy.connect_hook(self.path)
        _, commands = self.commands()
        self.assertEqual(len(commands), 1)
        self.assertIn(HOOK, commands[0])

    def test_a_file_that_cannot_be_written_or_read_is_a_no_not_a_failure(self):
        from hosts import agy
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertFalse(agy.connect_hook(self.path))                            # the owner's broken file is left alone
        self.assertEqual(open(self.path, encoding="utf-8").read(), "{not json")
        self.assertFalse(agy.connect_hook(os.path.join(self.dir, "no", "such", "hooks.json")))   # no agy folder: nothing is made
