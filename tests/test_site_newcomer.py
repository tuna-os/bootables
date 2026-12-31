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


class PlatformCopy(unittest.TestCase):
    def test_no_copy_lists_macos_next_to_the_no_usb_install(self):
        # "Windows, macOS or Linux" reads as if macOS can do the no-USB move.
        for m in re.finditer(r"Windows, macOS or Linux", APP):
            near = APP[m.start():m.end() + 160]
            self.assertIn("USB", APP[max(0, m.start() - 120):m.end() + 160])
            self.assertIn("only", near.lower(), "macOS copy must say USB-only")

    def test_cli_routes_are_a_disclosure_with_prerequisites(self):
        m = re.search(r'el\("details", \{ class: "advanced" \}.+?"summary".+?text: "([^"]+)"', APP, re.S)
        self.assertIsNotNone(m)
        self.assertTrue(m.group(1).startswith("Already running Linux?"))
        for needle in ("terminal", "reboot", "bootc system"):
            self.assertIn(needle, APP[m.start():m.start() + 1500])


class StartLinks(unittest.TestCase):
    def test_recommendations_are_linked(self):
        for href in ("https://www.virtualbox.org/",
                     "https://apps.gnome.org/Boxes/",
                     "image.html?id=bazzite",
                     "https://github.com/tuna-os/escape-hatch/releases/latest"):
            self.assertIn(f'href="{href}"', START)


class FromWindowsPage(unittest.TestCase):
    PAGE = ROOT / "site" / "switch.html"

    def test_linked_from_picker_start_and_desktop_pages(self):
        for name in ("index.html", "start.html"):
            self.assertIn('href="switch.html#windows"', (ROOT / "site" / name).read_text(), name)
        self.assertIn('href: "switch.html#windows"', APP)

    def test_every_carried_or_go_back_claim_has_proof_or_says_unproven(self):
        page = self.PAGE.read_text()
        claims = re.findall(r"<li data-claim>(.+?)</li>", page, re.S)
        self.assertGreaterEqual(len(claims), 10)
        proof = re.compile(r'<a href="https://github.com/tuna-os/escape-hatch/blob/[0-9a-f]{40}/')
        for claim in claims:
            self.assertTrue("<strong>Unproven" in claim or proof.search(claim), claim)

    def test_covers_state_backup_and_go_back_and_prints(self):
        page = self.PAGE.read_text()
        for word in ("Files", "Password", "Wi-Fi", "Wallpaper", "Browser", "Apps", "Dotfiles",
                     "Back up before", "Go back", "Remove the new desktop", "Print this page"):
            self.assertIn(word, page)
        self.assertIn("@media print", (ROOT / "site" / "style.css").read_text())


if __name__ == "__main__":
    unittest.main()
