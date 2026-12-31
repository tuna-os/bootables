"""Funnel counting (issue #151): opt-in, anonymous, off without an endpoint.

site/funnel.js runs in Node with stand-ins for the browser; nothing is sent.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
HARNESS = """
const [file, o] = [process.argv[1], JSON.parse(process.argv[2])];
let src = require("fs").readFileSync(file, "utf8");
if (o.endpoint) src = src.replace('var ENDPOINT = ""', 'var ENDPOINT = "https://count.example/count"');
const sent = [], store = o.optedIn ? { funnel: "yes" } : {}, on = {};
const window = {};
const document = { addEventListener: (t, f) => { on[t] = f; }, querySelector: () => null };
const localStorage = { getItem: k => store[k] || null, setItem: (k, v) => { store[k] = v; },
  removeItem: k => { delete store[k]; } };
const fetch = (url) => { sent.push(url); return Promise.resolve(); };
new Function("window", "document", "localStorage", "navigator", "fetch", src)(
  window, document, localStorage, o.navigator || {}, fetch);
for (const [call, arg] of o.calls || []) {
  if (call === "click") on.click({ target: { closest: () => ({ href: arg }) } });
  else window.Funnel[call](arg);
}
console.log(JSON.stringify(sent.map(u => new URL(u).searchParams.get("p"))));
"""


BROWSE = """
const seen = [];
const window = { Funnel: { send: n => seen.push(n) } };
const document = { querySelector: () => null, querySelectorAll: () => [], getElementById: () => ({}),
  addEventListener: () => {}, documentElement: {} };
new Function("window", "document", "location", "fetch", require("fs").readFileSync(process.argv[1], "utf8"))(
  window, document, { search: "" }, () => new Promise(() => {}));
window.Bootables.browse();
console.log(JSON.stringify(seen));
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class Funnel(unittest.TestCase):
    def sent(self, **options):
        out = subprocess.run(["node", "-e", HARNESS, str(SITE / "funnel.js"), json.dumps(options)],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_nothing_is_sent_without_opting_in_or_without_an_endpoint(self):
        calls = [["send", "catalog_view"]]
        self.assertEqual(self.sent(endpoint=True, calls=calls), [])
        self.assertEqual(self.sent(optedIn=True, calls=calls), [])

    def test_opting_in_sends_and_opting_out_stops(self):
        calls = [["choose", True], ["send", "catalog_view"], ["choose", False], ["send", "desktop_view"]]
        self.assertEqual(self.sent(endpoint=True, calls=calls), ["funnel/catalog_view"])

    def test_browser_privacy_signals_win(self):
        for navigator in ({"globalPrivacyControl": True}, {"doNotTrack": "1"}):
            self.assertEqual(self.sent(endpoint=True, optedIn=True, navigator=navigator,
                                       calls=[["send", "catalog_view"]]), [])

    def test_only_listed_events_are_sent(self):
        self.assertEqual(self.sent(endpoint=True, optedIn=True, calls=[["send", "image/bazzite"]]), [])

    def test_clicks_are_counted_without_the_link(self):
        calls = [["click", "tunaos-media-writer://build?bootables=a%2Fb"],
                 ["click", "https://github.com/tuna-os/escape-hatch/releases/latest/download/x.dmg"],
                 ["click", "https://github.com/tuna-os/escape-hatch"]]
        self.assertEqual(self.sent(endpoint=True, optedIn=True, calls=calls),
                         ["funnel/deeplink_attempt", "funnel/download_click"])

    def test_opening_the_list_counts_a_catalog_view(self):
        out = subprocess.run(["node", "-e", BROWSE, str(SITE / "app.js")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), ["catalog_view"])


class Pages(unittest.TestCase):
    def test_every_page_loads_the_counter_and_links_the_notice(self):
        for page in SITE.glob("*.html"):
            text = page.read_text()
            self.assertIn('<script src="funnel.js"></script>', text, page.name)
            self.assertIn('href="privacy.html"', text, page.name)


if __name__ == "__main__":
    unittest.main()
