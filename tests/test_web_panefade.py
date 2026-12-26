"""The dissolve between chats (main.js swap, panefade.js): the browser's own view transition, and an ordinary fade where
keeping its snapshots is dear (WebKit)."""
import json

import tests  # noqa: F401
from tests import test_web_e2e as e2e

COUNT = ("window.__vt = 0; { const f = document.startViewTransition; document.startViewTransition = function (...a) { window.__vt++; return f.apply(this, a); }; }"
         " window.__fades = 0; { const f = Element.prototype.animate; Element.prototype.animate = function (...a) { if (this.matches('main')) window.__fades++; return f.apply(this, a); }; }")
SAFARI = ("Object.defineProperty(navigator, 'userAgent', { configurable: true, get: () => 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
          "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Mobile/15E148 Safari/604.1' });")
STILL = ("{ const m = window.matchMedia; window.matchMedia = (q) => (/reduced-motion/.test(q) ? { matches: true, addEventListener() {} } "
         ": m.call(window, q)); }")


class PaneFade(e2e.PageInChrome):
    def chat(self, name):
        self.ev("session.requested", name, session_id="s-" + name, cwd="/w", channel="cli", owner=True)
        self.ev("session.started", name, session_id="s-" + name)
        self.ev("turn.started", name, marker=None, prompt_head="x")
        self.ev("session.said", name, text=f"{name} answer 0")

    def test_safari_takes_no_snapshots_for_the_dissolve_between_chats(self):
        """WebKit keeps the snapshots of a finished view transition: every move between chats stayed in the page's memory."""
        self.chat("a")
        self.chat("b")
        for init, want in ((COUNT, [2, 0]), (SAFARI + COUNT, [0, 2])):   # Chrome is as it was
            got = self.page({"go": "about:blank"}, {"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": init}, {"wait": "a answer 0", "ms": 15000},
                            {"sleep": 500}, {"eval": "(location.hash = '#/s/b', 1)"}, {"wait": "b answer 0", "ms": 8000}, {"sleep": 400},
                            {"eval": "(location.hash = '#/s/a', 1)"}, {"wait": "a answer 0", "ms": 8000}, {"sleep": 400},
                            {"eval": "[window.__vt, window.__fades]"})
            self.assertEqual(got[-1]["eval"], want)
        # asked for less motion — neither; moves one right after another leave one fade; a wide window fades from the list's address too
        go = ("(async () => { for (const h of %s) { location.hash = h; await new Promise((r) => setTimeout(r, 30)); } "
              "window.__left = document.querySelector('main').getAnimations().length; })(), 1")
        many = json.dumps(["#/s/b", "#/s/a", "#/s/b", "#/s/a"])
        for init, want in ((SAFARI + COUNT + STILL, [0, 0, 0]), (SAFARI + COUNT, [0, 4, 1])):
            got = self.page({"go": "about:blank"}, {"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": init}, {"wait": "a answer 0", "ms": 15000},
                            {"sleep": 500}, {"eval": go % many}, {"until": "window.__left !== undefined", "ms": 8000},
                            {"eval": "[window.__vt, window.__fades, window.__left]"})
            self.assertEqual(got[-1]["eval"], want)
        got = self.page({"go": "about:blank"}, {"size": [1300, 800]}, {"go": f"http://127.0.0.1:{self.port}/#/sessions", "init": SAFARI + COUNT},
                        {"until": "!!document.querySelector('#list .srow')", "ms": 8000}, {"sleep": 500},
                        {"eval": "(location.hash = '#/s/a', 1)"}, {"wait": "a answer 0", "ms": 8000}, {"eval": "window.__fades"})
        self.assertEqual(got[-1]["eval"], 1)


def load_tests(loader, standard, pattern):
    """Only its own test: the page's class comes with the import, and its tests already run in test_web_e2e."""
    return e2e.unittest.TestSuite([PaneFade("test_safari_takes_no_snapshots_for_the_dissolve_between_chats")])
