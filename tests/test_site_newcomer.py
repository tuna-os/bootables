"""Newcomer-safety rules for the static site (no network, no browser).

A first pick must never be an experimental, pre-alpha, stale or
experienced-user listing (Dakota, Apollo, Icefish, Marlin were the
reported cases), and only a newcomerSafe gating record for the visitor's
system may back "start here" wording. Also pins the detail-page
summary-before-install order and start.html links.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "site" / "app.js").read_text()
START = (ROOT / "site" / "start.html").read_text()


class NewcomerBadge(unittest.TestCase):
    def test_guard_covers_experimental_stale_prealpha_experienced(self):
        m = re.search(r"function firstPickEligible\(e\) \{(.+?)\n  \}", APP, re.S)
        self.assertIsNotNone(m, "firstPickEligible guard missing")
        body = m.group(1)
        for needle in ("e.experimental", "e.stale", "e.check",
                       "pre-alpha", "experimental", "experienced users"):
            self.assertIn(needle, body)

    def test_badge_and_start_label_are_guarded(self):
        self.assertIn("if (safe) kids.push(el(\"p\", { class: \"starthere\"", APP)
        self.assertIn("var start = safe && e.id === main.id", APP)
        self.assertIn('"Usual first pick: "', APP)
        # Detail page variant chips and variant help use the same guard.
        self.assertIn("firstPickEligible(s) && s.id === recommended(siblings).id", APP)
        self.assertIn("var safe = firstPickEligible(rec)", APP)

    def test_featured_uses_same_guard(self):
        self.assertIn("return firstPickEligible(e) &&", APP)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestedRecords(unittest.TestCase):
    """Runs the helper from site/app.js itself."""
    UA = {"windows": "Windows NT 10.0", "macos": "Macintosh", "linux": "X11; Linux", "": "Android; Linux"}

    def records(self, os, entry):
        funcs = [re.search(rf"  function {name}\(.*?\n  \}}", APP, re.S) for name in ("visitorOS", "testedRecords")]
        self.assertNotIn(None, funcs, "helper missing")
        script = "(function (navigator) {%s\nconsole.log(JSON.stringify(testedRecords(%s)));})(%s)" % (
            "\n".join(f.group(0) for f in funcs), json.dumps(entry), json.dumps({"userAgent": self.UA[os]}))
        return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)

    def test_only_fresh_records_for_the_visitors_system(self):
        fresh = {"startingOS": "windows", "newcomerSafe": True}
        self.assertEqual(self.records("windows", {"gating": [fresh]}), [fresh])
        for os in ("macos", "linux", ""):
            self.assertEqual(self.records(os, {"gating": [fresh]}), [], os)

    def test_missing_stale_or_blocked_is_not_tested(self):
        # The catalog publishes stale, blocked and failing records as false.
        for entry in ({}, {"gating": []}, {"gating": [{"startingOS": "windows", "newcomerSafe": False}]},
                      {"gating": [{"startingOS": "windows", "newcomerSafe": "true"}]},
                      {"gating": [{"startingOS": "windows"}]}):
            self.assertEqual(self.records("windows", entry), [], entry)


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

    def claim(self, start):
        claims = re.findall(r"<li data-claim>(.+?)</li>", self.PAGE.read_text(), re.S)
        found = [c for c in claims if c.startswith(start)]
        self.assertEqual(len(found), 1, start)
        return found[0]

    def steps(self, heading):
        section = self.PAGE.read_text().split(f"<h2>{heading}</h2>")[1]
        return re.findall(r"<li[^>]*>(.+?)</li>", section.split("</ol>")[0], re.S)

    def test_passing_run_is_named_and_linked_where_it_is_the_proof(self):
        for start in ("<b>Files</b>", "<b>Password", "<b>Wi-Fi", "<b>Wallpaper", "<b>Browser", "<b>Apps"):
            claim = self.claim(start)
            self.assertIn("Proven in a virtual machine", claim, start)
            self.assertIn("windows/docs/e2e-coverage.md", claim, start)
        page = self.PAGE.read_text()
        self.assertIn("https://github.com/tuna-os/wootc/actions/runs/44911373316", page)
        # status.md marks its older matrix as unverified: it proves nothing.
        self.assertNotIn(">test matrix</a>", page)

    def test_limits_of_the_passing_run_are_stated(self):
        self.assertIn("connecting was not tested", self.claim("<b>Wi-Fi"))
        self.assertIn("<strong>Unproven", self.claim("<b>Dotfiles"))
        browser = self.claim("<b>Browser")
        self.assertIn("windows/docs/user-guide.md#4-bring-your-stuff-over", browser)
        self.assertRegex(browser, r"Chrome and Edge[^.]*passwords")
        self.assertIn("<strong>Unproven", browser)
        self.assertIn("Export", browser)

    def test_recovery_drive_cannot_wipe_the_backup(self):
        item = next(i for i in re.findall(r"<label>(.+?)</label>", self.PAGE.read_text(), re.S)
                    if "recovery drive" in i)
        for needle in ("empty USB stick", "erased", "not your backup drive"):
            self.assertIn(needle, item)

    def test_go_back_starts_with_a_plain_restart_and_ends_with_recovery(self):
        steps = self.steps("Go back to Windows")
        self.assertIn("Windows should start by itself", steps[0])
        self.assertIn("recovery drive", steps[-1])
        self.assertIn("<strong>Unproven", steps[-1])
        start = (ROOT / "site" / "start.html").read_text()
        self.assertNotIn("on the menu you see when the computer starts", start)
        self.assertNotIn("pick Windows (or", start)

    def test_uninstall_goes_through_the_manage_screen(self):
        steps = " ".join(self.steps("Remove the new desktop"))
        for needle in ("name of the app you installed", "Manage", "Also delete my Linux data",
                       "own partitions"):
            self.assertIn(needle, steps)

    def test_covers_state_backup_and_go_back_and_prints(self):
        page = self.PAGE.read_text()
        for word in ("Files", "Password", "Wi-Fi", "Wallpaper", "Browser", "Apps", "Dotfiles",
                     "Back up before", "Go back", "Remove the new desktop", "Print this page"):
            self.assertIn(word, page)
        self.assertIn("@media print", (ROOT / "site" / "style.css").read_text())


if __name__ == "__main__":
    unittest.main()
