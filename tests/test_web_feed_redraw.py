"""A redraw the hub asks for on a long chat: whether anything else gets a turn while it goes. Counters, not times: a loaded
machine changes the times and not the counts."""
import tests  # noqa: F401
import unittest
from tests.test_web_e2e import PageInChrome

ROWS = 40


class FeedRedraw(PageInChrome):
    STATE = {"eval": "import('/static/js/state.js').then((m) => { window.__st = m; }), 1"}

    def chat(self):
        self.ev("session.requested", "maps", session_id="s-maps", cwd="/w")
        self.ev("session.started", "maps", session_id="s-maps")
        for i in range(ROWS):
            self.ev("turn.started", "maps", marker=f"m{i}")
            self.ev("session.said", "maps", text=f"answer-{i:02d}\n\n" + "\n\n".join(f"Point {n} to read." for n in range(50)))
            self.ev("turn.result", "maps", text=f"answer-{i:02d}", is_error=False)
        return ({"go": f"http://127.0.0.1:{self.port}/#/s/maps"}, {"wait": f"answer-{ROWS - 1}"}, self.STATE,
                {"until": "window.__st ? 1 : 0"}, {"sleep": 1000})

    def test_input_gets_a_turn_while_the_hubs_redraw_goes(self):
        # the clock of the page moves 20 ms at every look: a portion of the rows is one row, however fast the machine is
        go = r"""(() => {
          const w = window, st = w.__st, real = performance.now.bind(performance); let ahead = 0;
          performance.now = () => real() + (ahead += 20);
          w.__turns = 0; w.__done = 0; w.__late = null;
          const ch = new MessageChannel();
          const until = Date.now() + 1500;
          ch.port1.onmessage = () => { w.__turns++; if (Date.now() < until) ch.port2.postMessage(0); else { performance.now = real; w.__done = 1; } };
          const was = document.createElement.bind(document);
          // the turns the page gives between two rows of one redraw
          w.__between = 0; let at = -1;
          document.createElement = (...a) => { if (at >= 0 && w.__turns > at) w.__between++; at = w.__turns; return was(...a); };
          st.S.snap = {...st.S.snap};
          (st.renderSoon || st.renderLive)();
          ch.port2.postMessage(0);
          return 1;
        })()"""
        got = self.page(*self.chat(), {"eval": go}, {"until": "window.__done"}, {"eval": "window.__between"},
                        {"eval": "document.querySelectorAll('main .feed [data-key]').length"})
        self.assertGreaterEqual(got[-2]["eval"], ROWS // 2, got[-2:])
        self.assertGreaterEqual(got[-1]["eval"], ROWS)

    def test_an_action_in_the_middle_of_the_hubs_redraw_is_drawn_at_once_and_nothing_is_lost(self):
        # a session appears, the redraw of it has begun, and the owner presses something that draws the chat only: the chat is
        # drawn at once, and the list still gets what the hub sent
        self.page(*self.chat())
        go = r"""(() => {
          const st = window.__st, s = st.S.snap.sessions.find((x) => x.name === 'maps');
          st.S.snap = {...st.S.snap, sessions: [...st.S.snap.sessions, {...s, name: 'fresh-one', session_id: 's-fresh'}]};
          st.renderSoon();
          requestAnimationFrame(() => { st.renderPane(); window.__rows = document.querySelectorAll('main .feed [data-key]').length; });
          return 1;
        })()"""
        got = self.page({"eval": go}, {"until": "document.querySelector('#list').textContent.includes('fresh-one')", "ms": 5000},
                        {"eval": "document.querySelector('#list').textContent.includes('fresh-one')"}, {"eval": "window.__rows"})
        self.assertTrue(got[-2]["eval"], got)
        self.assertGreaterEqual(got[-1]["eval"], ROWS)

    def test_a_row_that_fails_while_it_is_built_ahead_does_not_stop_the_updates(self):
        # the first node a row built ahead asks for is refused, once: the next update of the hub is drawn with no click
        self.page(*self.chat())
        go = r"""(() => {
          const st = window.__st, was = document.createElement; window.__failed = 0;
          document.createElement = function (...a) {
            if (!window.__failed && new Error().stack.includes('/ahead.js')) { window.__failed = 1; throw new Error('a row that fails once'); }
            return was.apply(this, a);
          };
          st.S.snap = {...st.S.snap};
          (st.renderSoon || st.renderLive)();
          setTimeout(() => {
            document.createElement = was;
            const s = st.S.snap.sessions.find((x) => x.name === 'maps');
            st.S.snap = {...st.S.snap, sessions: [...st.S.snap.sessions, {...s, name: 'fresh-one', session_id: 's-fresh'}]};
            (st.renderSoon || st.renderLive)();
          }, 700);
          return 1;
        })()"""
        got = self.page({"eval": go}, {"until": "document.querySelector('#list').textContent.includes('fresh-one')", "ms": 5000},
                        {"eval": "document.querySelector('#list').textContent.includes('fresh-one')"}, {"eval": "window.__failed"},
                        {"eval": "document.querySelectorAll('main .feed [data-key]').length"})
        self.assertEqual(got[-2]["eval"], 1, got)
        self.assertTrue(got[-3]["eval"], got)
        self.assertGreaterEqual(got[-1]["eval"], ROWS)


def load_tests(loader, standard, pattern):   # only its own tests, not the ones inherited from the page
    return unittest.TestSuite(FeedRedraw(name) for name in FeedRedraw.__dict__ if name.startswith("test_"))
