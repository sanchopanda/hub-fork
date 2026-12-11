"""The native agy host: one process per session, the engine's own events as the core's facts, one error line, no restart loop."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock

import platforms
from hosts.agy import AgyHost, problem

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = [sys.executable, os.path.join(HERE, "fake_agy.py")]


class Agy(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="agy-host-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.cwd = os.path.join(self.state, "work")
        os.makedirs(self.cwd)
        self.log = os.path.join(self.state, "fake.log")
        env = mock.patch.dict(os.environ, {"FAKE_AGY_LOG": self.log, "HUB_STATE_DIR": self.state})
        env.start()
        self.addCleanup(env.stop)
        self.hosts = []

    def host(self, **kw):
        h = AgyHost(self.state, agy=FAKE, **kw)
        self.hosts.append(h)
        self.addCleanup(h.shutdown, 3.0)
        return h

    def spawn(self, h, name="a", **kw):
        kw = {"cwd": self.cwd, "model": "agy/gemini-4-neon", "effort": "low", "resume": False, **kw}
        return h.spawn(name, f"sid-{name}", **kw)

    def facts(self, h, until, timeout=15.0):
        """Facts polled until `until(all facts so far)` holds."""
        got, end = [], time.time() + timeout
        while time.time() < end:
            got += h.poll()
            if until(got):
                return got
            time.sleep(0.05)
        self.fail(f"not reached; facts so far: {[f[0] for f in got]}")

    def logged(self, want=None, timeout=10.0):
        """The fake's log lines; with `want` (a count of argv lines) — wait for the processes to have started."""
        end = time.time() + timeout
        while True:
            try:
                with open(self.log, encoding="utf-8") as f:
                    got = [json.loads(line) for line in f if line.strip()]
            except OSError:
                got = []
            if want is None or len([x for x in got if "argv" in x]) >= want or time.time() > end:
                return got
            time.sleep(0.05)

    def test_turn_facts_in_order(self):
        h = self.host()
        self.assertEqual(self.spawn(h), "spawned")
        got = self.facts(h, lambda f: any(x[0] == "session.info" for x in f))
        self.assertEqual([x[0] for x in got][:2], ["session.started", "session.info"])
        info = dict(next(x for x in got if x[0] == "session.info")[2])
        self.assertEqual((info["host"], info["model"], info["effort"]), ("agy", "gemini-4-neon-low", "low"))
        h.type("a", "[hub:m7] Say pong", message="m7")
        got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        kinds = [x[0] for x in got]
        self.assertEqual(kinds, ["turn.started", "session.said", "turn.stopped", "turn.result"])
        self.assertEqual(got[0][2].get("marker"), "m7")
        self.assertEqual(got[1][2]["text"], "pong")
        result = got[3][2]
        self.assertEqual((result["text"], result["is_error"], result["subtype"]), ("pong\n".strip(), False, "success"))
        self.assertGreater(result["tokens_in"], 0)

    def test_tool_steps_are_facts(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "tool"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] ls", message="m1")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        tool = next(x for x in got if x[0] == "turn.tool")[2]
        done = next(x for x in got if x[0] == "turn.tool_result")[2]
        self.assertEqual((tool["name"], tool["input"]), ("run_command", {"cmd": "ls"}))
        self.assertEqual((done["id"], done["error"], done["text"]), (tool["id"], False, "a.txt"))

    def test_the_first_message_carries_the_hub_instructions_and_later_ones_do_not(self):
        h = self.host()
        self.spawn(h)
        h.type("a", "[hub:m1] one", message="m1")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        h.type("a", "[hub:m2] two", message="m2")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        reads = [x["read"]["message"]["content"] for x in self.logged() if "read" in x]
        self.assertIn("<hub-instructions>", reads[0])
        self.assertTrue(reads[0].endswith("[hub:m1] one"))
        self.assertEqual(reads[1], "[hub:m2] two")

    def test_input_during_a_turn_waits_for_its_result(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "slow", "FAKE_AGY_SLOW": "1"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] one", message="m1")
            h.type("a", "[hub:m2] two", message="m2")
            self.logged(want=1)
            time.sleep(0.3)  # portable: a negative check needs a window — the second message must not arrive
            self.assertEqual(len([x for x in self.logged() if "read" in x]), 1)   # the second is held back
            got = self.facts(h, lambda f: sum(x[0] == "turn.result" for x in f) == 2)
        self.assertEqual([x[2].get("marker") for x in got if x[0] == "turn.started"], ["m1", "m2"])

    def test_model_change_resumes_the_conversation(self):
        h = self.host()
        self.spawn(h)
        h.type("a", "[hub:m1] one", message="m1")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        h.release("a")
        self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.assertEqual(self.spawn(h, resume=True, model="agy/claude-sonnet-5-5", effort="high"), "spawned")
        argvs = [x["argv"] for x in self.logged(want=2) if "argv" in x]
        self.assertNotIn("--conversation", argvs[0])
        self.assertIn("--conversation", argvs[1])
        self.assertEqual(argvs[1][argvs[1].index("--conversation") + 1], "b922a143-6118-478f-8c2a-5859ceb9aef0")
        self.assertEqual(argvs[0][argvs[0].index("--model") + 1], "gemini-4-neon-low")
        self.assertEqual(argvs[1][argvs[1].index("--model") + 1], "claude-sonnet-5-5-high")
        got = self.facts(h, lambda f: any(x[0] == "session.started" for x in f))
        self.assertEqual(next(x for x in got if x[0] == "session.started")[2]["source"], "resume")

    def test_a_resumed_conversation_gets_no_instructions_again(self):
        h = self.host()
        self.spawn(h)
        h.type("a", "[hub:m1] one", message="m1")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        h.release("a")
        self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.spawn(h, resume=True)
        h.type("a", "[hub:m2] two", message="m2")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        reads = [x["read"]["message"]["content"] for x in self.logged() if "read" in x]
        self.assertEqual(reads[-1], "[hub:m2] two")

    def test_mode_and_effort_flags(self):
        h = self.host()
        self.spawn(h, mode="plan")
        argv = [x["argv"] for x in self.logged(want=1) if "argv" in x][0]
        self.assertEqual(argv[:5], ["-p=", "--input-format", "stream-json", "--output-format", "stream-json"])
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        h2 = self.host()
        self.spawn(h2, name="b")   # bypassPermissions by default
        self.assertTrue(any("--dangerously-skip-permissions" in x["argv"] for x in self.logged(want=2) if "argv" in x))

    def test_a_missing_binary_is_one_clear_refusal(self):
        h = AgyHost(self.state, agy=None)
        with mock.patch("core.enginecatalog.binary", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                self.spawn(h)
        self.assertIn("not installed", str(ctx.exception))

    def test_addressed_mcp_is_refused_before_any_launch_side_effect(self):
        # The real resolver includes base tools, plugin MCP, aliases, and the session's grants.
        from core import catalog
        neutral = {"kind": "mcp", "as": "neutral", "server": {
            "command": sys.executable, "args": ["-c", "print('neutral')"], "env": {"MARKER": "synthetic-value"}}}
        h = self.host()
        for config, tools, kind in (({}, ["test"], "work"), ({"base": ["test"]}, [], "work"),
                                    ({"hub_tools": ["test"]}, [], "hub")):
            h.mcp_servers = lambda **kw: catalog.session_servers(cfg=config, catalog={"test": neutral}, **kw)
            for resume in (False, True):
                with self.subTest(config=config, resume=resume), \
                        mock.patch("hosts.agy.subprocess.Popen", side_effect=AssertionError("unexpected launch")) as popen, \
                        mock.patch("hosts.agy.connect_hook") as hook, \
                        mock.patch.object(h, "end_orphans") as orphans:
                    with self.assertRaisesRegex(RuntimeError, "session-specific MCP") as ctx:
                        self.spawn(h, tools=tools, kind=kind, resume=resume)
                    self.assertNotIn("synthetic-value", str(ctx.exception))
                    popen.assert_not_called()
                    hook.assert_not_called()
                    orphans.assert_not_called()
                    self.assertNotIn("a", h.procs)

    def test_project_mcp_respects_the_core_policy_but_is_not_connected(self):
        from core import catalog
        path = os.path.join(self.cwd, ".mcp.json")
        neutral = {"mcpServers": {"neutral": {"command": sys.executable, "args": ["-c", "print('neutral')"]}}}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(neutral, f)
        h = self.host()
        h.tool_flags = lambda **kw: catalog.launch_flags(cfg={}, catalog={}, state_dir=self.state, **kw)
        with mock.patch("hosts.agy.subprocess.Popen", side_effect=AssertionError("unexpected launch")) as popen:
            with self.assertRaisesRegex(RuntimeError, "session-specific MCP"):
                self.spawn(h, project="all")
            popen.assert_not_called()
        self.assertEqual(self.spawn(h, project="none"), "spawned")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), neutral)

    def test_empty_project_mcp_does_not_block_the_legacy_launch(self):
        from core import catalog
        path = os.path.join(self.cwd, ".mcp.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {}}, f)
        h = self.host()
        h.tool_flags = lambda **kw: catalog.launch_flags(cfg={}, catalog={}, state_dir=self.state, **kw)
        self.assertEqual(self.spawn(h), "spawned")

    def test_unreadable_addressed_set_does_not_expose_the_resolver_error(self):
        h = self.host()
        h.mcp_servers = mock.Mock(side_effect=RuntimeError("token=synthetic-value"))
        with mock.patch("hosts.agy.subprocess.Popen", side_effect=AssertionError("unexpected launch")) as popen:
            with self.assertRaisesRegex(RuntimeError, "session-specific MCP") as ctx:
                self.spawn(h)
            popen.assert_not_called()
        self.assertNotIn("synthetic-value", str(ctx.exception))

    def test_empty_addressed_set_keeps_the_legacy_launch_after_a_refused_grant(self):
        h = self.host()
        h.mcp_servers = lambda tools, **_: {"neutral": {"command": sys.executable}} if "test" in tools else {}
        self.assertEqual(self.spawn(h, name="b"), "spawned")
        with self.assertRaisesRegex(RuntimeError, "session-specific MCP"):
            self.spawn(h, name="a", tools=["test"])
        # Removing the grant allows the old launch; it never claims an MCP server was connected.
        self.assertEqual(self.spawn(h, name="a", tools=[]), "spawned")
        self.assertTrue(h.alive("b"))
        facts = self.facts(h, lambda f: sum(x[0] == "session.info" for x in f) == 2)
        self.assertTrue(all(x[2]["mcp"] == [] for x in facts if x[0] == "session.info"))
        self.assertEqual(len([x for x in self.logged(want=2) if "argv" in x]), 2)
        with self.assertRaisesRegex(RuntimeError, "session-specific MCP"):
            self.spawn(h, name="a", tools=["test"])
        self.assertTrue(h.alive("a"))

    def test_no_inherited_claude_live_mcp_control(self):
        h = self.host()
        self.spawn(h)
        with mock.patch.object(h, "_mcp_ask") as ask:
            self.assertEqual(h.mcp_set("a", tools=["test"], live=["test"]), "unsupported")
            self.assertEqual(h.mcp_status("a"), "unsupported")
            self.assertEqual(h.mcp_reconnect("a", "neutral"), "unsupported")
            self.assertEqual(h.mcp_login("a", "neutral", "attempt"), "unsupported")
            self.assertEqual(h.mcp_callback("a", "neutral", "attempt", "http://example.invalid"), "unsupported")
            self.assertEqual(h.mcp_login_poll("a", "neutral", "attempt"), "unsupported")
            ask.assert_not_called()

    def test_no_sign_in_is_one_line_and_no_second_process(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "noauth"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] hi", message="m1")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f), timeout=15)
        result = next(x for x in got if x[0] == "turn.result")[2]
        self.assertTrue(result["is_error"])
        self.assertIn("not signed in", result["text"])
        self.assertNotIn("\n", result["text"])
        time.sleep(0.5)  # portable: a negative check needs a window — no second process may start
        self.assertEqual(len([x for x in self.logged() if "argv" in x]), 1)   # the host did not start it again

    def test_quota_is_one_line_with_the_reset(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "quota"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] hi", message="m1")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        text = next(x for x in got if x[0] == "turn.result")[2]["text"]
        self.assertEqual(text, "Antigravity: quota is used up, resets in 35m32s — pick another model or wait")

    def test_a_crash_in_a_turn_ends_it_with_one_error(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "crash"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] hi", message="m1")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        results = [x for x in got if x[0] == "turn.result"]
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0][2]["is_error"])
        self.assertIn("something broke", results[0][2]["text"])
        self.assertFalse(h.alive("a"))

    def test_the_ceiling_of_live_processes(self):
        h = self.host(max_sessions=2)
        self.spawn(h, name="a")
        self.spawn(h, name="b")
        with self.assertRaises(RuntimeError) as ctx:
            self.spawn(h, name="c")
        self.assertIn("agy.max_sessions", str(ctx.exception))
        h.kill("a")
        self.assertEqual(self.spawn(h, name="c"), "spawned")

    def test_release_ends_the_process_cleanly(self):
        h = self.host()
        self.spawn(h)
        pid = h.procs["a"].popen.pid
        self.assertEqual(h.release("a"), "releasing")
        got = self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.assertEqual(next(x for x in got if x[0] == "host.done")[2]["result"], "released")
        with self.assertRaises(OSError):
            os.kill(pid, 0)

    def test_interrupt_ends_the_turn_as_interrupted(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "interrupt"}):
            h = self.host()
            # A background shell can leave SIGINT ignored across exec. The stand-in must still model
            # an engine that responds to an interrupt.
            previous = signal.signal(signal.SIGINT, signal.SIG_IGN) if os.name != "nt" else None
            try:
                self.spawn(h)
            finally:
                if previous is not None:
                    signal.signal(signal.SIGINT, previous)
            h.type("a", "[hub:m1] long", message="m1")
            end = time.monotonic() + 10
            while not any("read" in x for x in self.logged()) and time.monotonic() < end:
                time.sleep(0.05)
            self.assertTrue(any("read" in x for x in self.logged()), "the fake received the turn before the interrupt")
            self.assertEqual(h.interrupt("a"), "interrupted")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        self.assertFalse(h.alive("a"))
        results = [x[2] for x in got + h.poll() if x[0] == "turn.result"]
        self.assertEqual(len(results), 1)
        self.assertEqual((results[0]["text"], results[0]["is_error"]), ("Antigravity: interrupted", True))

    def test_make_host_registers_agy_only_when_installed(self):
        from core import daemon
        from hosts.router import EngineRouter
        from hosts.streamjson import StreamHost
        missing = os.path.join(self.state, "missing")
        with mock.patch.dict(os.environ, {"HUB_AGY_BIN": missing, "HUB_OPENCODE_BIN": missing, "HUB_CODEX": "0"}):
            self.assertIsInstance(daemon.make_host(self.state), StreamHost)   # no agy: the host as it was
        exe = os.path.join(self.state, "agy")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(exe, 0o755)
        with mock.patch.dict(os.environ, {"HUB_AGY_BIN": exe, "HUB_OPENCODE_BIN": missing, "HUB_CODEX": "0"}):
            host = daemon.make_host(self.state)
        self.addCleanup(host.shutdown, 1.0)
        self.assertIsInstance(host, EngineRouter)
        self.assertEqual(sorted(host.hosts), ["agy", "stream"])
        self.assertIs(host.key_for("claude-agy-gemini-4-neon-high"), "agy")
        self.assertIs(host.key_for("opus"), "stream")

    def test_a_hub_entirely_on_codex_still_runs_an_agy_model_on_agy(self):
        """hub.json "host": "codex" (the whole hub on Codex): a session switched to Antigravity goes to Antigravity — not to Codex
        with the model of Codex under an Antigravity caption; the sessions with no model of their own stay on Codex."""
        from core import daemon
        from hosts.agy import AgyHost
        from hosts.codex import CodexHost
        exe = os.path.join(self.state, "agy")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(exe, 0o755)
        with mock.patch.object(daemon.catalog, "load_config", return_value={"host": "codex", "codex": {"model": "m1"}}), \
                mock.patch.dict(os.environ, {"HUB_AGY_BIN": exe, "HUB_OPENCODE_BIN": os.path.join(self.state, "none"),
                                             "HUB_CODEX_BIN": os.path.join(self.state, "no-codex")}):
            host = daemon.make_host(self.state)
        self.addCleanup(host.shutdown, 1.0)
        self.assertIsInstance(host.hosts["agy"], AgyHost)
        self.assertIsInstance(host.hosts["codex"], CodexHost)
        self.assertIs(host.key_for("agy/"), "agy")
        self.assertIs(host.key_for("agy/gemini-4-neon"), "agy")
        self.assertIs(host.key_for("codex/gpt-6.2-sol"), "codex")
        self.assertIs(host.key_for(""), "codex")        # no model of its own: the hub's engine
        self.assertIs(host.key_for("opus"), "codex")    # a Claude name: the whole-Codex hub has no Claude, as before
        self.assertEqual((host.all_sessions, host.default_model), (True, "m1"))   # what the core reads of a hub on Codex
        self.assertIs(type(host).codex_models, True)

    def test_the_hook_is_connected_once_for_a_real_agy_and_never_for_a_given_command_or_a_copy(self):
        from unittest import mock
        with mock.patch("hosts.agy.connect_hook", return_value=True) as connect:
            h = self.host()                                 # a command given (the fake): the machine's hooks file is not touched
            self.spawn(h)
            self.assertEqual((connect.call_count, h.hooked), (0, False))
            real = AgyHost(self.state)
            self.hosts.append(real)
            self.addCleanup(real.shutdown, 3.0)
            with mock.patch("hosts.agy.enginecatalog.binary", return_value=FAKE):
                self.spawn(real, "r1")
                self.spawn(real, "r2")
            self.assertEqual((connect.call_count, real.hooked), (1, True))   # once per host, not per session
            copy = AgyHost(self.state)
            self.hosts.append(copy)
            self.addCleanup(copy.shutdown, 3.0)
            with mock.patch("hosts.agy.enginecatalog.binary", return_value=FAKE), mock.patch.dict(os.environ, {"HUB_ISOLATED": "1"}):
                self.spawn(copy, "c1")
            self.assertEqual((connect.call_count, copy.hooked), (1, False))

    def test_problem_lines(self):
        self.assertIn("not signed in", problem("Error: authentication required"))
        self.assertTrue(problem("some \n multi line\nerror").count("\n") == 0)
        self.assertEqual(problem("", "error"), "Antigravity: error")
        self.assertNotIn("sk-abcdefghijklmnop1234", problem("api key=sk-abcdefghijklmnop1234 refused"))


if __name__ == "__main__":
    unittest.main()
