"""`hub spend`: read-only journal and archive spending breakdown by cause, session, task and pair."""
import tests  # noqa: F401 — keep the machine's settings out
import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest

import platforms
from core import journal, usage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = 1_798_670_000.0   # 2026-12-30 22:33:20 UTC
SECRET_BODY = "TOP_SECRET_MESSAGE_BODY_DO_NOT_PRINT_42"


class SpendFixtures(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="spend-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.lines, self.seq = [], 0

    def ev(self, offset, kind, entity=None, src="host", **data):
        self.seq += 1
        rec = {"seq": self.seq, "ts": NOW + offset, "src": src, "type": kind, "entity": entity, "data": data}
        self.lines.append(rec)
        return self.seq

    def write(self, rel="journal.jsonl", lines=None, gz=False):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        raw = "".join(journal._line(x) for x in (self.lines if lines is None else lines)).encode("utf-8")
        if gz:
            with gzip.open(path, "wb") as f:
                f.write(raw)
        else:
            with open(path, "wb") as f:
                f.write(raw)
        return path

    def test_causes_metrics_and_no_message_text(self):
        # 1. Owner message -> 2 tools (not thin)
        m_owner = self.ev(-3600, "message.received", None, src="web", to="hub-dev", channel="web", owner=True,
                          text=SECRET_BODY)
        self.ev(-3599, "turn.started", "hub-dev", src="hook", marker=f"m{m_owner}", prompt_head=SECRET_BODY)
        self.ev(-3590, "turn.tool", "hub-dev", name="Read")
        self.ev(-3580, "turn.tool", "hub-dev", name="Edit")
        self.ev(-3500, "turn.result", "hub-dev", text=SECRET_BODY, tokens_in=100_000, tokens_out=1_000,
                context=50_000, turns=2, cache_read_input_tokens=80_000)

        # 2. Session letter -> 0 tools (thin)
        m_sess = self.ev(-3000, "message.received", None, src="session", to="hub-dev", channel="session", owner=False,
                         sender="ops", text=SECRET_BODY)
        self.ev(-2999, "turn.started", "hub-dev", src="hook", marker=f"m{m_sess}", prompt_head=SECRET_BODY)
        self.ev(-2950, "turn.result", "hub-dev", text=SECRET_BODY, tokens_in=40_000, tokens_out=200,
                context=40_000, turns=1, cache_read_input_tokens=30_000)

        # 3. Schedule -> 1 tool (thin)
        s_sched = self.ev(-2000, "schedule.due", "check-job", src="scheduler")
        self.ev(-1999, "turn.started", "ops", src="hook", marker=f"m{s_sched}")
        self.ev(-1990, "turn.tool", "ops", name="Bash")
        self.ev(-1950, "turn.result", "ops", text=SECRET_BODY, tokens_in=20_000, tokens_out=100, context=20_000, turns=1)

        # 4. Core hub run ended -> 0 tools (thin)
        s_run = self.ev(-1500, "core.run_ended", "run42", src="core", code=0)
        self.ev(-1499, "turn.started", "ops", src="hook", marker=f"m{s_run}")
        self.ev(-1450, "turn.result", "ops", text=SECRET_BODY, tokens_in=10_000, tokens_out=50, context=10_000, turns=1)

        # 5. Missing-seq fallback via prompt_head (source outside window)
        self.ev(-1000, "turn.started", "ops", src="hook", marker="m999999",
                prompt_head=f"[hub:m999999 from schedule] {SECRET_BODY}")
        self.ev(-950, "turn.result", "ops", text=SECRET_BODY, tokens_in=5_000, tokens_out=50, context=10_000, turns=1)

        # 6. No marker (background) -> other
        self.ev(-500, "turn.started", "ops", src="hook", marker="")
        self.ev(-450, "turn.result", "ops", text=SECRET_BODY, tokens_in=15_000, tokens_out=50, context=30_000, turns=1)

        self.write()
        rep = usage.spend(self.dir, since=NOW - 86400, now=NOW, by="cause")
        self.assertEqual(rep["total"]["turns"], 6)
        self.assertEqual(rep["total"]["tokens_in"], 190_000)
        self.assertEqual(rep["total"]["cache_read"], 110_000)
        self.assertEqual(rep["total"]["thin_turns"], 5)
        self.assertEqual(rep["total"]["avg_context"], round((50_000 + 40_000 + 20_000 + 10_000 + 10_000 + 30_000) / 6))

        by_cause = {r["key"]: r for r in rep["rows"]}
        self.assertEqual(by_cause["owner"]["turns"], 1)
        self.assertEqual(by_cause["owner"]["thin_turns"], 0)
        self.assertEqual(by_cause["session:message"]["turns"], 1)
        self.assertEqual(by_cause["schedule"]["turns"], 2)
        self.assertEqual(by_cause["core:run"]["turns"], 1)
        self.assertEqual(by_cause["other"]["turns"], 1)

        # No message text anywhere in JSON or formatted text
        rendered = usage.format_spend(rep)
        self.assertNotIn(SECRET_BODY, json.dumps(rep))
        self.assertNotIn(SECRET_BODY, rendered)
        # Read-only: no sidecar files created
        self.assertEqual(os.listdir(self.dir), ["journal.jsonl"])

    def test_task_includes_executor_and_raiser(self):
        d_seq = self.ev(-3000, "delegation.created", None, src="session", session="exec-1", sender="hub-dev",
                        channel="session", owner=False, context=SECRET_BODY)
        did = f"d{d_seq}"
        # Executor turn 1 (task start)
        self.ev(-2990, "turn.started", "exec-1", src="hook", marker=f"m{d_seq}")
        self.ev(-2980, "turn.tool", "exec-1", name="Read")
        self.ev(-2970, "turn.tool", "exec-1", name="Edit")
        res_seq = self.ev(-2900, "turn.result", "exec-1", text=SECRET_BODY, tokens_in=80_000, tokens_out=500,
                          context=40_000, turns=2)
        # Raiser turn triggered by executor reply (m<res_seq>x1)
        self.ev(-2890, "turn.started", "hub-dev", src="hook", marker=f"m{res_seq}x1")
        self.ev(-2850, "turn.result", "hub-dev", text=SECRET_BODY, tokens_in=50_000, tokens_out=300,
                context=50_000, turns=1)
        # Follow-up about dN
        m_about = self.ev(-2800, "message.received", None, src="session", to="exec-1", sender="hub-dev",
                          channel="session", owner=False, about=did, text=SECRET_BODY)
        self.ev(-2790, "turn.started", "exec-1", src="hook", marker=f"m{m_about}")
        self.ev(-2750, "turn.result", "exec-1", text=SECRET_BODY, tokens_in=30_000, tokens_out=100,
                context=30_000, turns=1)

        self.write()
        rep = usage.spend(self.dir, since=NOW - 86400, now=NOW, by="task")
        self.assertEqual(len(rep["rows"]), 1)
        row = rep["rows"][0]
        self.assertEqual(row["task"], did)
        self.assertEqual(row["executor"], "exec-1")
        self.assertEqual(row["raiser"], "hub-dev")
        self.assertEqual(row["turns"], 3)
        self.assertEqual(row["executor_turns"], 2)
        self.assertEqual(row["raiser_turns"], 1)
        self.assertEqual(row["tokens_in"], 160_000)

        # Reply also counted under cause=session:reply
        causes = {r["key"]: r for r in usage.spend(self.dir, since=NOW - 86400, now=NOW, by="cause")["rows"]}
        self.assertEqual(causes["session:task"]["turns"], 1)
        self.assertEqual(causes["session:reply"]["turns"], 1)
        self.assertEqual(causes["session:message"]["turns"], 1)

    def test_pair_counts_letters_and_turns_including_silent_letters(self):
        # 2 letters from a -> b, only 1 starts a turn; plus 1 rejected letter ignored
        m1 = self.ev(-2000, "message.received", None, src="session", to="b", sender="a", channel="session", owner=False,
                     text=SECRET_BODY)
        self.ev(-1999, "turn.started", "b", src="hook", marker=f"m{m1}")
        self.ev(-1950, "turn.result", "b", text=SECRET_BODY, tokens_in=25_000, tokens_out=100, context=25_000, turns=1)
        self.ev(-1900, "message.received", None, src="session", to="b", sender="a", channel="session", owner=False,
                fyi=True, text=SECRET_BODY)
        m_rej = self.ev(-1850, "message.received", None, src="session", to="b", sender="a", channel="session",
                        owner=False, text=SECRET_BODY)
        self.ev(-1849, "core.rejected", None, src="core", of=m_rej)

        self.write()
        rep = usage.spend(self.dir, since=NOW - 86400, now=NOW, by="pair")
        self.assertEqual(len(rep["rows"]), 1)
        row = rep["rows"][0]
        self.assertEqual(row["from"], "a")
        self.assertEqual(row["to"], "b")
        self.assertEqual(row["letters"], 2)
        self.assertEqual(row["turns"], 1)
        self.assertEqual(row["tokens_in"], 25_000)

    def test_reads_gzipped_archive_and_deduplicates_rotation_tail(self):
        m1 = self.ev(-5000, "message.received", None, src="web", to="s1", channel="web", owner=True, text=SECRET_BODY)
        self.ev(-4999, "turn.started", "s1", src="hook", marker=f"m{m1}")
        self.ev(-4950, "turn.result", "s1", text=SECRET_BODY, tokens_in=60_000, tokens_out=200, context=30_000, turns=1)
        arch_lines = list(self.lines)
        self.write(os.path.join("journal-archive", "journal-1-3.jsonl.gz"), lines=arch_lines, gz=True)

        # Current journal repeats the tail (seq 3) and adds a new turn
        m2 = self.ev(-1000, "message.received", None, src="web", to="s1", channel="web", owner=True, text=SECRET_BODY)
        self.ev(-999, "turn.started", "s1", src="hook", marker=f"m{m2}")
        self.ev(-950, "turn.result", "s1", text=SECRET_BODY, tokens_in=40_000, tokens_out=100, context=20_000, turns=1)
        self.write("journal.jsonl", lines=[arch_lines[-1]] + self.lines[3:])

        rep = usage.spend(self.dir, since=NOW - 86400, now=NOW, by="session")
        self.assertEqual(rep["total"]["turns"], 2)
        self.assertEqual(rep["total"]["tokens_in"], 100_000)
        # No sidecars written into journal-archive either
        self.assertEqual(os.listdir(os.path.join(self.dir, "journal-archive")), ["journal-1-3.jsonl.gz"])

    def test_parse_since(self):
        self.assertEqual(usage.parse_since("24h", NOW, "UTC"), NOW - 86400)
        self.assertEqual(usage.parse_since("2d", NOW, "UTC"), NOW - 2 * 86400)
        self.assertEqual(usage.parse_since("30m", NOW, "UTC"), NOW - 1800)
        ts = usage.parse_since("2026-12-30", NOW, "UTC")
        self.assertEqual(ts, 1_798_588_800.0)
        with self.assertRaises(ValueError):
            usage.parse_since("bogus", NOW, "UTC")

    def test_cli_spend_json_and_table(self):
        import time as _time
        base = _time.time()
        self.lines = [
            {"seq": 1, "ts": base - 600, "src": "web", "type": "message.received", "entity": None,
             "data": {"to": "s1", "channel": "web", "owner": True, "text": SECRET_BODY}},
            {"seq": 2, "ts": base - 599, "src": "hook", "type": "turn.started", "entity": "s1",
             "data": {"marker": "m1"}},
            {"seq": 3, "ts": base - 550, "src": "host", "type": "turn.result", "entity": "s1",
             "data": {"text": SECRET_BODY, "tokens_in": 50_000, "tokens_out": 100, "context": 25_000, "turns": 1}},
        ]
        self.write()
        env = {**os.environ, "HUB_STATE_DIR": self.dir, "HUB_CONFIG_DIR": self.dir}
        for key in ("HUB_SESSION", "HUB_MODULE"):
            env.pop(key, None)

        r_json = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "hub"), "spend", "--since", "24h",
                                 "--by", "cause", "--json"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r_json.returncode, 0, r_json.stderr)
        data = json.loads(r_json.stdout)
        self.assertEqual(data["by"], "cause")
        self.assertEqual(data["total"]["turns"], 1)
        self.assertNotIn(SECRET_BODY, r_json.stdout)

        r_txt = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "hub"), "spend", "--since", "24h",
                                "--by", "session"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r_txt.returncode, 0, r_txt.stderr)
        self.assertIn("s1", r_txt.stdout)
        self.assertNotIn(SECRET_BODY, r_txt.stdout)

        r_bad = subprocess.run([sys.executable, os.path.join(ROOT, "bin", "hub"), "spend", "--by", "nope"],
                               cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r_bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()
