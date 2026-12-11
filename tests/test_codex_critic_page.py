"""Codex (experimental): «Settings → Codex» after the sign-in offers the critic (another model checks the important
decisions before the owner does) while it is off: a line and «Enable» — the Modules card's switch (POST /api/modules/toggle,
critic.enabled); on — a short line, no button. Before the sign-in, or from a server that sends no such field — no row.
On a hub on Codex the critic's model is one of the sign-in's own list (modules/critic: codex_fit)."""
import tests  # noqa: F401
import os
import tempfile
import time
from unittest import mock

from core import catalog, i18n

from tests.test_web_e2e import PageInChrome

ROW = "document.querySelector('.cx-critic')"
OFF = {i18n.tr(x, "web.codex.critic_off") for x in ("en", "ru")}
ON = {i18n.tr(x, "web.codex.critic_on") for x in ("en", "ru")}


class CodexCriticPage(PageInChrome):
    def critic_off(self):
        """hub.json outlives a test (the config folder is the run's): the critic starts and ends off."""
        with catalog.edit_settings(catalog.config_path(self.state)) as cfg:
            cfg.pop("critic", None)

    def hub(self, signed=True):
        self.critic_off()
        self.addCleanup(self.critic_off)
        self.ev("codex.host", None, on=True, whole=True, channel="core", owner=False)
        if signed:
            self.ev("codex.login", None, email="hub@example.com", plan="plus", account="codex-1", channel="cli",
                    owner=True)
        self.settle()
        real = self.web.config
        self.enterContext(mock.patch.object(self.web, "config", lambda: {**real(), "host": "codex"}))
        self.enterContext(mock.patch("core.codexcli.page_status", lambda state_dir: None))
        self.enterContext(mock.patch.object(self.web, "engine_settings", return_value={}))
        return real

    def settings(self, **kw):
        return {"go": f"http://127.0.0.1:{self.port}/#/", **kw}

    TAB = {"eval": "localStorage.setItem('hub.settingsTab', 'codex'), location.hash = '#/settings', 1"}

    def shot(self, name):
        folder = os.environ.get("HUB_TEST_SHOTS")   # a folder: the row as a picture, light and dark
        return [{"shot": os.path.join(folder, f"{name}-{theme}.png"), "theme": theme, "width": 900, "height": 520}
                for theme in ("light", "dark")] if folder else []

    def test_enable_from_the_codex_tab_and_it_is_the_modules_switch(self):
        real = self.hub()
        got = self.page(self.settings(), self.TAB,
                        {"until": f"!!{ROW}", "ms": 10000},
                        {"eval": f"{ROW}.innerText"}, *self.shot("classic-off"),
                        {"eval": f"{ROW}.querySelector('.cx-critic-on').click(), 1"})
        self.assertTrue(got[2]["until"], got)
        self.assertIn(got[3]["eval"].split("\n")[0], OFF)
        # the switch is the Modules card's: hub.json now holds critic.enabled (the page's snapshot follows the journal's
        # settings.changed, which hubd writes from the web's spool — no hubd here, so the event comes by hand)
        end = time.time() + 10
        while not (real().get("critic") or {}).get("enabled") and time.time() < end:
            time.sleep(0.1)
        self.assertTrue((real().get("critic") or {}).get("enabled"))
        self.ev("settings.changed", None, what="critic.enabled", old=False, new=True, channel="web")
        self.settle()
        got = self.page({"until": f"{ROW}.dataset.on === '1'", "ms": 10000},
                        {"eval": f"[{ROW}.innerText, {ROW}.querySelectorAll('.btn').length]"},
                        *self.shot("classic-on"))
        self.assertTrue(got[0]["until"], got)
        self.assertIn(got[1]["eval"][0], ON)
        self.assertEqual(got[1]["eval"][1], 0)

    def test_the_same_row_in_clean(self):
        self.hub()
        got = self.page({"go": "about:blank", "look": None}, self.settings(look=None), self.TAB,
                        {"until": f"!!{ROW}", "ms": 10000},
                        {"eval": f"[document.documentElement.classList.contains('th-clean'), {ROW}.innerText.split('\\n')[0]]"},
                        *self.shot("clean-off"))
        self.assertTrue(got[3]["until"], got)
        self.assertTrue(got[4]["eval"][0] and got[4]["eval"][1] in OFF, got)

    def test_no_row_before_the_sign_in_and_none_when_the_server_did_not_send_the_field(self):
        self.hub(signed=False)
        got = self.page(self.settings(), self.TAB, {"until": "!!document.querySelector('.cx')", "ms": 10000},
                        {"sleep": 500}, {"eval": f"!!{ROW}"})
        self.assertTrue(got[2]["until"], got)
        self.assertFalse(got[4]["eval"])
        self.ev("codex.login", None, email="hub@example.com", plan="plus", account="codex-1", channel="cli", owner=True)
        self.settle()
        real = self.web.codex_view
        self.enterContext(mock.patch.object(self.web, "codex_view",
                                            lambda cfg: {"codex": {k: v for k, v in real(cfg)["codex"].items() if k != "critic"}}))
        got = self.page(self.settings(), self.TAB, {"until": "!!document.querySelector('.cx')", "ms": 10000},
                        {"sleep": 500}, {"eval": f"[document.querySelectorAll('.cx .ac-sum').length, !!{ROW}]"})
        self.assertEqual(got[4]["eval"], [1, False], got)   # the older server: the sign-in line, no critic row

    def test_engine_settings_replaces_codex_and_keeps_its_controls_and_old_address(self):
        self.hub(signed=False)
        now = time.time()
        self.ev("codex.host", None, on=True, whole=False, channel="core", owner=False)
        self.ev("account.limits", None, engine="codex", status="allowed",
                windows={"five_hour": {"used": 0.2, "resets": now + 3600}})
        self.ev("account.limits", None, status="allowed",
                windows={"five_hour": {"used": 0.9, "resets": now + 3600}})
        self.settle()
        path = "/example/bin/codex"
        rows = {p: {"installed": p != "agy", "path": "/example/bin/" + p if p != "agy" else None,
                    "version": "1.2.3" if p != "agy" else None, "auth": "unknown",
                    "profile": "/example/hub/codex-home" if p == "codex" else "/example/home/.claude" if p == "claude" else None,
                    "config": "/example/home/.gemini/config" if p == "agy" else "/example/home/.config/opencode/opencode.json" if p == "opencode" else None,
                    "candidates": [{"id": "a", "path": path, "version": "1.2.3", "selectable": True},
                                   {"id": "b", "path": "/example/other/codex", "version": "2.0.0", "selectable": True}]
                    if p == "codex" else []} for p in ("claude", "codex", "agy", "opencode")}
        self.enterContext(mock.patch.object(self.web, "engine_settings", return_value={"engines": rows}))
        self.enterContext(mock.patch.object(self.web, "codex_auth", return_value="saved"))
        self.enterContext(mock.patch.object(self.web, "engine_select", return_value=(200, {"ok": True})))
        folder = os.environ.get("HUB_TEST_SHOTS")
        shots = [{"shot": os.path.join(folder, f"engines-{w}.png"), "width": w, "height": 900}
                 for w in (390, 1440)] if folder else []
        got = self.page(self.settings(), self.TAB,
                        {"until": "!!document.querySelector('select[data-engine=codex]')", "ms": 10000},
                        {"eval": """[document.querySelector('[data-settings-tab][aria-selected=true]').dataset.settingsTab,
                           [...document.querySelectorAll('.engine-settings-card')].map(x => x.dataset.engine),
                           document.querySelector('.engine-settings-card[data-engine=codex]').innerText,
                           !!document.querySelector('.cx .ac-go'),
                           document.querySelectorAll('select[data-engine=codex] option').length]"""}, *shots)
        self.assertTrue(got[2]["until"], got)
        selected, cards, codex, control, options = got[3]["eval"]
        self.assertEqual(selected, "engines")
        self.assertEqual(cards, ["claude", "codex", "agy", "opencode"])
        self.assertIn(path, codex)
        self.assertIn("/example/hub/codex-home", codex)
        self.assertTrue(control)
        self.assertEqual(options, 3)
        self.assertNotIn(i18n.tr("en", "web.codex.logged_out"), codex)
        self.assertNotIn(i18n.tr("ru", "web.codex.logged_out"), codex)
        self.assertIn("80%", codex)
        self.assertNotIn("10%", codex)
        self.page({"eval": """(() => { const s = document.querySelector('select[data-engine=codex]');
                    s.value = 'b'; s.dispatchEvent(new Event('change')); return 1; })()"""},
                  {"until": "document.querySelector('.engine-settings > .ac-note')?.textContent.length > 0", "ms": 5000})
        self.web.engine_select.assert_called_once_with({"provider": "codex", "id": "b"})

    def test_claude_profile_and_accounts_are_editable_only_in_engines_even_with_old_server(self):
        from core import catalog
        from modules.web import settings

        folder = tempfile.mkdtemp(dir=self.state)
        other = tempfile.mkdtemp(dir=self.state)
        path = catalog.config_path(self.state)
        before = catalog.read_settings(path)
        with catalog.edit_settings(path) as cfg:
            cfg.update({"claude_config_dir": folder, "fork_subagents": False, "title": "Keep"})
        self.addCleanup(catalog.write_settings, path, before)
        self.enterContext(mock.patch.object(self.web, "engine_settings", return_value={}))
        self.enterContext(mock.patch.object(self.web, "accounts", return_value={"accounts": {
            "pool": [{"name": "Synthetic account", "probe": True}], "on": True, "switch_at": 0.95,
            "gateway": {"enabled": False, "level": "off", "text": ""}}}))
        profile = f"input[aria-label={settings.texts('en')[0]['claude_config_dir'][0]!r}]"
        forkLabel = settings.texts("en")[0]["fork_subagents"][0]
        field = f"document.querySelector({profile!r})"
        claude = "document.querySelector('.engine-settings-card[data-engine=claude]')"
        url = f"http://127.0.0.1:{self.port}/#/settings"
        oldServer = """const originalFetch = window.fetch; window.fetch = (url, ...args) =>
            url === '/api/engines/settings' ? Promise.resolve(new Response('', {status: 404})) : originalFetch(url, ...args);"""
        got = self.page({"local": {"hub.settingsTab": "accounts"}}, {"go": url, "init": oldServer},
                        {"until": "!!document.querySelector('.ac-card')"},
                        {"eval": f"[document.querySelector('[data-settings-tab][aria-selected=true]').dataset.settingsTab, "
                                 f"!!{claude}?.contains({field}), {field}?.value, "
                                 f"!!{claude}?.querySelector('.ac-gw'), !!document.querySelector('[data-settings-tab=accounts]')]"})
        self.assertEqual(got[-1]["eval"], ["engines", True, folder, True, False], got)
        self.page({"eval": f"{field}.value = {other!r}; {field}.dispatchEvent(new Event('change')); 1"},
                  {"until": f"{field}.parentElement.querySelector('.set-note').textContent.length > 1"})
        self.assertEqual(catalog.read_settings(path)["claude_config_dir"], other)
        self.assertEqual(catalog.read_settings(path)["title"], "Keep")
        got = self.page({"eval": f"{claude}.querySelector('details').open = true; 1"},
                        {"eval": f"[...{claude}.querySelectorAll('label.opt')].find(x => x.textContent.includes({forkLabel!r})).querySelector('input').checked"})
        self.assertFalse(got[-1]["eval"])
        got = self.page({"eval": "dispatchEvent(new CustomEvent('hub-open-settings', {detail:'general',cancelable:true}));1"},
                        {"until": "document.querySelector('[data-settings-tab=general]').getAttribute('aria-selected') === 'true'"},
                        {"eval": f"[!!{field}, [...document.querySelectorAll('.settings-groups label')].some(x => "
                                 f"x.textContent.includes({forkLabel!r}))]"})
        self.assertEqual(got[-1]["eval"], [False, False], got)
        got = self.page({"eval": "dispatchEvent(new CustomEvent('hub-open-settings', {detail:'accounts',cancelable:true}));1"},
                        {"until": f"!!{claude}?.querySelector('.ac-card')"},
                        {"eval": f"!!{claude}?.contains({field})"})
        self.assertTrue(got[-1]["eval"], got)

    def test_four_engine_installations_and_their_own_profile_and_account_controls(self):
        self.hub(signed=True)
        self.enterContext(mock.patch.object(self.web, "accounts", return_value={"accounts": {
            "pool": [{"name": "Synthetic account", "probe": True}], "on": True, "switch_at": 0.95,
            "gateway": {"enabled": False, "level": "off", "text": ""}}}))
        rows = {p: {"installed": True, "path": f"/example/bin/{p}", "version": "2.0.0",
                    "auth": "known" if p == "claude" else "unknown",
                    "profile" if p in ("claude", "codex") else "config": f"/example/profiles/{p}",
                    "candidates": [{"id": f"{p}-second", "path": f"/example/second/{p}",
                                    "version": "3.0.0", "selectable": True}]}
                for p in ("claude", "codex", "agy", "opencode")}
        self.enterContext(mock.patch.object(self.web, "engine_settings", return_value={"engines": rows}))
        select = self.enterContext(mock.patch.object(self.web, "engine_select", return_value=(200, {"ok": True})))
        self.page({"local": {"hub.settingsTab": "engines"}},
                  {"go": f"http://127.0.0.1:{self.port}/#/settings"},
                  {"until": "document.querySelectorAll('select[data-engine]').length === 4", "ms": 10000})
        got = self.page({"eval": """[...document.querySelectorAll('.engine-settings-card')].map(c =>
            [c.dataset.engine, c.innerText.includes('/example/profiles/' + c.dataset.engine),
             !!c.querySelector('.ac-card'), !!c.querySelector('.cx'), !!c.querySelector('.engine-profile-fields input')])"""})
        self.assertEqual(got[-1]["eval"], [
            ["claude", True, True, False, True], ["codex", True, False, True, False],
            ["agy", True, False, False, False], ["opencode", True, False, False, False]], got)
        folder = os.environ.get("HUB_TEST_SHOTS")
        if folder:
            self.page(*[{"shot": os.path.join(folder, f"engines-with-accounts-{w}.png"), "width": w, "height": 900}
                        for w in (390, 1440)])
        for p in rows:
            self.page({"eval": f"""(() => {{ const s = document.querySelector('select[data-engine={p}]');
                window.__selected = s; s.value = '{p}-second'; s.dispatchEvent(new Event('change')); return 1; }})()"""},
                      {"until": f"window.__selected !== document.querySelector('select[data-engine={p}]')", "ms": 10000})
        self.assertEqual([x.args[0] for x in select.call_args_list],
                         [{"provider": p, "id": f"{p}-second"} for p in rows])


def load_tests(loader, standard, pattern):
    import unittest
    return unittest.TestSuite(CodexCriticPage(n) for n in CodexCriticPage.__dict__ if n.startswith("test_"))
