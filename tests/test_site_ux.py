"""Regression checks for the minor UX fixes in issue #43 (static source checks)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "site" / "app.js").read_text()
CSS = (ROOT / "site" / "style.css").read_text()


class EmptySearch(unittest.TestCase):
    def test_hidden_attribute_beats_display_rules(self):
        # .bento sets display:grid, which would override the hidden attribute
        # and leave the featured block above a 0-result search.
        self.assertRegex(CSS, r"\[hidden\]\s*\{\s*display:\s*none\s*!important")


class EscapeHatchFilter(unittest.TestCase):
    def test_labelled_as_filter(self):
        self.assertIn("Only images that install with Escape Hatch", APP)
        self.assertNotIn('"Only Escape Hatch installs"', APP)

    def test_not_offered_on_servers_page(self):
        self.assertIn("if (!servers && ehCount && ehCount < entries.length)", APP)


class Mobile(unittest.TestCase):
    def test_mobile_block_tightens_layout(self):
        m = re.search(r"@media \(max-width: 639px\) \{(.+?)\n\}", CSS[CSS.index(".cmd code"):], re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn(".card .thumb { width: 8.5rem; }", body)
        self.assertIn(".featured .frame", body)

    def test_family_anchor_clears_sticky_bars(self):
        self.assertIn("scroll-margin-top: calc(var(--topbar-h) + 9rem)", CSS)


if __name__ == "__main__":
    unittest.main()
