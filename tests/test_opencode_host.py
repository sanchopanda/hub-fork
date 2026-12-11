"""The native opencode host: one shared server, sessions over HTTP, the event stream as the core's facts, one error line."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import platforms
from hosts.opencode import OpencodeHost, Server, Session, problem, split_model

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = [sys.executable, os.path.join(HERE, "fake_opencode.py")]
MODEL = "opencode/deepseek/deepseek-v4-pro"


class Opencode(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="oc-host-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.cwd = os.path.join(self.state, "work")
        os.makedirs(self.cwd)
        self.log = os.path.join(self.state, "fake.log")
        env = mock.patch.dict(os.environ, {"FAKE_OC_LOG": self.log, "HUB_STATE_DIR": self.state})
        env.start()
        self.addCleanup(env.stop)

    def host(self, **kw):
        h = OpencodeHost(self.state, opencode=FAKE, **kw)
        self.addCleanup(h.shutdown, 3.0)
        return h

    def spawn(self, h, name="a", **kw):
        kw = {"cwd": self.cwd, "model": MODEL, "resume": False, **kw}
        return h.spawn(name, f"sid-{name}", **kw)

    def facts(self, h, until, timeout=15.0):
        got, end = [], time.time() + timeout
        while time.time() < end:
            got += h.poll()
            if until(got):
                return got
            time.sleep(0.05)
        self.fail(f"not reached; facts so far: {[f[0] for f in got]}")

    def posts(self, path_end=None):
        try:
            with open(self.log, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f if line.strip()]
        except OSError:
            return []
        return [r for r in rows if path_end is None or r["post"].endswith(path_end)]

    def test_split_model_keeps_the_slashes_of_the_model_id(self):
        self.assertEqual(split_model("deepseek/deepseek-v4-pro"), {"providerID": "deepseek", "modelID": "deepseek-v4-pro"})
        self.assertEqual(split_model("lmstudio/qwen/qwen3-coder-30b"),
                         {"providerID": "lmstudio", "modelID": "qwen/qwen3-coder-30b"})
        self.assertIsNone(split_model(""))
        self.assertIsNone(split_model("deepseek"))

    def test_turn_facts_in_order(self):
        h = self.host()
        self.assertEqual(self.spawn(h), "spawned")
        got = self.facts(h, lambda f: any(x[0] == "session.info" for x in f))
        self.assertEqual([x[0] for x in got][:2], ["session.started", "session.info"])
        h.type("a", "[hub:m3] Say pong", message="m3")
        got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        self.assertEqual([x[0] for x in got], ["turn.started", "session.said", "turn.stopped", "turn.result"])
        self.assertEqual(got[0][2].get("marker"), "m3")
        self.assertEqual(got[1][2]["text"], "pong")
        result = got[3][2]
        self.assertEqual((result["text"], result["is_error"], result["tokens_in"], result["tokens_out"]),
                         ("pong", False, 120, 4))

    def test_the_session_is_created_in_its_folder_and_the_model_goes_in_each_message(self):
        h = self.host()
        self.spawn(h)
        h.type("a", "[hub:m1] one", message="m1")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        h.type("a", "[hub:m2] two", message="m2")
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        made = self.posts("/session")[0]
        self.assertIn(os.path.basename(self.cwd), made["query"])
        sent = self.posts("/prompt_async")
        self.assertEqual(len(sent), 2)
        for post in sent:
            self.assertEqual(post["body"]["model"], {"providerID": "deepseek", "modelID": "deepseek-v4-pro"})
            self.assertIn("hub", post["body"]["system"].lower())
        self.assertEqual(sent[1]["body"]["parts"][0]["text"], "[hub:m2] two")

    def test_a_server_is_started_once_for_all_sessions(self):
        h = self.host()
        self.spawn(h, name="a")
        first = h.server.popen.pid
        self.spawn(h, name="b")
        self.assertEqual(h.server.popen.pid, first)
        self.assertEqual(sorted(h.sessions()), ["a", "b"])

    def mcp_catalog(self, h, cfg=None):
        from core import catalog
        entries = {
            "neutral": {"kind": "mcp", "server": {"command": sys.executable, "args": ["-V"]}},
            "skill": {"kind": "plugin", "path": self.cwd},
            "bundle": {"kind": "plugin", "path": self.cwd, "with": ["neutral"]},
        }
        cfg = cfg or {}
        h.tool_flags = lambda **kw: catalog.launch_flags(
            cfg=cfg, catalog=entries, state_dir=self.state, **kw)
        h.mcp_servers = lambda **kw: catalog.session_servers(cfg=cfg, catalog=entries, **kw)

    def test_addressed_mcp_refused_before_server_start(self):
        h = self.host()
        self.mcp_catalog(h)
        with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
            self.spawn(h, tools=["neutral"])
        self.assertIsNone(h.server)
        self.assertFalse(h.alive("a"))
        self.assertEqual(self.posts(), [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "sessions", "a", "mcp.json")))

    def test_mcp_refusal_does_not_change_another_live_session(self):
        h = self.host()
        self.mcp_catalog(h)
        self.spawn(h, name="a")
        server = h.server
        with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
            self.spawn(h, name="b", tools=["neutral"])
        self.assertIs(h.server, server)
        self.assertEqual(h.sessions(), ["a"])
        self.assertEqual(len(self.posts("/session")), 1)
        with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
            self.spawn(h, name="a", resume=True, tools=["neutral"])
        self.assertIs(h.server, server)
        self.assertTrue(h.alive("a"))
        # After the requested grant is revoked, the ordinary session starts.
        self.assertEqual(self.spawn(h, name="b"), "spawned")
        self.assertEqual(sorted(h.sessions()), ["a", "b"])

    def test_implicit_mcp_in_base_or_bundle_is_refused(self):
        for cfg, tools in [({"base": ["neutral"]}, []), ({}, ["bundle"])]:
            with self.subTest(cfg=cfg, tools=tools):
                h = self.host()
                self.mcp_catalog(h, cfg)
                with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
                    self.spawn(h, tools=tools)
                self.assertIsNone(h.server)

    def test_non_mcp_tool_set_keeps_the_ordinary_launch(self):
        h = self.host()
        self.mcp_catalog(h)
        self.assertEqual(self.spawn(h, tools=["skill"]), "spawned")

    def test_project_mcp_obeys_project_policy(self):
        h = self.host()
        self.mcp_catalog(h)
        with open(os.path.join(self.cwd, ".mcp.json"), "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"neutral": {"command": sys.executable, "args": ["-V"]}}}, f)
        with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
            self.spawn(h)
        self.assertIsNone(h.server)
        self.assertEqual(self.spawn(h, project="none"), "spawned")

    def test_empty_project_mcp_does_not_break_the_ordinary_launch(self):
        h = self.host()
        self.mcp_catalog(h)
        with open(os.path.join(self.cwd, ".mcp.json"), "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {}}, f)
        self.assertEqual(self.spawn(h), "spawned")

    def test_invalid_project_mcp_is_refused_before_start(self):
        h = self.host()
        self.mcp_catalog(h)
        with open(os.path.join(self.cwd, ".mcp.json"), "w", encoding="utf-8") as f:
            f.write("not a configuration")
        with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
            self.spawn(h)
        self.assertIsNone(h.server)

    def test_live_mcp_set_is_explicitly_refused_without_server_requests(self):
        h = self.host()
        self.mcp_catalog(h)
        self.spawn(h)
        before = self.posts()
        with self.assertRaisesRegex(RuntimeError, "addressed MCP"):
            h.mcp_set("a", tools=["neutral"], live=["neutral"])
        self.assertEqual(self.posts(), before)
        self.assertTrue(h.alive("a"))

    def permission_host(self):
        h = self.host()
        h.server = mock.Mock()
        h.server.call.return_value = (200, True)
        for name in ("a", "b"):
            proc = Session(name, f"hub-{name}", os.path.join(self.cwd, name), None, "")
            proc.oc, proc.open, proc.began = f"ses_{name}", True, h.clock()
            h.procs[name] = proc
        return h

    def permission(self, h, session="ses_b", request="per_1"):
        h._route({"type": "permission.asked", "properties": {
            "id": request, "sessionID": session, "permission": "external_directory",
            "patterns": ["/outside/*"], "always": ["/outside/*"], "metadata": {}}})
        return h.poll()

    def test_permission_request_is_rejected_in_its_own_session_and_turn_ends(self):
        h = self.permission_host()
        self.permission(h, session="ses_unknown")
        self.permission(h, session=None)
        h.server.call.assert_not_called()
        self.permission(h)
        h.server.call.assert_called_once_with("POST", "/permission/per_1/reply", {"reply": "reject"},
                                             directory=h.procs["b"].cwd)
        self.permission(h)  # duplicate event must not send a second reply
        h.server.call.assert_called_once()
        h._route({"type": "session.idle", "properties": {"sessionID": "ses_b"}})
        got = h.poll()
        self.assertEqual([(t, n) for t, n, _ in got], [("turn.stopped", "b"), ("turn.result", "b")])
        self.assertTrue(got[-1][2]["is_error"])
        self.assertIn("permission", got[-1][2]["text"])
        self.assertTrue(h.procs["a"].open)
        self.assertFalse(h.procs["b"].open)

    def test_failed_permission_reply_aborts_only_its_own_session(self):
        h = self.permission_host()
        h.server.call.side_effect = [(404, None), (200, True)]
        self.permission(h)
        self.assertEqual(h.server.call.call_args_list[-1],
                         mock.call("POST", "/session/ses_b/abort", directory=h.procs["b"].cwd))
        h._route({"type": "session.idle", "properties": {"sessionID": "ses_b"}})
        self.assertTrue(h.poll()[-1][2]["is_error"])
        self.assertTrue(h.procs["a"].open)

    def test_permission_from_replaced_session_is_not_sent_to_new_session(self):
        h = self.permission_host()
        h._route({"type": "permission.asked", "properties": {
            "sessionID": "ses_b", "id": "per_old", "permission": "external_directory"}})
        replacement = Session("b", "hub-new", self.cwd, None, "")
        replacement.oc, replacement.open = "ses_new", True
        h.procs["b"] = replacement
        self.assertEqual(h.poll(), [])
        h.server.call.assert_not_called()

    def test_permission_transport_failure_disconnects_only_affected_session(self):
        h = self.permission_host()
        h.procs["b"].backlog.append("next")
        h.server.call.side_effect = OSError("unavailable")
        got = self.permission(h)
        self.assertEqual([(t, n) for t, n, _ in got], [("turn.stopped", "b"), ("turn.result", "b")])
        self.assertTrue(got[-1][2]["is_error"])
        self.assertFalse(h.alive("b"))
        self.assertTrue(h.alive("a"))
        self.assertEqual(h.server.call.call_count, 2)
        self.assertEqual(h.procs["b"].backlog, ["next"])

    def test_the_server_stops_after_idle_and_comes_back(self):
        h = self.host(idle=0.2)
        self.spawn(h, name="a")
        first = h.server.popen.pid
        h.release("a")
        self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        end = time.time() + 10
        while h.server is not None and time.time() < end:
            h.poll()
            time.sleep(0.05)
        self.assertIsNone(h.server)
        with self.assertRaises(OSError):
            os.kill(first, 0)
        self.spawn(h, name="a")
        self.assertNotEqual(h.server.popen.pid, first)

    def test_tool_parts_are_facts(self):
        with mock.patch.dict(os.environ, {"FAKE_OC_MODE": "tool"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] ls", message="m1")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        tool = next(x for x in got if x[0] == "turn.tool")[2]
        done = next(x for x in got if x[0] == "turn.tool_result")[2]
        self.assertEqual((tool["name"], tool["input"]), ("bash", {"command": "ls"}))
        self.assertEqual((done["id"], done["error"], done["text"]), (tool["id"], False, "a.txt"))

    def test_an_engine_error_is_one_line_without_secrets_and_nothing_restarts(self):
        with mock.patch.dict(os.environ, {"FAKE_OC_MODE": "error"}):
            h = self.host()
            self.spawn(h)
            first = h.server.popen.pid
            h.type("a", "[hub:m1] hi", message="m1")
            got = self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        result = next(x for x in got if x[0] == "turn.result")[2]
        self.assertTrue(result["is_error"])
        self.assertTrue(result["text"].startswith("OpenCode: no credentials"))
        self.assertNotIn("sk-abcdefghijklmnop1234", result["text"])
        self.assertNotIn("\n", result["text"])
        self.assertEqual(h.server.popen.pid, first)
        self.assertEqual(len(self.posts("/session")), 1)

    def test_input_during_a_turn_waits_for_its_end(self):
        with mock.patch.dict(os.environ, {"FAKE_OC_MODE": "slow", "FAKE_OC_SLOW": "1"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] one", message="m1")
            h.type("a", "[hub:m2] two", message="m2")
            self.assertEqual(len(self.posts("/prompt_async")), 1)   # the second waits
            got = self.facts(h, lambda f: sum(x[0] == "turn.result" for x in f) == 2)
        self.assertEqual([x[2].get("marker") for x in got if x[0] == "turn.started"], ["m1", "m2"])

    def test_resume_uses_the_stored_session_id(self):
        h = self.host()
        self.spawn(h)
        h.release("a")
        self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.assertEqual(self.spawn(h, resume=True), "spawned")
        self.assertEqual(len(self.posts("/session")), 1)   # no second session was made
        got = self.facts(h, lambda f: any(x[0] == "session.started" for x in f))
        self.assertEqual(next(x for x in got if x[0] == "session.started")[2]["source"], "resume")

    def test_release_is_instant_and_leaves_no_waiting_spawn(self):
        h = self.host()
        self.spawn(h)
        self.assertEqual(h.release("a"), "releasing")
        self.assertFalse(h.alive("a"))
        self.assertTrue(h.leaving("a"))
        got = self.facts(h, lambda f: any(x[0] == "host.done" for x in f))
        self.assertEqual(next(x for x in got if x[0] == "host.done")[2]["result"], "released")
        self.assertFalse(h.leaving("a"))

    def test_interrupt_asks_the_server_to_abort(self):
        with mock.patch.dict(os.environ, {"FAKE_OC_MODE": "slow", "FAKE_OC_SLOW": "2"}):
            h = self.host()
            self.spawn(h)
            h.type("a", "[hub:m1] long", message="m1")
            self.assertEqual(h.interrupt("a"), "interrupted")
            end = time.time() + 5
            while not self.posts("/abort") and time.time() < end:
                time.sleep(0.05)
        self.assertEqual(len(self.posts("/abort")), 1)

    def test_a_missing_binary_is_one_clear_refusal(self):
        h = OpencodeHost(self.state, opencode=None)
        with mock.patch("core.enginecatalog.binary", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                self.spawn(h)
        self.assertIn("not installed", str(ctx.exception))

    def test_the_password_is_random_per_server_and_not_in_the_log(self):
        a, b = Server(FAKE, {}, os.path.join(self.state, "a.log")), Server(FAKE, {}, os.path.join(self.state, "b.log"))
        self.assertNotEqual(a.password, b.password)
        self.assertGreaterEqual(len(a.password), 24)
        h = self.host()
        self.spawn(h)
        with open(os.path.join(self.state, "logs", "opencode-server.log"), encoding="utf-8") as f:
            self.assertNotIn(h.server.password, f.read())

    def test_make_host_registers_opencode_only_when_installed(self):
        from core import daemon
        from hosts.router import EngineRouter
        gone = os.path.join(self.state, "missing")
        with mock.patch.dict(os.environ, {"HUB_OPENCODE_BIN": gone, "HUB_AGY_BIN": gone, "HUB_CODEX": "0"}):
            self.assertNotIn("opencode", getattr(daemon.make_host(self.state), "hosts", {}))
        exe = os.path.join(self.state, "opencode")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(exe, 0o755)
        with mock.patch.dict(os.environ, {"HUB_OPENCODE_BIN": exe, "HUB_AGY_BIN": gone, "HUB_CODEX": "0"}):
            host = daemon.make_host(self.state)
        self.assertIsInstance(host, EngineRouter)
        self.assertEqual(host.key_for("claude-deepseek"), "opencode")

    def test_modules_may_change_the_input_text(self):
        # StreamHost.mod_input keeps the modules that changed the text on the session's row (the live copy hit its absence)
        h = self.host()
        self.spawn(h)
        h.modules = object()   # after the launch: only the input point is under test
        with mock.patch("core.modprompt.text", return_value=("[hub:m1] changed", ["m"])), \
                mock.patch("core.modprompt.fact") as fact:
            h.type("a", "[hub:m1] one", message="m1")
        fact.assert_called_once()
        self.facts(h, lambda f: any(x[0] == "turn.result" for x in f))
        self.assertEqual(self.posts("/prompt_async")[0]["body"]["parts"][0]["text"], "[hub:m1] changed")

    def test_problem_line(self):
        self.assertEqual(problem(""), "OpenCode: the turn failed without a text")
        self.assertNotIn("\n", problem("a\nb"))


if __name__ == "__main__":
    unittest.main()
