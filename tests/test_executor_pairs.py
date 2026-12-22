"""An executor nobody named a model for takes the owner's setting for its kind of work (hub.json executors.agents.<agent>, then
executors.normal | risky), else the choice of whoever raised it. The core applies it at the launch, in one place
(core/modelrule.launch): the command, the page, a route and the queue give the same. It is a setting, not a pin."""
import tests  # noqa: F401 — don't see the machine's settings
import json
import os
import tempfile
import unittest

from core import enginecatalog, executors, modelrule, reducer, switch

OWNER = {"channel": "cli", "owner": True}
SONNET = {"normal": {"model": "sonnet", "effort": "high"}, "risky": {"model": "sonnet", "effort": "high"}}
HOSTS = ["agy", "codex", "opencode", "stream"]


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Fold(unittest.TestCase):
    def setUp(self):
        self.st, self.seq = reducer.empty(), 0
        self.ok("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ok("session.requested", "maps", cwd="/m", session_id="s-m", role="agent", about="Maps", **OWNER)
        for n in ("hub", "maps"):
            self.ok("session.started", n)
        self.ok("codex.host", on=True, channel="core")
        self.st["codex"] = {**(self.st.get("codex") or {}), "host": True}

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        self.st, self.acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": 100 + self.seq, "type": etype,
                                                           "entity": entity, "data": data})
        return why

    def ok(self, etype, entity=None, **data):
        self.assertIsNone(self.ev(etype, entity, **data), (etype, entity, data))

    def pairs(self, executors_cfg):
        self.ok("owner.settings", None, timezone="UTC", channel="core",
                pairs=modelrule.pairs_from({"executors": executors_cfg}))

    def lead(self, model, effort=None, name="maps"):
        self.ok("session.switch_requested", name, model=model, **({"effort": effort} if effort else {}), **OWNER)

    def born(self, name, **extra):
        for etype, entity, data in executors.events_for(self.st, name, self.st["runs"][name], cwd="/m/x", worktree=None):
            self.ok(etype, entity, **{**data, **(extra if etype == "session.requested" else {})})
        return self.st["sessions"][name]

    def up(self, name="e1", sender="maps", work="normal", levels=None, **extra):
        self.ok("task.run_requested", name, task="do it", **({"work": work} if work else {}),
                **(by(sender) if sender else OWNER), **extra)
        return self.born(name, **({"levels": levels} if levels is not None else {}))

    def choice(self, sess):
        return sess.get("model"), sess.get("effort")


class Order(Fold):
    def test_the_kind_of_work_gives_the_pair_not_the_raiser(self):
        self.pairs({"normal": {"model": "sonnet", "effort": "high"}, "risky": {"model": "fable", "effort": "low"}})
        self.lead("opus", "medium")
        self.assertEqual(self.choice(self.up("a")), ("sonnet", "high"))
        self.assertEqual(self.choice(self.up("b", work="risky")), ("fable", "low"))
        self.assertEqual(self.choice(self.up("c", work=None)), ("sonnet", "high"))   # no kind: everything else

    def test_the_launch_carries_it(self):
        self.pairs(SONNET)
        self.lead("opus", "medium")
        self.up()
        self.assertEqual((self.st["sessions"]["e1"]["model"], self.st["sessions"]["e1"].get("model_pin")), ("sonnet", None))

    def test_the_own_pair_of_the_agent_goes_first_field_by_field(self):
        self.pairs({**SONNET, "agents": {"maps": {"model": "fable"}, "hub": {"effort": "max"}}})
        self.lead("opus", "medium")
        self.assertEqual(self.choice(self.up("a")), ("fable", "high"))
        self.assertEqual(self.choice(self.up("b", sender="hub")), ("sonnet", "max"))
        self.assertEqual(self.choice(self.up("c", sender="b")), ("sonnet", "max"))    # down the chain: the lead's pair

    def test_the_owners_word_outranks_the_setting(self):
        self.pairs(SONNET)
        e = self.up(sender=None, model="opus", effort="low")
        self.assertEqual((self.choice(e), e["model_pin"], e.get("model_pair")), (("opus", "low"), True, None))

    def test_the_owners_own_executor_without_a_model_takes_the_setting(self):
        self.pairs(SONNET)
        self.assertEqual(self.choice(self.up(sender=None)), ("sonnet", "high"))


class Provider(Fold):
    def test_a_lead_on_another_provider_raises_on_its_own_model(self):
        self.pairs(SONNET)
        for i, (model, effort) in enumerate((("codex/gpt-9-sol", "medium"), ("agy/gemini-4-neon", "low"),
                                             ("opencode/deepseek/deepseek-v4-pro", None))):
            self.lead(model, effort)
            e = self.up(f"e{i}")
            self.assertEqual((self.choice(e), e.get("model_pair")), ((model, effort), None))

    def test_a_pair_of_the_leads_provider_works_on_each(self):
        for i, (lead, pair, effort) in enumerate((("codex/gpt-9-sol", "codex/gpt-9-mini", "ultra"),
                                                  ("agy/gemini-4-neon", "agy/gemini-4-hydrogen", "low"),
                                                  ("opus", "sonnet", "max"))):
            self.pairs({"normal": {"model": pair, "effort": effort}})
            self.lead(lead, "medium")
            self.assertEqual(self.choice(self.up(f"e{i}")), (pair, effort))
        self.pairs({"normal": {"model": "opencode/openrouter/x", "effort": "high"}})
        self.lead("opencode/deepseek/y")
        self.assertEqual(self.choice(self.up("oc")), ("opencode/openrouter/x", None))   # the engine has no levels

    def test_a_lead_with_no_model_is_on_the_hubs_default_engine(self):
        self.pairs(SONNET)
        routing = {"default": "stream", "alias": {"claude": "stream"}, "hosts": HOSTS, "model": "codex/gpt-9-sol"}
        self.ok("catalog.loaded", tools={}, routing=routing, channel="core")
        self.assertEqual(self.choice(self.up("a")), (None, None))                     # the hub's default is Codex
        self.ok("catalog.loaded", tools={}, routing={**routing, "model": "opus"}, channel="core")
        self.assertEqual(self.choice(self.up("b")), ("sonnet", "high"))

    def test_a_hub_that_cannot_run_claude_does_not_take_a_claude_pair(self):
        self.pairs(SONNET)
        self.ok("catalog.loaded", tools={}, channel="core",
                routing={"default": "codex", "alias": {"claude": "codex"}, "hosts": ["codex"], "model": ""})
        self.assertEqual(self.choice(self.up()), (None, None))

    def test_the_provider_is_looked_at_when_the_executor_rises_not_when_it_was_asked_for(self):
        self.pairs(SONNET)
        self.lead("opus", "medium")
        self.ok("task.queue_paused", None, why="wait", **OWNER)
        self.ok("task.run_requested", "e1", task="do it", work="normal", **by("maps"))
        self.assertEqual(self.st["runs"]["e1"]["state"], "queued")
        self.assertNotIn("model", self.st["runs"]["e1"])
        self.lead("codex/gpt-9-sol", "low")
        self.ok("task.run_go", "e1", **OWNER)
        self.assertEqual(self.choice(self.born("e1")), ("codex/gpt-9-sol", "low"))


class Broken(Fold):
    def test_no_pair_an_empty_or_an_unknown_one_inherits(self):
        self.lead("opus", "medium")
        for i, cfg in enumerate((None, {}, [], {"normal": "sonnet"}, {"normal": {"model": "", "effort": ""}},
                                 {"normal": {"model": "gpt-9", "effort": "huge"}}, {"normal": {"model": 7, "effort": ["x"]}},
                                 {"normal": {"model": "codex/"}}, {"agents": ["maps"]}, {"agents": {"maps": "sonnet"}})):
            self.pairs(cfg)
            self.assertEqual(self.choice(self.up(f"e{i}")), ("opus", "medium"), cfg)

    def test_the_fields_are_independent(self):
        self.lead("opus", "medium")
        self.pairs({"normal": {"effort": "max"}})
        self.assertEqual(self.choice(self.up("a")), ("opus", "max"))
        self.pairs({"normal": {"model": "sonnet"}})
        self.assertEqual(self.choice(self.up("b")), ("sonnet", "medium"))

    def test_a_level_the_model_does_not_have_is_not_taken(self):
        self.lead("agy/gemini-4-neon", "low")
        self.pairs({"normal": {"effort": "max"}})                                       # agy has no max
        self.assertEqual(self.choice(self.up("a")), ("agy/gemini-4-neon", "low"))
        self.lead("agy/orchestrator")
        self.st["sessions"]["maps"].pop("effort", None)
        self.pairs({"normal": {"effort": "high"}})
        self.assertEqual(self.choice(self.up("b", levels=[])), ("agy/orchestrator", None))   # the model has no levels
        self.assertEqual(self.choice(self.up("c", levels=["low", "high"])), ("agy/orchestrator", "high"))

    def test_the_levels_of_a_model_come_from_the_engines_own_list(self):
        with tempfile.TemporaryDirectory() as state:
            path = enginecatalog._path(state, "agy")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump({"ts": 1, "models": [{"id": "orchestrator", "label": "O", "efforts": []},
                                               {"id": "neon", "label": "N", "efforts": ["low"]}]}, f)
            self.assertEqual([enginecatalog.levels(state, m) for m in ("agy/orchestrator", "agy/neon-low", "agy/x", "", "opus")],
                             [[], ["low"], None, None, None])


class NotAPin(Fold):
    def setUp(self):
        super().setUp()
        self.pairs(SONNET)
        self.lead("opus", "medium")
        self.e = self.up()
        self.ok("session.started", "e1")

    def now(self, name="e1"):
        return self.choice(self.st["sessions"][name])

    def test_a_change_inside_the_provider_leaves_it(self):
        self.lead("fable", "max")
        self.assertEqual(self.now(), ("sonnet", "high"))
        self.assertNotIn("e1", self.st.get("switch_pending") or {})                      # nobody asks the owner about it

    def test_an_executor_that_inherited_follows_as_before(self):
        self.pairs({})
        self.up("e2")
        self.lead("fable", "max")
        self.assertEqual((self.now(), self.now("e2")), (("sonnet", "high"), ("fable", "max")))

    def test_what_inherited_the_setting_down_the_chain_stays_with_it(self):
        self.up("mid", sender="hub")
        self.pairs({})
        self.assertEqual(self.choice(self.up("sub", sender="mid")), ("sonnet", "high"))
        self.lead("fable", name="mid")
        self.assertEqual(self.now("sub"), ("sonnet", "high"))

    def test_a_move_to_another_provider_takes_it_along(self):
        self.lead("codex/gpt-9-sol", "low")
        self.assertEqual(self.now(), ("codex/gpt-9-sol", "low"))
        self.assertNotIn("model_pair", self.st["sessions"]["e1"])

    def test_the_plan_the_page_shows_names_who_stays_inside_the_provider(self):
        plan = switch.plan(self.st, "maps")
        self.assertEqual((plan["moves"], plan["pinned"], plan["own"]), (["e1"], [], {"e1": "claude"}))
        self.assertEqual(switch.followers(plan, "claude"), [])
        self.assertEqual(switch.followers(plan, "codex"), ["e1"])

    def test_a_later_change_of_the_setting_and_a_wake_leave_the_model(self):
        self.pairs({"normal": {"model": "haiku", "effort": "low"}})
        self.assertEqual(self.now(), ("sonnet", "high"))
        self.st["sessions"]["e1"]["state"] = "removed"
        old = self.st["sessions"]["e1"]
        self.ok("session.requested", "e1", session_id=old["session_id"], cwd=old["cwd"], revive=True, **OWNER)
        self.assertEqual(self.now(), ("sonnet", "high"))
        self.assertTrue(self.st["sessions"]["e1"]["model_pair"])


class OnlyTheOwnersWord(Fold):
    def task(self):
        self.ok("turn.started", "maps", marker=None, prompt_head="long work")
        self.ok("delegation.created", None, session="maps", context="check", for_session="hub", work="normal", **by("hub"))
        return f"d{self.seq}"

    def test_a_route_gives_the_same_pair(self):
        self.pairs(SONNET)
        self.lead("opus", "medium")
        did = self.task()
        self.ok("message.routed", did, route="executor", name="r1", **by("hub"))
        e = self.born("maps-r1")
        self.assertEqual((self.choice(e), e.get("model_pin")), (("sonnet", "high"), None))

    def test_a_route_of_a_session_may_not_name_a_model(self):
        did = self.task()
        for extra in ({"model": "opus"}, {"effort": "max"}):
            self.assertIn("recommend", self.ev("message.routed", did, route="executor", name="r1", **extra, **by("hub")) or "")
        self.assertFalse(self.st.get("runs"))

    def test_the_hub_raising_a_queued_one_does_not_change_the_choice(self):
        self.pairs(SONNET)
        self.lead("opus", "medium")
        self.ok("task.queue_paused", None, why="wait", **OWNER)
        self.ok("task.run_requested", "e1", task="do it", work="risky", **by("maps"))
        self.ok("task.run_go", "e1", model="opus", **by("hub"))
        self.assertEqual(self.choice(self.born("e1")), ("sonnet", "high"))

    def test_the_economy_pair_stays_off(self):
        self.assertEqual(modelrule.pairs_from({"executors": {"economy": {"model": "haiku"}}}), {})

    def test_the_lead_keeps_its_own_model(self):
        self.lead("opus", "medium")
        self.pairs({**SONNET, "agents": {"maps": {"model": "haiku"}}})
        self.up()
        self.assertEqual(self.choice(self.st["sessions"]["maps"]), ("opus", "medium"))


class Told(unittest.TestCase):
    def test_the_rule_of_the_command_names_the_pairs_that_are_set(self):
        text = " ".join(modelrule.rule({"executors": {"normal": {"model": "sonnet", "effort": "high"}}}).split())
        self.assertIn("everything else (sonnet, high)", text)
        self.assertIn("even an exact edit in them (as whoever raised it)", text)

    def test_the_daemon_writes_the_setting_as_a_fact_when_it_changes_and_only_then(self):
        from core import catalog, journal
        from core.daemon import Hub
        with tempfile.TemporaryDirectory(prefix="pairs-") as state, tempfile.TemporaryDirectory() as registry:
            h = Hub(state, type("H", (), {"alive": lambda s, n: True, "poll": lambda s: []})(), registry_dir=registry)
            h.execute = lambda a: None

            def write(cfg):
                with open(catalog.config_path(state), "w") as f:
                    json.dump({"executors": cfg}, f)
                h.load_catalog()
                return [e["data"].get("pairs") for e in journal.read_tail(os.path.join(state, "journal.jsonl"))
                        if e["type"] == "owner.settings"]
            self.assertEqual(write({}), [None])                                    # nothing set: not in the fact at all
            write(SONNET)
            self.assertEqual(h.state["owner"]["pairs"], SONNET)
            self.assertEqual(len(write(SONNET)), 2)                                # unchanged: no new fact
            self.assertIsNone(h.pair_levels({"work": "normal"}))                   # the engine's list is not read yet
            write({"normal": "sonnet"})
            self.assertEqual(h.state["owner"]["pairs"], {})


if __name__ == "__main__":
    unittest.main()
