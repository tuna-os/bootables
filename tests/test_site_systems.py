"""The USB button on systems.html, run in Node with a tiny stand-in page.

Skipped where Node is missing; CI's runners have it.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "site" / "app.js"
RULE = {"how": "yes", "evidence": "https://example.org/rule"}
BASE = {"summary": "s", "desktop": "gnome", "base": "Debian", "homepage": "https://example.org",
        "download": "https://example.org/get", "readOnlyRoot": RULE, "imageBased": RULE,
        "sandboxedApps": RULE, "screenshots": []}
WITH = {**BASE, "id": "with-usb", "name": "With", "installer": {
    "name": "a.iso", "urls": ["https://example.org/a.iso"], "bytes": 8300000000, "note": "Pick the disk."}}
WITHOUT = {**BASE, "id": "no-usb", "name": "Without", "installer": None}

PAGE = r"""
const [app, systems, ua] = JSON.parse(require("fs").readFileSync(0, "utf8"));
function node(tag) {
  const n = { tag, attrs: {}, kids: [], style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute(k, v) { n.attrs[k] = String(v); }, getAttribute(k) { return n.attrs[k]; },
    removeAttribute() {}, addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; },
    appendChild(c) { n.kids.push(c); return c; }, insertBefore(c) { n.kids.push(c); return c; },
    get textContent() { return n.kids.map(c => typeof c === "string" ? c : c.textContent).join(""); },
    set textContent(v) { n.kids = v ? [String(v)] : []; } };
  for (const p of ["href", "src", "className", "id"])
    Object.defineProperty(n, p, { get() { return n.attrs[p === "className" ? "class" : p]; },
      set(v) { n.attrs[p === "className" ? "class" : p] = String(v); } });
  return n;
}
const ids = { grid: node("div"), count: node("span") };
const doc = { ...node("#document"), documentElement: node("html"), body: node("body"), head: node("head"),
  createElement: node, createElementNS: (_, t) => node(t), createTextNode: t => String(t),
  getElementById: i => ids[i] || null };
const store = { getItem() { return null; }, setItem() {}, removeItem() {} };
const win = { document: doc, addEventListener() {}, console, localStorage: store, sessionStorage: store,
  matchMedia: () => ({ matches: false, addEventListener() {} }) };
const loc = { search: "", hash: "", pathname: "/systems.html", href: "https://bootables.org/systems.html" };
win.location = loc;
const fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ entries: [], systems }) });
win.fetch = fetch;
new Function("window", "document", "navigator", "location", "fetch", "localStorage", "sessionStorage", app)(
  win, doc, { userAgent: ua, platform: "" }, loc, fetch, store, store);
win.Bootables.systems();
setTimeout(() => {
  const links = [];
  (function walk(n) { if (typeof n === "string") return; if (n.tag === "a") links.push(n.attrs.href); n.kids.forEach(walk); })(ids.grid);
  console.log(JSON.stringify({ links, text: ids.grid.textContent }));
}, 20);
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class SystemsPage(unittest.TestCase):
    def page(self, systems, ua="Mozilla/5.0 (X11; Linux x86_64)"):
        out = subprocess.run(["node", "-e", PAGE], input=json.dumps([APP.read_text(), systems, ua]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_only_systems_with_an_installer_open_escape_hatch(self):
        page = self.page([WITH, WITHOUT])
        self.assertEqual([h for h in page["links"] if h.startswith("tunaos-media-writer:")],
                         ["tunaos-media-writer://build?system=with-usb"])
        self.assertEqual(page["links"].count("https://example.org/get"), 2)
        self.assertIn("8.3 GB", page["text"])
        self.assertIn("Pick the disk.", page["text"])

    def test_an_unknown_download_size_is_left_out(self):
        text = self.page([{**WITH, "installer": {**WITH["installer"], "bytes": None}}])["text"]
        self.assertNotIn("0.0 GB", text)
        self.assertIn("The USB installer is for Intel and AMD computers. Pick the disk.", text)

    def test_the_app_for_this_computer_is_offered_once(self):
        for ua, name in (("Windows NT 10.0", "Windows-x64.msi"), ("Macintosh; Intel Mac OS X", "macOS.dmg"),
                         ("X11; Linux x86_64", "Linux-x86_64.flatpak")):
            with self.subTest(ua):
                links = self.page([WITH, {**WITH, "id": "two"}], ua)["links"]
                self.assertEqual(len([h for h in links if h.endswith(name)]), 1)

    def test_no_app_is_offered_when_no_system_can_use_it(self):
        self.assertFalse([h for h in self.page([WITHOUT])["links"] if "escape-hatch" in h])


if __name__ == "__main__":
    unittest.main()
