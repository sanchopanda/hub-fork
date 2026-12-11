"""Engines by the fact of installation (fork): the core finds Codex itself when its program is on the machine (as agy and
opencode), /api/engines and the snapshot say which engines are installed, and a hub with no engine at all says so in words."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import json
import os
import tempfile
import unittest
from unittest import mock

import platforms

from core import daemon, enginecatalog

NOWHERE = "/nonexistent-engine-path"


def program(folder, name, text="#!/bin/sh\nexit 0\n"):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o755)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="engines-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.bin = os.path.join(self.dir, "bin")
        os.makedirs(self.bin)
        self.home = os.path.join(self.dir, "home")
        os.makedirs(self.home)
        # a machine with nothing: PATH is a folder of ours, HOME is empty, no variable names a program
        env = {"PATH": self.bin, "HOME": self.home, "HUB_STATE_DIR": os.path.join(self.dir, "state"),
               "HUB_CONFIG": os.path.join(self.dir, "hub.json"),
               "HUB_CODEX_BIN": "", "HUB_AGY_BIN": "", "HUB_OPENCODE_BIN": "", "HUB_CLAUDE": ""}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("HUB_CODEX_BIN", "HUB_AGY_BIN", "HUB_OPENCODE_BIN", "HUB_CLAUDE", "HUB_CODEX"):
            os.environ.pop(k, None)
        more = mock.patch.object(enginecatalog, "BIN_MORE", {})   # Homebrew's folders are the real machine's
        more.start()
        self.addCleanup(more.stop)
        enginecatalog.forget()

class Found(Base):
    def test_first_setup_does_not_confirm_a_implicit_codex_profile_wrapper(self):
        path = program(self.bin, "codex", "#!/bin/sh\nexport CODEX_HOME=/other\n")
        state = os.environ["HUB_STATE_DIR"]
        rows = enginecatalog.first_installations(state, {"setup_provider": "pending"})
        self.assertFalse(rows["codex"]["installed"])
        self.assertIsNone(rows["codex"]["path"])
        with mock.patch.dict(os.environ, {"HUB_CODEX_BIN": path}):
            rows = enginecatalog.first_installations(state, {"setup_provider": "pending"})
            self.assertTrue(rows["codex"]["installed"])
            self.assertEqual(rows["codex"]["path"], path)

    def test_only_discovered_verified_installations_can_be_selected(self):
        first = program(self.bin, "codex", "\x7fELF-first")
        other = os.path.join(self.dir, "other")
        os.makedirs(other)
        second = program(other, "codex", "\x7fELF-second")
        os.environ["PATH"] = os.pathsep.join([self.bin, other])
        state = os.environ["HUB_STATE_DIR"]
        with mock.patch.object(enginecatalog, "_version", return_value="1.2.3"):
            rows = enginecatalog.discovery("codex", state)
            self.assertEqual([r["path"] for r in rows], [first, second])
            self.assertEqual(enginecatalog.resolve_candidate("codex", rows[1]["id"], state), second)
            self.assertIsNone(enginecatalog.resolve_candidate("codex", second, state))
            os.unlink(second)
            self.assertIsNone(enginecatalog.resolve_candidate("codex", rows[1]["id"], state))

    def test_wrapper_and_explicit_launch_are_not_new_selectable_choices(self):
        path = program(self.bin, "codex", "#!/bin/sh\nCODEX_HOME=/x exec /usr/bin/codex")
        state = os.environ["HUB_STATE_DIR"]
        with mock.patch.object(enginecatalog, "_version", return_value="1.2.3"):
            self.assertFalse(enginecatalog.discovery("codex", state)[0]["selectable"])
            self.assertIsNone(enginecatalog.resolve_candidate("codex", enginecatalog.candidate_id(path), state))
        native = program(self.bin, "codex", "\x7fELF-binary")
        with mock.patch.dict(os.environ, {"HUB_CODEX_BIN": native}), mock.patch.object(enginecatalog, "_version", return_value="1.2.3"):
            self.assertFalse(enginecatalog.discovery("codex", state)[0]["selectable"])
            self.assertIsNone(enginecatalog.resolve_candidate("codex", enginecatalog.candidate_id(native), state))

    def test_selection_is_pinned_on_start_not_when_settings_are_edited(self):
        from core import catalog
        first = program(self.bin, "agy", "\x7fELF-first")
        other = os.path.join(self.dir, "other")
        os.makedirs(other)
        second = program(other, "agy", "\x7fELF-second")
        state = os.environ["HUB_STATE_DIR"]
        os.environ["PATH"] = os.pathsep.join([self.bin, other])
        with mock.patch.object(enginecatalog, "_version", return_value="1.2.3"):
            with catalog.edit_settings(catalog.config_path(state)) as cfg:
                cfg["engine_binaries"] = {"agy": second}
            self.addCleanup(self.clear_selection, state)
            self.assertEqual(enginecatalog.binary("agy"), first)
            enginecatalog.pin(state)
            self.assertEqual(enginecatalog.binary("agy"), second)
            self.clear_selection(state)
            self.assertEqual(enginecatalog.binary("agy"), second)
            enginecatalog.pin(state)
            self.assertEqual(enginecatalog.binary("agy"), first)

    def clear_selection(self, state):
        from core import catalog
        with catalog.edit_settings(catalog.config_path(state)) as cfg:
            cfg.pop("engine_binaries", None)

    def test_codex_on_the_path_is_found(self):
        self.assertIsNone(enginecatalog.binary("codex"))
        exe = program(self.bin, "codex")
        self.assertEqual(enginecatalog.binary("codex"), exe)

    def test_codex_in_the_usual_install_places_is_found_without_the_path(self):
        local = os.path.join(self.home, ".local", "bin")
        os.makedirs(local)
        exe = program(local, "codex")
        self.assertEqual(enginecatalog.binary("codex"), exe)

    def test_a_wrapper_that_pins_codex_home_is_passed_by(self):
        # the machine's ~/.local/bin/codex of the owner sends Codex to his own sign-in: the hub takes the real program after it
        program(self.bin, "codex", "#!/bin/sh\nexport CODEX_HOME=$HOME/.codex\nexec /opt/real/codex \"$@\"\n")
        self.assertIsNone(enginecatalog.binary("codex"))
        other = os.path.join(self.dir, "other")
        os.makedirs(other)
        real = program(other, "codex", "\x7fELF-pretend\n")
        os.environ["PATH"] = os.pathsep.join([self.bin, other])
        self.assertEqual(enginecatalog.binary("codex"), real)

    def test_the_variable_names_the_program_as_before(self):
        exe = program(self.dir, "my-codex", "#!/bin/sh\nexport CODEX_HOME=/x\n")   # asked for by name: taken, wrapper or not
        with mock.patch.dict(os.environ, {"HUB_CODEX_BIN": exe}):
            self.assertEqual(enginecatalog.binary("codex"), exe)
        with mock.patch.dict(os.environ, {"HUB_CODEX_BIN": os.path.join(self.dir, "gone")}):
            self.assertIsNone(enginecatalog.binary("codex"))

    def test_installed_says_it_for_each_engine(self):
        self.assertEqual(enginecatalog.installed_map(), {"claude": False, "codex": False, "agy": False, "opencode": False})
        program(self.bin, "codex")
        program(self.bin, "claude")
        program(self.bin, "opencode")
        enginecatalog.forget()
        self.assertEqual(enginecatalog.installed_map(), {"claude": True, "codex": True, "agy": False, "opencode": True})

    def test_a_claude_named_by_the_hub_variable_counts(self):
        exe = program(self.dir, "my-claude")
        with mock.patch.dict(os.environ, {"HUB_CLAUDE": exe}):
            enginecatalog.forget()
            self.assertTrue(enginecatalog.installed("claude"))
        with mock.patch.dict(os.environ, {"HUB_CLAUDE": os.path.join(self.dir, "gone")}):
            enginecatalog.forget()
            self.assertFalse(enginecatalog.installed("claude"))


class MakeHost(Base):
    def state(self):
        path = os.path.join(self.dir, "state")
        os.makedirs(path, exist_ok=True)
        return path

    def test_new_setup_default_on_all_four_engines_and_missing_native_does_not_fall_back(self):
        from core import engines
        from hosts.streamjson import StreamHost
        for provider in engines.PROVIDERS:
            program(self.bin, provider)
        with mock.patch("hosts.codex.codex_rules.prepare_home"):
            for provider in engines.PROVIDERS:
                with self.subTest(provider=provider):
                    cfg = {"setup_provider": provider, **({"host": "codex"} if provider == "codex" else {})}
                    with mock.patch("core.catalog.config_or_last", return_value=cfg):
                        host = daemon.make_host(self.state())
                    want = "stream" if provider == "claude" else provider
                    self.assertEqual(host.routing()["default"], want)
                    self.assertEqual(host.key_for(""), want)
                    host.shutdown(0.1)
            with mock.patch("core.catalog.config_or_last", return_value={"setup_provider": "pending"}):
                host = daemon.make_host(self.state())
                self.assertIs(type(host), StreamHost)
            os.unlink(os.path.join(self.bin, "agy"))
            with mock.patch("core.catalog.config_or_last", return_value={"setup_provider": "agy"}):
                host = daemon.make_host(self.state())
                self.assertEqual(host.key_for(""), "agy")
                host.shutdown(0.1)

    def test_first_setup_holds_model_spawns_even_after_config_changes_before_restart(self):
        from core import catalog
        from tests.test_engine_router import FakeHost
        cfg = {"setup_provider": "pending", "hub": {"enabled": True, "name": "hub-core"}}
        catalog.write_settings(catalog.config_path(self.state()), cfg)
        host = FakeHost("before-choice")
        h = daemon.Hub(self.state(), host, dark=lambda: False)
        h.ensure_hub()
        self.assertFalse(h.state["sessions"])
        h.execute({"do": "spawn", "session": "manual", "session_id": "before"})
        self.assertFalse(host.calls)
        h.config["setup_provider"] = "claude"
        h.ensure_hub()
        self.assertFalse(h.state["sessions"])

    def test_codex_is_a_host_when_its_program_is_installed_without_hub_codex(self):
        from hosts.codex import MuxHost
        program(self.bin, "claude")
        host = daemon.make_host(self.state())
        self.assertNotIn("codex", getattr(host, "hosts", {}))      # not installed: the host as it was
        program(self.bin, "codex")
        host = daemon.make_host(self.state())
        self.addCleanup(host.shutdown, 1.0)
        self.assertIsInstance(host, MuxHost)
        self.assertEqual(sorted(host.hosts), ["codex", "stream"])
        self.assertIs(host.key_for("codex/gpt-6.2-sol"), "codex")
        self.assertIs(host.key_for("opus"), "stream")

    def test_hub_codex_still_switches_it_on_and_off(self):
        from hosts.codex import MuxHost
        program(self.bin, "codex")
        with mock.patch.dict(os.environ, {"HUB_CODEX": "0"}):       # off by hand: not found by itself
            self.assertNotIsInstance(daemon.make_host(self.state()), MuxHost)
        os.environ.pop("HUB_CODEX_BIN", None)
        with mock.patch.dict(os.environ, {"HUB_CODEX": "1"}):       # on by hand, as before, even where nothing is found
            os.unlink(os.path.join(self.bin, "codex"))
            host = daemon.make_host(self.state())
            self.addCleanup(host.shutdown, 1.0)
            self.assertIsInstance(host, MuxHost)

    def test_the_settings_of_the_hub_say_the_codex_host_too_when_it_is_installed(self):
        from core import catalog
        self.assertFalse(catalog.codex_host({}))
        program(self.bin, "codex")
        enginecatalog.forget()
        self.assertTrue(catalog.codex_host({}))
        with mock.patch.dict(os.environ, {"HUB_CODEX": "0"}):
            self.assertFalse(catalog.codex_host({}))


class NoEngine(Base):
    def test_a_hub_with_no_engine_at_all_says_so(self):
        text = daemon.no_engine_text()
        self.assertIsNotNone(text)
        for name in ("Claude Code", "Codex", "Antigravity", "OpenCode"):
            self.assertIn(name, text)
        program(self.bin, "opencode")
        enginecatalog.forget()
        self.assertIsNone(daemon.no_engine_text())          # one is enough
        os.unlink(os.path.join(self.bin, "opencode"))
        program(self.bin, "claude")
        enginecatalog.forget()
        self.assertIsNone(daemon.no_engine_text())


if __name__ == "__main__":
    unittest.main()
