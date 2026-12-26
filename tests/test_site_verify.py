"""The cosign command on image.html, run in Node with a tiny stand-in page.

Skipped where Node is missing; CI's runners have it.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "site" / "app.js"
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY = "^https://github\\.com/o/r/$"
ENTRY = {"id": "x", "name": "X", "summary": "s", "owner": "o", "source": "o/r", "image": "ghcr.io/o/r",
         "tag": "latest", "ref": "ghcr.io/o/r:latest", "desktop": "gnome", "desktopName": "GNOME",
         "base": "Fedora 44", "architectures": ["amd64"], "screenshots": [],
         "signature": {"keyless": {"identityRegexp": IDENTITY}}}

PAGE = r"""
const [app, entry] = JSON.parse(require("fs").readFileSync(0, "utf8"));
function node(tag) {
  const n = { tag, attrs: {}, kids: [], style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute(k, v) { n.attrs[k] = String(v); }, getAttribute(k) { return n.attrs[k]; },
    removeAttribute() {}, addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; },
    appendChild(c) { n.kids.push(c); return c; }, insertBefore(c) { n.kids.push(c); return c; },
    get textContent() { return n.kids.map(c => typeof c === "string" ? c : c.textContent).join(""); },
    set textContent(v) { n.kids = v ? [String(v)] : []; } };
  return n;
}
const ids = { detail: node("main") };
const doc = { ...node("#document"), documentElement: node("html"), body: node("body"), head: node("head"),
  createElement: node, createElementNS: (_, t) => node(t), createTextNode: t => String(t),
  getElementById: i => ids[i] || null };
const store = { getItem() { return null; }, setItem() {}, removeItem() {} };
const win = { document: doc, addEventListener() {}, console, localStorage: store, sessionStorage: store,
  matchMedia: () => ({ matches: false, addEventListener() {} }) };
const loc = { search: "?id=" + entry.id, hash: "", pathname: "/image.html", href: "https://bootables.org/image.html" };
win.location = loc;
const fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ entries: [entry] }) });
win.fetch = fetch;
new Function("window", "document", "navigator", "location", "fetch", "localStorage", "sessionStorage", app)(
  win, doc, { userAgent: "X11; Linux x86_64", platform: "" }, loc, fetch, store, store);
win.Bootables.detail();
setTimeout(() => {
  const codes = [];
  (function walk(n) { if (typeof n === "string") return; if (n.tag === "code") codes.push(n.textContent); n.kids.forEach(walk); })(ids.detail);
  console.log(JSON.stringify(codes));
}, 20);
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class VerifyCommand(unittest.TestCase):
    def test_omitted_keyless_issuer_defaults_to_github_actions(self):
        out = subprocess.run(["node", "-e", PAGE], input=json.dumps([APP.read_text(), ENTRY]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"cosign verify --certificate-oidc-issuer {ISSUER} "
                      f"--certificate-identity-regexp '{IDENTITY}' ghcr.io/o/r:latest", json.loads(out.stdout))


if __name__ == "__main__":
    unittest.main()
