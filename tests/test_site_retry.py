"""What a click on an app link shows, run in Node with a tiny stand-in page.

A tunaos-media-writer:// link does nothing when Escape Hatch is missing.
Skipped where Node is missing; CI's runners have it.
"""
import shutil
import unittest

import test_site_systems
from test_site_stick import BOOTABLES, MOVE, TARGET
from test_site_trust import AGENTS, run
from test_site_verify import APP, ENTRY, PAGE

RELEASES = "https://github.com/tuna-os/escape-hatch/releases/latest"
FILES = {"windows": "Windows-x64.msi", "macos": "macOS.dmg", "linux": "Linux-x86_64.flatpak"}
SCHEME = "tunaos-media-writer:"

# Clicks every app link twice, noting what appeared and where.
CLICK = r"""
  const all = (n, f, out = []) => { if (typeof n === "string") return out;
    if (f(n)) out.push(n); n.kids.forEach(k => all(k, f, out)); return out; };
  const isApp = n => n.tag === "a" && String(n.attrs.href).startsWith("tunaos-media-writer:");
  const slots = () => all(ROOT, n => n.className === "ehretry" || n.attrs.class === "ehretry");
  const before = slots().map(s => s.textContent);
  const clicks = all(ROOT, isApp).map(a => {
    let prevented = false;
    const ev = { preventDefault() { prevented = true; } };
    (a.on || []).forEach(f => f(ev));
    (a.on || []).forEach(f => f(ev));
    // Only the region that follows the clicked link's row, in the same parent.
    const shown = [];
    all(ROOT, p => { const i = p.kids.findIndex(k => typeof k !== "string" && k.kids.includes(a));
      if (i >= 0) shown.push(...p.kids.slice(i + 1).filter(k => slots().includes(k) && k.kids.length)); return false; });
    return { href: a.attrs.href, prevented, shown: shown.map(s => ({
      role: s.attrs.role, text: s.textContent, links: all(s, n => n.tag === "a").map(n => n.attrs.href),
      titles: all(s, n => n.tag === "strong" && n.textContent === "Nothing happened?").length })) };
  });
  console.log(JSON.stringify({ before, clicks }));
}, 20);
"""
LISTEN = ("addEventListener() {}, querySelector", "addEventListener(t, f) { if (t === \"click\") (n.on = n.on || []).push(f); }, querySelector")


def script(page, names, root):
    body = page[:page.index("  const " + names)].replace(*LISTEN)
    return body + CLICK.replace("ROOT", root)


LISTING = script(PAGE, "codes = [];", "ids.detail").replace(
    "const [app, entry]", "const [app, entry, ua]").replace('"X11; Linux x86_64"', "ua")
SYSTEMS = script(test_site_systems.PAGE, "links = [];", "ids.grid")


@unittest.skipUnless(shutil.which("node"), "needs Node")
class Retry(unittest.TestCase):
    def check(self, page, system):
        self.assertEqual(set(page["before"]) - {""}, set(), "shown before any click")
        for click in page["clicks"]:
            self.assertFalse(click["prevented"], "the app must still open")
            self.assertEqual(len(click["shown"]), 1, click["href"])
            block = click["shown"][0]
            self.assertEqual(block["role"], "status")
            self.assertEqual(block["titles"], 1)
            self.assertEqual(block["links"].count(click["href"]), 1)
            self.assertEqual(block["links"].count("trust.html"), 1)
            download = RELEASES + "/download/TunaOS-Media-Writer-" + FILES[system] if system in FILES else RELEASES
            self.assertEqual(block["links"].count(download), 1, block["links"])
            self.assertIn("open it once" if system in FILES else "Open it once", block["text"])

    def test_listing_header_and_install_box(self):
        stick = {**MOVE, "migratePlatforms": ["linux", "windows"]}
        for listing, eh in {"bootables": {**BOOTABLES, **stick}, "target": TARGET}.items():
            for system, ua in AGENTS.items():
                with self.subTest(listing=listing, system=system):
                    page = run(LISTING, [APP.read_text(), {**ENTRY, "escapeHatch": eh}, ua])
                    hrefs = sorted(c["href"] for c in page["clicks"])
                    # Each link once in the header and once in the install box.
                    if listing == "target":
                        want = [eh["link"]]
                    elif system == "macos":  # no Bootables links on a Mac, as before
                        want = []
                    else:
                        want = [eh["link"], eh["migrateLink"]]
                    self.assertEqual(hrefs, sorted(want * 2))
                    self.check(page, system)

    def test_the_card_button_on_other_systems(self):
        for system, ua in AGENTS.items():
            with self.subTest(system=system):
                two = [test_site_systems.WITH, {**test_site_systems.WITH, "id": "two"}]
                page = run(SYSTEMS, [APP.read_text(), two, ua])
                self.assertEqual(len(page["clicks"]), 2)
                self.check(page, system)


if __name__ == "__main__":
    unittest.main()
