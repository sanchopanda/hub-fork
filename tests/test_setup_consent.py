"""Download consent is per component and separate from artifact ownership."""
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from modules.setup import consent, optional, ownership, setup


class Consent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)

    def test_an_install_does_not_authorize_another_component_or_an_update(self):
        self.assertFalse(consent.allowed(self.state, "claude"))
        consent.grant(self.state, "claude")
        self.assertTrue(consent.allowed(self.state, "claude"))
        self.assertFalse(consent.allowed(self.state, "claude", update=True))
        self.assertFalse(consent.allowed(self.state, "chrome"))
        consent.grant(self.state, "chrome", updates=True)
        consent.grant(self.state, "chrome")
        self.assertTrue(consent.allowed(self.state, "chrome", update=True))
        self.assertFalse(consent.allowed(self.state, "claude", update=True))

    def test_invalid_receipt_never_authorizes_a_download(self):
        consent.grant(self.state, "claude", updates=True)
        path = self.state / "setup/component-consent.json"
        path.write_text(json.dumps({"version": 2, "components": {"claude": {"updates": True}}}))
        self.assertFalse(consent.allowed(self.state, "claude"))
        self.assertFalse(consent.allowed(self.state, "claude", update=True))

    def test_only_confirmed_setup_action_spawns_optional_worker(self):
        spawn = mock.Mock()
        panel = setup.Setup(str(self.state), lambda: {}, app=True, spawn=spawn)
        with mock.patch("modules.setup.consent.restricted", return_value=True):
            self.assertEqual(panel.run("chrome")[0], 409)
            spawn.assert_not_called()
            self.assertEqual(panel.run("chrome", confirmed=True)[0], 202)
        spawn.assert_called_once()
        self.assertTrue(consent.allowed(self.state, "chrome"))
        self.assertFalse(consent.allowed(self.state, "claude"))

    def test_new_mcp_and_codex_are_owned_but_foreign_paths_stay(self):
        from core import codexinstall
        state = self.state.resolve()
        mcp = state / "runtime/browser-mcp/1.2.3"
        mcp.mkdir(parents=True)
        codex = Path(codexinstall.own_place(state))
        codex.parent.mkdir()
        codex.write_text("fixture")
        foreign = codex.parent / "other"
        foreign.write_text("fixture")
        self.assertTrue(ownership.record(state, mcp, None))
        self.assertTrue(ownership.record(state, codex, None))
        self.assertFalse(ownership.record(state, foreign, None))
        self.assertFalse(ownership.record(state, codex.parent, None))

    def test_mcp_install_uses_the_lock_and_does_not_start_lifecycle_scripts(self):
        from core import catalog, uninstall
        state = self.state.resolve()
        config = state / "config"
        config.mkdir()
        node_root = state / "app/runtime/node"
        node = node_root / "bin/node"
        npm = node_root / "lib/node_modules/npm/bin/npm-cli.js"
        for file in (node, npm):
            file.parent.mkdir(parents=True)
            file.write_text("fixture")
        node.chmod(0o755)
        pin = optional.mcp_pin()
        rel = Path("node_modules/chrome-devtools-mcp") / pin["bin"]["chrome-devtools-mcp"]

        def npm_ci(argv, **kw):
            self.assertEqual(argv[:3], [str(node), str(npm), "ci"])
            self.assertIn("--ignore-scripts", argv)
            self.assertIn("--no-audit", argv)
            self.assertEqual(kw["env"]["PUPPETEER_SKIP_DOWNLOAD"], "true")
            self.assertEqual((kw["cwd"] / "package-lock.json").read_bytes(),
                             (optional.MCP / "package-lock.json").read_bytes())
            path = kw["cwd"] / rel
            path.parent.mkdir(parents=True)
            path.write_text("fixture")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with mock.patch.object(catalog, "config_dir", return_value=str(config)), \
                mock.patch("modules.browser.browsers.env", return_value={"PATH": str(config)}):
            path = optional.install_mcp(state, run=npm_ci)
            again = mock.Mock(side_effect=AssertionError("MCP already installed"))
            self.assertIsNone(optional.install_mcp(state, run=again))
        self.assertTrue(Path(path).is_file())
        self.assertIn(str(state / "runtime/browser-mcp" / pin["version"]), uninstall.ownership(state, config))

    def test_voice_cli_needs_separate_consent_when_stdin_is_not_a_tty(self):
        with mock.patch("modules.setup.consent.restricted", return_value=True), \
                mock.patch("modules.setup.consent.sys.stdin.isatty", return_value=False), \
                mock.patch("modules.voice.install.status", return_value={"on": False}), \
                mock.patch("modules.setup.setup.voice_line", return_value="fixture"), \
                mock.patch.object(setup.Setup, "job", return_value={"state": "done", "started": time.time()}), \
                mock.patch("modules.setup.setup.subprocess.run") as run:
            self.assertEqual(setup.voice_cli(str(self.state), ["on"]), 0)
            run.assert_not_called()
            self.assertEqual(setup.voice_cli(str(self.state), ["on", "--yes"]), 0)
            run.assert_called_once()
        self.assertTrue(consent.allowed(self.state, "voice"))
