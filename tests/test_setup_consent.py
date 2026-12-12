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


class VideoConsent(unittest.TestCase):
    """hub video in the open app: an optional module, off until the person agrees; its dependencies (a headless Chrome
    to record with) come only with that consent, and a refusal downloads nothing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        self.config = self.state / "config"
        self.config.mkdir()
        from core import catalog
        patch = mock.patch.object(catalog, "config_dir", return_value=str(self.config))
        patch.start()
        self.addCleanup(patch.stop)

    def test_video_is_offered_only_with_consent_and_a_refusal_starts_nothing(self):
        spawn = mock.Mock()
        panel = setup.Setup(str(self.state), lambda: {}, app=True, spawn=spawn)
        with mock.patch("modules.setup.consent.restricted", return_value=True):
            code, body = panel.run("video")
            self.assertEqual((code, body.get("component")), (409, "video"))
            spawn.assert_not_called()
            self.assertFalse(consent.allowed(self.state, "video"))
            self.assertEqual(panel.run("video", confirmed=True)[0], 202)
        spawn.assert_called_once()
        self.assertTrue(consent.allowed(self.state, "video"))
        self.assertFalse(consent.allowed(self.state, "test-chrome"))   # the video's own consent covers its browser

    def run_step(self, found):
        from core import catalog
        from modules.setup import job
        installed = []
        pin = {"version": "1.2.3", "url": "https://example.test/h.zip", "sha256": "0" * 64, "size": 5_000_000}
        with mock.patch("modules.testchrome.chrome.find", return_value=found), \
                mock.patch("modules.setup.chrome.pinned", return_value=pin), \
                mock.patch.object(optional, "install_test_chrome",
                                  side_effect=lambda state, p, **kw: installed.append(p) or "/x/chrome-headless-shell"):
            j = job.Job(str(self.state), "video")
            job.step_video(j)
        st = json.loads((self.state / "setup/video.json").read_text())
        return st, installed, catalog.config_or_last(str(self.state))

    def test_the_consented_step_brings_the_browser_and_turns_the_module_on(self):
        st, installed, cfg = self.run_step(found=None)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(len(installed), 1)
        self.assertIs((cfg.get("video") or {}).get("enabled"), True)

    def test_a_browser_already_there_is_not_downloaded_again(self):
        st, installed, cfg = self.run_step(found="/usr/bin/chromium")
        self.assertEqual((st["state"], installed), ("done", []))
        self.assertIs((cfg.get("video") or {}).get("enabled"), True)

    def test_a_hand_set_flag_does_not_turn_video_on_without_consent(self):
        from modules.proof import video
        cfg = {"video": {"enabled": True}}
        with mock.patch("modules.setup.consent.restricted", return_value=True):
            self.assertFalse(video.enabled(cfg, str(self.state)))
            consent.grant(self.state, "video")
            self.assertTrue(video.enabled(cfg, str(self.state)))
        self.assertTrue(video.enabled(cfg, None))   # a hub from git or a team build: the flag, as before

    def test_the_open_app_offers_video_in_setup_and_not_as_a_bare_switch(self):
        from modules.web import modinfo
        panel = setup.Setup(str(self.state), lambda: {}, app=True, spawn=mock.Mock())
        pin = {"version": "1.2.3", "url": "https://example.test/h.zip", "sha256": "0" * 64, "size": 5_000_000}
        with mock.patch("modules.setup.consent.restricted", return_value=True), \
                mock.patch("modules.testchrome.chrome.find", return_value=None), \
                mock.patch("modules.setup.chrome.pinned", return_value=pin):
            row = next(a for a in panel.browser_addons({}) if a["id"] == "video")
            self.assertEqual((row["state"], row["available"], row["mb"]), ("todo", True, 5))
            mods = modinfo.modules(str(self.state), {"video": {"enabled": True}}, {})
        video = next(m for m in mods if m["id"] == "video")
        self.assertEqual(video["state"], "off")   # the flag alone, without the consent, records nothing
        self.assertFalse(video.get("toggle"))
