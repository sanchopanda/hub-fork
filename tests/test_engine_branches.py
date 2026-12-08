"""The core does not grow new branches on an engine's name (docs/fork/warm-sessions-research.md §5).

What an engine can do is read from its passport (core/engines.caps); a branch like `engine == "codex"` or
`startswith("codex/")` in core/ ties the core to one engine. The old ones stay until the stage that generalises what
they decide (limits and accounts — stage 3); this test only lets their number fall. When you remove some, lower
BASELINE in the same commit. Names of providers are allowed in core/engines.py alone."""
import tests  # noqa: F401 — don't see the machine's settings
import glob
import os
import re
import unittest

CORE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "core")
# engine-name branches: the name of an engine compared, or a model prefix tested
BRANCH = re.compile(r'''startswith\(\(?[^)]*"(codex|agy|opencode)/"|[=!]=\s*"(codex|agy|opencode)"|"(codex|agy|opencode)"\s+(not\s+)?in\b'''
                    r'''|engine\s*[=!]=|\bis_codex\(|\bprovider\s*[=!]=''')
BASELINE = 62   # the count when the fork's engine layer began (stage 2, task 4)


def branches():
    found = []
    for path in sorted(glob.glob(os.path.join(CORE, "*.py"))):
        if os.path.basename(path) == "engines.py":
            continue
        with open(path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if BRANCH.search(line):
                    found.append(f"{os.path.basename(path)}:{n}")
    return found


class EngineBranches(unittest.TestCase):
    def test_the_number_of_engine_name_branches_does_not_grow(self):
        found = branches()
        self.assertLessEqual(len(found), BASELINE, "a new branch on an engine's name in core/ — ask core/engines.caps "
                                                   f"instead (or lower BASELINE if some were removed): {len(found)} found")

    def test_no_provider_comparison_in_core(self):
        for path in sorted(glob.glob(os.path.join(CORE, "*.py"))):
            if os.path.basename(path) == "engines.py":
                continue
            with open(path, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    self.assertNotRegex(line, r'\bprovider\s*[=!]=\s*"', f"{os.path.basename(path)}:{n}")


if __name__ == "__main__":
    unittest.main()
