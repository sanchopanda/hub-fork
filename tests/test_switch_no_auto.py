"""No path of the core changes a session's model or level without the owner's word (design §8.6 rule 1, criterion 10).

A list of every place in the code that writes a session's model or effort (or a model setting). A new place makes this test
red: it has to be put into the list with the reason that it is the owner's word, an inheritance at a launch, or not a
session's choice at all."""
import tests  # noqa: F401 — don't see the machine's settings
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRITE = re.compile(r'\[\s*"(model|effort)"\s*\]\s*(,[^=\n]*)?=(?!=)|\.pop\(\s*"(model|effort)"|\.update\(named|\.setdefault\(\s*"(model|effort)"')

# file -> how many places, and why each is allowed
ALLOWED = {
    # session.effort_set pop + set, `_apply_model` (the one place a model or a level is put into a session, behind _chooser
    # in model_set, switch_requested and pin_answered: the owner's word); the executor's birth takes what the owner named (`sess.update(named)`, refused unless his word named
    # it: delegations.pinned with the state); `_project_switch`: the project's own default model and level (4 places), behind
    # switch.may_choose, and the sessions it moves go through `_apply_model`; the two `action[...] = sess[...]` copy the session's choice into its launch
    "core/reducer.py": 14,
    # launch(): what a new executor rises on when nobody named a model — the owner's setting for executors, else its raiser's
    # choice; it fills only what the owner's word left open and never touches a session that exists
    "core/modelrule.py": 2,
    "core/modsrc.py": 1,         # the module list in the settings, not a model
    "core/refusals.py": 1,       # a record of what Claude Code switched to after a refusal: nothing is written to the session
    "hosts/codex_cmds.py": 2,    # the Codex host's own thread parameters: what the session's choice became on the engine
    "hosts/router.py": 1,        # a session with no model of its own starts on the hub's default (hub.json model), at launch
    "modules/critic/critic.py": 2,   # the critic's model call settings, not a session
}


def sources():
    out = glob.glob(os.path.join(ROOT, "core", "*.py")) + glob.glob(os.path.join(ROOT, "hosts", "*.py")) \
        + glob.glob(os.path.join(ROOT, "modules", "**", "*.py"), recursive=True) + [os.path.join(ROOT, "bin", "hub")]
    return sorted(out)


class NoAuto(unittest.TestCase):
    def test_the_places_that_write_a_model_or_a_level_are_the_known_ones(self):
        found = {}
        for path in sources():
            with open(path, encoding="utf-8") as f:
                n = sum(1 for line in f if WRITE.search(line))
            if n:
                found[os.path.relpath(path, ROOT)] = n
        self.assertEqual(found, ALLOWED, "a new place writes a model or a level: it must be the owner's word "
                                         "(core/switch.may_choose) — then list it here with the reason")

    def test_the_two_setters_of_the_session_are_behind_the_owners_word(self):
        with open(os.path.join(ROOT, "core", "reducer.py"), encoding="utf-8") as f:
            text = f.read()
        for kind in ("session.effort_set", "session.model_set"):
            body = text.split(f'if kind == "{kind}":', 1)[1].split("\n    if kind ==", 1)[0]
            self.assertIn("_chooser(st, sess, data)", body[:900], kind)

    def test_the_project_choice_is_behind_the_owners_word_too(self):
        with open(os.path.join(ROOT, "core", "reducer.py"), encoding="utf-8") as f:
            text = f.read()
        body = text.split("def _project_switch(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("switch.may_choose(st, data)", body[:600])

    def test_no_economy_or_pair_reaches_the_executors_through_the_command(self):
        with open(os.path.join(ROOT, "bin", "hub"), encoding="utf-8") as f:
            text = f.read()
        body = text.split("def pin_flags(", 1)[1].split("\ndef codex_model(", 1)[0]
        self.assertIn('pin = {**pin, **({"work": kind} if kind else {})}', body)
        self.assertNotIn("**(by_work or {})", body)


if __name__ == "__main__":
    unittest.main()
