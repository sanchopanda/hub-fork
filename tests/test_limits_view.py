"""The limits board in the page's snapshot and in `hub limits`."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

import platforms
from core import journal, views

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HUB = os.path.join(ROOT, "bin", "hub")


class Board(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="limits-view-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.j = journal.Journal(os.path.join(self.state, "journal.jsonl"))
        now = time.time()
        self.now = now
        self.j.append("account.limits", None, {"status": "allowed", "windows": {
            "five_hour": {"used": 0.62, "resets": now + 7800}, "seven_day": {"used": 0.31, "resets": now + 3 * 86400}}},
            ts=now - 30)
        self.j.append("limits.read", None, {"provider": "agy", "channel": "core", "owner": False, "error": None, "windows": [
            {"key": "gemini_five_hour", "label": "Gemini Models · 5 hours", "used": 0.01, "resets": now + 3600}]},
            ts=now - 1200)

    def hub(self, *args):
        env = {**os.environ, "HUB_STATE_DIR": self.state, "HUB_CLI_WAIT": "0", "HUB_LANG": "en"}
        for k in ("HUB_SESSION", "HUB_EXTENSION", "HUB_MODULE", "HUB_WEB_PORT"):
            env.pop(k, None)
        return subprocess.run([sys.executable, HUB, *args], env=env, capture_output=True, text=True, encoding="utf-8",
                              timeout=60, stdin=subprocess.DEVNULL)

    def test_the_snapshot_has_the_four_providers_without_an_age(self):
        r = views.Reader()
        r.feed_all([e for e in journal.Journal(os.path.join(self.state, "journal.jsonl")).read_all()]
                   if hasattr(journal.Journal, "read_all") else self.events())
        got = r.snapshot()["provider_limits"]
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertEqual(got["claude"]["windows"][0]["used"], 0.62)
        self.assertNotIn("age", got["claude"])
        self.assertEqual(got["codex"]["windows"], [])

    def events(self):
        with open(os.path.join(self.state, "journal.jsonl"), encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_hub_limits_prints_a_line_per_provider(self):
        out = self.hub("limits")
        self.assertEqual(out.returncode, 0, out.stderr)
        lines = out.stdout.strip().splitlines()
        self.assertEqual([x.split(":")[0] for x in lines], ["claude", "codex", "agy", "opencode"])
        self.assertIn("5 hours 62%, resets", lines[0])
        self.assertIn("week 31%", lines[0])
        self.assertIn("no data yet", lines[1])
        self.assertIn("Gemini Models · 5 hours 1%", lines[2])
        self.assertIn("data 20 min old", lines[2])

    def test_hub_limits_json(self):
        got = json.loads(self.hub("limits", "--json").stdout)
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertAlmostEqual(got["claude"]["age"], 30, delta=60)

    def test_help_lists_the_command(self):
        self.assertIn("  limits ", self.hub("--help").stdout)


if __name__ == "__main__":
    unittest.main()
