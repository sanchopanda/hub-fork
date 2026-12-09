"""The project entity: made, renamed, archived, a direction moved into one and out (core/projects.py; design §8.5, criterion 9)."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import tempfile
import unittest

import platforms
from core import projects, reducer, views

OWNER = {"channel": "cli", "owner": True}


def by(sender):
    return {"channel": "session", "owner": False, "sender": sender}


class Fold:
    def __init__(self):
        self.st, self.seq, self.events = reducer.empty(), 0, []
        self.ev("session.requested", "hub", cwd="/h", session_id="s-h", kind="hub", **OWNER)
        self.ev("session.started", "hub")
        for name in ("dir-a", "dir-b"):
            self.ev("session.requested", name, cwd=f"/w/{name}", session_id=f"s-{name}", **OWNER)
            self.ev("session.started", name)
            self.ev("task.backlog", name, slug=name, **OWNER)

    def ev(self, etype, entity=None, **data):
        self.seq += 1
        event = {"seq": self.seq, "ts": 100 + self.seq, "type": etype, "entity": entity, "data": data}
        self.st, acts, why = reducer.reduce(self.st, event)
        if why is None:
            self.events.append(event)
        return why

    def project(self, slug="paper", **extra):
        return self.ev("project.created", None, slug=slug, **extra, **OWNER)


class Made(unittest.TestCase):
    def test_a_project_is_made_with_a_name_and_repositories(self):
        f = Fold()
        self.assertIsNone(f.project(name="Paper trading", repos=["/code/a", "/code/a", " /code/b "]))
        p = f.st["projects"]["paper"]
        self.assertEqual((p["name"], p["repos"], p["archived"], p["model"]), ("Paper trading", ["/code/a", "/code/b"], False, None))

    def test_the_name_defaults_to_the_slug_and_a_double_slug_is_refused(self):
        f = Fold()
        f.project()
        self.assertEqual(f.st["projects"]["paper"]["name"], "paper")
        self.assertIn("exists already", str(f.project()))

    def test_bad_and_reserved_slugs_are_refused(self):
        f = Fold()
        for bad in ("A", "x", "has space", "new", "list", "", "-x" + "a"):
            self.assertIn("slug", str(f.project(bad)), bad)
        self.assertNotIn("projects", f.st)

    def test_only_the_owner_or_the_hub_changes_projects(self):
        f = Fold()
        why = f.ev("project.created", None, slug="paper", **by("dir-a"))
        self.assertIn("owner or the hub", str(why))
        self.assertIsNone(f.ev("project.created", None, slug="paper", **by("hub")))

    def test_rename_archive_and_back(self):
        f = Fold()
        f.project()
        self.assertIsNone(f.ev("project.renamed", None, slug="paper", name="  Paper   trading ", **OWNER))
        self.assertEqual(f.st["projects"]["paper"]["name"], "Paper trading")
        self.assertIn("name", str(f.ev("project.renamed", None, slug="paper", name=" ", **OWNER)))
        f.ev("project.archived", None, slug="paper", **OWNER)
        self.assertTrue(f.st["projects"]["paper"]["archived"])
        self.assertEqual(projects.active(f.st), [])
        f.ev("project.unarchived", None, slug="paper", **OWNER)
        self.assertEqual(projects.active(f.st), ["paper"])
        self.assertIn("no project", str(f.ev("project.archived", None, slug="ghost", **OWNER)))


class Moved(unittest.TestCase):
    def test_a_direction_goes_into_a_project_and_out(self):
        f = Fold()
        f.project()
        self.assertIsNone(f.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER))
        self.assertEqual(projects.of_direction(f.st, "dir-a"), "paper")
        self.assertEqual(projects.directions(f.st, "paper"), ["dir-a"])
        self.assertIsNone(f.ev("direction.moved", None, direction="dir-a", project=None, **OWNER))
        self.assertIsNone(projects.of_direction(f.st, "dir-a"))
        self.assertNotIn("direction_project", f.st)

    def test_one_project_per_direction_the_move_replaces_the_link(self):
        f = Fold()
        f.project("paper")
        f.project("other")
        f.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER)
        f.ev("direction.moved", None, direction="dir-a", project="other", **OWNER)
        self.assertEqual((projects.directions(f.st, "paper"), projects.directions(f.st, "other")), ([], ["dir-a"]))

    def test_refusals(self):
        f = Fold()
        f.project()
        self.assertIn("no project", str(f.ev("direction.moved", None, direction="dir-a", project="ghost", **OWNER)))
        self.assertIn("no direction", str(f.ev("direction.moved", None, direction="nowhere", project="paper", **OWNER)))
        f.ev("project.archived", None, slug="paper", **OWNER)
        self.assertIn("archive", str(f.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER)))
        self.assertIn("owner or the hub", str(f.ev("direction.moved", None, direction="dir-a", project=None, **by("dir-a"))))

    def test_an_archived_project_keeps_its_directions_and_gives_them_back(self):
        f = Fold()
        f.project()
        f.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER)
        f.ev("project.archived", None, slug="paper", **OWNER)
        self.assertEqual(projects.directions(f.st, "paper"), ["dir-a"])
        f.ev("project.unarchived", None, slug="paper", **OWNER)
        self.assertEqual(projects.of_direction(f.st, "dir-a"), "paper")


class Tree(unittest.TestCase):
    def test_the_tree_has_projects_and_the_directions_without_one(self):
        f = Fold()
        f.project("paper", name="Paper")
        f.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER)
        out, loose = projects.tree(f.st)
        self.assertEqual([(p["slug"], p["directions"]) for p in out], [("paper", ["dir-a"])])
        self.assertEqual(loose, ["dir-b"])

    def test_an_executor_belongs_to_the_project_of_whoever_raised_it(self):
        f = Fold()
        f.project()
        f.ev("direction.moved", None, direction="dir-a", project="paper", **OWNER)
        f.ev("task.run_requested", "ex1", task="work", **by("dir-a"))
        from core import executors
        for etype, entity, data in executors.events_for(f.st, "ex1", f.st["runs"]["ex1"], cwd="/w/ex1", worktree=None):
            f.ev(etype, entity, **data)
        self.assertEqual(projects.of_session(f.st, "ex1"), "paper")
        self.assertEqual(projects.of_session(f.st, "dir-a"), "paper")
        self.assertIsNone(projects.of_session(f.st, "dir-b"))
        self.assertIsNone(projects.of_session(f.st, "hub"))


class Old(unittest.TestCase):
    def test_a_journal_without_projects_has_none_of_it(self):
        f = Fold()
        self.assertNotIn("projects", f.st)
        self.assertEqual(projects.tree(f.st), ([], ["dir-a", "dir-b"]))
        again = reducer.replay(f.events)
        self.assertNotIn("projects", again)

    def test_the_journal_with_projects_replays(self):
        f = Fold()
        f.project("paper")
        f.ev("direction.moved", None, direction="dir-b", project="paper", **OWNER)
        again = reducer.replay(f.events)
        self.assertEqual(again["direction_project"], {"dir-b": "paper"})
        self.assertEqual(again["projects"]["paper"]["created"], f.st["projects"]["paper"]["created"])


class Rules(unittest.TestCase):
    def test_the_rules_file_is_read_and_cut(self):
        d = tempfile.mkdtemp(prefix="projrules-")
        self.addCleanup(platforms.current.rmtree, d)
        self.assertEqual(projects.rules_text(d, "paper"), "")
        os.makedirs(os.path.dirname(projects.rules_path(d, "paper")))
        with open(projects.rules_path(d, "paper"), "w", encoding="utf-8") as f:
            f.write("  Always answer briefly.  \n")
        self.assertEqual(projects.rules_text(d, "paper"), "Always answer briefly.")
        with open(projects.rules_path(d, "paper"), "w", encoding="utf-8") as f:
            f.write("x" * (projects.RULES_MAX + 500))
        self.assertEqual(len(projects.rules_text(d, "paper")), projects.RULES_MAX)


if __name__ == "__main__":
    unittest.main()
