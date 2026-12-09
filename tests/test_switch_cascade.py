"""Who a change of model reaches: the cascade model (core/switch.py), the cases of the design's criterion 6."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import switch


def sess(state="idle", up=None, kind=None, model=None, pin=False):
    return {"state": state, **({"raised_by": up} if up else {}), **({"kind": kind} if kind else {}),
            **({"model": model} if model else {}), **({"model_pin": True} if pin else {})}


def state(**sessions):
    return {"sessions": sessions}


def board(provider, used, resets=None):
    return {provider: {"provider": provider, "windows": [{"key": "five_hour", "used": used, "resets": resets}]}}


class Cascade(unittest.TestCase):
    def test_an_active_descendant_follows(self):
        st = state(lead=sess(), a=sess("busy", "lead"), b=sess("parked", "lead"), c=sess("asleep", "lead"))
        self.assertEqual(switch.plan(st, "lead")["moves"], ["a", "b", "c"])

    def test_a_finished_descendant_keeps_its_model(self):
        st = state(lead=sess(), done=sess("retired", "lead"), gone=sess("removed", "lead"), bad=sess("failed", "lead"),
                   shut=sess("closed", "lead"), live=sess("idle", "lead"))
        got = switch.plan(st, "lead")
        self.assertEqual(got["moves"], ["live"])
        self.assertEqual(sorted(got["finished"]), ["bad", "done", "gone", "shut"])

    def test_a_descendant_with_a_running_turn_is_a_move(self):
        # the change does not interrupt it: the reducer restarts it after the turn; the plan only says who follows
        st = state(lead=sess(), a=sess("busy", "lead"), b=sess("dialog", "lead"))
        self.assertEqual(switch.plan(st, "lead")["moves"], ["a", "b"])

    def test_it_goes_down_all_levels(self):
        st = state(top=sess(), mid=sess("idle", "top"), low=sess("idle", "mid"), lowest=sess("idle", "low"))
        self.assertEqual(switch.descendants(st, "top"), ["mid", "low", "lowest"])

    def test_the_hub_passes_nothing_down(self):
        st = state(hub=sess(kind="hub"), a=sess("idle", "hub"), b=sess("idle", "a"))
        self.assertEqual(switch.plan(st, "hub"), {"moves": [], "pinned": [], "finished": []})

    def test_a_direction_without_a_project_changes_with_its_executors_only(self):
        st = state(hub=sess(kind="hub"), dir=sess("idle", "hub"), e1=sess("idle", "dir"), other=sess("idle", "hub"))
        self.assertEqual(switch.plan(st, "dir")["moves"], ["e1"])

    def test_an_executor_without_a_parent_changes_itself_only(self):
        st = state(solo=sess(), other=sess("idle", "somebody"))
        self.assertEqual(switch.plan(st, "solo"), {"moves": [], "pinned": [], "finished": []})

    def test_a_loop_of_raisers_is_walked_once(self):
        st = state(a=sess("idle", "b"), b=sess("idle", "a"), c=sess("idle", "b"))
        self.assertEqual(sorted(switch.descendants(st, "a")), ["b", "c"])

    def test_a_missing_root_has_nobody_below(self):
        self.assertEqual(switch.plan(state(x=sess()), "ghost"), {"moves": [], "pinned": [], "finished": []})


class Pinned(unittest.TestCase):
    def test_a_pinned_descendant_is_asked_not_moved(self):
        st = state(lead=sess(), p=sess("idle", "lead", model="opus", pin=True), q=sess("idle", "lead"))
        got = switch.plan(st, "lead")
        self.assertEqual(got["moves"], ["q"])
        self.assertEqual([p["name"] for p in got["pinned"]], ["p"])
        self.assertEqual(got["pinned"][0]["provider"], "claude")

    def test_a_pinned_one_with_a_limit_is_marked_keep(self):
        st = state(lead=sess(), p=sess("idle", "lead", model="opus", pin=True))
        st["provider_limits"] = board("claude", 0.6, 5000)
        (row,) = switch.plan(st, "lead", now=1000)["pinned"]
        self.assertEqual(row["preset"], "keep")
        self.assertAlmostEqual(row["left"], 0.4)

    def test_a_pinned_one_with_the_limit_used_up_is_marked_move(self):
        st = state(lead=sess(), p=sess("idle", "lead", model="agy/gemini-4-neon", pin=True))
        st["provider_limits"] = board("agy", 1.0, 5000)
        (row,) = switch.plan(st, "lead", now=1000)["pinned"]
        self.assertEqual((row["provider"], row["preset"]), ("agy", "move"))

    def test_a_used_up_window_that_has_reset_is_not_exhausted(self):
        st = {"provider_limits": board("claude", 1.0, 500)}
        self.assertFalse(switch.exhausted(st, "claude", 1000))

    def test_no_board_means_keep(self):
        st = state(lead=sess(), p=sess("idle", "lead", model="codex/gpt-6", pin=True))
        (row,) = switch.plan(st, "lead", now=1)["pinned"]
        self.assertEqual((row["preset"], row["left"]), ("keep", None))

    def test_a_finished_pinned_one_is_not_asked(self):
        st = state(lead=sess(), p=sess("retired", "lead", model="opus", pin=True))
        got = switch.plan(st, "lead")
        self.assertEqual((got["pinned"], got["finished"]), ([], ["p"]))


if __name__ == "__main__":
    unittest.main()
