"""A turn cut by a provider's limit, at any of the four providers, and the groups the owner is asked about (core/cutgroup.py;
design §8.6 rule 8, criterion 7)."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import cutgroup, reducer, views

OWNER = {"channel": "cli", "owner": True}
NOW = 1000
MODELS = {"claude": "opus", "codex": "codex/gpt-6.2-sol", "agy": "agy/gemini-4-neon", "opencode": "opencode/deepseek/deepseek-v4-pro"}


class Fold:
    def __init__(self):
        self.st, self.seq, self.events = reducer.empty(), 0, []
        self.ev("codex.host", None, on=True, channel="core")
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ev("session.started", "hub")

    def ev(self, etype, entity=None, ts=None, **data):
        self.seq += 1
        event = {"seq": self.seq, "ts": ts or NOW + self.seq, "type": etype, "entity": entity, "data": data}
        self.st, acts, why = reducer.reduce(self.st, event)
        if why is None:
            self.events.append(event)
        return acts, why

    def session(self, name, provider, up=None):
        if up:
            self.ev("task.run_requested", name, task="work", channel="session", owner=False, sender=up)
            from core import executors
            for etype, entity, data in executors.events_for(self.st, name, self.st["runs"][name], cwd=f"/w/{name}", worktree=None):
                self.ev(etype, entity, **data)
        else:
            self.ev("session.requested", name, cwd=f"/w/{name}", session_id=f"s-{name}", **OWNER)
        self.ev("session.started", name)
        if up is None:   # an executor takes the choice of whoever raised it
            self.ev("session.model_set", name, model=MODELS[provider], **OWNER)
        return name

    def cut(self, name, provider, resets=None, text=None, **extra):
        """A turn of the session that the provider's limit stops."""
        self.ev("turn.started", name, marker=None)
        words = text or {"claude": "You've hit your session limit", "codex": "You've hit your usage limit",
                         "agy": "Quota exceeded for this model group", "opencode": "429 rate limit reached"}[provider]
        self.ev("turn.result", name, text=words, is_error=True, turns=1, **({"engine": "codex", "limit_resets": resets} if provider == "codex" else {}),
                **extra)
        self.ev("turn.stopped", name)

    def sess(self, name):
        return self.st["sessions"][name]


class Detect(unittest.TestCase):
    def test_every_provider_cut_is_a_cut_with_its_provider(self):
        for provider in MODELS:
            f = Fold()
            f.session("s", provider)
            f.cut("s", provider, resets=NOW + 5000)
            cut = f.sess("s").get("limit_cut")
            self.assertIsNotNone(cut, provider)
            self.assertEqual(cutgroup.provider_of_cut(f.sess("s")), provider, provider)

    def test_agy_is_cut_by_its_boards_used_up_window_and_takes_its_reset(self):
        f = Fold()
        f.session("s", "agy")
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000},
            {"key": "3p_five_hour", "label": "t", "used": 0.1, "resets": NOW + 100}], error=None)
        f.cut("s", "agy", text="something failed")   # the words say nothing: the board does
        self.assertEqual(f.sess("s")["limit_cut"]["resets"], NOW + 9000)   # its group's window, not the other group's

    def test_agy_models_of_the_other_group_read_the_other_window(self):
        f = Fold()
        f.session("s", "agy")
        f.ev("session.model_set", "s", model="agy/claude-sonnet-4", **OWNER)
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000}], error=None)
        f.cut("s", "agy", text="something failed")
        self.assertNotIn("limit_cut", f.sess("s"))   # its group (3p) is not used up and the words do not say a limit

    def test_a_failure_that_is_not_a_limit_is_no_cut(self):
        for provider in ("agy", "opencode"):
            f = Fold()
            f.session("s", provider)
            f.cut("s", provider, text="the model server is down")
            self.assertNotIn("limit_cut", f.sess("s"), provider)

    def test_opencode_has_no_reset_to_wait_for(self):
        f = Fold()
        f.session("s", "opencode")
        f.cut("s", "opencode")
        self.assertNotIn("resets", f.sess("s")["limit_cut"])

    def test_a_turn_cut_while_the_model_changes_is_the_old_providers(self):
        f = Fold()
        f.session("s", "agy")
        f.ev("turn.started", "s", marker=None)
        f.ev("session.model_set", "s", model="opus", **OWNER)
        f.ev("turn.result", "s", text="Quota exceeded", is_error=True, turns=1)
        self.assertEqual(cutgroup.provider_of_cut(f.sess("s")), "agy")


class Groups(unittest.TestCase):
    def test_one_limit_one_group_and_another_window_another_group(self):
        f = Fold()
        for n in ("a", "b", "c"):
            f.session(n, "agy")
        f.session("k", "claude")
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000}], error=None)
        for n in ("a", "b"):
            f.cut(n, "agy")
        f.cut("c", "agy", text="Quota exceeded")
        f.sess("c")["limit_cut"]["resets"] = NOW + 90000   # another window
        f.cut("k", "claude")
        groups = cutgroup.groups(f.st, NOW)
        agy = sorted((g["sessions"] for g in groups if g["provider"] == "agy"), key=len)
        self.assertEqual(agy, [["c"], ["a", "b"]])
        self.assertEqual([g["sessions"] for g in groups if g["provider"] == "claude"], [["k"]])

    def test_resets_a_minute_apart_are_one_window(self):
        f = Fold()
        for n in ("a", "b"):
            f.session(n, "codex")
        f.cut("a", "codex", resets=NOW + 5000)
        f.cut("b", "codex", resets=NOW + 5040)
        self.assertEqual(len(cutgroup.groups(f.st, NOW)), 1)

    def test_options_are_the_other_providers_with_room(self):
        f = Fold()
        f.session("a", "claude")
        f.ev("account.limits", None, status="rejected", windows={"five_hour": {"used": 1.0, "resets": NOW + 5000}})
        f.cut("a", "claude", resets=NOW + 5000)
        f.ev("account.limits", None, engine="codex", status="allowed", windows={"five_hour": {"used": 0.62, "resets": NOW + 7800}})
        f.ev("limits.read", None, provider="agy", channel="core", windows=[
            {"key": "gemini_five_hour", "label": "g", "used": 1.0, "resets": NOW + 9000}], error=None)
        (g,) = cutgroup.groups(f.st, NOW)
        by = {o["provider"]: o for o in g["options"]}
        self.assertNotIn("claude", by)           # the one that cut them
        self.assertNotIn("agy", by)              # its limit is used up too
        self.assertAlmostEqual(by["codex"]["left"], 0.38)
        self.assertTrue(by["opencode"]["pay"])   # billed by tokens: no window, still an option

    def test_a_decided_or_continued_cut_is_not_asked_again(self):
        f = Fold()
        f.session("a", "agy")
        f.cut("a", "agy")
        f.sess("a")["limit_cut"]["decided"] = NOW
        self.assertEqual(cutgroup.groups(f.st, NOW), [])
        f.sess("a").pop("limit_cut")
        self.assertEqual(cutgroup.groups(f.st, NOW), [])

    def test_the_snapshot_carries_the_groups(self):
        f = Fold()
        f.session("a", "opencode")
        f.cut("a", "opencode")
        r = views.Reader()
        r.feed_all(f.events)
        (g,) = r.snapshot()["cuts"]
        self.assertEqual((g["provider"], g["sessions"]), ("opencode", ["a"]))


if __name__ == "__main__":
    unittest.main()
