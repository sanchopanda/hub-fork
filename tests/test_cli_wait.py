"""`hub …` waiting for the core's decision on its own fact: a recorded fact is never called "not recorded yet" (a loaded
machine read the 4 MB journal tail in about half a second a pass and two passes did not fit HUB_CLI_WAIT)."""
import tests  # noqa: F401 — ignore the machine's settings
import contextlib
import io
import os
import tempfile
import time
import unittest
from unittest import mock

import platforms
from core import journal, spool
from tests import cliprobe


class Decided(unittest.TestCase):
    """journal.decided: the fact seen on the last pass before the deadline is not "not recorded"."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.path = os.path.join(self.dir, "journal.jsonl")
        self.j = journal.Journal(self.path)

    def passes(self, *batches, lag=0.2):
        """journal._appended giving one batch of events a pass, the first pass slow (it ends after the deadline)."""
        it = iter(batches)

        def appended(path, at):
            time.sleep(lag if not getattr(appended, "n", 0) else 0)
            appended.n = getattr(appended, "n", 0) + 1
            return list(next(it, [])), at
        return mock.patch.object(journal, "_appended", appended)

    def test_the_fact_on_the_last_pass_is_found(self):
        fact = {"seq": 5, "type": "x", "data": {"req": "r1"}}
        with self.passes([fact]):
            self.assertEqual(journal.decided(self.path, "r1", 0.05, start=(None, 0)), (5, None))

    def test_the_refusal_behind_the_fact_on_the_last_pass_is_found(self):
        """An earlier core wrote the refusal after the fact, in a record of its own."""
        fact = {"seq": 5, "type": "x", "data": {"req": "r1"}}
        refusal = {"seq": 6, "type": "core.rejected", "data": {"of": 5, "reason": "no"}}
        with self.passes([fact], [refusal]):
            seq, why = journal.decided(self.path, "r1", 0.05, start=(None, 0))
        self.assertEqual(seq, 5)
        self.assertTrue(why)

    def test_no_fact_by_the_deadline_is_not_recorded(self):
        with self.passes([]):
            self.assertEqual(journal.decided(self.path, "r1", 0.05, start=(None, 0)), (None, None))
        self.assertEqual(journal.decided(self.path, "r1", 0), (None, None))


class Put(unittest.TestCase):
    """bin/hub put on a hubd that records the fact at once and a slow read of the journal tail."""

    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="cliwait-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.journal = journal.Journal(os.path.join(self.state, "journal.jsonl"))
        for i in range(50):   # events between the fact and the end of the journal
            self.journal.append("session.info", "maps", {"i": i})
        self.enterContext(mock.patch.dict(os.environ))   # cliprobe.load sets the folders in the environment
        self.hub = cliprobe.load(self.state)
        self.hub.ME = None

    def hubd(self, folder, type, entity, data, src=None, **kw):
        """spool.put that hubd answers at once: the fact is in the journal before the command looks."""
        self.journal.append(type, entity, data)
        for i in range(30):
            self.journal.append("session.info", "maps", {"i": i})

    def put(self, wait):
        """The tail read takes 0.6 s on a clock of its own (nothing really sleeps)."""
        slow, now = journal.read_tail, [time.time()]
        clock = mock.Mock(time=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))

        def read_tail(*a, **k):
            now[0] += 0.6
            return slow(*a, **k)
        out = io.StringIO()
        with mock.patch.object(spool, "put", self.hubd), mock.patch.object(journal, "read_tail", read_tail), \
                mock.patch.object(journal, "time", clock), contextlib.redirect_stdout(out):
            seq = self.hub.put("owner.decided", None, {"text": "x"}, wait=wait)
        return seq, out.getvalue()

    def test_a_recorded_fact_is_accepted_under_a_slow_journal_read(self):
        seq, text = self.put(0.65)
        self.assertIsNotNone(seq, text)
        self.assertNotIn("not recorded", text)
        self.assertNotIn("spooled", text)

    def test_the_command_does_not_read_the_tail_to_wait(self):
        calls = []
        real = journal.read_tail
        with mock.patch.object(journal, "read_tail", lambda *a, **k: calls.append(1) or real(*a, **k)), \
                mock.patch.object(spool, "put", self.hubd), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNotNone(self.hub.put("owner.decided", None, {"text": "x"}, wait=2))
        self.assertEqual(calls, [])

    def test_an_unreadable_journal_does_not_stop_the_fact(self):
        """The mark is taken before the inbox: a journal it cannot read (here a folder in its place) must not keep the
        fact out of the spool — the wait may fail after it, as before the mark."""
        os.replace(self.journal.path, os.path.join(self.state, "journal.old"))
        os.mkdir(self.journal.path)
        spooled = []
        with mock.patch.object(spool, "put", lambda *a, **k: spooled.append(a[1])), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(OSError):
            self.hub.put("owner.decided", None, {"text": "x"}, wait=0.1)
        self.assertEqual(spooled, ["owner.decided"])


if __name__ == "__main__":
    unittest.main()
