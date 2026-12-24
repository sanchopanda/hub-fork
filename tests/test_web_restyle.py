"""A redraw that changes nothing costs nothing. The page is built anew on every snapshot, about once a second while sessions
work; whatever it writes into the document makes the browser restyle what the rules tie to it. Two things turned one
event into 400 ms of a frozen tab on a hub of 300 sessions: a :has() rule that ends in "any element" (the browser then
restyles everything under every ancestor such a rule may look at, for every node put into the page), and blocks written
over with what they already said."""
import os
import re
import unittest

import tests  # noqa: F401

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "modules", "web")


def selectors(css):
    """Every selector of a style sheet, one by one (a comma inside brackets does not split)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for head in re.findall(r"([^{};]+)\{", css):
        if head.strip().startswith("@"):
            continue
        depth, part = 0, ""
        for c in head + ",":
            depth += (c in "([") - (c in ")]")
            if c == "," and not depth:
                yield " ".join(part.split())
                part = ""
            else:
                part += c


def last(selector):
    """The compound a selector ends in — the element it styles."""
    depth, at = 0, 0
    for i, c in enumerate(selector):
        depth += (c in "([") - (c in ")]")
        if c in " >+~" and not depth:
            at = i + 1
    return selector[at:]


def anything(compound):
    """The compound names no class, id, attribute or tag of the element itself: "*", ":not(.x)"."""
    named = re.sub(r"::?not\((?:[^()]|\([^()]*\))*\)", "", compound)
    return not re.search(r"[.#\[]|(?<![:\w-])[a-z]", named)


class Rules(unittest.TestCase):
    def test_no_has_rule_ends_in_any_element(self):
        bad = []
        for folder, _, files in os.walk(WEB):
            for name in files:
                if name.endswith(".css"):
                    path = os.path.join(folder, name)
                    with open(path, encoding="utf-8") as f:
                        found = [s for s in selectors(f.read()) if ":has(" in s and ":has(" not in last(s) and anything(last(s))]
                    bad += [f"{os.path.relpath(path, WEB)}: {s}" for s in found]
        self.assertEqual(bad, [], "name the elements (a class, a tag) or set a variable on the anchor:\n" + "\n".join(bad))

    def test_the_check_sees_the_rules_that_froze_the_page(self):
        for s in ("main:has(> .x) > *", ".r:has(> .y) > :not(.y)", ".c:is([data-open], :has(:focus-visible)) .p > *"):
            self.assertTrue(anything(last(s)), s)
        for s in (".r:has(> .y) > .z", ".c:has(.x) .p > :is(.a, .b)", ".c:has(.x) > span", ".c:has(.x) > [data-s]"):
            self.assertFalse(anything(last(s)), s)


if __name__ == "__main__":
    unittest.main()
