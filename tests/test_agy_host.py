"""The native agy host: one process per session, the engine's own events as the core's facts, one error line, no restart loop."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
from pathlib import Path
import re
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

    # agy cuts the end of one message past 192000 bytes: with long instructions in front of it the task was lost, and the
    # turn still ended as a success ("ready, what is the task?")
    def long_agent(self, h, size=250_000):
        """The host's instructions with an agent's file of `size` bytes: numbered lines of two-byte letters."""
        line = ("\u0436" * 7 + " ") * 8
        text = "".join(f"R{i:05d} {line}\n" for i in range(size // (len(line.encode()) + 8)))
        patch = mock.patch("hosts.agy.native.instructions", return_value=text + "\nTHE-NOTE")
        patch.start()
        self.addCleanup(patch.stop)
        return text

    def turn(self, h, text, message="m1"):
        h.type("a", text, message=message)
        return self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))

    def model_got(self):
        return [x["model"] for x in self.logged() if "model" in x]

    def test_long_instructions_do_not_push_the_task_out_and_reach_the_model_whole(self):
        for size in (90_000, 185_000, 250_000, 400_000):
            with self.subTest(size=size):
                h = self.host()
                rules = self.long_agent(h, size)
                self.spawn(h)
                got = self.turn(h, "[hub:m1] Task from session boss: THE-TASK")
                seen = self.model_got()[-1]
                self.assertTrue("THE-TASK" in seen[0], "the task was cut off")
                whole = "\n".join(seen)
                self.assertFalse("<truncated" in whole, "agy cut a part")
                self.assertTrue(re.findall(r"R\d{5}", whole) == re.findall(r"R\d{5}", rules))   # all, in order
                self.assertTrue("THE-NOTE" in whole)
                self.assertEqual(next(x for x in got if x[0] == "turn.started")[2].get("marker"), "m1")
                self.assertNotIn("session.input_cut", [x[0] for x in got])
                self.turn(h, "[hub:m2] two", "m2")
                self.assertEqual(len(self.model_got()[-1]), 1)   # once per conversation
                h.shutdown(3.0)

    def test_instructions_agy_did_not_take_are_told_and_stay_in_a_file(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "nohooks"}):
            h = self.host()
            self.long_agent(h)
            self.spawn(h)
            got = self.turn(h, "[hub:m1] THE-TASK")
        first = self.model_got()[0][0]
        self.assertTrue("THE-TASK" in first, "the task was cut off")
        cuts = [x[2] for x in got if x[0] == "session.input_cut"]
        self.assertEqual([c["what"] for c in cuts], ["instructions"])
        self.assertTrue(cuts[0]["file"] in first)   # the model knows where they are
        with open(cuts[0]["file"], encoding="utf-8") as f:
            self.assertTrue("THE-NOTE" in f.read())

    def test_a_message_longer_than_agy_takes_is_in_a_file_whole_and_the_model_is_told(self):
        h = self.host()
        self.long_agent(h, 60_000)
        self.spawn(h)
        for n, size in ((1, 100_000), (2, 150_000)):   # with the instructions in front of it, and a later one
            text = f"[hub:m{n}] " + ("\u0436" * 5 + " ") * (size // 6) + "\nTHE-END"
            got = self.turn(h, text, f"m{n}")
            seen = self.model_got()[-1][0]
            self.assertFalse("<truncated" in seen, "agy cut the message")
            self.assertFalse("THE-END" in seen)
            cut = next(x[2] for x in got if x[0] == "session.input_cut")
            self.assertEqual((cut["what"], cut["bytes"]), ("message", len(text.encode())))
            self.assertTrue(cut["file"] in seen)
            with open(cut["file"], "rb") as f:
                body = f.read()
            self.assertTrue(body.decode() == text)
            if os.name != "nt":
                self.assertEqual(os.stat(cut["file"]).st_mode & 0o777, 0o600)
            at = int(re.search(r"ByteOffset=(\d+)", seen).group(1))
            self.assertTrue(body[:at].decode() in seen)   # what is above plus the rest from there is the whole message
        self.turn(h, "[hub:m3] short", "m3")
        self.assertTrue(self.model_got()[-1][0].startswith("<USER_REQUEST>\n[hub:m3] short\n<"))

    def test_short_instructions_add_no_start_hook(self):
        h = self.host()
        self.spawn(h)
        with open(os.path.join(self.workspace("a"), ".agents", "hooks.json"), encoding="utf-8") as f:
            self.assertNotIn("SessionStart", f.read())

    def test_a_restart_before_the_first_message_does_not_lose_the_instructions(self):
        # agy names the conversation at its start, before any message: such a one has no instructions yet
        h = self.host()
        self.spawn(h)
        self.facts(h, lambda f: any(x[0] == "session.info" for x in f))
        end = time.time() + 10
        while h.procs["a"].conv is None and time.time() < end:
            h.poll()
            time.sleep(0.05)
        self.assertIsNotNone(h.procs["a"].conv)
        h.release("a")
        self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.spawn(h, resume=True)
        self.turn(h, "[hub:m1] one")
        self.assertTrue("<hub-instructions>" in self.model_got()[-1][0])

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

    NEUTRAL = {"kind": "mcp", "as": "neutral", "server": {
        "command": sys.executable, "args": ["-c", "print('neutral')", "${HUB_SESSION}"],
        "env": {"MARKER": "synthetic-value"}}}

    def with_catalog(self, h, config=None, tools=None):
        """The real resolver of the hub (core/catalog.launch_flags): base tools, the hub's own, grants, plugin MCP."""
        from core import catalog
        h.tool_flags = lambda **kw: catalog.launch_flags(cfg=config or {}, catalog=tools or {"test": self.NEUTRAL},
                                                         state_dir=self.state, **kw)
        return h

    def workspace(self, name):
        return os.path.join(self.state, "sessions", name, "agy-ws")

    def servers(self, name):
        path = os.path.join(self.workspace(name), ".agents", "mcp_config.json")
        if os.name != "nt":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)   # server env may hold keys
        with open(path, encoding="utf-8") as f:
            return json.load(f)["mcpServers"]

    def test_granted_mcp_reaches_agy_through_the_sessions_own_folder(self):
        for n, (config, tools, kind) in enumerate((({}, ["test"], "work"), ({"base": ["test"]}, [], "work"),
                                                   ({"hub_tools": ["test"]}, [], "hub"))):
            with self.subTest(config=config):
                h = self.with_catalog(self.host(), config)
                self.assertEqual(self.spawn(h, name=f"s{n}", tools=tools, kind=kind), "spawned")
                self.assertEqual(self.servers(f"s{n}"), {"neutral": {
                    "command": sys.executable, "args": ["-c", "print('neutral')", f"s{n}"],   # ${NAME} expanded here
                    "env": {"MARKER": "synthetic-value"}}})
        argv = [x["argv"] for x in self.logged(want=3) if "argv" in x]
        self.assertEqual(len(argv), 3)
        # the three processes run side by side and log in any order: each session's own folder, once
        self.assertCountEqual([a[a.index("--add-dir") + 1] for a in argv], [self.workspace(f"s{n}") for n in range(3)])
        self.assertFalse(any("synthetic-value" in " ".join(a) or "--mcp-config" in a for a in argv))

    def test_a_server_name_agy_would_hide_is_renamed_to_letters_digits_dash_underscore(self):
        # agy 1.5.30 raises a server named browser:laptop and reads its tools/list, but shows the model none of its
        # tools: a server name outside [A-Za-z0-9_-] has an empty tool list in agy's prompt
        neutral = lambda name: {"kind": "mcp", "as": name, "server": {"command": sys.executable}}  # noqa: E731
        tools = {"b1": neutral("browser:laptop"), "b2": neutral("browser_laptop"), "b3": neutral("keep-me_1")}
        h = self.with_catalog(self.host(), tools=tools)
        self.spawn(h, tools=["b1", "b2", "b3"])
        got = self.servers("a")
        self.assertEqual(len(got), 3)   # a renamed one does not override a neighbour with that name
        self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_-]+", n) for n in got), got)
        self.assertIn("keep-me_1", got)
        self.assertIn("browser_laptop", got)

    def test_no_grant_is_an_empty_map_and_a_revoke_rewrites_the_same_folder(self):
        # agy's conversation remembers the folders of its earlier turns: a revoke must empty the file, not drop the flag
        h = self.with_catalog(self.host())
        self.spawn(h, tools=["test"])
        h.type("a", "[hub:m1] one", message="m1")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        h.release("a")
        self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.spawn(h, resume=True, tools=[])
        argvs = [x["argv"] for x in self.logged(want=2) if "argv" in x]
        self.assertIn("--conversation", argvs[1])
        self.assertEqual([a[a.index("--add-dir") + 1] for a in argvs], [self.workspace("a")] * 2)
        self.assertEqual(self.servers("a"), {})

    def test_no_secret_in_facts_or_argv(self):
        h = self.with_catalog(self.host())
        self.spawn(h, tools=["test"])
        got = self.facts(h, lambda f: any(x[0] == "session.info" for x in f))
        self.assertNotIn("synthetic-value", json.dumps(got))
        self.assertNotIn("synthetic-value", json.dumps([x for x in self.logged(want=1) if "argv" in x]))

    def test_project_mcp_reaches_agy_and_an_unreadable_one_is_refused_as_with_codex(self):
        path = os.path.join(self.cwd, ".mcp.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"proj": {"command": sys.executable}}}, f)
        h = self.with_catalog(self.host(), tools={})
        self.assertEqual(self.spawn(h, name="p0", project="all"), "spawned")
        self.assertEqual(self.servers("p0"), {"proj": {"command": sys.executable, "args": []}})
        with open(path, "w", encoding="utf-8") as f:
            f.write("not json")
        with self.assertRaisesRegex(RuntimeError, "addressed MCP configuration could not be read"):
            self.spawn(self.with_catalog(self.host(), tools={}), name="p1", project="all")
        self.assertEqual(len([x for x in self.logged(want=1) if "argv" in x]), 1)   # no process for the refused one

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

    def test_native_profile_hooks_stay_untouched(self):
        home = Path(self.state, "home")
        global_hooks = home / ".gemini" / "config" / "hooks.json"
        global_hooks.parent.mkdir(parents=True)
        original = b'{"user":{}}\n'
        global_hooks.write_bytes(original)
        host = AgyHost(self.state)
        self.addCleanup(host.shutdown, 3.0)
        with mock.patch("hosts.agy.enginecatalog.binary", return_value=FAKE), mock.patch.dict(
                os.environ, {"HOME": str(home), "USERPROFILE": str(home), "HUB_ISOLATED": ""}):
            self.spawn(host)
        self.assertEqual(global_hooks.read_bytes(), original)
        self.assertEqual(list(global_hooks.parent.iterdir()), [global_hooks])
        workspace = Path(self.state, "sessions", "a", "agy-ws", ".agents")
        hooks = json.loads((workspace / "hooks.json").read_text(encoding="utf-8"))
        commands = hooks["agents-hub"]["PreToolUse"][0]["hooks"]
        self.assertIn("agy_hook.py", commands[0]["command"])

    def test_exact_legacy_hook_is_reused_and_a_disabled_or_removed_hook_is_replaced(self):
        from hosts import agy

        h = self.host()
        home = Path(self.state, "home")
        global_hooks = home / ".gemini" / "config" / "hooks.json"
        global_hooks.parent.mkdir(parents=True)
        workspace = Path(self.workspace("a"), ".agents", "hooks.json")
        old_hub = agy.workspace_hooks()
        user = {"user": {"Stop": [{"type": "command", "command": "user-command"}]}}
        legacy = {**user, **old_hub}
        disabled = {**user, "agents-hub": {**old_hub["agents-hub"], "enabled": False}}

        # A previous release installed the global hook. The upgrade reuses it
        # and the previous release can resume using exactly the same file.
        original = json.dumps(legacy).encode()
        global_hooks.write_bytes(original)
        h.mcp_workspace("a", [], {"HOME": str(home), "USERPROFILE": str(home)})
        self.assertEqual(json.loads(workspace.read_text(encoding="utf-8")), {})
        self.assertEqual(global_hooks.read_bytes(), original)

        for contents in (disabled, user):
            with self.subTest(contents=contents):
                original = json.dumps(contents).encode()
                global_hooks.write_bytes(original)
                h.mcp_workspace("a", [], {"HOME": str(home), "USERPROFILE": str(home)})
                self.assertEqual(json.loads(workspace.read_text(encoding="utf-8")), old_hub)
                self.assertEqual(global_hooks.read_bytes(), original)

    def test_equivalent_legacy_hook_survives_python_and_layer_path_changes(self):
        from hosts import agy

        base = Path(self.state)
        settings = base / ".gemini" / "config"
        settings.mkdir(parents=True)
        python = []
        hooks = []
        for layer in ("previous layer", "current layer"):
            directory = base / layer / "hooks"
            directory.mkdir(parents=True)
            exe = directory.parent / "python3"
            exe.write_bytes(b"synthetic Python binary")
            exe.chmod(0o700)
            python.append(exe)
            hook = directory / "agy_hook.py"
            hook.write_text(f'"""{layer} hook documentation."""\nprint("guard")\n', encoding="utf-8")
            (directory / "deny_hint.py").write_text('RULE = "deny"\n', encoding="utf-8")
            hooks.append(hook)

        with mock.patch.object(agy.sys, "executable", str(python[0])), mock.patch.object(agy, "HOOK", str(hooks[0])):
            legacy = agy.workspace_hooks()
        (settings / "hooks.json").write_text(json.dumps(legacy), encoding="utf-8")
        environment = {"HOME": str(base), "USERPROFILE": str(base)}
        with mock.patch.object(agy.sys, "executable", str(python[1])), mock.patch.object(agy, "HOOK", str(hooks[1])):
            self.assertEqual(agy.session_hooks(environment), {})
            hooks[0].write_text('print("different behavior")\n', encoding="utf-8")
            self.assertEqual(agy.session_hooks(environment), agy.workspace_hooks())

    def test_problem_lines(self):
        self.assertIn("not signed in", problem("Error: authentication required"))
        self.assertTrue(problem("some \n multi line\nerror").count("\n") == 0)
        self.assertEqual(problem("", "error"), "Antigravity: error")
        self.assertNotIn("sk-abcdefghijklmnop1234", problem("api key=sk-abcdefghijklmnop1234 refused"))

    def test_unavailable_model_falls_back_without_model_flag_and_delivers_turn(self):
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "bad_model"}):
            h = self.host()
            self.spawn(h, model="agy/gemini-4-neon", effort="medium")
            got = self.turn(h, "[hub:m1] Say pong", message="m1")
        result = next(x[2] for x in got if x[0] == "turn.result")
        self.assertFalse(result["is_error"])
        self.assertEqual(result["text"], "pong")
        argvs = [x["argv"] for x in self.logged(want=2) if "argv" in x]
        self.assertIn("gemini-4-neon-medium", argvs[0])
        self.assertNotIn("--model", argvs[1])

    def test_resume_conversation_not_found_forgets_id_and_starts_fresh_with_instructions(self):
        from hosts import native
        native.Remember(self.state, "a", "agy-conversations.json").put("sid-a", "conv-gone-404")
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "not_found_resume"}):
            h = self.host()
            self.spawn(h, resume=True)
            got = self.turn(h, "[hub:m2] continue", message="m2")
        result = next(x[2] for x in got if x[0] == "turn.result")
        self.assertFalse(result["is_error"])
        self.assertEqual(result["text"], "pong")
        argvs = [x["argv"] for x in self.logged(want=2) if "argv" in x]
        self.assertIn("--conversation", argvs[0])
        self.assertIn("conv-gone-404", argvs[0])
        self.assertNotIn("--conversation", argvs[1])
        reads = [x["read"]["message"]["content"] for x in self.logged() if "read" in x]
        self.assertIn("<hub-instructions>", reads[-1])
        saved = native.Remember(self.state, "a", "agy-conversations.json").get("sid-a")
        self.assertTrue(saved and saved != "conv-gone-404")

    def test_resume_http_404_on_turn_forgets_id_and_retries_fresh(self):
        from hosts import native
        native.Remember(self.state, "a", "agy-conversations.json").put("sid-a", "conv-http-404")
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "not_found_404_turn"}):
            h = self.host()
            self.spawn(h, resume=True)
            got = self.turn(h, "[hub:m3] continue", message="m3")
        result = next(x[2] for x in got if x[0] == "turn.result")
        self.assertFalse(result["is_error"])
        self.assertEqual(result["text"], "pong")
        argvs = [x["argv"] for x in self.logged(want=2) if "argv" in x]
        self.assertIn("conv-http-404", argvs[0])
        self.assertNotIn("--conversation", argvs[1])
        reads = [x["read"]["message"]["content"] for x in self.logged() if "read" in x]
        self.assertIn("<hub-instructions>", reads[-1])
        saved = native.Remember(self.state, "a", "agy-conversations.json").get("sid-a")
        self.assertTrue(saved and saved != "conv-http-404")

    def test_bad_model_and_404_resume_recover_both_in_sequence(self):
        from hosts import native
        native.Remember(self.state, "a", "agy-conversations.json").put("sid-a", "conv-both-404")
        with mock.patch.dict(os.environ, {"FAKE_AGY_MODE": "bad_model_and_not_found"}):
            h = self.host()
            self.spawn(h, model="agy/gemini-4-neon", effort="medium", resume=True)
            got = self.turn(h, "[hub:m4] continue", message="m4")
        result = next(x[2] for x in got if x[0] == "turn.result")
        self.assertFalse(result["is_error"])
        self.assertEqual(result["text"], "pong")
        argvs = [x["argv"] for x in self.logged(want=3) if "argv" in x]
        self.assertIn("gemini-4-neon-medium", argvs[0])
        self.assertNotIn("--model", argvs[1])
        self.assertIn("conv-both-404", argvs[1])
        self.assertNotIn("--model", argvs[2])
        self.assertNotIn("--conversation", argvs[2])


if __name__ == "__main__":
    unittest.main()
