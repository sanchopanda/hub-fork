"""The sandbox profile of a fork copy: no writes into the owner's home folder except where the copy and its engines write."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import platforms
from tools import fork_guard

SANDBOX = shutil.which("sandbox-exec")


class Profile(unittest.TestCase):
    def test_the_denial_comes_first_the_allowances_after_it_and_the_personal_hub_last(self):
        text = fork_guard.profile("/h", "/h/.hub-fork", "/h/.hub-fork/config", "/h/.hub-personal", "/h/.config/hub-personal")
        lines = text.splitlines()
        deny = lines.index('(deny file-write* (subpath "/h"))')
        allows = [i for i, x in enumerate(lines) if x.startswith("(allow file-write*")]
        self.assertTrue(allows and min(allows) > deny)
        self.assertTrue(lines[-1].startswith("(deny file-write*") and "/h/.hub-personal" in lines[-1]
                        and "/h/.config/hub-personal" in lines[-1])
        self.assertIn('"/h/.hub-fork"', text)
        for engine in (".codex/auth.json", ".gemini", ".opencode"):
            self.assertIn(f'"/h/{engine}"', text)
        self.assertNotIn('"/h/.codex"', text)      # only the sign-in file of codex, not its folder
        self.assertIn('"/h/.claude"', text)         # no folder chosen: the machine's own sign-in renews there
        self.assertNotIn('.claude-work', text)      # the working hub's folder opens only when the setting names it
        self.assertNotIn('"/h/.config"', text)     # nor the settings folder with the machine's hub registry

    def test_nothing_of_the_owners_own_is_in_the_allowances(self):
        text = fork_guard.profile("/h", "/h/.hub-fork", "/h/.hub-fork/config", "/h/.hub-personal", "/h/.config/hub-personal")
        for owned in ("Documents", "Desktop", "code", "Downloads"):
            self.assertNotIn(f'/h/{owned}"', text)

    def test_the_extra_allowance_is_a_path_the_owner_names(self):
        text = fork_guard.profile("/h", "/h/s", "/h/c", "/h/lp", "/h/lc", extra=["/h/open"])
        self.assertIn('(subpath "/h/open")', text)

    def test_quotes_in_a_path_cannot_break_the_profile(self):
        self.assertEqual(fork_guard.quote('a"b'), '"a\\"b"')


@unittest.skipUnless(SANDBOX and sys.platform == "darwin", "macOS sandbox-exec")
class Real(unittest.TestCase):
    """The real sandbox with a made-up home folder (the temp folder is not in the allowances here)."""

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="guard-home-"))
        self.addCleanup(platforms.current.rmtree, self.home)
        for sub in (".hub-fork", ".hub-fork/config", ".hub-personal", ".config/hub-personal", ".claude-work", ".claude", ".codex", ".gemini",
                    ".config/agents-hub/hubs", "Storage", "code/repo"):
            os.makedirs(os.path.join(self.home, sub))
        self.profile = fork_guard.profile(self.home, os.path.join(self.home, ".hub-fork"),
                                          os.path.join(self.home, ".hub-fork", "config"),
                                          os.path.join(self.home, ".hub-personal"),
                                          os.path.join(self.home, ".config", "hub-personal"), temp=())

    def touch(self, rel):
        path = os.path.join(self.home, rel)
        done = subprocess.run([SANDBOX, "-p", self.profile, "/usr/bin/touch", path], capture_output=True, text=True,
                              timeout=30)
        return done.returncode == 0 and os.path.exists(path)

    def test_the_copys_own_folders_and_the_engines_are_writable(self):
        for rel in (".hub-fork/x", ".hub-fork/config/x", ".claude/x", ".claude.json", ".claude.json.backup", ".claude.json.lock", ".claude.json.tmp.1.2", ".codex/auth.json", ".gemini/x"):
            self.assertTrue(self.touch(rel), rel)

    def test_a_chosen_claude_folder_is_the_only_claude_place_that_opens(self):
        work = os.path.join(self.home, ".claude-work")
        profile = fork_guard.profile(self.home, os.path.join(self.home, ".hub-fork"), os.path.join(self.home, ".hub-fork", "config"),
                                     os.path.join(self.home, ".hub-personal"), os.path.join(self.home, ".config", "hub-personal"),
                                     temp=(), claude_dir=work)
        for rel, ok in ((".claude-work/x", True), (".claude/x", False), (".claude.json", False)):
            path = os.path.join(self.home, rel)
            done = subprocess.run([SANDBOX, "-p", profile, "/usr/bin/touch", path], capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode == 0 and os.path.exists(path), ok, rel)

    def test_the_owners_files_and_repositories_are_not(self):
        for rel in ("Storage/x.md", "code/repo/x", "top-level-file", ".config/agents-hub/hubs/fork.json", ".codex/other", ".claude-work/x", ".claude.jsonx/y", ".claudeish/x"):
            self.assertFalse(self.touch(rel), rel)

    def test_the_personal_hub_is_not(self):
        for rel in (".hub-personal/x", ".config/hub-personal/x"):
            self.assertFalse(self.touch(rel), rel)

    def test_reads_are_free(self):
        os.makedirs(os.path.join(self.home, "Storage"), exist_ok=True)
        with open(os.path.join(self.home, "Storage", "a.md"), "w") as f:
            f.write("x")
        done = subprocess.run([SANDBOX, "-p", self.profile, "/bin/cat", os.path.join(self.home, "Storage", "a.md")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout), (0, "x"))


if __name__ == "__main__":
    unittest.main()
