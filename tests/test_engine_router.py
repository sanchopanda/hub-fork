"""The engine router sends a session to the host of the provider its model names; one process per session."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import tempfile
import types
import unittest
from unittest import mock

from core import engines
from hosts.router import EngineMissing, EngineRouter


class Proc:
    leaving = False


class FakeHost:
    def __init__(self, label, lines=()):
        self.label, self.calls, self.procs, self._lines = label, [], {}, list(lines)
        self.env_missing = {}
        self.wiring = None

    def spawn(self, name, session_id, **kw):
        self.calls.append(("spawn", name, kw.get("model")))
        self.procs[name] = Proc()
        return "spawned"

    def kill(self, name):
        self.calls.append(("kill", name))

    def type(self, name, text, **kw):
        self.calls.append(("type", name, text))

    def alive(self, name):
        return name in self.procs

    def sessions(self):
        return list(self.procs)

    def leaving(self, name, session_id=None):
        return False

    def reap(self, pid, session_id):
        return pid == self.label

    def stamped(self):
        lines, self._lines = self._lines, []
        return 10.0, lines

    def shutdown(self, wait=8.0, final=False):
        self.calls.append(("shutdown",))

    def kill_server(self):
        self.calls.append(("kill_server",))

    def liaison_settings(self):
        return {"from": self.label}


def router(**extra):
    hosts = {k: FakeHost(k) for k in ("claude", "codex", "agy", "opencode")}
    hosts.update(extra)
    return EngineRouter(hosts, "claude"), hosts


class Routing(unittest.TestCase):
    def test_routes_by_provider_of_model(self):
        r, h = router()
        for name, model, want in (("a", "opus", "claude"), ("b", "codex/gpt-6.2-sol", "codex"),
                                  ("c", "agy/gemini-4-neon", "agy"), ("d", "opencode/deepseek/deepseek-v4-pro", "opencode"),
                                  ("e", None, "claude"), ("f", "claude-deepseek", "opencode"),
                                  ("g", "claude-agy-gemini-4-neon-high", "agy")):
            r.spawn(name, "id-" + name, model=model)
            self.assertEqual(r.host_of(name), want, model)
            self.assertIn(("spawn", name, model), h[want].calls)

    def test_calls_follow_the_session(self):
        r, h = router()
        r.spawn("c", "i", model="agy/gemini-4-neon")
        r.type("c", "hello")
        self.assertIn(("type", "c", "hello"), h["agy"].calls)
        self.assertNotIn(("type", "c", "hello"), h["claude"].calls)

    def test_mcp_set_follows_the_session_after_provider_change(self):
        r, h = router()
        for key, host in h.items():
            def bind(label):
                return lambda name, **kw: (label, name, kw)
            host.mcp_set = bind(key)
        r.spawn("a", "i", model="opus")
        self.assertEqual(r.mcp_set("a", tools=["maps"], live=["maps"])[0], "claude")
        r.spawn("a", "i", model="codex/gpt-test")
        self.assertEqual(r.mcp_set("a", tools=[], live=[])[0], "codex")

    def test_liaison_goes_to_the_default_host(self):
        r, h = router()
        r.spawn("l", "i", model="codex/gpt-6.2-sol", liaison=True)
        self.assertEqual(r.host_of("l"), "claude")
        self.assertEqual(r.liaison_settings(), {"from": "claude"})

    def test_provider_change_stops_the_old_process_first(self):
        r, h = router()
        r.spawn("c", "i", model="agy/gemini-4-neon")
        r.spawn("c", "i", model="opencode/deepseek/deepseek-v4-pro")
        self.assertIn(("kill", "c"), h["agy"].calls)
        self.assertNotIn("c", h["agy"].procs)
        self.assertEqual(r.host_of("c"), "opencode")

    def test_a_released_process_is_left_to_its_own_thread(self):
        r, h = router()
        r.spawn("c", "i", model="agy/gemini-4-neon")
        h["agy"].procs["c"].leaving = True
        r.spawn("c", "i", model="opus")
        self.assertNotIn(("kill", "c"), h["agy"].calls)

    def test_an_engine_without_a_host_is_refused_by_name(self):
        r = EngineRouter({"claude": FakeHost("claude")}, "claude")
        with self.assertRaises(EngineMissing) as ctx:
            r.spawn("c", "i", model="agy/gemini-4-neon")
        self.assertIn("agy", str(ctx.exception))
        self.assertIsNone(r.host_of("c"))
        self.assertIsNone(r.resumable("c", {"model": "agy/gemini-4-neon"}))

    def test_alias_names_the_key_of_a_provider(self):
        r = EngineRouter({"stream": FakeHost("stream"), "codex": FakeHost("codex")}, "stream", alias={"claude": "stream"})
        r.spawn("a", "i", model="opus")
        self.assertEqual(r.host_of("a"), "stream")


class HubModel(unittest.TestCase):
    """A session with no model of its own runs on the engine of the hub's model (hub.json `model`)."""

    def router(self, model):
        hosts = {k: FakeHost(k) for k in ("claude", "codex")}
        hosts["claude"].hub_config = lambda: {"model": model}
        return EngineRouter(hosts, "claude"), hosts

    def test_a_session_without_a_model_follows_the_hubs_model(self):
        r, h = self.router("codex/gpt-6.2-sol")
        r.spawn("a", "i", model=None)
        self.assertEqual(r.host_of("a"), "codex")
        self.assertIn(("spawn", "a", "codex/gpt-6.2-sol"), h["codex"].calls)

    def test_its_own_model_wins(self):
        r, h = self.router("codex/gpt-6.2-sol")
        r.spawn("a", "i", model="opus")
        self.assertEqual(r.host_of("a"), "claude")

    def test_the_liaison_ignores_the_hubs_model(self):
        r, h = self.router("codex/gpt-6.2-sol")
        r.spawn("a", "i", model=None, liaison=True)
        self.assertEqual(r.host_of("a"), "claude")

    def test_a_hub_model_of_an_engine_without_a_host_is_the_default_host(self):
        r, h = self.router("agy/gemini-4-neon")
        r.spawn("a", "i", model=None)
        self.assertEqual(r.host_of("a"), "claude")
        self.assertIn(("spawn", "a", None), h["claude"].calls)

    def test_resumable_follows_the_hubs_model_too(self):
        r, h = self.router("codex/gpt-6.2-sol")
        h["codex"].resumable = lambda name, sess: "codex-says"
        self.assertEqual(r.resumable("a", {}), "codex-says")

    def test_mcp_contract_and_router_agree_on_default_and_explicit_models(self):
        r, h = router()
        h["claude"].hub_config = lambda: {"model": "agy/gemini-test"}
        st = {"engine_routing": r.routing()}
        for i, (model, liaison) in enumerate(((None, False), ("opus", False), ("codex/gpt-test", False),
                                              ("opencode/vendor/model", False), (None, True))):
            name = str(i)
            r.spawn(name, name, model=model, liaison=liaison)
            self.assertEqual(engines.mcp_style(st, {"model": model, "liaison": liaison}),
                             engines.caps(r.host_of(name)).mcp_style)

    def test_mcp_contract_follows_fallback_when_default_engine_is_missing(self):
        r, h = self.router("agy/gemini-test")
        r.spawn("a", "i", model=None)
        self.assertEqual(engines.mcp_style({"engine_routing": r.routing()}, {}),
                         engines.caps(r.host_of("a")).mcp_style)

    def test_catalog_reload_records_the_default_for_journal_replay(self):
        from core import catalog, journal, reducer
        from core.daemon import Hub
        from hosts.streamjson import StreamHost
        with tempfile.TemporaryDirectory() as state:
            h = StreamHost(state)
            r = EngineRouter({"stream": h, "agy": StreamHost(state)}, "stream", alias={"claude": "stream"})
            hub = Hub(state, r, registry_dir=os.path.join(state, "registry"), dark=lambda: False)
            cfg = catalog.load_config(state)
            for model, style in (("agy/gemini-test", "unsupported"), ("opus", "config-file")):
                with mock.patch.object(hub, "read_config", return_value={**cfg, "model": model}):
                    hub.load_catalog()
                self.assertEqual(hub.state["engine_routing"], r.routing())
                replayed = reducer.replay(journal.read(hub.journal.path))
                self.assertEqual(engines.mcp_style(replayed, {}), style)


class Plumbing(unittest.TestCase):
    def test_setattr_reaches_every_host(self):
        r, h = router()
        marker = object()
        r.tool_flags = marker
        for host in h.values():
            self.assertIs(host.tool_flags, marker)

    def test_stamped_merges_all_hosts_in_one_poll_moment(self):
        hosts = {"claude": FakeHost("claude", [(5.0, "turn.stopped", "a", {})]),
                 "agy": FakeHost("agy", [(7.0, "session.said", "b", {}), (12.0, "turn.stopped", "b", {})])}
        r = EngineRouter(hosts, "claude")
        until, lines = r.stamped()
        self.assertEqual(until, 10.0)
        self.assertEqual([f[0] for f in lines], [5.0, 7.0])
        self.assertEqual([f[0] for f in r.held], [12.0])   # after the moment: the next poll
        hosts["claude"]._lines = [(11.0, "x", "a", {})]
        _, again = r.stamped()
        self.assertEqual([f[0] for f in again], [])   # both 12.0 and 11.0 are after this poll moment too
        self.assertEqual(sorted(f[0] for f in r.held), [11.0, 12.0])

    def test_sessions_leaving_reap_and_shutdown_cover_all_hosts(self):
        r, h = router()
        r.spawn("a", "i", model="opus")
        r.spawn("b", "i", model="agy/x")
        self.assertEqual(sorted(r.sessions()), ["a", "b"])
        self.assertTrue(r.reap("opencode", "s"))
        r.shutdown()
        r.kill_server()
        for host in h.values():
            self.assertIn(("shutdown",), host.calls)
            self.assertIn(("kill_server",), host.calls)

    def test_env_missing_record_is_shared(self):
        r, h = router()
        h["agy"].env_missing["a"] = ["x"]
        self.assertIs(h["agy"].env_missing, h["claude"].env_missing)

    def test_unknown_attribute_comes_from_the_default_host(self):
        r, h = router()
        h["claude"].extra = 7
        self.assertEqual(r.extra, 7)


if __name__ == "__main__":
    unittest.main()
