"""trust.html: what is signed, checksums and warnings, linked at every download."""
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
APP = (SITE / "app.js").read_text()


class TrustPage(unittest.TestCase):
    def test_says_what_is_signed_and_how_to_check(self):
        page = (SITE / "trust.html").read_text()
        for text in ("releases/latest/download/SHA256SUMS", "releases/latest/download/signing.json",
                     ".github/workflows/publish.yml@refs/heads/main", "cosign verify-blob",
                     "Smart App Control", "Open Anyway", "Flatpak", "not in the Microsoft Store"):
            self.assertIn(text, page)

    def test_every_page_and_download_section_links_it(self):
        for page in SITE.glob("*.html"):
            html = page.read_text()
            self.assertIn('href="trust.html"', html.split('<footer class="sitefoot">')[1], page.name)
        start = (SITE / "start.html").read_text()
        self.assertIn('href="trust.html"', start.split('id="download"')[1].split("</section>")[0])
        index = (SITE / "index.html").read_text()
        self.assertIn('href="trust.html"', index.split('class="ehbanner"')[1].split("</section>")[0])

    def test_download_hints_from_the_script_link_it(self):
        for name in ("downloadHint", "downloadStep"):
            body = APP.split(f"function {name}(x) {{")[1].split("\n  }\n")[0]
            self.assertEqual(body.count("trustLink()"), 2, name)


if __name__ == "__main__":
    unittest.main()
