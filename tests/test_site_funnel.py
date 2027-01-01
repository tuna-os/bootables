"""Funnel counting (issue #151): opt-in, anonymous, off without an endpoint.

site/funnel.js and site/app.js run in Node with stand-ins for the browser;
nothing is sent.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
EVENTS = ["catalog_view", "desktop_view", "picker_start", "picker_complete", "recommendation_shown", "recommendation_none",
          "backup_checklist_view", "download_click", "deeplink_attempt"]
HARNESS = """
const [file, o] = [process.argv[1], JSON.parse(process.argv[2])];
let src = require("fs").readFileSync(file, "utf8");
if (!o.realEndpoint) src = src.replace(/var ENDPOINT = "[^"]*"/,
  'var ENDPOINT = "' + (o.endpoint ? "https://count.example/count" : "") + '"');
const sent = [], store = o.optedIn ? { funnel: "yes" } : {}, on = {}, views = [];
const button = { hidden: true, textContent: "", addEventListener: (t, f) => { on["button " + t] = f; } };
const state = { textContent: "" }, heading = {};
const found = o.page === "privacy" ? { "[data-funnel-toggle]": button, "[data-funnel-state]": state }
  : o.page === "start" ? { "[data-funnel-backup]": heading } : {};
const window = {};
if (o.page === "start") window.IntersectionObserver = class {
  constructor(callback) { this.callback = callback; this.live = true; views.push(this); }
  observe(target) { this.target = target; }
  disconnect() { this.live = false; }
};
const document = { addEventListener: (t, f) => { on[t] = f; }, querySelector: s => found[s] || null };
const blocked = () => { if (o.blocked) throw new Error("storage blocked"); };
const localStorage = { getItem: k => { blocked(); return store[k] || null; },
  setItem: (k, v) => { blocked(); store[k] = v; }, removeItem: k => { blocked(); delete store[k]; } };
const fetch = (url, options) => { sent.push({ url, options });
  return o.offline ? Promise.reject(new Error("offline")) : Promise.resolve(); };
new Function("window", "document", "localStorage", "navigator", "fetch", "IntersectionObserver", src)(
  window, document, localStorage, o.navigator || {}, fetch, window.IntersectionObserver);
const switches = [], look = () => switches.push([button.hidden, button.textContent, state.textContent]);
if (o.page === "privacy") look();
for (const [call, arg] of o.calls || []) {
  if (call === "click") on.click({ target: { closest: () => ({ href: arg }) } });
  else if (call === "press") { on["button click"](); look(); }
  else if (call === "scroll") views.filter(v => v.live && v.target === heading)
    .forEach(v => v.callback([{ isIntersecting: arg }], v));
  else window.Funnel[call](arg);
}
console.log(JSON.stringify({ sent, switches }));
"""

# Runs one of app.js's page functions with a stand-in page and a stub counter.
APP = r"""
const [app, view, arg, catalog, search] = JSON.parse(require("fs").readFileSync(0, "utf8"));
function node(tag) {
  const n = { tag, style: {}, children: [], value: "", classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    setAttribute() {}, getAttribute: () => null, removeAttribute() {}, addEventListener() {}, querySelector: () => null,
    querySelectorAll: () => [], appendChild: c => c, scrollIntoView() {} };
  return n;
}
const seen = [], ids = {};
const window = { console, Funnel: { send: n => seen.push(n) } };
const document = { querySelector: () => null, querySelectorAll: () => [], addEventListener() {},
  documentElement: node("html"), body: node("body"), createElement: node, createElementNS: (_, t) => node(t),
  createTextNode: String, getElementById: i => ids[i] || (ids[i] = node("div")) };
const location = { search, hash: "", pathname: "/", href: "https://bootables.org/" + search };
const fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve(catalog) });
new Function("window", "document", "navigator", "location", "fetch", "history", app)(
  window, document, { userAgent: "", platform: "" }, location, fetch, { replaceState() {} });
window.Bootables[view](arg);
setTimeout(() => console.log(JSON.stringify(seen)), 20);
"""


def entry(ident, **more):
    return {"id": ident, "name": "Demo", "owner": "o", "source": "o/r", "image": "ghcr.io/o/r",
            "tag": "latest", "ref": "ghcr.io/o/r:latest", "desktop": "gnome", "summary": "s",
            "signature": {"key": "k"}, "check": {"ok": True}, **more}


@unittest.skipUnless(shutil.which("node"), "needs node")
class Funnel(unittest.TestCase):
    def run_funnel(self, **options):
        out = subprocess.run(["node", "-e", HARNESS, str(SITE / "funnel.js"), json.dumps(options)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def sent(self, **options):
        return [s["url"].split("?p=funnel/")[1].removesuffix("&e=true") for s in self.run_funnel(**options)["sent"]]

    def test_nothing_is_sent_without_opting_in_or_without_an_endpoint(self):
        calls = [["send", "catalog_view"]]
        self.assertEqual(self.sent(endpoint=True, calls=calls), [])
        self.assertEqual(self.sent(optedIn=True, calls=calls), [])
        self.assertEqual(self.sent(endpoint=True, blocked=True, calls=[["choose", True]] + calls), [])

    def test_the_configured_goatcounter_endpoint_still_needs_opting_in(self):
        calls = [["send", "catalog_view"]]
        self.assertEqual(self.run_funnel(realEndpoint=True, calls=calls)["sent"], [])
        out = self.run_funnel(realEndpoint=True, optedIn=True, calls=calls)
        self.assertEqual([s["url"] for s in out["sent"]],
                         ["https://bootables.goatcounter.com/count?p=funnel/catalog_view&e=true"])
        for navigator in ({"globalPrivacyControl": True}, {"doNotTrack": "1"}):
            self.assertEqual(self.run_funnel(realEndpoint=True, optedIn=True, navigator=navigator,
                                             calls=calls)["sent"], [])

    def test_opting_in_sends_and_opting_out_stops(self):
        calls = [["choose", True], ["send", "catalog_view"], ["choose", False], ["send", "desktop_view"]]
        self.assertEqual(self.sent(endpoint=True, calls=calls), ["catalog_view"])

    def test_browser_privacy_signals_win(self):
        for navigator in ({"globalPrivacyControl": True}, {"doNotTrack": "1"}):
            self.assertEqual(self.sent(endpoint=True, optedIn=True, navigator=navigator,
                                       calls=[["send", "catalog_view"]]), [])

    def test_only_listed_events_are_sent(self):
        calls = [["send", "image/bazzite"]] + [["send", name] for name in EVENTS]
        self.assertEqual(self.sent(endpoint=True, optedIn=True, calls=calls), EVENTS)

    def test_a_request_carries_the_event_name_and_nothing_else(self):
        out = self.run_funnel(endpoint=True, optedIn=True, offline=True, calls=[["send", "catalog_view"]])
        self.assertEqual(out["sent"], [{
            "url": "https://count.example/count?p=funnel/catalog_view&e=true",
            "options": {"mode": "no-cors", "credentials": "omit", "referrerPolicy": "no-referrer",
                        "cache": "no-store", "keepalive": True}}])

    def test_clicks_are_counted_without_the_link(self):
        releases = "https://github.com/tuna-os/escape-hatch/releases"
        for link, events in (
                ("tunaos-media-writer://build?bootables=a%2Fb", ["deeplink_attempt"]),
                ("tunaos-media-writer://migrate?image=x", ["deeplink_attempt"]),
                (releases, ["download_click"]),
                (releases + "/latest", ["download_click"]),
                (releases + "/latest/download/x.dmg", ["download_click"]),
                (releases + "/latest/download/SHA256SUMS", []),
                (releases + "/latest/download/signing.json", []),
                (releases + "-notes", []),
                ("https://github.com/tuna-os/escape-hatch", [])):
            with self.subTest(link):
                self.assertEqual(self.sent(endpoint=True, optedIn=True, calls=[["click", link]]), events)

    def test_the_backup_advice_counts_once_when_it_comes_into_view(self):
        def views(*scrolls):
            return self.sent(endpoint=True, optedIn=True, page="start", calls=[["scroll", s] for s in scrolls])
        self.assertEqual(views(False), [])
        self.assertEqual(views(False, True, False, True), ["backup_checklist_view"])

    def test_the_button_turns_sharing_on_and_off(self):
        out = self.run_funnel(endpoint=True, page="privacy", calls=[
            ["press", None], ["send", "catalog_view"], ["press", None], ["send", "desktop_view"]])
        off = [False, "Share anonymous counts", "You are not sharing anything."]
        self.assertEqual(out["switches"], [off, [False, "Stop sharing", "You are sharing anonymous counts."], off])
        self.assertEqual(len(out["sent"]), 1)

    def test_the_button_is_hidden_when_nothing_can_be_sent(self):
        for options, text in (
                ({}, "Counting is not switched on yet: nothing is sent."),
                ({"endpoint": True, "navigator": {"doNotTrack": "1"}}, "Your browser asks sites not to track you"),
                ({"endpoint": True, "navigator": {"globalPrivacyControl": True}},
                 "Your browser asks sites not to track you")):
            with self.subTest(options):
                hidden, _, state = self.run_funnel(page="privacy", **options)["switches"][0]
                self.assertTrue(hidden)
                self.assertIn(text, state)


@unittest.skipUnless(shutil.which("node"), "needs node")
class Steps(unittest.TestCase):
    def seen(self, view, arg=None, catalog=None, search=""):
        data = [(SITE / "app.js").read_text(), view, arg, catalog or {"entries": []}, search]
        out = subprocess.run(["node", "-e", APP], input=json.dumps(data), capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stderr, "")
        return json.loads(out.stdout)

    def test_every_list_counts_a_catalog_view(self):
        for view, arg in (("browse", None), ("browse", {"view": "servers"}), ("systems", None)):
            with self.subTest(view=view, arg=arg):
                self.assertEqual(self.seen(view, arg), ["catalog_view"])

    def detail(self, *entries, ident="a"):
        return self.seen("detail", catalog={"entries": list(entries)}, search="?id=" + ident)

    def test_a_single_version_counts_only_the_page(self):
        self.assertEqual(self.detail(entry("a")), ["desktop_view"])

    def test_an_unknown_page_counts_nothing(self):
        self.assertEqual(self.detail(entry("a"), ident="missing"), [])

    def test_a_safe_recommendation_is_counted(self):
        self.assertEqual(self.detail(entry("a"), entry("b", variant="NVIDIA")),
                         ["desktop_view", "recommendation_shown"])

    def test_no_safe_recommendation_is_counted(self):
        self.assertEqual(self.detail(entry("a", experimental=True), entry("b", variant="NVIDIA", experimental=True)),
                         ["desktop_view", "recommendation_none"])


class Pages(unittest.TestCase):
    def test_every_page_loads_the_counter_and_links_the_notice(self):
        for page in SITE.glob("*.html"):
            text = page.read_text()
            self.assertIn('<script src="funnel.js"></script>', text, page.name)
            self.assertIn('href="privacy.html"', text, page.name)

    def test_the_pages_carry_the_markers_the_counter_looks_for(self):
        self.assertRegex((SITE / "start.html").read_text(), r"<h2 data-funnel-backup>Will I lose my files\?</h2>")
        notice = (SITE / "privacy.html").read_text()
        self.assertIn("GoatCounter", notice)
        self.assertIn("turned off its optional data collection", notice)
        self.assertIn("data-funnel-state", notice)
        self.assertRegex(notice, r"<button[^>]* data-funnel-toggle hidden>")

    def test_the_notice_names_every_step_that_is_counted(self):
        notice = (SITE / "privacy.html").read_text()
        counted = re.search(r"<h2>What is counted</h2>\s*<p>(.+?)</p>", notice, re.S).group(1)
        words = {"catalog_view": "a list of desktops or server images was opened",
                 "desktop_view": "page of one desktop or server image was opened",
                 "picker_start": "questions on the front page were started",
                 "picker_complete": "or all answered",
                 "recommendation_shown": "did, or did not, have one to recommend",
                 "recommendation_none": "did, or did not, have one to recommend",
                 "backup_checklist_view": "backup advice",
                 "download_click": "link to download Escape Hatch",
                 "deeplink_attempt": "button that opens Escape Hatch"}
        self.assertEqual(list(words), EVENTS)
        for event, said in words.items():
            self.assertIn(said, counted, event)
        not_sent = re.search(r"<h2>What is not sent</h2>\s*<p>(.+?)</p>", notice, re.S).group(1)
        self.assertIn("answers to the questions on the front page", not_sent)


if __name__ == "__main__":
    unittest.main()
