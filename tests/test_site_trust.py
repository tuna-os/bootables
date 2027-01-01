"""trust.html: what is signed, checksums and warnings, linked at every download."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

import test_site_systems
from test_site_stick import BOOTABLES, CUSTOM, MOVE, TARGET
from test_site_verify import APP, ENTRY, PAGE

SITE = Path(__file__).resolve().parent.parent / "site"
LABEL = "Is this download safe?"
AGENTS = {"windows": "Windows NT 10.0", "macos": "Macintosh; Intel Mac OS X",
          "linux": "X11; Linux x86_64", "phone": "iPhone"}
LISTINGS = {"bootables": BOOTABLES, "custom": CUSTOM, "target": TARGET,
            "move": {**BOOTABLES, **MOVE}, "move only": {"available": False, **MOVE}}

# image.html's stand-in page for any visitor; prints each hint and install box.
BOXES = PAGE[:PAGE.index("  const codes = [];")].replace(
    "const [app, entry]", "const [app, entry, ua]").replace('"X11; Linux x86_64"', "ua") + r"""
  const boxes = [];
  (function walk(n) { if (typeof n === "string") return;
    if (n.className === "ehhint" || n.className === "installbox") {
      const links = [];
      (function find(m) { if (typeof m === "string") return;
        if (m.tag === "a") links.push(m.attrs.href); m.kids.forEach(find); })(n);
      boxes.push({ name: n.className, links, text: n.textContent });
    }
    n.kids.forEach(walk); })(ids.detail);
  console.log(JSON.stringify(boxes));
}, 20);
"""


def run(script, data):
    out = subprocess.run(["node", "-e", script], input=json.dumps(data),
                         capture_output=True, text=True, timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


class TrustPage(unittest.TestCase):
    def test_says_what_is_signed_and_how_to_check(self):
        page = (SITE / "trust.html").read_text()
        for text in ("releases/latest/download/SHA256SUMS", "releases/latest/download/signing.json",
                     ".github/workflows/publish.yml@refs/heads/main", "cosign verify-blob",
                     "Smart App Control", "Open Anyway", "Flatpak", "not in the Microsoft Store"):
            self.assertIn(text, page)

    def test_no_page_suggests_a_mac_app_store_download(self):
        # The Mac App Store cannot carry Escape Hatch (escape-hatch ADR 0003).
        for path in [*SITE.glob("*.html"), *SITE.glob("*.js")]:
            text = " ".join(path.read_text().split()).lower()
            for store in ("mac app store", "apple app store", "apple's app store"):
                self.assertNotIn(store, text, path.name)

    def test_signature_claims_leave_out_the_other_systems(self):
        page = (SITE / "trust.html").read_text()
        signed = page.split("What is signed, and by whom?")[1].split("<h2>")[0]
        desktops, other = signed.split("More image-based desktops", 1)
        self.assertIn("main list", desktops.split("each one is signed")[0])
        self.assertNotIn("the desktop's signature", desktops.split("The catalog")[0])
        self.assertIn('href="systems.html"', desktops)
        self.assertIn("don't check who signed them", other)
        self.assertIn("arrived intact", other)
        self.assertIn("For a desktop on the main list, Escape Hatch also checks", signed)

    def test_checksum_steps_work_as_written(self):
        page = (SITE / "trust.html").read_text()
        steps = page.split("Check your download</h2>")[1].split("<h2>")[0]
        # Get-FileHash prints capitals; SHA256SUMS has small letters.
        self.assertIn("Capital and small letters count as the same", steps)
        # A new terminal does not start in the Downloads folder.
        self.assertIn("<code>cd Downloads</code>", steps)

    def test_every_page_and_download_section_links_it(self):
        for page in SITE.glob("*.html"):
            html = page.read_text()
            self.assertIn('href="trust.html"', html.split('<footer class="sitefoot">')[1], page.name)
        start = (SITE / "start.html").read_text()
        self.assertIn('href="trust.html"', start.split('id="download"')[1].split("</section>")[0])
        catalog = (SITE / "catalog.html").read_text()
        self.assertIn('href="trust.html"', catalog.split('class="ehbanner"')[1].split("</section>")[0])


@unittest.skipUnless(shutil.which("node"), "needs Node")
class ScriptHints(unittest.TestCase):
    def assert_linked(self, links, text):
        self.assertIn("trust.html", links, text)
        # Set apart from the sentence before it.
        self.assertRegex(text, r"\s" + LABEL.replace("?", r"\?"))

    def test_every_hint_and_install_box_on_a_listing_links_it(self):
        for listing, eh in LISTINGS.items():
            for system, ua in AGENTS.items():
                with self.subTest(listing=listing, system=system):
                    boxes = run(BOXES, [APP.read_text(), {**ENTRY, "escapeHatch": eh}, ua])
                    self.assertEqual({b["name"] for b in boxes}, {"ehhint", "installbox"})
                    for box in boxes:
                        self.assert_linked(box["links"], box["text"])

    def test_the_hint_above_other_systems_links_it(self):
        for system, ua in AGENTS.items():
            with self.subTest(system=system):
                page = run(test_site_systems.PAGE, [APP.read_text(), [test_site_systems.WITH], ua])
                self.assert_linked(page["links"], page["text"])


if __name__ == "__main__":
    unittest.main()
