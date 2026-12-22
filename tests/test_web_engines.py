"""The page asks the core for each engine's models (/api/engines) and sets a session's model with provider and level."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from core import enginecatalog
from modules.web.server import Web
from platforms import current


def ask(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, json.dumps(body) if body is not None else None,
              {"Host": f"127.0.0.1:{port}", "X-Hub": "1", "Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data or b"{}")


class Engines(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="web-engines-")
        self.addCleanup(current.rmtree, self.state)
        self.cfg = tempfile.mkdtemp(prefix="web-engines-cfg-")
        self.addCleanup(current.rmtree, self.cfg)
        env = mock.patch.dict(os.environ, {"HUB_CONFIG_DIR": self.cfg, "HUB_CONFIG": os.path.join(self.cfg, "hub.json")})
        env.start()
        self.addCleanup(env.stop)
        self.web = Web(self.state)
        self.web.decide_wait = 0
        self.server = self.web.serve(port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.web.stop.set)

    def test_the_catalog_of_the_four_engines(self):
        fake = {"ok": True, "error": None, "age": 0, "models": [{"id": "m", "label": "M", "efforts": []}]}
        with mock.patch.object(enginecatalog, "read", lambda p, *a, **k: {"provider": p, **fake}):
            code, got = ask(self.port, "GET", "/api/engines")
        self.assertEqual(code, 200)
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertEqual(got["agy"]["efforts"], ["low", "medium", "high"])
        self.assertEqual(got["opencode"]["efforts"], [])
        self.assertEqual(got["claude"]["models"][0]["id"], "m")

    def test_each_engine_says_whether_it_is_installed(self):
        fake = {"ok": True, "error": None, "age": 0, "models": []}
        have = {"claude": True, "codex": False, "agy": True, "opencode": False}
        with mock.patch.object(enginecatalog, "read", lambda p, *a, **k: {"provider": p, **fake}), \
                mock.patch.object(enginecatalog, "installed", lambda p: have[p]):
            _, got = ask(self.port, "GET", "/api/engines")
        self.assertEqual({p: got[p]["installed"] for p in got}, have)

    def test_the_snapshot_says_which_engines_are_installed(self):
        from core import views
        have = {"claude": False, "codex": True, "agy": False, "opencode": False}
        with mock.patch.object(enginecatalog, "installed_map", lambda: have):
            self.assertEqual(views.Reader().snapshot()["engines_installed"], have)

    def claude_said(self, models):
        os.makedirs(os.path.join(self.state, "cache"), exist_ok=True)
        with open(os.path.join(self.state, "cache", "engine-models-claude.json"), "w", encoding="utf-8") as f:
            json.dump({"ts": 1, "key": "", "models": models}, f)   # an old answer is still the last good one

    def test_the_commands_and_the_settings_have_the_models_claude_code_lists(self):
        self.claude_said([{"id": "opus", "label": "Opus 9.1", "efforts": ["low", "high"]},
                          {"id": "claude-mythos-2-1", "label": "Mythos 2.1", "efforts": [], "alias": "mythos"}])
        got = self.web.model_lists({})
        self.assertEqual(got["models"], ["opus", "claude-mythos-2-1", "default"])
        self.assertEqual(got["titles"], {"opus": "Opus 9.1", "claude-mythos-2-1": "Mythos 2.1"})
        self.assertEqual(got["model_efforts"], {"opus": ["low", "high"], "claude-mythos-2-1": []})
        self.assertNotIn("codex", got)
        cfg = {"model": "sonnet", "executors": {"agents": {"maps": {"model": "opus"}}}}
        rows = {r["key"]: r for r in self.web.settings_view(cfg, "en")}
        self.assertEqual(rows["model"]["choices"], ["", "opus", "claude-mythos-2-1", "sonnet"])   # what is set stays listed and set
        self.assertEqual(rows["model"]["value"], "sonnet")
        for key in ("model", "executors.normal.model", "executors.economy.model", "executors.agents.maps.model"):
            self.assertIn("claude-mythos-2-1", rows[key]["choices"], key)
            self.assertEqual(rows[key]["names"]["opus"], "Opus 9.1", key)
        self.assertNotIn("names", rows["executors.normal.effort"])

    def test_until_claude_code_has_answered_the_lists_are_the_aliases_with_no_versions(self):
        got = self.web.model_lists({})
        self.assertEqual(got["models"], ["opus", "sonnet", "fable", "haiku", "default"])
        self.assertNotIn("titles", got)
        rows = {r["key"]: r for r in self.web.settings_view({}, "en")}
        self.assertEqual(rows["model"]["choices"], ["", "opus", "sonnet", "haiku", "fable"])
        self.assertNotIn("names", rows["model"])

    def test_a_listed_model_can_be_saved_in_the_settings(self):
        from modules.web import settings
        for key in ("model", "executors.normal.model", "executors.agents.maps.model"):
            self.assertEqual(settings.validate(key, "claude-mythos-2-1", "en", {}), ("claude-mythos-2-1", None))
            self.assertIsNotNone(settings.validate(key, "gpt-9", "en", {})[1])

    def test_an_open_page_gets_another_list_without_an_event(self):
        snap = self.web.tail.snapshot
        key, _ = self.web.stream_view(snap, [], "en")
        self.claude_said([{"id": "opus", "label": "Opus 9.1", "efforts": []}])
        self.web.claude_rev += 1
        self.web._view = None
        again, parts = self.web.stream_view(snap, [], "en", seen=key)
        self.assertNotEqual(again, key)
        self.assertIn("Opus 9.1", parts["commands"])

    def test_a_failing_engine_says_why_and_the_others_are_there(self):
        def read(provider, *a, **k):
            if provider == "agy":
                return {"provider": provider, "ok": False, "error": "agy is not installed", "age": None, "models": []}
            return {"provider": provider, "ok": True, "error": None, "age": 0, "models": []}
        with mock.patch.object(enginecatalog, "read", read):
            _, got = ask(self.port, "GET", "/api/engines")
        self.assertFalse(got["agy"]["ok"])
        self.assertEqual(got["agy"]["error"], "agy is not installed")
        self.assertTrue(got["claude"]["ok"])

    def test_settings_select_only_a_verified_id_and_do_not_restart_or_sign_in(self):
        from core import catalog
        with mock.patch.object(enginecatalog, "resolve_candidate", return_value=None):
            code, _ = ask(self.port, "POST", "/api/engines/select", {"provider": "codex", "id": "/arbitrary"})
            self.assertEqual(code, 400)
        path = os.path.join(self.state, "test-codex")
        with mock.patch.object(enginecatalog, "resolve_candidate", return_value=path):
            code, _ = ask(self.port, "POST", "/api/engines/select", {"provider": "codex", "id": "verified"})
            self.assertEqual(code, 200)
        cfg = catalog.load_config(self.state)
        self.assertEqual(cfg["engine_binaries"], {"codex": path})
        code, _ = ask(self.port, "POST", "/api/engines/select", {"provider": "codex", "id": None})
        self.assertEqual(code, 200)
        self.assertNotIn("engine_binaries", catalog.load_config(self.state))

    def test_selection_does_not_accept_a_non_page_request(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/engines/select", json.dumps({"provider": "codex", "id": "verified"}),
                  {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
        r = c.getresponse()
        self.assertEqual(r.status, 403)
        r.read()
        c.close()

    def test_first_choice_uses_the_same_discovery_and_launches_the_selected_installation(self):
        from core import catalog, daemon, engines
        from tests.test_engine_installed import program
        first, second = (os.path.join(self.state, n) for n in ("first-bin", "second-bin"))
        for folder in (first, second):
            os.makedirs(folder)
        path = catalog.config_path(self.state)
        env = {"PATH": os.pathsep.join((first, second)), "HOME": self.state, "HUB_STATE_DIR": self.state}
        with mock.patch.dict(os.environ, env), mock.patch.object(enginecatalog, "BIN_MORE", {}), \
                mock.patch.object(enginecatalog, "_version", return_value="9.9.9"), \
                mock.patch("hosts.codex.codex_rules.prepare_home"):
            for p in engines.PROVIDERS:
                for folder in (first, second):
                    program(folder, p, "\x7fELF-test")
            for p in engines.PROVIDERS:
                with self.subTest(provider=p):
                    catalog.write_settings(path, {"setup_provider": "pending", "rules": ["keep"]})
                    enginecatalog.pin(self.state)
                    code, setup = ask(self.port, "GET", "/api/setup?full=0")
                    self.assertEqual(code, 200)
                    rows = setup["provider_choice"]["candidates"][p]
                    selected = os.path.realpath(os.path.join(second, p))
                    ident = next(r["id"] for r in rows if r["path"] == selected)
                    if p in ("agy", "opencode"):
                        self.assertEqual(ask(self.port, "POST", "/api/setup/host", {"host": p, "id": ident})[0], 400)
                    self.assertEqual(ask(self.port, "POST", "/api/setup/host", {"host": p, "id": ident, "confirmed": True})[0], 202)
                    self.assertEqual(catalog.read_settings(path)["engine_binaries"], {p: selected})
                    self.assertEqual(enginecatalog.current_path(p, self.state), os.path.join(first, p))
                    enginecatalog.pin(self.state)   # exactly the service-start operation
                    self.assertEqual(enginecatalog.current_path(p, self.state), selected)
                    host = daemon.make_host(self.state)
                    self.assertEqual(host.key_for(""), "stream" if p == "claude" else p)
                    actual = {"claude": lambda: host.claude[0], "codex": lambda: host.hosts["codex"].codex[0],
                              "agy": lambda: host.agy()[0], "opencode": lambda: host.exe()[0]}[p]()
                    self.assertEqual(actual, selected)
                    self.assertEqual(catalog.read_settings(path)["rules"], ["keep"])
                    self.assertGreaterEqual(ask(self.port, "POST", "/api/setup/host", {"host": p, "id": ident})[0], 400)
                    host.shutdown(0.1)

    def test_first_choice_rejects_a_request_outside_the_owner_page(self):
        from core import catalog
        path = catalog.config_path(self.state)
        catalog.write_settings(path, {"setup_provider": "pending"})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/setup/host", json.dumps({"host": "codex", "id": "verified"}),
                  {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"})
        r = c.getresponse()
        self.assertEqual(r.status, 403)
        r.read()
        c.close()
        self.assertEqual(catalog.read_settings(path)["setup_provider"], "pending")

    @unittest.skipUnless(os.name == "posix", "a standalone native version-only fixture")
    def test_verified_selected_binary_is_actually_invoked_after_pin(self):
        import shutil
        import subprocess
        from core import catalog, daemon
        git = shutil.which("git")
        if not git or not enginecatalog._native(git):
            self.skipTest("no native git version fixture")
        folders = [os.path.join(self.state, n) for n in ("bin-a", "bin-b")]
        for folder in folders:
            os.makedirs(folder)
            shutil.copy2(git, os.path.join(folder, "agy"))
        env = {"PATH": os.pathsep.join(folders), "HOME": self.state, "HUB_STATE_DIR": self.state}
        with mock.patch.dict(os.environ, env), mock.patch.object(enginecatalog, "BIN_MORE", {}):
            path = catalog.config_path(self.state)
            catalog.write_settings(path, {"setup_provider": "pending"})
            rows = enginecatalog.discovery("agy", self.state)
            selected = os.path.realpath(os.path.join(folders[1], "agy"))
            row = next(r for r in rows if r["path"] == selected)
            if not row["selectable"]:
                self.skipTest("platform git is not relocatable")
            self.assertEqual(ask(self.port, "POST", "/api/setup/host", {"host": "agy", "id": row["id"],
                                                                       "confirmed": True})[0], 202)
            enginecatalog.pin(self.state)
            host = daemon.make_host(self.state)
            try:
                command = host.agy()
                self.assertEqual(command, [selected])
                got = subprocess.run(command + ["--version"], capture_output=True, text=True, timeout=5)
                self.assertEqual(got.returncode, 0)
                self.assertIn(row["version"], got.stdout)
            finally:
                host.shutdown(0.1)

    def test_codex_file_without_login_fact_is_saved_not_logged_out(self):
        from core import codexcli
        home = codexcli.home_of(self.state)
        os.makedirs(home, exist_ok=True)
        with open(os.path.join(home, "auth.json"), "w") as f:
            json.dump({"token": "synthetic-secret-never-in-page"}, f)
        data = self.web.codex_view({"host": "codex"})["codex"]
        self.assertIsNone(data["login"])
        self.assertEqual(data["auth"], "saved")
        self.assertNotIn("synthetic-secret", json.dumps(data))

    def test_engine_settings_returns_independent_profile_and_cli_metadata_without_secrets(self):
        from core import codexcli
        sample = {"installed": False, "path": None, "real_path": None, "version": None,
                  "selected": None, "fixed": False, "pending": False, "candidates": []}
        with mock.patch.object(enginecatalog, "installation", side_effect=lambda *args: dict(sample)):
            code, got = ask(self.port, "GET", "/api/engines/settings")
        self.assertEqual(code, 200)
        rows = got["engines"]
        self.assertEqual(set(rows), {"claude", "codex", "agy", "opencode"})
        self.assertEqual(rows["codex"]["profile"], codexcli.home_of(self.state))
        self.assertIsNone(rows["codex"]["path"])
        self.assertEqual(rows["agy"]["auth"], "unknown")
        self.assertEqual(rows["opencode"]["auth"], "unknown")


if __name__ == "__main__":
    unittest.main()
