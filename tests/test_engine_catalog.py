"""Per-engine model catalogs: parsing what `agy models` and `opencode models` print, the five-minute cache, a failing source."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import platforms
from core import enginecatalog

AGY_OUT = """Fetching available models...
gemini-4-neon-high\tGemini 4 Neon (High)
gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)
gemini-4-neon-medium\tGemini 4 Neon (Medium)
gemini-4-neon-low\tGemini 4 Neon (Low)
gemini-4-carbon-high\tGemini 4 Carbon (High)
gemini-pro-orchestrator-neon\tOrchestrator (Neon)
claude-opus-5-5-low\tClaude Opus 5.5 (Low)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
"""
OPENCODE_OUT = """opencode/big-pickle
deepseek/deepseek-v4-pro
lmstudio/qwen/qwen3-coder-30b
openrouter/~moonshotai/kimi-latest
"""


class Parsing(unittest.TestCase):
    def test_agy_login_status_uses_the_installed_cli_and_only_the_status_command(self):
        run = mock.Mock(return_value=subprocess.CompletedProcess([], 0))
        with mock.patch.object(enginecatalog, "_native", return_value=True):
            self.assertEqual(enginecatalog.agy_auth({"real_path": "test-agy", "version": "1.6.1"}, run=run), "known")
            run.assert_called_once_with(["test-agy", "login", "--status"], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            run.return_value.returncode = 1
            self.assertEqual(enginecatalog.agy_auth({"real_path": "test-agy", "version": "1.6.1"}, run=run), "profile_out")
            run.reset_mock()
            self.assertEqual(enginecatalog.agy_auth({"real_path": "old-agy", "version": "1.5.30"}, run=run), "unknown")
            run.assert_not_called()

    def test_agy_models_are_grouped_by_level(self):
        models = {m["id"]: m for m in enginecatalog.parse_agy(AGY_OUT)}
        self.assertEqual(models["gemini-4-neon"]["efforts"], ["low", "medium", "high"])   # xhigh is not offered
        self.assertEqual(models["gemini-4-neon"]["label"], "Gemini 4 Neon")
        self.assertEqual(models["gemini-4-carbon"]["efforts"], ["high"])
        self.assertEqual(models["claude-opus-5-5"]["efforts"], ["low", "high"])
        self.assertEqual(models["gemini-pro-orchestrator-neon"]["efforts"], [])   # no level in its id
        self.assertNotIn("Fetching", " ".join(models))

    def test_agy_order_is_the_engines(self):
        self.assertEqual([m["id"] for m in enginecatalog.parse_agy(AGY_OUT)],
                         ["gemini-4-neon", "gemini-4-carbon", "gemini-pro-orchestrator-neon", "claude-opus-5-5"])

    def test_opencode_models_keep_their_provider(self):
        got = enginecatalog.parse_opencode(OPENCODE_OUT)
        self.assertEqual([m["id"] for m in got], ["opencode/big-pickle", "deepseek/deepseek-v4-pro",
                                                  "lmstudio/qwen/qwen3-coder-30b", "openrouter/~moonshotai/kimi-latest"])
        self.assertTrue(all(m["efforts"] == [] for m in got))

    def test_an_agy_id_of_a_model_roundtrips_through_the_choice(self):
        from core import engines
        for m in enginecatalog.parse_agy(AGY_OUT):
            for level in m["efforts"]:
                self.assertEqual(engines.split_agy(engines.agy_id(m["id"], level)), (m["id"], level))


class Cache(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="engine-catalog-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.calls = []
        fake = os.path.join(self.state, "fake-agy")
        with open(fake, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
        auth, config = os.path.join(self.state, "auth.json"), os.path.join(self.state, "opencode.json")
        with open(auth, "w", encoding="utf-8") as f:   # the providers of OPENCODE_OUT are connected: deepseek and openrouter by sign-in, LM Studio by its server
            json.dump({"deepseek": {"type": "api", "key": "k"}, "openrouter": {"type": "api", "key": "k"}}, f)
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"provider": {"lmstudio": {"options": {"baseURL": "http://192.0.2.7:1234"}}}}, f)
        env = mock.patch.dict(os.environ, {"HUB_AGY_BIN": fake, "HUB_OPENCODE_BIN": fake, "HUB_OPENCODE_AUTH": auth, "HUB_OPENCODE_CONFIG": config})
        env.start()
        self.addCleanup(env.stop)
        up = mock.patch("core.opencodeaccounts.answers", lambda url: True)
        up.start()
        self.addCleanup(up.stop)

    def run_ok(self, out):
        def run(argv, timeout=0):
            self.calls.append(argv)
            return 0, out
        return run

    def test_a_list_is_read_once_in_five_minutes(self):
        first = enginecatalog.read("agy", self.state, now=1000, run=self.run_ok(AGY_OUT))
        again = enginecatalog.read("agy", self.state, now=1200, run=self.run_ok("nothing"))
        self.assertTrue(first["ok"] and again["ok"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(again["age"], 200)
        self.assertEqual([m["id"] for m in again["models"]][:1], ["gemini-4-neon"])
        enginecatalog.read("agy", self.state, now=1000 + enginecatalog.TTL + 1, run=self.run_ok(AGY_OUT))
        self.assertEqual(len(self.calls), 2)

    def test_a_failing_source_gives_the_old_list_with_its_age_and_one_line(self):
        enginecatalog.read("opencode", self.state, now=1000, run=self.run_ok(OPENCODE_OUT))

        def boom(argv, timeout=0):
            raise subprocess.TimeoutExpired(argv, timeout)
        got = enginecatalog.read("opencode", self.state, now=2000, run=boom)
        self.assertFalse(got["ok"])
        self.assertEqual(got["age"], 1000)
        self.assertEqual(len(got["models"]), 4)
        self.assertIn("did not list", got["error"])
        self.assertNotIn("\n", got["error"])

    def test_opencodes_list_has_only_the_providers_that_are_connected(self):
        with open(os.path.join(self.state, "auth.json"), "w", encoding="utf-8") as f:
            json.dump({"deepseek": {"type": "api", "key": "k"}}, f)
        with mock.patch("core.opencodeaccounts.answers", lambda url: False):
            got = enginecatalog.read("opencode", self.state, now=1, run=self.run_ok(OPENCODE_OUT))
        self.assertEqual([m["id"] for m in got["models"]], ["opencode/big-pickle", "deepseek/deepseek-v4-pro"])   # no account for openrouter, LM Studio is down
        again = enginecatalog.read("opencode", self.state, now=1 + enginecatalog.TTL + 1, run=self.run_ok(OPENCODE_OUT))
        self.assertEqual([m["id"] for m in again["models"]], ["opencode/big-pickle", "deepseek/deepseek-v4-pro", "lmstudio/qwen/qwen3-coder-30b"])   # the server is up: its models are back

    def test_no_binary_is_a_plain_error(self):
        with mock.patch.dict(os.environ, {"HUB_AGY_BIN": os.path.join(self.state, "missing")}):
            got = enginecatalog.read("agy", self.state, now=1, run=self.run_ok(AGY_OUT))
        self.assertEqual((got["ok"], got["models"], got["age"]), (False, [], None))
        self.assertIn("not installed", got["error"])
        self.assertEqual(self.calls, [])

    def test_an_empty_answer_is_an_error_not_an_empty_list(self):
        got = enginecatalog.read("agy", self.state, now=1, run=self.run_ok("Fetching available models...\n"))
        self.assertFalse(got["ok"])
        self.assertIn("signed in", got["error"])

    def test_the_page_gets_the_old_list_at_once_and_the_engine_is_read_again_behind_it(self):
        enginecatalog.read("opencode", self.state, now=1000, run=self.run_ok(OPENCODE_OUT))
        release, started = threading.Event(), threading.Event()

        def slow(argv, timeout=0):
            started.set()
            release.wait(10)
            return 0, "deepseek/deepseek-v4-pro\n"
        got = enginecatalog.read("opencode", self.state, now=5000, run=slow, stale_ok=True)
        self.assertEqual((got["ok"], len(got["models"]), got["age"]), (True, 4, 4000))   # the old list, not waited for
        self.assertTrue(started.wait(5))
        self.assertEqual(len(enginecatalog.read("opencode", self.state, now=5001, run=slow, stale_ok=True)["models"]), 4)
        release.set()
        end = time.time() + 5
        while time.time() < end and len(enginecatalog.read("opencode", self.state, now=5002)["models"]) != 1:
            time.sleep(0.05)
        self.assertEqual([m["id"] for m in enginecatalog.read("opencode", self.state, now=5002)["models"]],
                         ["deepseek/deepseek-v4-pro"])

    def test_the_engines_are_read_side_by_side(self):
        running, peak, lock = [0], [0], threading.Lock()

        def source(state_dir, run):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(0.2)
            with lock:
                running[0] -= 1
            return [], "off"
        with mock.patch.dict(enginecatalog.SOURCES, {p: source for p in enginecatalog.SOURCES}):
            enginecatalog.read_all(self.state, now=1)
        self.assertGreater(peak[0], 1)

    def test_claude_is_the_constant_list(self):
        got = enginecatalog.read("claude", self.state, now=1)
        self.assertEqual([m["id"] for m in got["models"]], ["opus", "sonnet", "fable", "haiku"])
        self.assertEqual(got["models"][0]["efforts"], ["low", "medium", "high", "xhigh", "max"])

    def test_claude_names_the_versions_its_aliases_stand_for(self):
        rows = [{"value": "default", "resolvedModel": "claude-opus-9-1"}, {"value": "opus", "resolvedModel": "claude-opus-9-1"},
                {"value": "claude-fable-9-2[1m]", "resolvedModel": "claude-fable-9-2"},
                {"value": "sonnet", "resolvedModel": "claude-sonnet-9-20300101"}, {"value": "haiku"}, "junk"]
        answer = json.dumps({"type": "control_response", "response": {"subtype": "success", "response": {"models": rows}}})
        asked = []

        def run(argv, **kw):
            asked.append((argv, kw))
            return 0, "not json\n[]\n" + answer + "\n"
        with mock.patch.dict(os.environ, {"HUB_NO_MODEL": "", "HUB_CLAUDE": "/bin/echo"}):
            got = enginecatalog.read("claude", self.state, now=1, run=run)
        self.assertEqual([(m["id"], m["label"]) for m in got["models"]],
                         [("opus", "Opus 9.1"), ("sonnet", "Sonnet 9"), ("fable", "Fable 9.2"), ("haiku", "Haiku")])
        self.assertEqual(json.loads(asked[0][1]["input"])["request"], {"subtype": "initialize"})   # no turn, no model call

    def test_claude_that_does_not_answer_keeps_the_plain_names(self):
        def slow(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 1)
        for run in (slow, lambda argv, **kw: (1, "")):
            with mock.patch.dict(os.environ, {"HUB_NO_MODEL": "", "HUB_CLAUDE": "/bin/echo"}):
                models, _ = enginecatalog._claude(self.state, run)
            self.assertEqual([m["label"] for m in models], ["Opus", "Sonnet", "Fable", "Haiku"])

    def test_read_all_has_four_providers_and_their_efforts(self):
        with mock.patch.object(enginecatalog, "_from_engine", return_value=([], "off")):
            got = enginecatalog.read_all(self.state, now=1)
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertEqual(got["agy"]["efforts"], ["low", "medium", "high"])


if __name__ == "__main__":
    unittest.main()
