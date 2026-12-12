"""The core takes a session's model as provider, model and effort; an old journal's strings replay as they were."""
import tests  # noqa: F401 — don't see the machine's settings
import tempfile
import unittest
from unittest import mock

from core import journal, modelrule, reducer, views
from core.daemon import Hub
from hosts.codex import MuxHost, WholeCodexHost
from tests.test_engine_router import FakeHost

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
    def test_a_busy_session_keeps_its_process_until_the_next_launch(self):
        stream, codex = FakeHost("stream"), FakeHost("codex")
        stream.hub_config = lambda: {"model": "codex/gpt-6.2-sol"}
        router = MuxHost(stream, codex)
        f = Fold()
        f.ev("codex.host", on=True, channel="core")
        f.ev("catalog.loaded", tools={}, routing=router.routing())
        f.ev("session.parked", "maps", channel="core")
        actions, why = f.ev("message.received", to="maps", text="first", **OWNER)
        self.assertIsNone(why)
        spawn = next(a for a in actions if a["do"] == "spawn")
        router.spawn("maps", spawn["session_id"], model=spawn.get("model"))
        self.assertEqual(router.host_of("maps"), "codex")
        first = f"m{f.seq}"
        f.ev("session.started", "maps")
        f.ev("turn.started", "maps", marker=first)
        self.assertEqual(f.sess()["turn_by"], "codex")
        f.ev("session.info", "maps", host="codex", model="gpt-6.2-sol")

        actions, why = f.ev("session.switch_requested", "maps", model="opus", **OWNER)
        self.assertIsNone(why)
        self.assertFalse(any(a["do"] in ("spawn", "release") for a in actions))
        self.assertTrue(f.sess()["dirty"])
        reader = views.Reader()
        reader.feed_all(f.events)
        row = next(s for s in reader.snapshot()["sessions"] if s["name"] == "maps")
        self.assertEqual((row["provider"], row["current_provider"], row["info"]["model"]),
                         ("claude", "codex", "gpt-6.2-sol"))
        actions, why = f.ev("message.received", to="maps", text="second", **OWNER)
        self.assertIsNone(why)
        self.assertFalse(any(a["do"] == "type" for a in actions))
        second = f"m{f.seq}"
        actions, why = f.ev("turn.stopped", "maps")
        self.assertIsNone(why)
        self.assertEqual([a["do"] for a in actions if a["do"] in ("release", "spawn", "type")], ["release", "spawn"])
        f.ev("turn.result", "maps", engine="codex", turns=1)
        spawn = next(a for a in actions if a["do"] == "spawn")
        router.spawn("maps", spawn["session_id"], model=spawn["model"])
        self.assertEqual(router.host_of("maps"), "stream")
        self.assertNotIn("model", f.sess().get("info", {}))
        actions, why = f.ev("session.started", "maps", source="resume")
        self.assertIsNone(why)
        self.assertEqual([a["message"] for a in actions if a["do"] == "type"], [second])
        f.ev("session.info", "maps", model="claude-opus-5-5")
        f.ev("turn.started", "maps", marker=second)
        r = views.Reader()
        r.feed_all(f.events)
        row = next(s for s in r.snapshot()["sessions"] if s["name"] == "maps")
        self.assertEqual((row["provider"], row["current_provider"], row["info"]["model"]),
                         ("claude", "claude", "claude-opus-5-5"))
        self.assertEqual(r.state["sessions"]["maps"]["turn_by"], "claude")
        self.assertIn("codex", r.state["sessions"]["maps"]["seen_by"])
        self.assertEqual(r.state["messages"][first]["state"], "delivered")
        self.assertEqual(r.state["messages"][second]["state"], "delivered")

    def test_a_legacy_claude_choice_on_whole_codex_counts_the_actual_turn(self):
        f = Fold()
        router = WholeCodexHost(FakeHost("codex"), agy=FakeHost("agy"))
        f.ev("codex.host", on=True, whole=True, channel="core")
        f.ev("catalog.loaded", tools={}, routing=router.routing())
        f.ev("session.switch_requested", "maps", model="opus", **OWNER)
        f.ev("session.started", "maps", source="resume")
        f.ev("session.info", "maps", host="codex", model="gpt-6.2-sol")
        f.ev("turn.started", "maps")
        f.ev("turn.stopped", "maps")
        f.ev("turn.result", "maps", engine="codex", turns=1)
        sess = reducer.replay(f.events)["sessions"]["maps"]
        self.assertEqual((sess["model"], sess["turn_by"]), ("opus", "codex"))
        self.assertEqual(set(sess["seen_by"]), {"codex"})

    def test_a_new_claude_choice_on_whole_codex_is_refused_before_relaunch(self):
        router = WholeCodexHost(FakeHost("codex"), agy=FakeHost("agy"))
        with tempfile.TemporaryDirectory() as state:
            h = Hub(state, router, registry_dir=state, dark=lambda: False)
            with mock.patch.object(h, "execute") as execute:
                h.record("catalog.loaded", data={"tools": {}, "routing": router.routing()})
                h.record("codex.host", data={"on": True, "whole": True, "channel": "core"})
                h.record("session.requested", "maps", {"session_id": "s-m", "cwd": "/m", **OWNER})
                h.record("session.started", "maps")
                # A choice left open before the hub switched to whole Codex.
                h.state["switch_pending"] = {"maps": {"model": "opus", "effort": ""}}
                execute.reset_mock()
                requests = [
                    h.record("session.switch_requested", "maps", {"model": "opus", "channel": "web", "owner": True}),
                    h.record("session.model_set", "maps", {"model": "opus", **OWNER}),
                    h.record("project.switch_requested", data={"model": "opus", **OWNER}),
                    h.record("cut.decided", data={"choice": "opus", **OWNER}),
                    h.record("session.pin_answered", "maps", {"answer": "move", **OWNER}),
                ]
                execute.assert_not_called()
            self.assertNotIn("model", h.state["sessions"]["maps"])
            events = journal.read(h.journal.path)
            refusals = {x["data"]["of"]: x["data"]["reason"] for x in events if x["type"] == "core.rejected"}
            for request in requests:
                self.assertIn("Claude is unavailable", refusals[request["seq"]])
            self.assertNotIn("model", reducer.replay(events)["sessions"]["maps"])
            with mock.patch.object(h, "execute"):
                h.record("session.model_set", "maps", {"model": "codex/gpt-6.2-sol", **OWNER})
            self.assertEqual(h.state["sessions"]["maps"]["model"], "codex/gpt-6.2-sol")
            mixed = MuxHost(FakeHost("stream"), FakeHost("codex"))
            with mock.patch.object(h, "execute"):
                h.record("catalog.loaded", data={"tools": {}, "routing": mixed.routing()})
                h.record("codex.host", data={"on": True, "channel": "core"})
                h.record("session.model_set", "maps", {"model": "opus", **OWNER})
            self.assertEqual(h.state["sessions"]["maps"]["model"], "opus")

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
