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
        # modclaims: the list of snapshot keys; switch.py: marks the choice the owner's window offers beforehand (keep or move, the
        # providers with room) — he confirms it, nothing changes by the limit alone (stage 4)
        # executors.py: the queue admits a request by the limit of its own provider's route (a closed window of that provider
        # holds the request, an open one lets it through), instead of applying the Claude pool mode to every request
        shown = {"limitsboard.py", "reducer.py", "views.py", "modclaims.py", "switch.py", "executors.py"}
        readers = []
        for path in glob.glob(os.path.join(root, "core", "*.py")) + glob.glob(os.path.join(root, "hosts", "*.py")):
            with open(path, encoding="utf-8") as f:
                if "provider_limits" in f.read() and os.path.basename(path) not in shown:
                    readers.append(os.path.basename(path))
        self.assertEqual(readers, [])


if __name__ == "__main__":
    unittest.main()


class Spend(unittest.TestCase):
    def folded(self, host="opencode", model="opencode/deepseek/deepseek-v4-pro"):
        f = Fold()
        f.ev("session.requested", "oc", cwd="/w", session_id="s-oc", model=model, **OWNER)
        f.ev("session.started", "oc", session_id="s-oc")
        f.ev("session.info", "oc", host=host, model="x")
        return f

    def turn(self, f, ts, tin, tout, turns=1):
        f.seq += 1
        f.st, _, why = reducer.reduce(f.st, {"seq": f.seq, "ts": ts, "type": "turn.result", "entity": "oc",
                                             "data": {"text": "ok", "turns": turns, "tokens_in": tin, "tokens_out": tout}})
        return why

    def test_turns_of_the_token_billed_engine_are_counted_by_the_owners_day(self):
        f = self.folded()
        f.st["owner"]["tz"] = "UTC"
        day = 1796745600   # 2026-12-08T16:00:00Z
        self.turn(f, day, 1000, 10)
        self.turn(f, day + 60, 500, 5)
        self.turn(f, day - 86400, 200, 2)         # yesterday
        self.turn(f, day - 8 * 86400, 900, 9)     # eight days ago: out of the week
        spend = limitsboard.view(f.st, day + 120)["opencode"]["spend"]
        self.assertEqual(spend["day"], {"in": 1500, "out": 15})
        self.assertEqual(spend["week"], {"in": 1700, "out": 17})

    def test_the_day_follows_the_owners_timezone(self):
        f = self.folded()
        f.st["owner"]["tz"] = "Europe/Moscow"
        self.turn(f, 1796687000, 100, 1)   # 2026-12-07T23:23:20Z = 02:23 on the 8th in Moscow
        now = 1796687000 + 3600
        self.assertEqual(limitsboard.view(f.st, now)["opencode"]["spend"]["day"], {"in": 100, "out": 1})
        self.assertEqual(limitsboard.view(f.st, now + 86400)["opencode"]["spend"]["day"], {"in": 0, "out": 0})

    def test_other_engines_and_commands_are_not_counted(self):
        f = self.folded(host="agy", model="agy/gemini-4-neon")
        self.turn(f, 1796745600, 1000, 10)
        self.assertIsNone(limitsboard.view(f.st, 1796745700)["opencode"]["spend"])
        g = self.folded()
        self.turn(g, 1796745600, 1000, 10, turns=0)   # a command's answer, not a model turn
        self.assertIsNone(limitsboard.view(g.st, 1796745700)["opencode"]["spend"])

    def test_old_days_are_dropped(self):
        f = self.folded()
        f.st["owner"]["tz"] = "UTC"
        for n in range(20):
            self.turn(f, 1796745600 + n * 86400, 10, 1)
        self.assertLessEqual(len(f.st["provider_spend"]["opencode"]), limitsboard.SPEND_KEEP)
