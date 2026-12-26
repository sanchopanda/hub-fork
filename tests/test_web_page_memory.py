"""What the page keeps and builds anew. It is redrawn about once a second while sessions work, and every node and string a
redraw makes is garbage until the browser collects it: a tab of a big hub left open for a day held a gigabyte of it. So a
redraw makes nothing nobody sees, and what the page keeps does not grow with the hub's size."""
import os
import unittest

import tests  # noqa: F401
from tests.test_web_e2e import PageInChrome


class PageMemory(PageInChrome):
    def chat(self, name, rows):
        self.ev("session.requested", name, session_id=f"s-{name}", cwd="/w", channel="cli", owner=True)
        self.ev("session.started", name, session_id=f"s-{name}")
        for i in range(rows):
            self.ev("turn.started", name, marker=None, prompt_head="x")
            self.ev("session.said", name, text=f"{name} answer {i}\n\n" + "a line of the answer\n\n" * 6)
            self.ev("turn.result", name, text=f"{name} answer {i}")

    def test_a_row_that_has_not_changed_is_not_built(self, mode="compact"):
        """Counted at document.createElement: an event of another session builds nothing of the feed, one of this session —
        its own rows, however long the feed is."""
        self.chat("a", 30)
        self.chat("b", 1)
        count = ("(() => { const f = document.createElement; window.__rows = 0; document.createElement = function (...a) { const n = f.apply(this, a);"
                 " queueMicrotask(() => { if (n.matches('.row') && !n.closest('aside')) window.__rows++; }); return n; }; return 1; })()")
        self.page({"local": {"hub.feed": mode}}, {"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "a answer 29"}, {"sleep": 1200}, {"eval": count})
        # the page has settled: what it asked for on opening (its plugins, the paths in the texts) has come and been drawn
        self.page({"until": "window.__rows ? (window.__rows = 0, window.__t = performance.now(), false) : performance.now() - (window.__t ??= performance.now()) > 1200", "ms": 15000})
        self.ev("turn.started", "b", marker=None, prompt_head="x")
        got = self.page({"until": "document.querySelector('#list [data-s=b] .glyph, #list [data-m=b] .glyph')?.dataset.s === 'busy'", "ms": 5000},
                        {"sleep": 400}, {"eval": "window.__rows"}, {"eval": "(window.__was = [...document.querySelectorAll('.feed-inner > .row[data-key]')], window.__rows = 0, 1)"})
        self.assertTrue(got[0]["until"])
        self.assertLess(got[2]["eval"], 4, "the feed is built anew for another session's event")   # "Show earlier", the working row
        self.ev("turn.started", "a", marker=None, prompt_head="x")
        self.ev("session.said", "a", text="one more answer")
        got = self.page({"wait": "one more answer"}, {"sleep": 400}, {"eval": "[window.__rows, window.__was.length, window.__was.filter((n) => n.isConnected).length]"})
        made, rows, kept = got[2]["eval"]
        self.assertGreater(rows, 25)
        self.assertEqual(kept, rows)
        self.assertLess(made, 12, "the feed is built anew for one new row")

    def test_a_row_that_has_not_changed_is_not_built_in_detailed(self):
        self.test_a_row_that_has_not_changed_is_not_built("full")

    def test_a_kept_row_shows_what_changed_around_it(self):
        # what a row shows of the rest of the hub: a session's icon in the byline, a link to a file opened later
        self.chat("a", 3)
        self.ev("session.said", "a", text="see `plan.md` about it")
        self.ev("turn.started", "a", marker=None, prompt_head="x")
        link = "[...document.querySelectorAll('.feed .md')].some((n) => n.textContent.includes('about it') && n.querySelector('a, .path-wait'))"
        got = self.page({"local": {"hub.feed": "full"}}, {"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "about it"}, {"sleep": 800}, {"eval": link})
        was = got[-1]["eval"]
        path = os.path.join(self.state, "notes", "plan.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Plan")
        self.ev("turn.tool", "a", id="t-1", name="Read", input={"file_path": path})
        self.assertFalse(was)
        self.assertTrue(self.page({"until": link, "ms": 5000})[0]["until"])


def load_tests(loader, standard, pattern):
    """Only its own tests: the page's class comes with the import, and its tests already run in test_web_e2e."""
    return unittest.TestSuite(PageMemory(n) for n in PageMemory.__dict__ if n.startswith("test_"))
