"""The catalog has its own page and header tab; old front-page URLs still work."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from test_site_funnel import APP

SITE = Path(__file__).resolve().parent.parent / "site"
# Every page but privacy.html has the header nav and the mobile drawer.
PAGES = ("index.html", "catalog.html", "start.html", "image.html", "servers.html",
         "systems.html", "switch.html", "trust.html")
REDIRECT = """
const [src, url] = JSON.parse(require("fs").readFileSync(0, "utf8"));
const u = new URL(url), went = [];
const location = { search: u.search, hash: u.hash, replace: to => went.push(to) };
new Function("location", "URLSearchParams", src)(location, URLSearchParams);
console.log(JSON.stringify(went));
"""


def read(name):
    return (SITE / name).read_text()


class Header(unittest.TestCase):
    def test_catalog_replaces_browse_in_the_nav_and_drawer(self):
        for name in PAGES:
            html = read(name)
            for label, pattern in (("nav", r'<nav class="topnav".+?</nav>'), ("drawer", r'<div class="drawer .+?</nav>')):
                with self.subTest(page=name, part=label):
                    part = re.search(pattern, html, re.S).group(0)
                    links = re.findall(r'<a href="catalog\.html" data-nav="catalog"([^>]*)>(.*?)</a>', part)
                    self.assertEqual(len(links), 1)
                    attrs, text = links[0]
                    self.assertTrue(text.endswith("Catalog"), text)
                    self.assertEqual('aria-current="page"' in attrs, name == "catalog.html")
                    self.assertNotIn("Browse", part)

    def test_no_page_has_an_old_link_to_the_catalog(self):
        old = re.compile(r'(?:href=|href: |action=)"\./(?:\?|"|#(?!how|picker))')
        for path in list(SITE.glob("*.html")) + [SITE / "app.js"]:
            for line in path.read_text().splitlines():
                # The brand goes home, as does the way back from the privacy notice.
                if 'class="brand"' in line or "Back to Bootables" in line:
                    continue
                self.assertIsNone(old.search(line), f"{path.name}: {line}")

    def test_search_goes_to_the_catalog(self):
        for name in PAGES:
            self.assertIn('<form class="search" role="search" action="catalog.html"', read(name), name)


class Split(unittest.TestCase):
    def test_the_catalog_left_the_front_page(self):
        index, catalog = read("index.html"), read("catalog.html")
        for needle in ('id="grid"', 'id="featured"', 'id="images"', 'id="chips"'):
            self.assertNotIn(needle, index)
            self.assertIn(needle, catalog)
        self.assertIn('id="how"', index)
        self.assertIn("Bootables.browse()", catalog)

    def test_the_front_page_intro_points_to_the_picker(self):
        intro = re.search(r'<section class="wrap pagehead">.+?</section>', read("index.html"), re.S).group(0)
        for href in ("#picker", "start.html", "switch.html#windows", "trust.html"):
            self.assertIn(f'href="{href}"', intro)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class OldAddresses(unittest.TestCase):
    def went(self, rest):
        head = read("index.html").split("</head>")[0]
        script = [s for s in re.findall(r"<script>(.+?)</script>", head, re.S) if "location.replace" in s]
        self.assertEqual(len(script), 1)
        out = subprocess.run(["node", "-e", REDIRECT], input=json.dumps([script[0], "https://bootables.org/" + rest]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_catalog_addresses_move_with_query_and_hash_unchanged(self):
        for rest in ("?q=bazzite", "?q=", "?eh=1", "?desktop=kde", "?base=Fedora", "?hardware=nvidia",
                     "#images", "#family-tunaos", "?eh=1#images", "?q=a%20b&utm_source=x#family-ublue"):
            with self.subTest(rest):
                self.assertEqual(self.went(rest), ["catalog.html" + rest])

    def test_the_front_page_stays(self):
        for rest in ("", "#how", "#picker", "#main", "?utm_source=x", "?utm_source=x#how"):
            with self.subTest(rest):
                self.assertEqual(self.went(rest), [])

    def test_every_filter_the_catalog_reads_is_redirected(self):
        # The keys browse() reads from the address, so a new filter isn't missed.
        app = read("app.js")
        keys = re.findall(r'\{ key: "(\w+)", label:', app) + re.findall(r'params\.get\("(\w+)"\)', app) + ["q"]
        self.assertGreaterEqual(len(keys), 5)
        for key in keys:
            with self.subTest(key):
                self.assertEqual(self.went(f"?{key}=1"), [f"catalog.html?{key}=1"])


# browse() on a page that has only the elements the front page has.
FRONT = APP.replace("ids[i] || (ids[i] = node(\"div\"))", "i === \"stats\" ? (ids[i] || (ids[i] = node(\"div\"))) : null") \
    .replace("appendChild: c => c,", "appendChild: c => { n.children.push(c); return c; },") \
    .replace("JSON.stringify(seen)", "JSON.stringify([seen, ids.stats ? ids.stats.children.length : 0])")


@unittest.skipUnless(shutil.which("node"), "needs Node")
class FrontPageScript(unittest.TestCase):
    def test_browse_without_the_catalog_fills_the_numbers_and_counts_no_view(self):
        for catalog in ({"entries": []}, None):  # None: the catalog fails to load
            with self.subTest(catalog=catalog):
                script = FRONT if catalog else FRONT.replace("ok: true", "ok: false")
                data = [read("app.js"), "browse", None, catalog, ""]
                out = subprocess.run(["node", "-e", script], input=json.dumps(data),
                                     capture_output=True, text=True, timeout=30)
                self.assertEqual(out.returncode, 0, out.stderr)
                seen, stats = json.loads(out.stdout)
                self.assertEqual(seen, [])
                self.assertEqual(stats, 3 if catalog else 0)
                if catalog:
                    self.assertEqual(out.stderr, "")


if __name__ == "__main__":
    unittest.main()
