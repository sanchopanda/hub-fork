"""The fork copy shares the machine's Codex sign-in FILE (a symlink), never a copy of the token."""
import tests  # noqa: F401 — keeps the machine's settings out
import os
import tempfile
import unittest

import platforms
from tools import fork_codex_link


class ForkCodexLink(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="fork-codex-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.state = os.path.join(self.dir, "state")
        self.shared = os.path.join(self.dir, "shared")
        os.makedirs(self.state)
        os.makedirs(self.shared)
        self.auth = os.path.join(self.state, "codex-home", "auth.json")

    def _shared_login(self):
        with open(os.path.join(self.shared, "auth.json"), "w", encoding="utf-8") as f:
            f.write("{}")

    def test_links_to_the_shared_file_not_a_copy(self):
        self._shared_login()
        self.assertEqual(fork_codex_link.link(self.state, self.shared), "linked")
        self.assertTrue(os.path.islink(self.auth))
        self.assertEqual(os.readlink(self.auth), os.path.join(self.shared, "auth.json"))

    def test_a_refresh_in_the_shared_file_reaches_the_copy(self):
        self._shared_login()
        fork_codex_link.link(self.state, self.shared)
        with open(os.path.join(self.shared, "auth.json"), "w", encoding="utf-8") as f:
            f.write('{"n": 2}')
        with open(self.auth, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"n": 2}')

    def test_own_sign_in_is_left_alone(self):
        self._shared_login()
        os.makedirs(os.path.dirname(self.auth))
        with open(self.auth, "w", encoding="utf-8") as f:
            f.write("own")
        self.assertEqual(fork_codex_link.link(self.state, self.shared), "kept")
        self.assertFalse(os.path.islink(self.auth))

    def test_no_shared_sign_in_links_nothing(self):
        self.assertEqual(fork_codex_link.link(self.state, self.shared), "missing")
        self.assertFalse(os.path.lexists(self.auth))

    def test_second_run_is_a_no_op(self):
        self._shared_login()
        fork_codex_link.link(self.state, self.shared)
        self.assertEqual(fork_codex_link.link(self.state, self.shared), "kept")


if __name__ == "__main__":
    unittest.main()
