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

from test_site_verify import ENTRY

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


# Loads the whole of site/app.js with a stand-in page and reaches its renderers.
RENDER = r"""
const [app, ua, expr] = JSON.parse(require("fs").readFileSync(0, "utf8"));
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
const els = {};
const doc = { documentElement: node("html"), body: node("body"), createElement: node,
  createElementNS: (_, t) => node(t), createTextNode: t => String(t), getElementById: id => els[id] || null,
  addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; } };
const win = { document: doc, addEventListener() {}, matchMedia: () => ({ matches: true, addEventListener() {} }) };
const hook = "window.T = { testedNote, variantHelp, productCard, featuredArea, browse }; window.Bootables = {";
let catalog;
new Function("window", "document", "navigator", "location", "fetch", app.replace("window.Bootables = {", hook))(
  win, doc, { userAgent: ua, platform: "" }, { search: "", hash: "" },
  () => Promise.resolve({ ok: true, json: () => catalog }));
// Runs the catalog page with these entries and gives the link and text of each spot.
function spots(entries) {
  catalog = { entries };
  const host = els.spots = node("div");
  Object.defineProperty(host, "children", { get: () => host.kids });
  win.T.browse();
  return new Promise(done => setTimeout(() => done(host.kids.map(a => a.attrs.href + " " + words(a)).join("\n"))));
}
function words(n) {
  if (!n) return "";
  if (typeof n === "string") return n;
  return n.kids.map(words).join("") + " " + (n.attrs["aria-label"] || "") + " ";
}
Promise.resolve(new Function("T", "node", "spots", "return " + expr)(win.T, node, spots))
  .then(v => console.log(JSON.stringify(words(v))));
"""

UA = {"windows": "Windows NT 10.0", "macos": "Macintosh", "linux": "X11; Linux", "": "Android; Linux"}
NAMED = {"windows": "to start from Windows", "macos": "to start from macOS",
         "linux": "to start from Linux", "": "for your computer"}
RECORD = {"startingOS": "windows", "path": "keep", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
          "newcomerSafe": True, "evidence": {"url": "https://example.org/report"}}
MAIN = {**ENTRY, "id": "good", "name": "Good", "summary": "It looks like Windows.", "screenshots": [{"url": "s.png"}],
        "featurable": True, "escapeHatch": {"available": True, "link": "tunaos-media-writer://build?target=x"}}
NVIDIA = {**MAIN, "id": "good-nvidia", "variant": "NVIDIA"}
EARLIER = "the hardware test was on an earlier build; the current one was only booted in a virtual machine"
RECOMMENDING = ("New here?", "start here", "recommended starting point", "Most people", "safe choice",
                "Good first desktop")


def render(os, expr):
    out = subprocess.run(["node", "-e", RENDER], input=json.dumps([APP, UA[os], expr]),
                         capture_output=True, text=True, timeout=30)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


def surfaces(main, sibling):
    """Every place app.js words a claim about testing."""
    pair = json.dumps([main, sibling])
    return {
        "detail note": f"T.testedNote({json.dumps(main)})",
        "variant help": f"T.variantHelp({json.dumps(main)}, {pair})",
        "sibling variant help": f"T.variantHelp({json.dumps(sibling)}, {pair})",
        "product card": f"T.productCard({pair})",
        "featured slide": f"(h => (T.featuredArea(h, [[{json.dumps(main)}]]), h))(node('div'))",
    }


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Wording(unittest.TestCase):
    def assert_scoped(self, os, record):
        for name, expr in surfaces({**MAIN, "gating": [record]}, NVIDIA).items():
            with self.subTest(os=os, surface=name):
                text = render(os, expr)
                self.assertIn("Not tested as safe " + NAMED[os], text)
                self.assertNotIn("on real hardware yet", text)
                for words in RECOMMENDING:
                    self.assertNotIn(words, text)

    def test_record_for_another_or_unknown_system(self):
        for os in ("macos", "linux", ""):
            self.assert_scoped(os, RECORD)

    def test_tested_but_not_safe(self):
        self.assert_scoped("windows", {**RECORD, "newcomerSafe": False, "blockers": ["no Wi-Fi"]})

    def test_tested_setup_is_named_without_claiming_others_were_not_tested(self):
        for name, expr in surfaces({**MAIN, "gating": [RECORD]}, NVIDIA).items():
            with self.subTest(surface=name):
                text = render("windows", expr)
                self.assertIn("Windows, keeping it, amd64, Intel graphics, Secure Boot on", text)
                self.assertIn("This says nothing about other setups.", text)
                self.assertNotIn("not tested", text.lower())

    def test_a_rebuilt_image_is_not_called_tested_on_hardware(self):
        rebuilt = {**RECORD, "bootedDigest": "sha256:" + "b" * 64}
        for name, expr in surfaces({**MAIN, "gating": [rebuilt]}, NVIDIA).items():
            with self.subTest(surface=name):
                self.assertIn(EARLIER, render("windows", expr))
                self.assertNotIn(EARLIER, render("windows", expr.replace("bootedDigest", "unused")))

    def test_featured_needs_the_catalog_to_say_so(self):
        slide = surfaces(MAIN, NVIDIA)["featured slide"]
        self.assertIn("Good", render("windows", slide))
        unsaid = {k: v for k, v in MAIN.items() if k != "featurable"}
        for entry in (unsaid, {**MAIN, "featurable": False}, {**MAIN, "featurable": "true"}):
            with self.subTest(featurable=entry.get("featurable")):
                text = render("windows", surfaces(entry, NVIDIA)["featured slide"])
                self.assertNotIn("Good", text)
                self.assertIn("Nothing is featured right now.", text)

    def test_a_spot_points_only_at_a_featurable_version(self):
        sibling = {**NVIDIA, "screenshots": [{"url": "n.png"}]}
        spot = lambda *entries: render("windows", f"spots({json.dumps(entries)})")
        self.assertIn("image.html?id=good ", spot(MAIN, sibling))
        for change in ({"featurable": False}, {"escapeHatch": {"available": True}}, {"experimental": True}):
            with self.subTest(change=change):
                text = spot({**MAIN, **change}, sibling)
                self.assertIn("image.html?id=good-nvidia ", text)
                self.assertIn("Good NVIDIA", text)
                self.assertNotIn("image.html?id=good ", text)
        self.assertEqual("", spot({**MAIN, "featurable": False}, {**sibling, "featurable": False}))

    def test_a_quarantined_version_is_not_called_the_first_pick(self):
        held = {**MAIN, "featurable": False,
                "quarantine": {"reason": "no desktop", "since": "2027-01-01T00:00:00Z"}}
        shown = surfaces(held, NVIDIA)
        for name in ("variant help", "sibling variant help", "product card"):
            with self.subTest(surface=name):
                text = render("windows", shown[name])
                self.assertNotIn("usual pick", text.lower())
                self.assertNotIn("usual first pick", text.lower())
        # An entry that is not quarantined keeps the wording.
        self.assertIn("Usual first pick", render("windows", surfaces({**MAIN, "quarantine": None}, NVIDIA)["product card"]))

    def test_no_usual_pick_when_no_version_is_eligible(self):
        main = {**MAIN, "experimental": True, "recommended": True}
        for os in UA:
            text = render(os, f"T.variantHelp({json.dumps(main)}, {json.dumps([main, NVIDIA])})")
            self.assertIn("None of these versions is a recommended first desktop yet.", text)
            self.assertIn("If no, pick a version without NVIDIA in its name.", text)
            self.assertNotIn("usual pick", text)
            self.assertNotIn("recommended version", text)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestedRecords(unittest.TestCase):
    """Runs the helper from site/app.js itself."""
    def records(self, os, entry):
        funcs = [re.search(rf"  function {name}\(.*?\n  \}}", APP, re.S) for name in ("visitorOS", "testedRecords")]
        self.assertNotIn(None, funcs, "helper missing")
        script = "(function (navigator) {%s\nconsole.log(JSON.stringify(testedRecords(%s)));})(%s)" % (
            "\n".join(f.group(0) for f in funcs), json.dumps(entry), json.dumps({"userAgent": UA[os]}))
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


class Footers(unittest.TestCase):
    def test_no_page_links_the_same_thing_twice_in_its_footer(self):
        for page in sorted((ROOT / "site").glob("*.html")):
            footer = re.search(r"<footer.*?</footer>", page.read_text(), re.S)
            if footer:
                links = re.findall(r'<a href="([^"]+)"[^>]*>([^<]*)</a>', footer.group(0))
                with self.subTest(page=page.name):
                    self.assertEqual(sorted(set(links)), sorted(links))


SWITCH = (ROOT / "site" / "switch.html").read_text()
PROOF = re.compile(r'<a href="https://github.com/tuna-os/escape-hatch/blob/66500783f97b0a3544a4a482ae9bbff697a43047/')


def os_section(os_id):
    """The part of switch.html for one starting system: its heading to the next one."""
    order = ["windows", "mac", "linux"]
    start = SWITCH.index(f'id="{os_id}"')
    later = order[order.index(os_id) + 1:]
    end = SWITCH.index(f'id="{later[0]}"') if later else SWITCH.index("</main>")
    return SWITCH[start:end]


def claims_in(text):
    return re.findall(r"<li data-claim>(.+?)</li>", text, re.S)


class FromWindowsPage(unittest.TestCase):
    def test_linked_from_picker_start_and_desktop_pages(self):
        for name in ("index.html", "start.html"):
            self.assertIn('href="switch.html#windows"', (ROOT / "site" / name).read_text(), name)
        self.assertIn('href: "switch.html#windows"', APP)

    def test_every_carried_or_go_back_claim_has_proof_or_says_unproven(self):
        claims = claims_in(os_section("windows"))
        self.assertGreaterEqual(len(claims), 10)
        proof = re.compile(r'<a href="https://github.com/tuna-os/escape-hatch/blob/[0-9a-f]{40}/')
        for claim in claims:
            self.assertTrue("<strong>Unproven" in claim or proof.search(claim), claim)

    def claim(self, start):
        claims = claims_in(os_section("windows"))
        found = [c for c in claims if c.startswith(start)]
        self.assertEqual(len(found), 1, start)
        return found[0]

    def steps(self, heading):
        section = os_section("windows").split(f"<h2>{heading}</h2>")[1]
        return re.findall(r"<li[^>]*>(.+?)</li>", section.split("</ol>")[0], re.S)

    def test_passing_run_is_named_and_linked_where_it_is_the_proof(self):
        for start in ("<b>Files</b>", "<b>Password", "<b>Wi-Fi", "<b>Wallpaper", "<b>Browser", "<b>Apps"):
            claim = self.claim(start)
            self.assertIn("Proven in a virtual machine", claim, start)
            self.assertIn("windows/docs/e2e-coverage.md", claim, start)
        page = os_section("windows")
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
        item = next(i for i in re.findall(r"<label>(.+?)</label>", os_section("windows"), re.S)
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
        page = os_section("windows")
        for word in ("Files", "Password", "Wi-Fi", "Wallpaper", "Browser", "Apps", "Dotfiles",
                     "Back up before", "Go back", "Remove the new desktop", "Print this page"):
            self.assertIn(word, page)
        self.assertIn("@media print", (ROOT / "site" / "style.css").read_text())


class SwitchPageCase(unittest.TestCase):
    """Rules shared by the Mac and Linux sections."""

    def assert_linked(self, os_id):
        for name in ("index.html", "start.html"):
            self.assertIn(f'href="switch.html#{os_id}"', (ROOT / "site" / name).read_text(), name)
        self.assertIn(f'href: "switch.html#{os_id}"', APP)
        self.assertIn(f'href="#{os_id}"', SWITCH)

    def assert_proof_or_unproven(self, os_id):
        claims = claims_in(os_section(os_id))
        self.assertGreaterEqual(len(claims), 10)
        for claim in claims:
            self.assertTrue("<strong>Unproven" in claim or PROOF.search(claim), claim)

    def assert_covers(self, os_id):
        section = os_section(os_id)
        for word in ("Files", "Password", "Wi-Fi", "Wallpaper", "Browser", "Apps", "Dotfiles",
                     "Back up before", "Go back", "Remove", "Print this page", 'class="checklist"'):
            self.assertIn(word, section)

    def claim(self, os_id, needle):
        found = [c for c in claims_in(os_section(os_id)) if needle in c]
        self.assertTrue(found, needle)
        return " ".join(found)


class FromMacPage(SwitchPageCase):
    def test_linked(self):
        self.assert_linked("mac")

    def test_claims_have_proof_or_say_unproven(self):
        self.assert_proof_or_unproven("mac")

    def test_covers_state_backup_go_back_and_prints(self):
        self.assert_covers("mac")
        self.assertIn("Time Machine", os_section("mac"))

    def test_usb_stick_does_not_start_apple_silicon(self):
        self.assertIn("do not start on a Mac with Apple silicon", os_section("mac"))
        self.assertIn("<strong>Unproven", self.claim("mac", "Intel Mac"))
        start = (ROOT / "site" / "start.html").read_text()
        self.assertNotIn("every desktop on a Mac, need a USB stick you can erase: Escape Hatch writes it, "
                         "and you start the computer", start)
        self.assertIn("does not start on a Mac with Apple silicon", start)

    def test_beside_macos_is_unproven_and_nothing_carries_over(self):
        self.assertIn("<strong>Unproven", self.claim("mac", "M1"))
        self.assertIn("Nothing is carried across", os_section("mac"))
        self.assertIn("https://github.com/tuna-os/escape-hatch/issues/141", os_section("mac"))
        self.assertNotIn("Proven in a virtual machine (", os_section("mac"))

    def test_go_back_and_remove_warn_to_copy_linux_files_first(self):
        for needle in ("Restoring or reinstalling macOS", "Removing the Linux partitions"):
            self.assertIn("Copy anything you made in Linux first", self.claim("mac", needle))


class FromLinuxPage(SwitchPageCase):
    def test_linked(self):
        self.assert_linked("linux")

    def test_claims_have_proof_or_say_unproven(self):
        self.assert_proof_or_unproven("linux")

    def test_covers_state_backup_go_back_and_prints(self):
        self.assert_covers("linux")

    def test_proven_moves_are_named_with_their_runs(self):
        section = os_section("linux")
        for needle in ("52837887212", "52837909269", "52837930881", "bonito:gnome",
                       "bluefin:stable", "dakota:stable", "Fedora Workstation"):
            self.assertIn(needle, section)

    def test_composefs_route_has_no_proven_way_back_without_the_new_system(self):
        claim = self.claim("linux", "does not start")
        self.assertIn("no proven way back", claim)
        self.assertIn("<strong>Unproven", claim)
        self.assertIn("<strong>not</strong> in the new boot menu", os_section("linux"))

    def test_go_back_warns_that_later_files_are_missing(self):
        for start in ("From a package-based system:", "From ostree to composefs:",
                      "From ostree to composefs, if", "Other moves:", "After a USB installer"):
            claim = self.claim("linux", f"<b>{start}")
            self.assertRegex(claim, r"[Cc]opy [^.]*(first|before)", start)
        for start in ("From ostree to composefs:", "From ostree to composefs, if"):
            claim = self.claim("linux", f"<b>{start}")
            self.assertIn("are not in the old system", claim, start)
            self.assertIn("bootc-migrate/README.md", claim, start)
        start_page = (ROOT / "site" / "start.html").read_text()
        self.assertIn("files you make after the move may not be in the old system", start_page)

    def test_files_left_behind_are_named_and_backed_up(self):
        files = self.claim("linux", "<b>Files:</b>")
        for needle in ("separate copy", "<code>/srv</code>", "database",
                       "bootc-migrate/README.md#coming-from-a-regular-non-bootc-install"):
            self.assertIn(needle, files)
        backup = os_section("linux").split("<h2>Back up before")[1].split("</ul>")[0]
        for needle in ("<code>/srv</code>", "database"):
            self.assertIn(needle, backup)
        self.assertIn("also missing if you go back", self.claim("linux", "<b>Wallpaper"))

    def test_printed_firmware_step_says_what_to_pick(self):
        claim = self.claim("linux", "does not start")
        for needle in ("F12", "F8", "Esc", "<strong>Fedora</strong>", "original entry", "______",
                       "bootc-migrate/README.md#manual-firmware-recovery"):
            self.assertIn(needle, claim)

    def test_remove_says_what_is_lost_and_where_there_is_no_button(self):
        claim = self.claim("linux", "Remove the Previous System")
        for needle in ("no Remove button", "linux/README.md", "<code>/srv</code>", "database"):
            self.assertIn(needle, claim)
        self.assertNotIn("After other moves", claim)

    def test_start_page_promises_are_route_specific(self):
        start = (ROOT / "site" / "start.html").read_text()
        self.assertNotIn("your home folder carries over", start)
        self.assertNotIn('On Linux, pick "Previous system" on the menu when the computer starts.', start)
        self.assertEqual(start.count('href="switch.html#linux"'), 2)


if __name__ == "__main__":
    unittest.main()
