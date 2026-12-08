"""tools/fork_up.sh: the copy's Claude sign-in comes only from the hub's vault (secret fork-claude-token), never printed."""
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
TOKEN = "stub-token-value-12345"

# a stand-in for `hub`: `secret list` names the secrets, `secret exec --env VAR=name -- cmd` runs cmd with VAR set
HUB = '''#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
if a[:2] == ["secret", "list"]:
    print("\\n".join(os.environ.get("STUB_SECRETS", "").split()) or "no secrets")
elif a[:2] == ["secret", "exec"]:
    var, _, name = a[3].partition("=")
    i = a.index("--")
    env = dict(os.environ)
    env[var] = "%s"
    os.execvpe(a[i + 1], a[i + 1:], env)
''' % TOKEN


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

    def run_up(self, secrets="", **env):
        e = {**os.environ, "PATH": self.bin + os.pathsep + os.environ["PATH"], "HOME": os.path.join(self.dir, "home"),
             "FORK_STATE": self.state, "FORK_PYTHON": sys.executable, "FORK_CODEX_BIN": os.path.join(self.bin, "codex"),
             "FORK_UP_DRY_RUN": "1", "STUB_SECRETS": secrets, **env}
        for k in ("FORK_SECRET_DONE", "FORK_CLAUDE_CONFIG_DIR", "CLAUDE_CONFIG_DIR", "FORK_CONFIG"):
            if k not in env:
                e.pop(k, None)
        os.makedirs(e["HOME"], exist_ok=True)
        return subprocess.run(["bash", SCRIPT], env=e, capture_output=True, text=True, timeout=60,   # portable: the Mac's script
                              stdin=subprocess.DEVNULL)

    def test_the_secret_becomes_the_copys_token_and_claude_gets_a_folder_inside_the_copy(self):
        done = self.run_up(secrets="other fork-claude-token")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f"token_length={len(TOKEN)} config={self.state}/claude-home", done.stdout)
        self.assertTrue(os.path.isdir(os.path.join(self.state, "claude-home")))

    def test_the_value_is_never_printed(self):
        done = self.run_up(secrets="fork-claude-token")
        self.assertNotIn(TOKEN, done.stdout + done.stderr)

    def test_without_the_secret_claude_is_left_alone_and_the_callers_token_does_not_leak_in(self):
        done = self.run_up(secrets="other", CLAUDE_CODE_OAUTH_TOKEN="callers-own-token")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("token_length=0 config=\n", done.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "claude-home")))

    def test_a_named_claude_folder_wins_over_the_default_one(self):
        done = self.run_up(secrets="fork-claude-token", FORK_CLAUDE_CONFIG_DIR=os.path.join(self.dir, "named"))
        self.assertIn(f"token_length={len(TOKEN)} config={os.path.join(self.dir, 'named')}", done.stdout)

    def test_the_secrets_name_can_be_changed(self):
        done = self.run_up(secrets="mine", FORK_CLAUDE_SECRET="mine")
        self.assertIn(f"token_length={len(TOKEN)}", done.stdout)


if __name__ == "__main__":
    unittest.main()
