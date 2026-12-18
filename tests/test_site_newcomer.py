"""Newcomer-safety rules for the static site (no network, no browser).

The "New here? Start with…" badge is a recommendation to first-time
visitors, so it must never appear on experimental, pre-alpha, stale or
experienced-user listings (Dakota, Apollo, Icefish, Marlin were the
reported cases). These tests pin the guard in site/app.js, the
detail-page summary-before-install order, and start.html links.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "site" / "app.js").read_text()
START = (ROOT / "site" / "start.html").read_text()


class NewcomerBadge(unittest.TestCase):
    def test_guard_covers_experimental_stale_prealpha_experienced(self):
        m = re.search(r"function newcomerSafe\(e\) \{(.+?)\n  \}", APP, re.S)
        self.assertIsNotNone(m, "newcomerSafe guard missing")
        body = m.group(1)
        for needle in ("e.experimental", "e.stale", "e.check",
                       "pre-alpha", "experimental", "experienced users"):
            self.assertIn(needle, body)

    def test_badge_and_start_label_are_guarded(self):
        self.assertIn("if (safe) kids.push(el(\"p\", { class: \"starthere\"", APP)
        self.assertIn("var start = safe && e.id === main.id", APP)
        # Detail page variant chips and variant help use the same guard.
        self.assertIn("newcomerSafe(s) && s.id === recommended(siblings).id", APP)
        self.assertIn("var safe = newcomerSafe(rec)", APP)

    def test_featured_uses_same_guard(self):
        self.assertIn("return newcomerSafe(e) &&", APP)


class DetailOrder(unittest.TestCase):
    def test_summary_before_install_hero(self):
        summary = APP.index('e.summary ? el("p", { class: "lead"')
        install = APP.index("].concat(installHero(e, x)))")
        self.assertLess(summary, install)


class StartLinks(unittest.TestCase):
    def test_recommendations_are_linked(self):
        for href in ("https://www.virtualbox.org/",
                     "https://apps.gnome.org/Boxes/",
                     "image.html?id=bazzite",
                     "https://github.com/tuna-os/escape-hatch/releases/latest"):
            self.assertIn(f'href="{href}"', START)


if __name__ == "__main__":
    unittest.main()
