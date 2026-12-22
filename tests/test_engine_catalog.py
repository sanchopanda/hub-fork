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

    def test_read_all_has_four_providers_and_their_efforts(self):
        with mock.patch.object(enginecatalog, "_from_engine", return_value=([], "off")):
            got = enginecatalog.read_all(self.state, now=1)
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertEqual(got["agy"]["efforts"], ["low", "medium", "high"])


LEVELS = ["low", "medium", "high", "xhigh", "max"]


def row(value, full, **more):
    return {"value": value, "resolvedModel": full, "displayName": value.capitalize(), "description": "", "supportsEffort": True,
            "supportedEffortLevels": LEVELS, **more}


ROWS = [row("default", "claude-opus-9-1"), row("opus", "claude-opus-9-1"), row("sonnet", "claude-sonnet-9-20300101"),
        row("haiku", "claude-haiku-9-5", supportsEffort=False), row("mythos", "claude-mythos-2-1", supportedEffortLevels=["low", "high", "new"])]


def answer(rows, **more):
    body = {"claude_code_version": "9.9.9", "account": {"email": "someone@example.com"}, **more}
    if rows is not None:
        body["models"] = rows
    return "not json\n[]\n" + json.dumps({"type": "control_response", "response": {"subtype": "success", "response": body}}) + "\n"


class Claude(unittest.TestCase):
    """Claude's models come from Claude Code's answer to `initialize`; its last good answer outlives any failure."""

    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="claude-models-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.exe = os.path.join(self.state, "claude")
        with open(self.exe, "w", encoding="utf-8") as f:
            f.write("one")
        env = mock.patch.dict(os.environ, {"HUB_NO_MODEL": "", "HUB_CLAUDE": self.exe, "CLAUDE_CONFIG_DIR": self.state,
                                           "HUB_CONFIG": os.path.join(self.state, "hub.json")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(enginecatalog._failed.clear)
        self.addCleanup(enginecatalog.ACCOUNT.update, active=None)
        self.asked, self.out = [], (0, answer(ROWS))

    def run_it(self, argv, **kw):
        self.asked.append((argv, kw))
        if isinstance(self.out, Exception):
            raise self.out
        return self.out

    def read(self, now, **kw):
        return enginecatalog.read("claude", self.state, now=now, run=self.run_it, **kw)

    def test_the_answer_gives_the_models_their_versions_and_levels(self):
        got = self.read(1)
        self.assertEqual([(m["id"], m["label"], m["efforts"]) for m in got["models"]],
                         [("opus", "Opus 9.1", LEVELS), ("sonnet", "Sonnet 9", LEVELS), ("haiku", "Haiku 9.5", []),
                          ("claude-mythos-2-1", "Mythos 2.1", ["low", "high"])])   # a new model is there; the core knows no level "new"
        self.assertTrue(got["ok"])
        self.assertEqual(enginecatalog.claude_models(self.state), (got["models"], True))
        self.assertEqual(enginecatalog.claude_named("mythos", self.state), "claude-mythos-2-1")
        self.assertEqual([enginecatalog.claude_named(m, self.state) for m in ("opus", "claude-opus-5-5", "default", "")],
                         ["opus", "claude-opus-5-5", "default", ""])

    def test_every_listed_model_passes_the_cores_gate(self):
        from core import catalog
        self.assertTrue(all(catalog.known_model(m["id"]) for m in self.read(1)["models"]))

    def test_the_process_has_no_turn_no_hooks_no_mcp_and_nothing_of_the_hub(self):
        with mock.patch.dict(os.environ, {"HUB_STATE_DIR": self.state, "CLAUDECODE": "1", "CLAUDE_CODE_MESSAGING_SOCKET": "/s"}):
            self.read(1)
        argv, kw = self.asked[0]
        self.assertEqual([json.loads(x)["request"] for x in kw["input"].splitlines()], [{"subtype": "initialize"}])
        self.assertEqual(argv[0], self.exe)
        for flag, value in (("--setting-sources", ""), ("--tools", "")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(kw["timeout"], enginecatalog.CLAUDE_TIMEOUT)
        self.assertEqual([k for k in kw["env"] if k.startswith("HUB_") or k in ("CLAUDECODE", "CLAUDE_CODE_MESSAGING_SOCKET")], [])
        self.assertEqual(kw["env"]["CLAUDE_CONFIG_DIR"], self.state)

    def test_nothing_of_the_account_is_kept(self):
        with open(os.path.join(self.state, ".claude.json"), "w", encoding="utf-8") as f:
            json.dump({"oauthAccount": {"accountUuid": "uuid-of-someone", "emailAddress": "someone@example.com"}}, f)
        self.read(1)
        with open(enginecatalog._path(self.state, "claude"), encoding="utf-8") as f:
            kept = f.read()
        self.assertNotIn("someone", kept)

    def test_names_come_from_the_answer_only(self):
        rows = [row("opus", "", description="Opus 9.3 · For complex work"), row("sonnet", "my-gateway-model", displayName="Sonnet"),
                row("claude-fable-9-2[1m]", "claude-fable-9-2"), row("opusplan", "claude-haiku-9-5"), row("haiku", "claude-haiku-9-5"),
                row("custom", "my-gateway-model"), "junk", {"value": 5}]
        models, version = enginecatalog.parse_claude(answer(rows))
        self.assertEqual([(m["id"], m["label"]) for m in models],
                         [("opus", "Opus 9.3"), ("sonnet", "Sonnet"), ("claude-fable-9-2[1m]", "Fable 9.2 (1M)"), ("haiku", "Haiku 9.5")])
        self.assertEqual(version, "9.9.9")

    def test_the_model_default_stands_for_goes_first(self):
        listed = [row("sonnet", "claude-sonnet-9"), row("fable", "claude-fable-9-2"), row("opus", "claude-opus-9-1")]
        ids = lambda rows: [m["id"] for m in enginecatalog.parse_claude(answer(rows))[0]]   # noqa: E731
        self.assertEqual(ids([row("default", "claude-opus-9-1[1m]"), *listed]), ["opus", "sonnet", "fable"])
        self.assertEqual(ids([row("default", "claude-other-1"), *listed]), ["sonnet", "fable", "opus"])
        self.assertEqual(ids(listed), ["sonnet", "fable", "opus"])

    def test_an_older_claude_code_without_levels_keeps_the_engines_ones(self):
        models, _ = enginecatalog.parse_claude(answer([{"value": "opus", "resolvedModel": "claude-opus-9-1"}]))
        self.assertEqual(models, [{"id": "opus", "label": "Opus 9.1", "efforts": LEVELS}])

    def test_a_failure_after_a_good_answer_keeps_the_versions_and_the_new_models(self):
        good, now = self.read(1)["models"], 1
        for out in (subprocess.TimeoutExpired("claude", 1), OSError("gone"), (1, ""), (0, answer([])), (0, answer(None))):
            enginecatalog._failed.clear()
            now += enginecatalog.TTL + 1
            self.out = out
            got = self.read(now)
            self.assertEqual((got["ok"], got["models"]), (False, good), out)
            self.assertNotIn("\n", got["error"])
            self.assertEqual(enginecatalog.claude_models(self.state), (good, True))

    def test_until_it_has_answered_the_aliases_have_no_versions(self):
        for out in (subprocess.TimeoutExpired("claude", 1), (0, answer(None))):   # no answer; a Claude Code without `models`
            enginecatalog._failed.clear()
            self.out = out
            got = self.read(1)
            self.assertFalse(got["ok"])
            self.assertEqual([m["label"] for m in got["models"]], ["Opus", "Sonnet", "Fable", "Haiku"])
            self.assertFalse(enginecatalog.claude_models(self.state)[1])

    def test_a_failure_is_not_asked_again_at_once(self):
        self.out = (0, answer(None))
        self.read(1)
        self.read(2)
        self.assertEqual(len(self.asked), 1)
        self.read(1 + enginecatalog.RETRY)
        self.read(2 + 2 * enginecatalog.RETRY)   # the second wait is twice as long
        self.assertEqual(len(self.asked), 2)

    def test_another_version_or_sign_in_is_asked_at_once(self):
        self.read(1)
        self.read(2)
        self.assertEqual(len(self.asked), 1)
        with open(self.exe, "w", encoding="utf-8") as f:
            f.write("another version")
        self.read(3)
        self.assertEqual(len(self.asked), 2)
        with open(os.path.join(self.state, ".claude.json"), "w", encoding="utf-8") as f:
            json.dump({"oauthAccount": {"accountUuid": "another"}}, f)
        self.read(4)
        self.assertEqual(len(self.asked), 3)
        enginecatalog.ACCOUNT["active"] = "spare"
        with mock.patch("core.profiles.model_env", lambda env, account, state=None: {**env, "WHO": account}):
            self.read(5)
        self.assertEqual(self.asked[3][1]["env"]["WHO"], "spare")

    def test_a_session_does_not_ask_with_its_own_environment(self):
        with mock.patch.dict(os.environ, {"HUB_SESSION": "maps"}):
            self.assertFalse(self.read(1)["ok"])
        self.assertEqual(self.asked, [])

    def test_the_file_of_an_earlier_release_is_not_the_engines_word(self):
        os.makedirs(os.path.join(self.state, "cache"))
        with open(enginecatalog._path(self.state, "claude"), "w", encoding="utf-8") as f:   # its constant list
            json.dump({"ts": 1, "models": [{"id": "opus", "label": "Opus", "efforts": LEVELS}]}, f)
        self.assertFalse(enginecatalog.claude_models(self.state)[1])
        self.assertEqual(self.read(2)["models"][0]["label"], "Opus 9.1")

    def test_an_earlier_release_reads_the_file_after_a_rollback(self):
        self.read(7)
        with open(enginecatalog._path(self.state, "claude"), encoding="utf-8") as f:
            got = json.load(f)
        self.assertEqual(float(got["ts"]), 7.0)   # what the release before reads: ts and models with id, label, efforts
        self.assertTrue(all(isinstance(m["id"], str) and m["label"] and isinstance(m["efforts"], list) for m in got["models"]))

    def test_the_page_servers_thread_reads_at_the_start_and_on_another_version(self):
        stop, told, rounds = threading.Event(), [], []

        def wait(_seconds):
            rounds.append(len(self.asked))
            if len(rounds) == 2:   # the second look asked nothing: the same version
                with open(self.exe, "w", encoding="utf-8") as f:
                    f.write("another version")
                self.out = (0, answer(ROWS[:2]))
            if len(rounds) == 3:
                self.out = OSError("gone")
                os.unlink(self.exe)
            if len(rounds) == 4:
                stop.set()
        self.read(time.time())   # a young list of the run before: the start asks anyway
        self.asked.clear()
        with mock.patch.object(stop, "wait", wait):
            enginecatalog.keep(self.state, stop, lambda: None, changed=lambda: told.append(1), run=self.run_it)
        self.assertEqual(rounds, [1, 1, 2, 3])
        self.assertEqual(len(told), 1)   # only the list that became another one; the failure changed nothing
        self.assertEqual([m["label"] for m in enginecatalog.claude_models(self.state)[0]], ["Opus 9.1"])


if __name__ == "__main__":
    unittest.main()
