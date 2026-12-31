"""Escape Hatch download links on the static site (no network, no browser).

Every plain "Get Escape Hatch" link should download the app for the
visitor's computer in one click, and start.html#download lists every
system, so nobody has to pick a file from the GitHub release page.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
APP = (SITE / "app.js").read_text()
START = (SITE / "start.html").read_text()
LATEST = "https://github.com/tuna-os/escape-hatch/releases/latest"
FILES = ("TunaOS-Media-Writer-Windows-x64.msi", "TunaOS-Media-Writer-macOS.dmg",
         "TunaOS-Media-Writer-Linux-x86_64.flatpak", "TunaOS-Media-Writer-Linux-aarch64.flatpak")


class DownloadSection(unittest.TestCase):
    def test_start_lists_every_system_by_latest_release(self):
        m = re.search(r'<section class="wrap ehdl" id="download".+?</section>', START, re.S)
        self.assertIsNotNone(m, "start.html#download missing")
        for f in FILES:
            self.assertIn(f'href="{LATEST}/download/{f}"', m.group(0))

    def test_no_msix(self):
        # The MSIX is for the Microsoft Store only and has no signature.
        for page in SITE.glob("*.html"):
            self.assertNotIn(".msix", page.read_text(), page.name)
        self.assertNotIn(".msix", APP)


class GenericLinks(unittest.TestCase):
    def test_get_escape_hatch_links_are_tagged(self):
        for name in ("index.html", "catalog.html", "start.html", "image.html", "servers.html", "systems.html", "switch.html"):
            html = (SITE / name).read_text()
            tagged = re.findall(r'href="' + re.escape(LATEST) + r'" data-eh-download', html)
            self.assertGreaterEqual(len(tagged), 3, name)

    def test_script_rewrites_tagged_links(self):
        self.assertIn('querySelectorAll("[data-eh-download]")', APP)
        self.assertIn('a.href = EH_DOWNLOAD + "/download/" + file;', APP)
        self.assertIn('a.href = "start.html#download";', APP)
        self.assertIn("wireDownloads();", APP)


if __name__ == "__main__":
    unittest.main()
