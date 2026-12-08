"""The board of providers' limits: what each engine says, for showing only (core/limitsboard.py)."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import limitsboard, reducer

OWNER = {"channel": "cli", "owner": True}
AGY = ("Gemini Models\tWeekly Limit Remaining\t41%\t2026-12-13T07:18:53Z\n"
       "Gemini Models\tFive Hour Limit Remaining\t99%\t2026-12-08T17:54:11Z\n"
       "Claude and GPT models\tWeekly Limit Remaining\t100%\t1970-01-01T00:00:00Z\n"
       "Claude and GPT models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\n")


class Fold:
    def __init__(self):
        self.st, self.seq = reducer.empty(), 0

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        self.st, acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": 1000 + self.seq, "type": etype,
                                                      "entity": entity, "data": data})
        return why


class Parsing(unittest.TestCase):
    def test_agy_usage_has_two_groups_with_two_windows(self):
        wins = {w["key"]: w for w in limitsboard.from_agy_usage(AGY)}
        self.assertEqual(sorted(wins), ["3p_five_hour", "3p_seven_day", "gemini_five_hour", "gemini_seven_day"])
        self.assertAlmostEqual(wins["gemini_seven_day"]["used"], 0.59)
        self.assertEqual(wins["gemini_seven_day"]["resets"], 1797146333)   # 2026-12-13T07:18:53Z
        self.assertEqual(wins["gemini_seven_day"]["label"], "Gemini Models · week")

    def test_a_reset_of_1970_is_no_reset(self):
        wins = {w["key"]: w for w in limitsboard.from_agy_usage(AGY)}
        self.assertIsNone(wins["3p_seven_day"]["resets"])
        self.assertEqual(wins["3p_seven_day"]["used"], 0.0)

    def test_garbage_lines_are_skipped(self):
        self.assertEqual(limitsboard.from_agy_usage("Fetching...\n\nGemini Models\tWeekly Limit Remaining\tnope\n"), [])

    def test_account_limits_become_ordered_windows(self):
        data = {"windows": {"seven_day": {"used": 0.5, "resets": 2000000000}, "five_hour": {"used": 0.62, "resets": 1900000000},
                            "suspended": {"resets": 5}, "codex_90m": {"used": 0.1, "resets": None}}}
        wins = limitsboard.from_account_limits(data)
        self.assertEqual([w["key"] for w in wins], ["five_hour", "seven_day", "codex_90m"])
        self.assertEqual(wins[0]["used"], 0.62)
        self.assertEqual(wins[0]["label"], "5 hours")

    def test_a_share_outside_zero_to_one_is_held_to_it(self):
        self.assertEqual(limitsboard.window("five_hour", 1.4, None)["used"], 1.0)
        self.assertIsNone(limitsboard.window("five_hour", "x", None)["used"])

    def test_an_unknown_provider_is_refused(self):
        with self.assertRaises(KeyError):
            limitsboard.row("gemini", [], 1)


class Board(unittest.TestCase):
    def test_account_limits_of_claude_and_codex_land_on_their_rows(self):
        f = Fold()
        f.ev("account.limits", None, status="allowed", windows={"five_hour": {"used": 0.62, "resets": 1900000000}})
        f.ev("account.limits", None, status="allowed", engine="codex", windows={"seven_day": {"used": 0.3, "resets": 2000000000}})
        board = f.st["provider_limits"]
        self.assertEqual([w["key"] for w in board["claude"]["windows"]], ["five_hour"])
        self.assertEqual([w["key"] for w in board["codex"]["windows"]], ["seven_day"])

    def test_the_latest_reading_replaces_the_row(self):
        f = Fold()
        f.ev("account.limits", None, status="allowed", windows={"five_hour": {"used": 0.5, "resets": 1900000000}})
        f.ev("account.limits", None, status="allowed", windows={"five_hour": {"used": 0.7, "resets": 1900000000}})
        self.assertEqual(f.st["provider_limits"]["claude"]["windows"][0]["used"], 0.7)

    def test_a_poll_puts_agy_windows_and_a_failed_poll_keeps_them(self):
        f = Fold()
        f.ev("limits.read", None, provider="agy", windows=limitsboard.from_agy_usage(AGY), channel="core", owner=False)
        first = f.st["provider_limits"]["agy"]
        self.assertEqual(len(first["windows"]), 4)
        f.ev("limits.read", None, provider="agy", windows=[], error="agy usage exited with 1", channel="core", owner=False)
        again = f.st["provider_limits"]["agy"]
        self.assertEqual(again["windows"], first["windows"])
        self.assertEqual((again["error"], again["ts"]), ("agy usage exited with 1", first["ts"]))

    def test_view_has_all_four_providers_with_an_age(self):
        f = Fold()
        f.ev("account.limits", None, status="allowed", windows={"five_hour": {"used": 0.5, "resets": 1900000000}})
        got = limitsboard.view(f.st, now=1000 + f.seq + 90)
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertEqual(got["claude"]["age"], 90)
        self.assertIsNone(got["agy"]["age"])
        self.assertEqual(got["agy"]["windows"], [])

    def test_the_old_state_without_the_board_is_read(self):
        self.assertEqual(limitsboard.view({}, now=5)["claude"]["windows"], [])

    def test_a_limits_read_from_the_mailbox_is_refused(self):
        from core import admit
        self.assertIn("limits.read", admit.CORE_ONLY)


class OnlyForShowing(unittest.TestCase):
    def test_no_decision_reads_the_board(self):
        # accounts, the executors' economy, the budget and the schedule keep their own numbers: the board is for showing
        import glob
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        shown = {"limitsboard.py", "reducer.py", "views.py"}
        readers = []
        for path in glob.glob(os.path.join(root, "core", "*.py")) + glob.glob(os.path.join(root, "hosts", "*.py")):
            with open(path, encoding="utf-8") as f:
                if "provider_limits" in f.read() and os.path.basename(path) not in shown:
                    readers.append(os.path.basename(path))
        self.assertEqual(readers, [])


if __name__ == "__main__":
    unittest.main()
