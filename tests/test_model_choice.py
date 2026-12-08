"""The core takes a session's model as provider, model and effort; an old journal's strings replay as they were."""
import tests  # noqa: F401 — don't see the machine's settings
import unittest

from core import modelrule, reducer, views

OWNER = {"channel": "cli", "owner": True}


class Fold:
    def __init__(self):
        self.st, self.seq, self.events = reducer.empty(), 0, []
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ev("session.requested", "maps", cwd="/m", session_id="s-m", **OWNER)
        self.ev("session.started", "maps")

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        event = {"seq": self.seq, "ts": 100 + self.seq, "type": etype, "entity": entity, "data": data}
        self.st, acts, why = reducer.reduce(self.st, event)
        if why is None:
            self.events.append(event)
        return acts, why

    def sess(self):
        return self.st["sessions"]["maps"]


class ModelSet(unittest.TestCase):
    def test_every_provider_is_accepted_and_kept_in_one_form(self):
        for given, kept, provider in (("opus", "opus", "claude"),
                                      ("agy/gemini-4-neon", "agy/gemini-4-neon", "agy"),
                                      ("opencode/deepseek/deepseek-v4-pro", "opencode/deepseek/deepseek-v4-pro",
                                       "opencode")):
            f = Fold()
            _, why = f.ev("session.model_set", "maps", model=given, **OWNER)
            self.assertIsNone(why, given)
            self.assertEqual(f.sess()["model"], kept)
            r = views.Reader()
            r.feed_all(f.events)
            (row,) = [s for s in r.snapshot()["sessions"] if s["name"] == "maps"]
            self.assertEqual(row["provider"], provider)

    def test_effort_with_the_model(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="agy/gemini-4-neon", effort="low", **OWNER)
        self.assertIsNone(why)
        self.assertEqual((f.sess()["model"], f.sess()["effort"]), ("agy/gemini-4-neon", "low"))

    def test_an_effort_the_provider_lacks_is_refused_with_its_levels(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="agy/gemini-4-neon", effort="max", **OWNER)
        self.assertIn("low, medium, high", why or "")
        self.assertNotIn("model", f.sess())

    def test_provider_alone_is_its_default_model(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="agy", **OWNER)
        self.assertIsNone(why)
        self.assertEqual(f.sess()["model"], "agy/")

    def test_default_clears(self):
        f = Fold()
        f.ev("session.model_set", "maps", model="agy/gemini-4-neon", **OWNER)
        f.ev("session.model_set", "maps", model="default", **OWNER)
        self.assertNotIn("model", f.sess())

    def test_unknown_claude_name_is_still_refused(self):
        f = Fold()
        _, why = f.ev("session.model_set", "maps", model="gpt-9", **OWNER)
        self.assertIsNotNone(why)

    def test_replay_old_model_strings(self):
        # what the extensions of the personal hub wrote: it replays without a refusal, as the provider it meant
        for old, kept, effort in (("claude-agy-gemini-4-hydrogen-high", "agy/gemini-4-hydrogen", "high"),
                                  ("claude-agy", "agy/", None),
                                  ("claude-deepseek", "opencode/deepseek/deepseek-v4-pro", None),
                                  ("claude-kimi", "opencode/openrouter/~moonshotai/kimi-latest", None),
                                  ("claude-qwen", "opencode/lmstudio/qwen/qwen3-coder-30b", None)):
            f = Fold()
            _, why = f.ev("session.model_set", "maps", model=old, **OWNER)
            self.assertIsNone(why, old)
            self.assertEqual(f.sess()["model"], kept, old)
            self.assertEqual(f.sess().get("effort"), effort, old)


class CommandForm(unittest.TestCase):
    def test_the_command_passes_other_providers_strings_as_they_are(self):
        self.assertEqual(modelrule.codex_name("agy/gemini-4-neon", {}, host=True), ("agy/gemini-4-neon", None))
        self.assertEqual(modelrule.codex_name("claude-deepseek", {}, host=True),
                         ("opencode/deepseek/deepseek-v4-pro", None))
        self.assertEqual(modelrule.codex_name("default", {}, host=True), ("default", None))


if __name__ == "__main__":
    unittest.main()
