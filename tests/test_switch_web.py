"""The page's side of the cascade: the model window's line "who follows" (/api/session/model_plan), the choice with the
owner's answers about pinned executors (/api/session/model), the answer about one that waited (/api/session/pin)."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import json
import unittest

from tests import test_web

OWNER = {"channel": "web", "owner": True}


class SwitchWeb(unittest.TestCase):
    # the page and journal scaffolding of tests/test_web.py (without its tests: they run there)
    setUp, tearDown = test_web.WebTest.setUp, test_web.WebTest.tearDown
    req, spooled, settle = test_web.WebTest.req, test_web.WebTest.spooled, test_web.WebTest.settle

    def tree(self):
        j = self.j
        j.append("session.requested", "lead", {"session_id": "s-l", "cwd": "/l", "role": "agent", "about": "Lead", **OWNER})
        j.append("session.started", "lead", {"session_id": "s-l"})
        for n in ("a", "p"):
            j.append("session.requested", n, {"session_id": f"s-{n}", "cwd": f"/l/{n}", "executor": True,
                                              "raised_by": "lead", "channel": "core"}, src="core")
            j.append("session.started", n, {"session_id": f"s-{n}"})
        j.append("session.model_set", "p", {"model": "sonnet", **OWNER})
        self.settle()

    def test_the_plan_says_who_follows_and_who_is_asked(self):
        self.tree()
        code, body = self.req("POST", "/api/session/model_plan", {"session": "lead"})
        self.assertEqual(code, 200)
        plan = json.loads(body)
        self.assertEqual(plan["moves"], ["a"])
        self.assertEqual([(p["name"], p["provider"], p["preset"]) for p in plan["pinned"]], [("p", "claude", "keep")])

    def test_the_choice_goes_as_one_fact_with_the_answers(self):
        self.tree()
        code, _ = self.req("POST", "/api/session/model", {"session": "lead", "model": "agy/gemini-4-neon", "effort": "low",
                                                           "decisions": {"p": "move"}})
        self.assertEqual(code, 202)
        (ev,) = self.spooled()
        self.assertEqual((ev["type"], ev["entity"]), ("session.switch_requested", "lead"))
        self.assertEqual((ev["data"]["model"], ev["data"]["effort"], ev["data"]["decisions"]),
                         ("agy/gemini-4-neon", "low", {"p": "move"}))

    def test_a_bad_answer_is_refused(self):
        self.tree()
        for bad in ({"p": "maybe"}, ["p"], {"p": 1}):
            code, _ = self.req("POST", "/api/session/model", {"session": "lead", "model": "opus", "decisions": bad})
            self.assertEqual(code, 400, bad)
        self.assertEqual(self.spooled(), [])

    def test_a_bare_provider_is_refused_for_a_session(self):
        self.tree()
        for bad in ("agy", "agy/", "opencode", "opencode/", "opencode/deepseek", "opencode/deepseek/", "codex", "codex/",
                    "claude", "claude/"):
            code, body = self.req("POST", "/api/session/model", {"session": "lead", "model": bad})
            self.assertEqual(code, 400, (bad, body))
        self.assertEqual(self.spooled(), [])

    def test_the_answer_about_a_waiting_one(self):
        self.tree()
        self.assertEqual(self.req("POST", "/api/session/pin", {"session": "p", "answer": "move"})[0], 202)
        (ev,) = self.spooled()
        self.assertEqual((ev["type"], ev["entity"], ev["data"]["answer"]), ("session.pin_answered", "p", "move"))
        self.assertEqual(self.req("POST", "/api/session/pin", {"session": "p", "answer": "x"})[0], 400)

    def test_the_choice_for_a_group_of_cut_sessions(self):
        code, _ = self.req("POST", "/api/cut", {"group": "agy:123", "choice": "codex/gpt-6.2-sol", "effort": "high",
                                                "decisions": {"p": "keep"}})
        self.assertEqual(code, 202)
        (ev,) = self.spooled()
        self.assertEqual((ev["type"], ev["entity"], ev["data"]["group"], ev["data"]["choice"], ev["data"]["decisions"]),
                         ("cut.decided", None, "agy:123", "codex/gpt-6.2-sol", {"p": "keep"}))
        self.assertEqual(self.req("POST", "/api/cut", {"group": "agy:123", "choice": "wait"})[0], 202)
        for bad in ({"choice": "wait"}, {"group": "g"}, {"group": "g", "choice": ""}, {"group": "g", "choice": "wait", "decisions": {"p": "x"}}):
            self.assertEqual(self.req("POST", "/api/cut", bad)[0], 400, bad)
        self.spooled()

    def tree_with_project(self):
        self.tree()
        self.j.append("task.backlog", "lead", {"slug": "lead", **OWNER})
        self.j.append("project.created", None, {"slug": "paper", "name": "Paper", **OWNER})
        self.j.append("direction.moved", None, {"direction": "lead", "project": "paper", **OWNER})
        self.settle()

    def test_the_project_commands_of_the_page_are_the_same_facts_as_the_cli(self):
        for body, kind, data in (({"op": "new", "slug": "paper", "name": "Paper", "repos": ["/c"]}, "project.created", {"slug": "paper", "name": "Paper", "repos": ["/c"]}),
                                 ({"op": "rename", "slug": "paper", "name": "P2"}, "project.renamed", {"slug": "paper", "name": "P2"}),
                                 ({"op": "archive", "slug": "paper"}, "project.archived", {"slug": "paper"}),
                                 ({"op": "unarchive", "slug": "paper"}, "project.unarchived", {"slug": "paper"}),
                                 ({"op": "move", "direction": "lead", "project": "paper"}, "direction.moved", {"direction": "lead", "project": "paper"}),
                                 ({"op": "move", "direction": "lead", "project": None}, "direction.moved", {"direction": "lead", "project": None})):
            self.assertEqual(self.req("POST", "/api/project", body)[0], 202, body)
            (ev,) = self.spooled()
            self.assertEqual((ev["type"], {k: ev["data"].get(k) for k in data}, ev["data"]["owner"]), (kind, data, True))
        for bad in ({"op": "burn"}, {"op": "new", "slug": 5}, {}):
            self.assertEqual(self.req("POST", "/api/project", bad)[0], 400, bad)
        self.assertEqual(self.spooled(), [])

    def test_the_project_window_asks_the_plan_of_the_project(self):
        self.tree_with_project()
        code, body = self.req("POST", "/api/project/model_plan", {"project": "paper"})
        self.assertEqual(code, 200)
        plan = json.loads(body)
        self.assertEqual(plan["moves"], ["lead", "a"])                       # the direction and its executor
        self.assertEqual([p["name"] for p in plan["pinned"]], ["p"])         # the owner's own choice: asked
        self.assertEqual(self.req("POST", "/api/project/model_plan", {"project": "ghost"})[0], 404)

    def test_the_choice_for_a_project_is_one_fact_with_the_answers(self):
        self.tree_with_project()
        code, _ = self.req("POST", "/api/project/model", {"project": "paper", "model": "agy/gemini-4-neon", "effort": "low",
                                                           "decisions": {"p": "keep"}})
        self.assertEqual(code, 202)
        (ev,) = self.spooled()
        self.assertEqual((ev["type"], ev["data"]["slug"], ev["data"]["model"], ev["data"]["effort"], ev["data"]["decisions"]),
                         ("project.switch_requested", "paper", "agy/gemini-4-neon", "low", {"p": "keep"}))
        for bad in ({"model": "opus"}, {"project": "paper"}, {"project": "paper", "model": "opus", "decisions": {"p": "x"}}):
            self.assertEqual(self.req("POST", "/api/project/model", bad)[0], 400, bad)


if __name__ == "__main__":
    unittest.main()
