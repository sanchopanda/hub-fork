"""What the page keeps and builds anew. It is redrawn about once a second while sessions work, and every node and string a
redraw makes is garbage until the browser collects it: a tab of a big hub left open for a day held a gigabyte of it. So a
redraw makes nothing nobody sees, and what the page keeps does not grow with the hub's size."""
import base64
import os
import time
import unittest

import tests  # noqa: F401
from tests.test_web_e2e import PageInChrome

ASLEEP = 40
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


class PageMemory(PageInChrome):
    def chat(self, name, rows):
        self.ev("session.requested", name, session_id=f"s-{name}", cwd="/w", channel="cli", owner=True)
        self.ev("session.started", name, session_id=f"s-{name}")
        for i in range(rows):
            self.ev("turn.started", name, marker=None, prompt_head="x")
            self.ev("session.said", name, text=f"{name} answer {i}\n\n" + "a line of the answer\n\n" * 6)
            self.ev("turn.result", name, text=f"{name} answer {i}")

    def fleet(self):
        self.ev("session.requested", "hub", session_id="s-h", cwd="/h", kind="hub", channel="cli", owner=True)
        self.ev("session.started", "hub", session_id="s-h")
        for i in range(ASLEEP):
            n = f"old-{i}"
            self.ev("session.requested", n, session_id=f"s-{n}", cwd="/w", executor=True, raised_by="hub", about="old task")
            self.ev("session.started", n, session_id=f"s-{n}")
            self.ev("session.close_requested", n, retire=True)
            self.ev("session.exited", n, why="sleep")

    def test_the_folded_group_of_sleeping_sessions_builds_no_rows(self):
        self.fleet()
        nodes = "document.querySelectorAll('#list details.resting *').length"
        rows = "document.querySelectorAll('#list details.resting li[data-m]').length"
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/"}, {"until": "!!document.querySelector('#list details.resting')"},
                        {"eval": nodes}, {"eval": "document.querySelector('#list details.resting > summary').innerText"},
                        # a press opens it with its rows in the same step, not a frame later
                        {"eval": f"(document.querySelector('#list details.resting > summary').click(), {rows})"},
                        {"sleep": 300}, {"eval": f"[document.querySelector('#list details.resting').open, {rows}]"},
                        {"eval": f"(document.querySelector('#list details.resting > summary').click(), {rows})"},
                        {"sleep": 300}, {"eval": f"[document.querySelector('#list details.resting').open, {rows}]"},
                        # opened by something else than a press: the rows come too
                        {"eval": "(document.querySelector('#list details.resting').open = true, 1)"}, {"until": f"{rows} === {ASLEEP}"})
        self.assertLess(got[2]["eval"], 12)
        self.assertIn(str(ASLEEP), got[3]["eval"])
        self.assertEqual(got[4]["eval"], ASLEEP)
        self.assertEqual(got[6]["eval"], [True, ASLEEP])
        self.assertEqual(got[7]["eval"], 0)
        self.assertEqual(got[9]["eval"], [False, 0])
        self.assertTrue(got[-1]["until"])

    def test_the_sleeping_group_folds_by_hand_with_its_session_open(self):
        self.fleet()
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/old-3"}, {"until": "document.querySelector('#list details.resting')?.open === true", "ms": 8000},
                        {"eval": "(document.querySelector('#list details.resting > summary').click(), 1)"}, {"sleep": 300},
                        {"eval": "document.querySelector('#list details.resting').open"},
                        {"eval": "(document.querySelector('#list details.resting > summary').click(), 1)"}, {"sleep": 300},
                        {"eval": "[document.querySelector('#list details.resting').open, document.querySelectorAll('#list details.resting li[data-m]').length]"})
        self.assertTrue(got[1]["until"])
        self.assertFalse(got[4]["eval"])
        self.assertEqual(got[7]["eval"], [True, ASLEEP])

    def test_the_heading_of_the_sleeping_group_keeps_the_focus(self):
        self.fleet()
        focus = "document.activeElement === document.querySelector('#list details.resting > summary')"
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/"}, {"until": "!!document.querySelector('#list details.resting')"},
                        {"eval": "(document.querySelector('#list details.resting > summary').focus(), document.activeElement.click(), 1)"}, {"eval": focus},
                        {"eval": "(document.activeElement.click(), 1)"}, {"eval": f"[{focus}, document.querySelector('#list details.resting').open]"})
        self.assertTrue(got[3]["eval"])
        self.assertEqual(got[5]["eval"], [True, False])

    HIDE = ("Object.defineProperty(document, 'hidden', { configurable: true, get: () => %s });"
            " Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (document.hidden ? 'hidden' : 'visible') });"
            " document.dispatchEvent(new Event('visibilitychange', { bubbles: true })), 1")

    def test_a_tab_in_the_background_draws_nothing_until_it_is_seen(self):
        self.chat("a", 2)
        count = ("(window.__made = 0, window.__mo = new MutationObserver((l) => { for (const m of l) window.__made += m.addedNodes.length; }),"
                 " window.__mo.observe(document.getElementById('app'), { subtree: true, childList: true }), 1)")
        self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "a answer 1", "ms": 15000}, {"sleep": 500}, {"eval": self.HIDE % "true"}, {"eval": count})
        for i in range(5):
            self.ev("session.said", "a", text=f"written behind {i}")
        self.ev("permission.requested", "a", request_id="r1", tool="AskUserQuestion", interactive=True, input={
            "questions": [{"question": "Go ahead?", "options": [{"label": "Yes"}, {"label": "No"}]}]})
        got = self.page({"until": "document.title.startsWith('(1)')"}, {"sleep": 700}, {"eval": "window.__made"},   # the title speaks without the page
                        {"eval": self.HIDE % "false"}, {"until": "document.body.innerText.includes('written behind 4')"},
                        {"until": "!!document.querySelector('.ask-card')"})
        self.assertTrue(got[0]["until"])
        self.assertEqual(got[2]["eval"], 0)
        self.assertTrue(got[4]["until"] and got[5]["until"])

    def test_back_in_the_tab_what_came_meanwhile_stands_under_the_new_line(self):
        self.chat("a", 2)
        self.ev("owner.seen", "a", seq=self.j.seq)
        self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "a answer 1", "ms": 15000}, {"sleep": 1500}, {"eval": self.HIDE % "true"}, {"sleep": 200})
        m = self.j.append("message.received", None, {"to": "a", "text": "a question", "channel": "web", "owner": True})
        self.ev("turn.started", "a", marker=f"m{m['seq']}", prompt_head="x")
        self.ev("session.said", "a", text="came behind")
        self.ev("turn.result", "a", text="came behind")
        got = self.page({"sleep": 1500}, {"eval": self.HIDE % "false"}, {"until": "document.body.innerText.includes('came behind')"},
                        {"until": "!!document.querySelector('.feed .row.newdiv')", "ms": 4000})
        self.assertTrue(got[2]["until"] and got[3]["until"])

    def test_a_picture_kept_from_a_left_chat_does_not_keep_its_feed(self):
        self.chat("a", 2)
        self.chat("b", 1)
        shot = os.path.join(self.state, "shot.png")
        with open(shot, "wb") as f:
            f.write(PNG)
        self.ev("owner.file", None, path=shot, caption="the picture", channel="session", owner=False, sender="a")
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"until": "!!document.querySelector('.feed img')", "ms": 8000},
                        {"eval": "(window.__img = document.querySelector('.feed img'), window.__img.getRootNode() === document)"},
                        {"eval": "(location.hash = '#/s/b', 1)"}, {"until": "document.body.innerText.includes('b answer 0')"},
                        {"until": "window.__img.parentNode === null", "ms": 4000},
                        {"eval": "(location.hash = '#/s/a', 1)"}, {"until": "document.querySelector('.feed img') === window.__img", "ms": 4000})
        self.assertTrue(got[2]["eval"])
        self.assertTrue(got[5]["until"], "the picture still holds the rows it stood in")
        self.assertTrue(got[7]["until"], "going back loaded the picture anew")

    def test_a_plugin_gets_every_snapshot_in_the_background_too(self):
        self.chat("a", 1)
        self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "a answer 0", "ms": 15000},
                  {"eval": "import('/static/js/ext.js').then((m) => m.registerBuiltIn('probe', '/', (hub) => hub.addSlot('sidebar.footer',"
                           " { id: 'probe', render: (root, snap) => { root.textContent = 'p'; window.__told = snap.sessions.find((s) => s.name === 'a').state; } }))), 1"},
                  {"eval": "import('/static/js/state.js').then((m) => m.render()), 1"}, {"until": "window.__told === 'idle'"}, {"eval": self.HIDE % "true"})
        self.ev("turn.started", "a", marker=None, prompt_head="x")
        self.assertTrue(self.page({"until": "window.__told === 'busy'", "ms": 5000})[0]["until"])

    def test_a_row_that_has_not_changed_is_not_built(self, mode="compact"):
        """Counted at document.createElement: an event of another session builds nothing of the feed, one of this session —
        its own rows, however long the feed is."""
        self.chat("a", 30)
        self.chat("b", 1)
        count = ("(() => { const f = document.createElement; window.__rows = 0; document.createElement = function (...a) { const n = f.apply(this, a);"
                 " queueMicrotask(() => { if (n.matches('.row') && !n.closest('aside')) window.__rows++; }); return n; }; return 1; })()")
        self.page({"local": {"hub.feed": mode}}, {"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "a answer 29", "ms": 15000}, {"sleep": 1200}, {"eval": count})
        # the page has settled: what it asked for on opening (its plugins, the paths in the texts) has come and been drawn
        self.page({"until": "window.__rows ? (window.__rows = 0, window.__t = performance.now(), false) : performance.now() - (window.__t ??= performance.now()) > 1200", "ms": 15000})
        self.ev("turn.started", "b", marker=None, prompt_head="x")
        got = self.page({"until": "document.querySelector('#list [data-s=b] .glyph, #list [data-m=b] .glyph')?.dataset.s === 'busy'", "ms": 5000},
                        {"sleep": 400}, {"eval": "window.__rows"}, {"eval": "(window.__was = [...document.querySelectorAll('.feed-inner > .row[data-key]')], window.__rows = 0, 1)"})
        self.assertTrue(got[0]["until"])
        self.assertLess(got[2]["eval"], 4, "the feed is built anew for another session's event")   # "Show earlier", the working row
        self.ev("turn.started", "a", marker=None, prompt_head="x")
        self.ev("session.said", "a", text="one more answer")
        got = self.page({"wait": "one more answer", "ms": 15000}, {"sleep": 400}, {"eval": "[window.__rows, window.__was.length, window.__was.filter((n) => n.isConnected).length]"})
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
        got = self.page({"local": {"hub.feed": "full"}}, {"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "about it", "ms": 15000}, {"sleep": 800}, {"eval": link})
        was = got[-1]["eval"]
        path = os.path.join(self.state, "notes", "plan.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Plan")
        self.ev("turn.tool", "a", id="t-1", name="Read", input={"file_path": path})
        self.assertFalse(was)
        self.assertTrue(self.page({"until": link, "ms": 5000})[0]["until"])

    def later(self, name, times=4):
        """The clock of the page goes on by a minute and another session's event comes, `times` times."""
        for i in range(times):
            self.page({"eval": "(window.__shift = (window.__shift || 0) + 61000, 1)"})
            self.ev("session.said", name, text=f"meanwhile {i}")
            self.page({"sleep": 700})

    CLOCK = "{ const now = Date.now.bind(Date); Date.now = () => now() + (window.__shift || 0); }"

    def test_the_first_row_has_no_gap_of_a_new_turn(self):
        # the feed's window begins in the middle of a turn that draws nothing in "Brief"; and a steps row that begins with a message
        self.ev("session.requested", "a", session_id="s-a", cwd="/w", channel="cli", owner=True)
        self.ev("session.started", "a", session_id="s-a")
        self.ev("turn.started", "a", marker="auto-0", prompt_head="x")
        self.ev("turn.tool", "a", id="t-1", name="Bash", input={"command": "make"})
        self.ev("turn.tool_result", "a", id="t-1", ok=True, text="done")
        for i in range(2):
            m = self.j.append("message.received", None, {"to": "a", "text": f"question {i}", "channel": "web", "owner": True})
            self.ev("turn.started", "a", marker=f"m{m['seq']}", prompt_head="question")
            self.ev("session.said", "a", text=f"reply {i}")
            self.ev("turn.result", "a", text=f"reply {i}")
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a", "feed": "compact"}, {"wait": "reply 1", "ms": 15000}, {"sleep": 500},
                        {"eval": "[...document.querySelectorAll('.feed-inner > .row.me')].map((n) => n.classList.contains('turn'))"},
                        {"eval": "document.querySelector('.feed-inner > .row[data-key]').classList.contains('me')"})
        self.assertTrue(got[-1]["eval"], "something stands above the first message")
        self.assertEqual(got[-2]["eval"], [False, True])

    # The rows on the page against a whole build of the same data: attributes in one order, without the clocks, that tick by themselves
    ROWS = ("window.__rowsNow = () => { const say = (n) => n.nodeType === 3 ? n.nodeValue : n.nodeType !== 1 ? '' : n.matches('.ago, .elapsed') ? '<t>'"
            " : '<' + n.tagName + [...n.attributes].filter((a) => !/^(data-clean.*|title)$/.test(a.name) && !(a.name === 'style' && !a.value) && !(a.name === 'class' && !a.value))"
            ".map((a) => ' ' + a.name + '=' + a.value).sort().join('') + '>' + [...n.childNodes].map(say).join('') + '</>';"
            " return [...document.querySelectorAll('.feed-inner > .row[data-key]')].map(say); };")

    def same_as_whole(self, what, sender="b"):
        """After a change, with another session's event on top: the rows say what a whole build of the feed says."""
        self.ev("turn.tool", sender, id=f"other-{what}", name="Bash", input={"command": "x"})
        # the page has this event and the open chat's own rows of before it: on a slow machine a pause alone compares too early
        got = self.page({"until": f"window.st.S.snap.seq >= {self.j.seq} && !performance.getEntriesByType('resource').some((r) => r.name.includes('/api/timeline') && !r.responseEnd)", "ms": 15000},
                        {"sleep": 900}, {"eval": "(window.__kept = window.__rowsNow(), window.st.render(), window.__whole = window.__rowsNow(), 1)"},
                        {"eval": "(() => { const a = window.__kept, b = window.__whole; if (a.length !== b.length) return [a.length, b.length]; const i = a.findIndex((x, k) => x !== b[k]);"
                                 " if (i < 0) return null; let k = 0; while (a[i][k] === b[i][k]) k++; return [i, a[i].slice(Math.max(0, k - 80), k + 160), b[i].slice(Math.max(0, k - 80), k + 160)]; })()"})
        with self.subTest(what):
            self.assertIsNone(got[-1].get("eval"), what)

    def watched(self, *first, init=""):
        """The page on session a with the whole-build comparison ready."""
        self.page({"local": {"hub.feed": "full"}}, {"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": init + self.CLOCK + self.ROWS}, *first,
                  {"eval": "import('/static/js/state.js').then((m) => { window.st = m; }), 1"}, {"until": "!!window.st"}, {"sleep": 1500})

    def test_a_kept_turn_says_what_a_whole_build_would(self):
        work = os.path.join(self.state, "work")
        os.makedirs(os.path.join(work, "docs"))
        for name in ("late.md", "seen.md"):
            with open(os.path.join(work, "docs", name), "w", encoding="utf-8") as f:
                f.write("# A file")
        # /api/paths answers when it is told to; the clocks of the page run fast
        init = ("{ const f = window.fetch; window.__hold = true; window.fetch = async (u, o) => { const r = await f(u, o); if (String(u).includes('/api/paths')) while (window.__hold) await new Promise((k) => setTimeout(k, 50)); return r; };"
                " const si = window.setInterval; window.setInterval = (g, ms, ...a) => si(g, ms >= 5000 ? 400 : ms, ...a); }")
        self.ev("session.requested", "a", session_id="s-a", cwd=work, channel="cli", owner=True)
        self.ev("session.started", "a", session_id="s-a")
        self.chat("b", 1)
        said = lambda text: (self.ev("turn.started", "a", marker=None, prompt_head="x"), self.ev("session.said", "a", text=text), self.ev("turn.result", "a", text=text))
        m = self.j.append("message.received", None, {"to": "a", "text": "A paragraph that is long enough to be measured, and fits. " * 12, "channel": "session", "sender": "b", "owner": False})
        self.ev("turn.started", "a", marker=f"m{m['seq']}", prompt_head="x")
        said("A paragraph that is long enough to be measured, and fits. " * 12)
        said("the file is `docs/late.md`, and `other` is a session to come")
        said("a picture nobody has: /w/none/shot.png")
        reply = self.j.append("session.said", "a", {"text": "react to this"})
        self.ev("owner.file", None, path=os.path.join(work, "report.md"), caption="as in `seen.md`", channel="session", owner=False, sender="a")
        self.ev("turn.started", "a", marker=None, prompt_head="x")
        self.ev("turn.tool", "a", id="run-1", name="Bash", input={"command": "make"})
        self.watched({"wait": "react to this", "ms": 15000}, init=init)
        self.same_as_whole("a message measured and shown whole")
        self.page({"eval": "(window.__hold = false, 1)"}, {"sleep": 700})
        self.same_as_whole("the answer about the paths came after the turn was kept")
        self.assertTrue(self.page({"eval": "[...document.querySelectorAll('.feed .md a')].some((a) => a.textContent.includes('late.md'))"})[0]["eval"])
        self.page({"sleep": 2500})
        self.same_as_whole("a picture that failed")
        self.ev("session.requested", "other", session_id="s-other", cwd="/w", channel="cli", owner=True)
        self.ev("session.started", "other", session_id="s-other")
        self.same_as_whole("a session named in the text appeared")
        self.ev("turn.tool", "a", id="read-1", name="Read", input={"file_path": os.path.join(work, "docs", "seen.md")})
        self.page({"sleep": 700})
        self.same_as_whole("a file named in a caption was opened by the session")
        self.ev("message.reacted", None, target=str(reply["seq"]), emoji="\U0001f44d", session="a", quote="react to this", channel="web", owner=True)
        self.same_as_whole("a reaction")
        self.ev("session.iconed", "b", icon="\U0001f4e6", channel="web", owner=True)
        self.same_as_whole("another icon of the session that wrote")
        self.assertIn("\U0001f4e6", self.page({"eval": "document.querySelector('.feed .row.from .byline').textContent"})[0]["eval"])
        self.ev("turn.tool_result", "a", id="run-1", ok=True, text="built")
        self.same_as_whole("a running step ended")
        ask = self.j.append("permission.requested", "a", {"request_id": "r1", "tool": "AskUserQuestion", "interactive": True,
                                                          "input": {"questions": [{"question": "Which one?", "options": [{"label": "One"}, {"label": "Two"}]}]}})
        self.same_as_whole("a card is open")
        self.ev("session.said", "a", text=f"as asked in q{ask['seq']}")
        self.ev("permission.answered", "a", request_id="r1", answers={"Which one?": "One"}, channel="web", owner=True)
        self.same_as_whole("the card is answered")
        self.page({"eval": "(localStorage.setItem('hub.theme', JSON.stringify({ id: 'core:clean' })), 1)"})
        self.same_as_whole("the theme was changed in another tab")
        self.page({"eval": "(window.dispatchEvent(new CustomEvent('hub-theme')), 1)"})
        self.same_as_whole("the theme was changed here")
        for mode in ("true", "false"):
            self.page({"eval": f"(window.st.setCompact({mode}), window.st.renderPane(), 1)"}, {"sleep": 300})
            self.same_as_whole(f"Brief: {mode}")
        self.page({"eval": "(window.st.setShortPaths(true), window.st.setBrief('quote', true), 1)"})
        self.same_as_whole("the boxes of the view")
        was = self.page({"eval": "document.querySelector('.feed .ago')?.textContent"})[0]["eval"]
        self.page({"eval": "(window.__shift = 3600000 * 30, 1)"}, {"sleep": 1500})
        self.same_as_whole("a day later")
        self.assertNotEqual(self.page({"eval": "document.querySelector('.feed .ago')?.textContent"})[0]["eval"], was)

    def test_a_kept_turn_says_what_a_whole_build_would_of_the_engines_and_cards(self):
        """What this hub adds to a feed: other engines, the executor, the secret card, the limit card, an attachment, a
        message on its way. A value typed into the secret card stays in its field and nowhere else."""
        self.seed_engine_catalogs()
        self.chat("b", 1)
        self.chat("a", 3)
        self.ev("session.requested", "x", session_id="s-x", cwd="/w/x", executor=True, raised_by="a")
        self.ev("session.started", "x", session_id="s-x")
        self.ev("message.received", None, to="a", text="the executor's result", channel="session", sender="x", owner=False)
        self.watched({"wait": "the executor's result", "ms": 15000})
        self.same_as_whole("a message of an executor")
        self.ev("session.iconed", "x", icon="\U0001f9ea", channel="web", owner=True)
        self.same_as_whole("another icon of the executor")
        self.ev("session.model_set", "x", model="codex/gpt-6.2-sol", channel="cli", owner=True)
        self.same_as_whole("another engine of the executor")
        for i, model in enumerate(("codex/gpt-6.2-sol", "agy/gemini-4-neon", "opencode/opencode/big-pickle", "opus")):
            self.ev("session.model_set", "a", model=model, channel="cli", owner=True)
            self.same_as_whole(f"the engine of the session: {model}")
            self.ev("turn.started", "a", marker=None, prompt_head="x")
            self.ev("turn.tool", "a", id=f"step-{i}", name="Bash", input={"command": "make"})
            self.same_as_whole(f"a running turn on {model}")
            self.ev("turn.tool_result", "a", id=f"step-{i}", ok=True, text="built")
            self.ev("session.said", "a", text=f"done on {model}")
            self.ev("turn.result", "a", text=f"done on {model}")
            self.same_as_whole(f"an ended turn on {model}")
        att = os.path.join(self.state, "attachments", "r1", "a.png")
        os.makedirs(os.path.dirname(att))
        with open(att, "wb") as f:
            f.write(PNG)
        sent = self.j.append("message.received", None, {"to": "a", "text": "look at this", "channel": "web", "owner": True,
                                                        "attachments": [{"path": att, "name": "a.png"}]})
        self.same_as_whole("a message with a file on its way")
        self.ev("turn.started", "a", marker=f"m{sent['seq']}", prompt_head="x")
        self.same_as_whole("the message arrived")
        self.ev("session.said", "a", text="seen")
        self.ev("turn.result", "a", text="seen")

        value = "typed-value-4711"
        ask = self.j.append("secret.asked", "a", {"item": "gitlab-token", "why": "open a merge request", "channel": "session",
                                                  "owner": False, "sender": "a"})
        self.same_as_whole("a secret card is open")
        typed = "document.querySelector('.ask-card input.sc-value')"
        got = self.page({"until": f"!!{typed}", "ms": 8000},
                        {"eval": f"(() => {{ const i = {typed}; i.focus(); i.value = '{value}'; i.dispatchEvent(new Event('input', {{ bubbles: true }})); return 1; }})()"})
        self.assertTrue(got[0]["until"])
        self.ev("session.said", "a", text="still waiting for it")
        self.same_as_whole("a value is typed into the secret card")
        got = self.page({"eval": f"{typed}?.value"}, {"eval": "JSON.stringify([window.__kept, window.__whole, {...localStorage}, {...sessionStorage}])"})
        self.assertEqual(got[0]["eval"], value, "the typed value is lost in a redraw")
        self.assertNotIn(value, got[1]["eval"])
        self.ev("permission.answered", "a", request_id=f"secret:a:{ask['seq']}", behavior="deny", channel="web", owner=True)
        self.same_as_whole("the secret card is refused")
        self.ev("secret.asked", "a", item="other-token", why="open a merge request", channel="session", owner=False, sender="a")
        self.same_as_whole("a second secret card")
        self.ev("secret.saved", "a", item="other-token", changed=["new", "value"], by="terminal", channel="web", owner=False)
        self.same_as_whole("the secret card is closed by a save")

        now = time.time()
        self.ev("session.model_set", "a", model="agy/gemini-4-neon", channel="cli", owner=True)
        self.ev("limits.read", None, provider="agy", channel="core", error=None, windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": now + 5400}])
        self.ev("turn.started", "a", marker=None)
        self.ev("turn.result", "a", text="Quota exceeded for this model group", is_error=True, turns=1)
        self.ev("turn.stopped", "a")
        got = self.page({"until": "!!document.querySelector('#cutcards .cutcard')", "ms": 8000})
        self.assertTrue(got[0]["until"])
        self.same_as_whole("the limit card")

    def test_a_kept_row_finds_the_file_that_was_not_there(self):
        # building the row was the try: a path that led nowhere became a link, a picture named before it was made appeared
        work = os.path.join(self.state, "work")
        os.makedirs(work)
        self.ev("session.requested", "a", session_id="s-a", cwd=work, channel="cli", owner=True)
        self.ev("session.started", "a", session_id="s-a")
        self.chat("b", 1)
        self.ev("session.said", "a", text="the picture will be `out/shot.png`, the text `out/plan.md`")
        self.ev("turn.started", "a", marker=None, prompt_head="x")
        self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": self.CLOCK}, {"wait": "the picture will be", "ms": 15000}, {"sleep": 1500})
        # still not there: asked about every minute, and the row stands as it is — an opened output would scroll back to its top
        self.ev("session.said", "a", text="nothing in `out/gone.md`")
        self.page({"wait": "nothing in", "ms": 5000}, {"sleep": 1500},
                  {"eval": "(window.__gone = [...document.querySelectorAll('.feed .md')].find((n) => n.textContent.includes('nothing in')).closest('.row'), 1)"})
        self.later("b", 3)
        self.assertTrue(self.page({"eval": "window.__gone.isConnected"})[0]["eval"], "the row was replaced for a path that is still not there")
        # a question's card is made once: a path of it that led nowhere a minute ago becomes a link in the card itself
        os.makedirs(os.path.join(work, "plans"))
        self.ev("session.said", "a", text="to be written: `plans/next.md`")
        self.page({"wait": "to be written", "ms": 5000}, {"sleep": 1200}, {"eval": "(window.__shift = (window.__shift || 0) + 61000, 1)"})
        with open(os.path.join(work, "plans", "next.md"), "w", encoding="utf-8") as f:
            f.write("# Next")
        self.ev("permission.requested", "a", request_id="r1", tool="AskUserQuestion", interactive=True,
                input={"questions": [{"question": "Go on with `plans/next.md`?", "options": [{"label": "Yes"}, {"label": "No"}]}]})
        got = self.page({"until": "!!document.querySelector('.ask-card legend a')", "ms": 8000}, {"eval": "document.querySelector('.ask-card legend')?.outerHTML.slice(0, 400)"})
        self.assertTrue(got[0]["until"], got[1]["eval"])
        os.makedirs(os.path.join(work, "out"))
        with open(os.path.join(work, "out", "shot.png"), "wb") as f:
            f.write(PNG)
        with open(os.path.join(work, "out", "plan.md"), "w", encoding="utf-8") as f:
            f.write("# Plan")
        self.later("b")
        got = self.page({"until": "[...document.querySelectorAll('.feed .md a')].some((a) => a.textContent.includes('plan.md'))", "ms": 4000},
                        {"eval": "document.querySelector('.feed .md').outerHTML.slice(0, 900)"})
        self.assertTrue(got[0]["until"], got[1]["eval"])

    def test_a_picture_that_is_still_not_there_leaves_no_broken_preview(self):
        # the chat is opened again after more than a minute: the row is drawn before the answer, which says the same as before
        self.chat("a", 1)
        self.chat("b", 1)
        self.ev("session.said", "a", text="it was in `/home/x/maps/gone.png`")
        path = "(() => { const n = [...document.querySelectorAll('main .feed .md')].find((x) => x.textContent.includes('it was in')); return %s; })()"
        text = {"until": path % "!!n && n.textContent.includes('gone.png') && !n.querySelector('.thumbs, .path-wait')", "ms": 6000}
        got = self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": self.CLOCK}, {"wait": "it was in", "ms": 15000}, text,
                        {"eval": "(location.hash = '#/s/b', 1)"}, {"wait": "b answer 0", "ms": 8000}, {"eval": "(window.__shift = 61000, location.hash = '#/s/a', 1)"},
                        {"wait": "it was in", "ms": 8000}, text, {"eval": path % "n?.outerHTML.slice(0, 600)"})
        self.assertTrue(got[2]["until"], "the path is not plain text at first")
        self.assertTrue(got[7]["until"], got[8]["eval"])

    def test_a_diagram_whose_library_did_not_load_is_drawn_later(self):
        lost = ("{ const d = Object.getOwnPropertyDescriptor(HTMLScriptElement.prototype, 'src'); Object.defineProperty(HTMLScriptElement.prototype, 'src',"
                " { get: d.get, set(v) { d.set.call(this, /mermaid/.test(v) && !window.__up ? '/vendor/none.js' : v); } }); }")
        self.chat("a", 1)
        self.chat("b", 1)
        self.ev("session.said", "a", text="```mermaid\ngraph TD\n  A-->B\n```")
        self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a", "init": self.CLOCK + lost}, {"until": "!!document.querySelector('.mermaid-box .warn')", "ms": 15000}, {"sleep": 500},
                  {"eval": "(window.__up = 1, 1)"})
        self.later("b")
        got = self.page({"until": "!!document.querySelector('.mermaid-box svg')", "ms": 8000}, {"eval": "document.querySelector('.mermaid-box')?.outerHTML.slice(0, 300)"})
        self.assertTrue(got[0]["until"], got[1]["eval"])

    def test_the_rows_stay_in_the_page_while_events_come(self):
        self.chat("a", 12)
        self.chat("b", 1)
        self.page({"go": f"http://127.0.0.1:{self.port}/#/s/a"}, {"wait": "a answer 11", "ms": 15000}, {"sleep": 1500},
                  {"eval": "(window.__gone = 0, new MutationObserver((l) => { for (const m of l) window.__gone += [...m.removedNodes].filter((n) => n.dataset?.key).length; })"
                           ".observe(document.querySelector('.feed-inner'), { childList: true }), 1)"})
        self.ev("turn.started", "b", marker=None, prompt_head="x")
        self.assertEqual(self.page({"sleep": 1200}, {"eval": "window.__gone"})[1]["eval"], 0)


def load_tests(loader, standard, pattern):
    """Only its own tests: the page's class comes with the import, and its tests already run in test_web_e2e."""
    return unittest.TestSuite(PageMemory(n) for n in PageMemory.__dict__ if n.startswith("test_"))
