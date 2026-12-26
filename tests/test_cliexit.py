"""The end of a `hub` command (core/cliexit.py): the code of a refused fact, and an exit that does not go over the state the
command read to free it - with everything else of an exit as it was."""
import tests  # noqa: F401 — ignore this machine's settings
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# a command: its last word says how it ends, "refused" - the core refused its fact
PROBE = """
import atexit, gc, sys
from core import cliexit
refused, how = [], sys.argv[1]
start = gc.get_freeze_count()   # an interpreter may freeze objects of its own at start (375 on macOS 3.12)
atexit.register(lambda: print("atexit", gc.get_freeze_count() > start))
def main():
    print("answer", gc.get_freeze_count() - start, gc.isenabled())
    if len(sys.argv) > 2: refused.append(7)
    if how == "text": sys.exit("why")
    if how == "raise": raise KeyError("broken")
    if how != "return": sys.exit(int(how) if how != "none" else None)
cliexit.run(main, refused)
"""


class Exit(unittest.TestCase):
    def ends(self, how, *refused):
        p = subprocess.run([sys.executable, "-c", PROBE, how, *refused], cwd=ROOT, capture_output=True,
                           text=True, timeout=60)
        # nothing is frozen while the command works; the output reaches a pipe whole, the atexit functions run
        self.assertEqual(p.stdout.splitlines(), ["answer 0 True", "atexit True"], p.stderr)
        return p.returncode, p.stderr.strip().splitlines()[-1:]

    def test_the_codes(self):
        for how, code, err in (("return", 0, []), ("none", 0, []), ("0", 0, []), ("3", 3, []), ("text", 1, ["why"]),
                               ("raise", 1, ["KeyError: 'broken'"])):
            with self.subTest(how=how):
                self.assertEqual(self.ends(how), (code, err))

    def test_a_refused_fact_is_never_a_success(self):
        for how, code, err in (("return", 1, []), ("none", 1, []), ("0", 1, []), ("3", 3, []), ("text", 1, ["why"])):
            with self.subTest(how=how):
                self.assertEqual(self.ends(how, "refused"), (code, err))


if __name__ == "__main__":
    unittest.main()
