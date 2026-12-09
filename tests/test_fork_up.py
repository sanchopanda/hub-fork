"""tools/fork_up.sh: the copy's Claude runs on the machine's own Claude Code sign-in: no token, no vault secret, no folder of
the calling session's."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import stat
import subprocess
import sys
import tempfile
import unittest

import platforms

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "tools", "fork_up.sh")

# a stand-in for `hub`: it must not even be asked for a secret
HUB = '''#!/usr/bin/env python3
import sys
sys.stderr.write("hub was called: " + " ".join(sys.argv[1:]))
sys.exit(3)
'''


class ForkUp(unittest.TestCase):
    def setUp(self):
        if sys.platform == "win32":
            self.skipTest("a bash script of the Mac")
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="fork-up-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.bin = os.path.join(self.dir, "bin")
        self.state = os.path.join(self.dir, "home", ".hub-fork")
        os.makedirs(self.bin)
        os.makedirs(self.state)
        open(os.path.join(self.state, "journal.jsonl"), "w").close()
        for name, body in (("hub", HUB), ("sandbox-exec", "#!/usr/bin/env python3\n"), ("codex", "#!/usr/bin/env python3\n")):
            path = os.path.join(self.bin, name)
            with open(path, "w") as f:
                f.write(body)
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def run_up(self, **env):
        e = {**os.environ, "PATH": self.bin + os.pathsep + os.environ["PATH"], "HOME": os.path.join(self.dir, "home"),
             "FORK_STATE": self.state, "FORK_PYTHON": sys.executable, "FORK_CODEX_BIN": os.path.join(self.bin, "codex"),
             "FORK_UP_DRY_RUN": "1", **env}
        for k in ("FORK_SECRET_DONE", "FORK_CLAUDE_CONFIG_DIR", "CLAUDE_CONFIG_DIR", "FORK_CONFIG", "CLAUDE_CODE_OAUTH_TOKEN"):
            if k not in env:
                e.pop(k, None)
        os.makedirs(e["HOME"], exist_ok=True)
        return subprocess.run(["bash", SCRIPT], env=e, capture_output=True, text=True, timeout=60,   # portable: the Mac's script
                              stdin=subprocess.DEVNULL)

    def test_claude_gets_no_token_and_no_folder_of_its_own(self):
        done = self.run_up()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("token_length=0 config= open= isolated=1\n", done.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "claude-home")))

    def test_codex_is_not_forced_on_the_copy_it_is_found_when_installed(self):
        # the core finds an installed Codex itself (core/enginecatalog.binary): no HUB_CODEX=1, and a machine with no real codex
        # still brings the copy up (the page says "not installed")
        with open(SCRIPT, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("export HUB_CODEX=1", text)
        done = self.run_up(FORK_CODEX_BIN="")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_callers_token_and_folder_never_leak_in(self):
        done = self.run_up(CLAUDE_CODE_OAUTH_TOKEN="callers-own-token", CLAUDE_CONFIG_DIR="/somewhere/else")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("token_length=0 config= open= isolated=1\n", done.stdout)
        self.assertNotIn("callers-own-token", done.stdout + done.stderr)

    def test_the_copy_is_isolated_from_the_other_hubs_of_the_machine(self):
        self.assertIn("isolated=1", self.run_up().stdout)

    def test_the_vault_is_not_asked_for_anything(self):
        done = self.run_up()
        self.assertNotIn("hub was called", done.stderr)

    def test_the_folder_of_the_setting_is_the_one_the_sandbox_opens_and_the_page_compares_with(self):
        config = os.path.join(self.state, "config")
        os.makedirs(config)
        with open(os.path.join(config, "hub.json"), "w") as f:
            f.write('{"claude_config_dir": "' + os.path.join(self.dir, "named") + '"}')
        done = self.run_up()
        self.assertIn(f"open={os.path.join(self.dir, 'named')} ", done.stdout)

    def test_the_variable_is_the_first_value_of_the_setting(self):
        done = self.run_up(FORK_CLAUDE_CONFIG_DIR=os.path.join(self.dir, "first"))
        self.assertIn(f"open={os.path.join(self.dir, 'first')} ", done.stdout)
        self.assertIn(os.path.join(self.dir, "first"), open(os.path.join(self.state, "config", "hub.json")).read())


if __name__ == "__main__":
    unittest.main()
