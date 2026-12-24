"""A redraw that changes nothing costs nothing. The page is built anew on every snapshot, about once a second while sessions
work; whatever it writes into the document makes the browser restyle what the rules tie to it. Two things turned one
event into 400 ms of a frozen tab on a hub of 300 sessions: a :has() rule that ends in "any element" (the browser then
restyles everything under every ancestor such a rule may look at, for every node put into the page), and blocks written
over with what they already said."""
import json
import os
import re
import time
import unittest
from unittest import mock

import tests  # noqa: F401
from core import enginecatalog, opencodeaccounts
from tests.test_web_e2e import PageInChrome

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "modules", "web")


def selectors(css):
    """Every selector of a style sheet, one by one (a comma inside brackets does not split)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for head in re.findall(r"([^{};]+)\{", css):
        if head.strip().startswith("@"):
            continue
        depth, part = 0, ""
        for c in head + ",":
            depth += (c in "([") - (c in ")]")
            if c == "," and not depth:
                yield " ".join(part.split())
                part = ""
            else:
                part += c


def last(selector):
    """The compound a selector ends in — the element it styles."""
    depth, at = 0, 0
    for i, c in enumerate(selector):
        depth += (c in "([") - (c in ")]")
        if c in " >+~" and not depth:
            at = i + 1
    return selector[at:]


def anything(compound):
    """The compound names no class, id, attribute or tag of the element itself: "*", ":not(.x)"."""
    named = re.sub(r"::?not\((?:[^()]|\([^()]*\))*\)", "", compound)
    return not re.search(r"[.#\[]|(?<![:\w-])[a-z]", named)


class Rules(unittest.TestCase):
    def test_no_has_rule_ends_in_any_element(self):
        bad = []
        for folder, _, files in os.walk(WEB):
            for name in files:
                if name.endswith(".css"):
                    path = os.path.join(folder, name)
                    with open(path, encoding="utf-8") as f:
                        found = [s for s in selectors(f.read()) if ":has(" in s and ":has(" not in last(s) and anything(last(s))]
                    bad += [f"{os.path.relpath(path, WEB)}: {s}" for s in found]
        self.assertEqual(bad, [], "name the elements (a class, a tag) or set a variable on the anchor:\n" + "\n".join(bad))

    def test_the_check_sees_the_rules_that_froze_the_page(self):
        for s in ("main:has(> .x) > *", ".r:has(> .y) > :not(.y)", ".c:is([data-open], :has(:focus-visible)) .p > *"):
            self.assertTrue(anything(last(s)), s)
        for s in (".r:has(> .y) > .z", ".c:has(.x) .p > :is(.a, .b)", ".c:has(.x) > span", ".c:has(.x) > [data-s]"):
            self.assertFalse(anything(last(s)), s)


# redraws with nothing new, and which containers had their children written: {"feed-inner": 2}
REDRAW = """(async () => {
  const frame = () => new Promise((r) => requestAnimationFrame(() => setTimeout(r)));
  const redraw = () => document.dispatchEvent(new Event("fullscreenchange"));
  for (let i = 0; i < 3; i++) { redraw(); await frame(); await frame(); }
  const seen = {};
  const mo = new MutationObserver((list) => { for (const m of list) { const k = m.target.id || m.target.className || m.target.nodeName; seen[k] = (seen[k] || 0) + 1; } });
  mo.observe(document.body, { subtree: true, childList: true });
  for (let i = 0; i < 3; i++) { redraw(); await frame(); await frame(); }
  mo.disconnect();
  window.__seen = seen;
})(), 1"""

# Clean for a page of a profile that has already shown Classic: the choice is kept in the browser, so it is taken off first
CLEAN = {"look": None, "init": "localStorage.removeItem('hub.theme')"}
IS_CLEAN = {"eval": "document.documentElement.classList.contains('th-clean')"}


class SameData(PageInChrome):
    def fleet(self):
        for name in ("a", "b", "c", "d"):
            self.ev("session.requested", name, session_id=f"s-{name}", cwd="/w")
            self.ev("session.started", name)
            m = self.j.append("message.received", None, {"to": name, "text": "make a report", "channel": "web", "owner": True})
            self.ev("turn.started", name, marker=f"m{m['seq']}", prompt_head="make")
            if name != "a":
                self.ev("turn.result", name, context=1000, text="The report is ready.")
        self.ev("session.exited", "d", why="sleep")   # the group of the sleeping ones: Clean keeps the group tools above it

    def written(self, **go):
        self.fleet()
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a", **go},
                        {"until": "document.querySelectorAll('#list .srow').length >= 4 && !!document.querySelector('.feed-inner [data-key]')", "ms": 10000},
                        {"sleep": 800}, {"eval": REDRAW}, {"until": "window.__seen", "ms": 8000})
        self.assertTrue(got[1]["until"], got)
        self.assertIsInstance(got[-1].get("until"), dict, got)
        return got[-1]["until"]

    def test_clean_writes_nothing(self):
        self.assertEqual(self.written(look=None), {})

    def test_classic_writes_nothing(self):
        self.assertEqual(self.written(), {})

    def test_the_clock_leaves_a_timer_with_no_start_alone(self):
        """The working panel of a session that does not work is hidden and empty; the page's clock wrote the time since 1970
        into it a second after the load, and in Clean put a mark beside it."""
        self.fleet()
        empty = "document.querySelector('.work-progress .elapsed')?.textContent"
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/b"},
                        {"until": f"{empty} === ''", "ms": 10000}, {"sleep": 1500}, {"eval": empty})
        self.assertEqual(got[-1]["eval"], "", got)

    def test_the_words_that_change_are_still_written(self):
        """The chips' counts, the footer's counts and "Show earlier" stay the same nodes and follow the data."""
        self.fleet()
        chip = "document.querySelector('#active-bar button').title"
        foot = "document.querySelector('#aside-foot .counts').textContent"
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"},
                        {"until": "document.querySelectorAll('#list .srow').length >= 4", "ms": 10000}, {"eval": f"[{chip}, {foot}]"},
                        {"eval": f"window.__was = [{chip}, {foot}], 1"})
        self.ev("session.requested", "e", session_id="s-e", cwd="/w")
        self.ev("session.started", "e")
        after = self.page({"until": f"{chip} !== __was[0] && {foot} !== __was[1]", "ms": 8000}, {"eval": f"[{chip}, {foot}]"})
        self.assertTrue(after[0]["until"], (got[2], after))

    def test_a_redraw_held_by_a_selection_comes_when_the_hold_ends(self):
        """Nothing else asks for it on a quiet hub: a plugin that connected meanwhile stayed unseen until the next event."""
        self.fleet()
        select = "(getSelection().selectAllChildren(document.querySelector('.feed-inner [data-key] .b')), String(getSelection()))"
        rows = "document.querySelectorAll('#list .srow').length"
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": "window.__hubHoldMs = 2500"},
                        {"until": f"{rows} >= 4 && !!document.querySelector('.feed-inner [data-key] .b')", "ms": 10000}, {"sleep": 500},
                        {"eval": select}, {"eval": f"window.__n = {rows}"})
        self.assertTrue(got[3]["eval"], got)
        self.ev("session.requested", "e", session_id="s-e", cwd="/w")
        got = self.page({"until": f"{rows} > window.__n", "ms": 8000}, {"eval": "String(getSelection()) !== ''"})
        self.assertEqual([got[0]["until"], got[1]["eval"]], [True, True], got)   # drawn with the text still selected

    def test_a_selection_survives_a_plugin_that_connects(self):
        """A plugin's code arrives when it arrives: the redraw it asks for is not the owner's, a selection stays."""
        path = os.path.join(self.state, "plug-slow")
        os.makedirs(path)
        with open(os.path.join(path, "hub-plugin.json"), "w") as f:
            json.dump({"name": "slow", "description": "d", "why": "w", "web": "main.js", "hub": "^1.0"}, f)
        with open(os.path.join(path, "main.js"), "w") as f:   # the code comes late, the selection is made meanwhile
            f.write("await new Promise((r) => setTimeout(r, 2500));\n"
                    "export default function register(hub) { window.__plugged = 1; }\n")
        cfg = os.path.join(self.state, "hub.json")
        with open(cfg, "w") as f:
            json.dump({"extensions": {"slow": {"path": path, "web": "main.js"}}}, f)
        env = mock.patch.dict(os.environ, {"HUB_CONFIG": cfg})
        env.start()
        self.addCleanup(env.stop)
        self.fleet()
        select = "(getSelection().selectAllChildren(document.querySelector('.feed-inner [data-key] .b')), String(getSelection()))"
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"},
                        {"until": "!!document.querySelector('.feed-inner [data-key] .b')", "ms": 10000}, {"sleep": 300},
                        {"eval": select}, {"eval": "window.__plugged || 0"},
                        {"until": "window.__plugged", "ms": 10000}, {"sleep": 500}, {"eval": "String(getSelection()) !== ''"})
        self.assertTrue(got[3]["eval"], got)
        self.assertEqual([got[4]["eval"], got[-1]["eval"]], [0, True], got)

    # ---- the fork's own blocks: the limits of the four engines and the card of a limit cut --------------------------------
    PLATES = ("JSON.stringify([...document.querySelectorAll('#limbar .limplate')].map((e) => [e.dataset.provider,"
              " e.querySelector('.limp')?.textContent || e.querySelector('.limbal')?.textContent || ''])"
              ".concat([[' cards', [...document.querySelectorAll('#cutcards .cutcard')].map((c) => c.textContent).join('|')]]))")

    def limits(self, **used):
        for provider, share in used.items():
            key = "gemini_five_hour" if provider == "agy" else "five_hour"
            self.ev("limits.read", None, provider=provider, error=None, channel="core", owner=False,
                    windows=[{"key": key, "used": share, "resets": time.time() + 8000}])

    def test_the_limits_of_the_four_engines_and_the_cut_card_stay_and_follow_the_data(self):
        self.seed_engine_catalogs()
        self.balance = {"deepseek": {"ok": True, "label": "DeepSeek", "left": 4.9, "currency": "USD"}}
        for patch in (mock.patch.object(enginecatalog, "installed", lambda provider: True),
                      mock.patch.object(opencodeaccounts, "peek", lambda state_dir, now=None: self.balance)):
            patch.start()
            self.addCleanup(patch.stop)
        self.fleet()
        self.limits(claude=0.62, codex=0.37, agy=0.2)
        self.ev("session.model_set", "a", model="agy/gemini-4-neon", channel="cli", owner=True)
        self.ev("turn.started", "a", marker=None)
        self.ev("turn.result", "a", text="Quota exceeded for this model group", is_error=True, turns=1)
        self.ev("turn.stopped", "a")
        for look, clean in (({}, False), (CLEAN, True)):
            self.limits(claude=0.62, codex=0.37, agy=0.2)
            self.balance = {"deepseek": {"ok": True, "label": "DeepSeek", "left": 4.9, "currency": "USD"}}
            # the first frame may still have the readings of the pass before: wait for these, or they arrive under the observer
            shown = " && ".join(f"{self.PLATES}.includes('{x}')" for x in ("62%", "37%", "20%", "$4.90"))
            got = self.page({"go": "about:blank"}, {"go": f"http://127.0.0.1:{self.port}/#/s/b", **look},
                            {"until": f"document.querySelectorAll('#limbar .limplate').length === 4 && !!document.querySelector('#cutcards .cutcard') && {shown}", "ms": 10000},
                            {"sleep": 800}, {"eval": REDRAW}, {"until": "window.__seen", "ms": 8000}, {"eval": self.PLATES},
                            {"eval": f"window.__was = {self.PLATES}, 1"})
            state = self.page(IS_CLEAN, {"eval": "[typeof window.__seen, performance.now() | 0, document.readyState]"})
            self.assertEqual(state[0]["eval"], clean)
            # no result at all: the observer never finished; a page a few seconds old — the document was replaced meanwhile
            self.assertEqual(got[-3].get("until"), {}, (look, got, state[1]["eval"]))
            before = dict(json.loads(got[-2]["eval"]))
            self.assertEqual([before[p] for p in ("claude", "codex", "agy")], ["62%", "37%", "20%"], (look, before))
            self.assertIn("$4.90", before["opencode"], (look, before))
            self.limits(claude=0.71, codex=0.44, agy=0.5)
            self.balance = {"deepseek": {"ok": True, "label": "DeepSeek", "left": 3.1, "currency": "USD"}}
            # every new number: the three readings are three events, the page may draw between them
            came = " && ".join(f"{self.PLATES}.includes('{x}')" for x in ("71%", "44%", "50%", "$3.10"))
            after = self.page({"until": came, "ms": 10000}, {"eval": self.PLATES})
            now = dict(json.loads(after[-1]["eval"]))
            self.assertEqual([now[p] for p in ("claude", "codex", "agy")], ["71%", "44%", "50%"], (look, now))
            self.assertIn("$3.10", now["opencode"], (look, now))


    def test_the_model_menu_the_draft_and_the_selection_stay_while_events_arrive(self):
        """The menu under the field, open on each engine's session, is still open after new limits and a new row;
        the typed draft and the selected words are where they were."""
        self.seed_engine_catalogs()
        patch = mock.patch.object(enginecatalog, "installed", lambda provider: True)
        patch.start()
        self.addCleanup(patch.stop)
        self.fleet()
        models = {"a": "sonnet", "b": "codex/gpt-6.2-sol", "c": "agy/gemini-4-neon", "d": "opencode/deepseek/deepseek-v4-pro"}
        for name, model in models.items():
            self.ev("session.model_set", name, model=model, channel="cli", owner=True)
        self.limits(claude=0.62, codex=0.37, agy=0.2)
        more = 0
        for look, clean in (({}, False), (CLEAN, True)):
            for name in models:
                more += 1
                got = self.page({"go": "about:blank"}, {"go": f"http://127.0.0.1:{self.port}/#/s/{name}", **look},
                                {"until": "!!document.querySelector('.stat-mod .menu-btn') && !!document.querySelector('.feed-inner [data-key] .b')"
                                          " && !!document.querySelector('#limbar .limplate')", "ms": 10000}, {"sleep": 800},
                                {"eval": "(() => { const i = document.querySelector('.composer textarea'); i.value = 'half typed';"
                                         " i.dispatchEvent(new Event('input', { bubbles: true })); return 1; })()"},
                                {"eval": "(document.querySelector('.stat-mod .menu-btn').click(), 1)"},
                                {"until": "!!document.querySelector('.stat-mod .menu [role=menuitemcheckbox]')", "ms": 8000},
                                {"eval": "window.__rows = document.querySelectorAll('#list .srow').length"})
                self.assertTrue(got[2]["until"] and got[6]["until"], (look, name, got))
                self.assertEqual(self.page(IS_CLEAN)[-1]["eval"], clean, name)
                drawn = {"until": "document.querySelectorAll('#list .srow').length > window.__rows", "ms": 8000}
                self.more_events(more)
                got = self.page(drawn, {"eval": "[!!document.querySelector('.stat-mod .menu [role=menuitemcheckbox]'),"
                                                " document.querySelector('.composer textarea').value]"})
                self.assertEqual([got[0]["until"], got[1]["eval"]], [True, [True, "half typed"]], (look, name))
                # selected words: the page waits with the redraw, they stay
                got = self.page({"key": "Escape"},
                                {"eval": "(getSelection().selectAllChildren(document.querySelector('.feed-inner [data-key] .b')),"
                                         " window.__sel = String(getSelection()), !!window.__sel)"})
                self.assertTrue(got[1]["eval"], (look, name, got))
                more += 1
                self.more_events(more)
                got = self.page({"sleep": 2000}, {"eval": "[String(getSelection()) === window.__sel,"
                                                          " document.querySelector('.composer textarea').value]"})
                self.assertEqual(got[-1]["eval"], [True, "half typed"], (look, name))

    def more_events(self, n):
        """New limits of the engines and one more session in the list."""
        self.limits(claude=0.62 + n / 100, codex=0.37 + n / 100, agy=0.2 + n / 100)
        self.ev("session.requested", f"e{n}", session_id=f"s-e{n}", cwd="/w")
        self.ev("session.started", f"e{n}")


def load_tests(loader, standard, pattern):
    """Only its own tests: the page's class comes with the import, and its tests already run in test_web_e2e."""
    suite = unittest.TestSuite()
    for case in (Rules, SameData):
        suite.addTests(case(n) for n in case.__dict__ if n.startswith("test"))
    return suite
