"""The guards of the liaison and a spec executor (hooks/*_guard.py, hooks/answer.py) end every call with an answer: their
settings and their exit codes. As Claude Code runs them: the settings' own command line. Ordinary sessions get no new
refusals from any of it (the fork)."""
import tests  # noqa: F401 — hide the machine's settings
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import platforms
from core import liaison, specmode
from hosts import common

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_CODEX = os.path.join(ROOT, "tests", "fakes", "fake_codex.py")
KINDS = ("liaison", "spec")
PASSES = {"liaison": ("Bash", {"command": "hub bus contact ls"})}
SHELL_LINE = "args" not in platforms.current.hook_command("p", "h")   # the settings run a guard through a shell here


class Stand(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guards-")
        self.addCleanup(platforms.current.rmtree, self.tmp)
        specmode.write_projection(self.tmp, "maps-1", {"task": "d7", "path": "specs/d7/spec.md", "boss": "maps",
                                                       "open": True})
        self.passes = {**PASSES, "spec": ("Write", {"file_path": specmode.abs_path(self.tmp, "specs/d7/spec.md")})}

    def hook(self, kind, repo=None, python=None):
        """The guard's entry of the settings of this kind of session; repo — a copy of the code it is run from."""
        path = common.write_hook_settings(os.path.join(self.tmp, "s.json"), python=python, **{kind: True})
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if repo:
            text = text.replace(json.dumps(ROOT)[1:-1], json.dumps(repo)[1:-1])
        return json.loads(text)["hooks"]["PreToolUse"][0]["hooks"][0]

    def run_hook(self, hook, given, own=False, env=()):
        argv = [hook["command"], *hook["args"]] if "args" in hook else ["/bin/sh", "-c", hook["command"]]
        if own:   # the guard's own exit code, as in the exec form: without the ending of the shell's line
            argv = argv[:2] + [line.removesuffix(common.ENDS) for line in argv[2:]]
        env = {**os.environ, "HUB_STATE_DIR": self.tmp, "HUB_SESSION": "maps-1", **dict(env)}
        given = given if isinstance(given, bytes) else json.dumps(given).encode()
        return subprocess.run(argv, input=given, capture_output=True, env=env, timeout=60)

    def copy(self):
        """The code the guards load, in a folder of its own: a test breaks a file there."""
        repo = os.path.join(self.tmp, "code")
        for d in ("hooks", "core", "platforms", "i18n"):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(repo, d), dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
        return repo

    def call(self, kind):
        tool, given = self.passes[kind]
        return {"tool_name": tool, "tool_input": given, "cwd": self.tmp}


class Guards(Stand):
    def test_their_work_goes_on(self):
        for kind in KINDS:
            r = self.run_hook(self.hook(kind), self.call(kind))
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""), kind)
            r = self.run_hook(self.hook(kind), {"tool_name": "Write", "tool_input": {"file_path": "/home/x/a"}})
            self.assertEqual((r.returncode, json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]), (0, "deny"))

    def test_the_time_and_the_ending_of_the_settings(self):
        from hooks import answer
        for kind in KINDS:
            hook = self.hook(kind)
            self.assertGreater(hook["timeout"], 10 * answer.LIMIT, kind)   # the guard's own limit comes first
            self.assertLess(hook["timeout"] * 1000, 2 ** 31, kind)   # a longer timer of Node fires at once
            if "args" not in hook:
                self.assertTrue(hook["command"].endswith(common.ENDS), kind)

    def test_an_input_that_is_no_call(self):
        deep = b'{"tool_name": "Read", "tool_input": ' + b"[" * 200000 + b"]" * 200000 + b"}"
        for kind in KINDS:
            for given in (b"", b"\xff\x00{", b"null", b"[]", b'"x"', b"{}", b'{"tool_name": ["Write"]}', deep,
                          {"tool_name": self.passes[kind][0], "tool_input": "x"}):
                r = self.run_hook(self.hook(kind), given, own=True)
                self.assertEqual((r.returncode, r.stdout), (2, b""), (kind, given[:40] if isinstance(given, bytes) else given))
                self.assertIn(b"was not run", r.stderr, kind)

    def test_code_that_does_not_load(self):
        repo = self.copy()
        for kind, module in (("liaison", "liaison.py"), ("spec", "specmode.py")):
            with open(os.path.join(repo, "core", module), "w", encoding="utf-8") as f:
                f.write("from core import gone\n")
            r = self.run_hook(self.hook(kind, repo), self.call(kind), own=True)
            self.assertEqual(r.returncode, 2, kind)
            self.assertIn(b"ImportError", r.stderr, kind)
        os.remove(os.path.join(repo, "hooks", "answer.py"))
        for kind in KINDS:
            self.assertEqual(self.run_hook(self.hook(kind, repo), self.call(kind), own=True).returncode, 2, kind)
            os.remove(os.path.join(repo, "hooks", kind + "_guard.py"))
            self.assertEqual(self.run_hook(self.hook(kind, repo), self.call(kind), own=True).returncode, 2, kind)

    def test_a_guard_past_its_own_limit(self):
        repo = self.copy()
        with open(os.path.join(repo, "hooks", "answer.py"), encoding="utf-8") as f:
            text = f.read()
        with open(os.path.join(repo, "hooks", "answer.py"), "w", encoding="utf-8") as f:
            f.write(text.replace("LIMIT = 120 ", "LIMIT = 0.5 "))
        for kind, module in (("liaison", "liaison.py"), ("spec", "specmode.py")):
            with open(os.path.join(repo, "core", module), "a", encoding="utf-8") as f:
                f.write("\nimport time\ntime.sleep(30)\n")
            r = self.run_hook(self.hook(kind, repo), self.call(kind), own=True)
            self.assertEqual(r.returncode, 2, kind)
            self.assertIn(b"0.5 s", r.stderr, kind)

    @unittest.skipUnless(SHELL_LINE, "the settings run the guard without a shell here")
    def test_a_guard_that_was_ended_or_has_no_python(self):
        repo = self.copy()
        for kind, module in (("liaison", "liaison.py"), ("spec", "specmode.py")):
            with open(os.path.join(repo, "core", module), "w", encoding="utf-8") as f:
                f.write("import os\nos.kill(os.getpid(), 9)\n")
            self.assertEqual(self.run_hook(self.hook(kind, repo), self.call(kind)).returncode, 2, kind)
            gone = self.hook(kind, python=os.path.join(self.tmp, "no-python"))
            self.assertEqual(self.run_hook(gone, self.call(kind)).returncode, 2, kind)


class Codex(Stand):
    """Codex has one hook for every session of the hub (hosts/codex_rules)."""

    def rules(self, **got):
        path = os.path.join(self.tmp, "sessions", "maps-1", "codex-rules.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"deny": [], **got}, f)

    @unittest.skipUnless(SHELL_LINE, "there an exit code does not count for Codex: the hook's own deny does")
    def test_the_line_of_codex_ends_by_who_calls(self):
        from hosts import codex_rules
        hook, why = codex_rules._hook()
        self.assertIsNone(why)
        for ended in ("/bin/sh -c 'kill -9 $$' 2>/dev/null", os.path.join(self.tmp, "no-python") + " 2>/dev/null",
                      "(exit 1)", "(exit 2)"):
            line = hook["command"].replace(hook["command"].removesuffix(common.CODEX_ENDS), f"({ended})")
            for env in ({"HUB_CODEX_GUARD": "1"}, {"HUB_CORE_MODEL": "1"}):
                r = self.run_hook({**hook, "command": line}, self.call("liaison"), env=env)
                self.assertEqual(r.returncode, 2, (ended, env))
                self.assertIn(b"was not run", r.stderr, ended)   # the word Codex asks for
            # any other session: a failed hook as before — Codex goes on at every exit but 0 and 2
            r = self.run_hook({**hook, "command": line}, self.call("liaison"), env={"HUB_CODEX_GUARD": "",
                                                                                  "HUB_CORE_MODEL": ""})
            self.assertEqual((r.returncode, b"was not run" in r.stderr), (1, False), ended)
        r = self.run_hook({**hook, "command": hook["command"].replace(hook["command"].removesuffix(common.CODEX_ENDS),
                                                                      "(exit 0)")}, self.call("liaison"),
                          env={"HUB_CODEX_GUARD": "1"})
        self.assertEqual(r.returncode, 0)

    def test_the_hook_of_codex_past_its_limit(self):
        repo = self.copy()
        path = os.path.join(repo, "hooks", "deny_hint.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("LIMIT = 120 ", "LIMIT = 0.5 "))
        with open(os.path.join(repo, "platforms", "__init__.py"), "a", encoding="utf-8") as f:
            f.write("\nimport time\ntime.sleep(3)\n")
        self.rules()

        def run(guard):
            r = subprocess.run([sys.executable, path], input=json.dumps(self.call("liaison")).encode(),
                               capture_output=True, timeout=60,
                               env={**os.environ, "HUB_ON_CODEX": "1", "HUB_STATE_DIR": self.tmp,
                                    "HUB_SESSION": "maps-1", "HUB_CODEX_GUARD": guard, "HUB_CORE_MODEL": ""})
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout

        said = json.loads(run("1"))["hookSpecificOutput"]
        self.assertEqual(said["permissionDecision"], "deny")
        self.assertIn("0.5 s", said["permissionDecisionReason"])
        self.assertEqual(run(""), b"")   # an ordinary session waits, as before


class OrdinarySessions(unittest.TestCase):
    """No new refusals for a session that is neither the liaison nor a spec executor."""

    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="guards-host-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.argv = os.path.join(self.state, "argv")
        os.mkdir(self.argv)

    def test_claude_settings_of_an_ordinary_session_are_as_before(self):
        with open(common.write_hook_settings(os.path.join(self.state, "s.json")), encoding="utf-8") as f:
            hooks = json.load(f)["hooks"]
        entries = [h for groups in hooks.values() for g in groups for h in g["hooks"]]
        self.assertEqual({h["timeout"] for h in entries}, {10})
        self.assertFalse([h for h in entries if h.get("command", "").endswith(common.ENDS)
                          or "_guard.py" in json.dumps(h)])

    def test_the_codex_host_marks_only_the_guarded_sessions(self):
        from hosts.codex import CodexHost
        host = CodexHost(self.state, codex=(sys.executable, FAKE_CODEX), all_sessions=True, default_model="gpt-def",
                         env={"FAKE_ARGV_DIR": self.argv, "HUB_CODEX_GUARD": "1"})   # a stray one of the hub's own env
        spec = {"open": True, "path": "specs/d7/spec.md", "task": "d7", "boss": "maps"}
        cases = {"maps": {}, "maps-lead": {"minihub": True}, "specopen": {"spec": spec},
                 "specdone": {"spec": {**spec, "open": False}},
                 liaison.NAME: {"liaison": True, "cwd": liaison.workspace(self.state)}}
        try:
            for name, kw in cases.items():
                self.assertEqual(host.spawn(name, f"sid-{name}", **{"cwd": self.state, "model": "sonnet", **kw}),
                                 "spawned")
            end = time.time() + 30
            while time.time() < end and len(glob.glob(os.path.join(self.argv, "codex-*.json"))) < len(cases):
                host.poll()
                time.sleep(0.05)
            got = {}
            for name in cases:
                (path, *_) = glob.glob(os.path.join(self.argv, f"codex-{name}-[0-9]*.json"))
                with open(path, encoding="utf-8") as f:
                    got[name] = json.load(f)["env"].get("HUB_CODEX_GUARD")
        finally:
            host.kill_server()
        self.assertEqual(got, {"maps": None, "maps-lead": None, "specopen": "1", "specdone": None, liaison.NAME: "1"})


if __name__ == "__main__":
    unittest.main()
