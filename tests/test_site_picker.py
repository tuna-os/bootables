"""The front-door picker never recommends a desktop without newcomer-safe evidence.

Runs site/picker.js in Node with a tiny stand-in page; skipped where Node is missing.
"""
import json
import shutil
import subprocess
import unittest

from test_site_verify import APP, ENTRY

SITE = APP.parent

RUN = r"""
const [app, picker, job] = JSON.parse(require("fs").readFileSync(0, "utf8"));
function node(tag) {
  const n = { tag, attrs: {}, kids: [], on: {}, style: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute(k, v) { n.attrs[k] = String(v); }, getAttribute(k) { return n.attrs[k]; },
    removeAttribute(k) { delete n.attrs[k]; }, addEventListener(k, f) { n.on[k] = f; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    appendChild(c) { n.kids.push(c); return c; },
    get textContent() { return n.kids.map(c => typeof c === "string" ? c : c.textContent).join(" "); },
    set textContent(v) { n.kids = v ? [String(v)] : []; } };
  return n;
}
const root = node("div");
const doc = { documentElement: node("html"), body: node("body"), createElement: node,
  createTextNode: t => String(t), getElementById: i => i === "picker" ? root : null,
  addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; } };
const win = { document: doc };
const sent = [];
if (job.funnel) win.Funnel = { send: (...args) => sent.push(args) };
const nav = { userAgent: job.userAgent || "", platform: "" };
const fetch = url => Promise.resolve({ ok: true, json: () => Promise.resolve(
  { entries: job.entries }) });
for (const src of [app, picker]) new Function("window", "document", "navigator", "fetch", src)(win, doc, nav, fetch);
function all(n, test, out = []) {
  if (typeof n === "string") return out;
  if (test(n)) out.push(n);
  n.kids.forEach(k => all(k, test, out));
  return out;
}
function choose(name, value) {
  const i = all(root, n => n.tag === "input" && n.attrs.name === name && n.attrs.value === value)[0];
  if (!i) throw new Error("no input " + name + "=" + value);
  i.checked = true;
  i.on.change();
}
win.Bootables.picker();
// Answers given before the catalog has loaded.
for (const [name, value] of job.early || []) choose(name, value);
setTimeout(() => {
  for (const [name, value] of job.choose) choose(name, value);
  if (job.tickAll) all(root, n => n.attrs.name === "backup").forEach(i => { i.checked = true; i.on.change(); });
  const slots = () => all(root, n => n.className === "ehretry");
  let click = null;
  if (job.click) {
    const a = all(root, n => n.tag === "a" && n.className === "btn")[0];
    let prevented = false;
    const ev = { preventDefault() { prevented = true; } };
    a.on.click(ev);
    a.on.click(ev);
    // The status region must sit right after the button.
    const next = all(root, p => p.kids.includes(a)).map(p => p.kids[p.kids.indexOf(a) + 1])[0];
    click = { href: a.attrs.href, prevented, next: next && next.attrs.role, slots: slots().length,
      text: next && next.textContent, links: next && all(next, n => n.tag === "a").map(n => n.attrs.href),
      titles: next && all(next, n => n.tag === "strong" && n.textContent === "Nothing happened?").length };
    for (const [name, value] of job.then || []) choose(name, value);
  }
  console.log(JSON.stringify({
    sent,
    click, filled: slots().filter(s => s.kids.length).length,
    text: root.textContent,
    links: all(root, n => n.tag === "a").map(n => n.attrs.href),
    paths: all(root, n => n.attrs.name === "path").map(n => n.attrs.value),
    buttons: all(root, n => n.tag === "a").map(n => [n.attrs.href, n.textContent]),
    headings: all(root, n => n.tag === "h2").map(n => n.textContent)
  }));
}, 20);
"""

MIGRATE = "tunaos-media-writer://migrate?image=x"
STICK = "tunaos-media-writer://build?target=x"
EVIDENCE = "https://example.org/test-report"
RECORD = {"startingOS": "windows", "path": "keep", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
          "minRamGiB": 8, "minDiskGiB": 40, "minEspMiB": 260, "newcomerSafe": True,
          "evidence": {"url": EVIDENCE, "runId": "1", "installer": "Escape Hatch 1.0", "date": "2026-12-01"}}
PLAIN = {**ENTRY, "id": "good", "name": "Good Desktop", "summary": "It looks like Windows.", "escapeHatch": {
    "available": True, "link": STICK, "migrateLink": MIGRATE, "migratePlatforms": ["windows", "linux"]}}


def gated(*records, **changes):
    return {**PLAIN, "gating": list(records), **changes}


GOOD = gated(RECORD)


def answers(os="windows", arch="amd64", graphics="intel", ram="8", disk="100", secure="on"):
    return [["os", os], ["arch", arch], ["graphics", graphics], ["ram", ram], ["disk", disk], ["secureBoot", secure]]


@unittest.skipUnless(shutil.which("node"), "needs Node")
class Picker(unittest.TestCase):
    def run_picker(self, choose, entries=(GOOD,), **extra):
        job = {"choose": choose, "entries": list(entries), **extra}
        out = subprocess.run(["node", "-e", RUN], capture_output=True, text=True, timeout=30,
                             input=json.dumps([APP.read_text(), (SITE / "picker.js").read_text(), job]))
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def assertNoSafeOption(self, page):
        self.assertIn("cannot recommend a desktop", page["text"])
        self.assertNotIn("Good Desktop", page["text"])
        self.assertEqual(page["paths"], [])
        self.assertFalse([h for h in page["links"] if h.startswith(("tunaos-", "image.html"))])
        self.assertIn("https://www.virtualbox.org/", page["links"])

    def assertReason(self, page, reason):
        reasons = {"untested": "has yet been tested", "hardware": "processor, graphics, memory, free space and Secure Boot",
                   "unavailable": "cannot recommend it right now"}
        self.assertEqual([k for k, v in reasons.items() if v in page["text"]], [reason], page["text"])

    def test_nothing_is_recommended_before_every_question_is_answered(self):
        self.assertNotIn("Good Desktop", self.run_picker(answers()[:5])["text"])

    def test_safe_result_says_why_and_offers_only_tested_paths(self):
        page = self.run_picker(answers())
        self.assertIn("Good Desktop", page["text"])
        self.assertIn("It looks like Windows.", page["text"])
        self.assertIn("with Intel graphics", page["text"])
        self.assertIn("at least 260 MiB", page["text"])
        self.assertIn(EVIDENCE, page["links"])
        self.assertEqual(page["paths"], ["keep"])

    def test_a_rebuilt_image_is_not_called_tested_on_hardware(self):
        page = self.run_picker(answers(), entries=(gated({**RECORD, "bootedDigest": "sha256:" + "b" * 64}),))
        self.assertIn("an earlier build was tested on real hardware", page["text"])
        self.assertIn("current build was only booted in a virtual machine", page["text"])
        self.assertNotIn("earlier build", self.run_picker(answers())["text"])

    def test_install_step_waits_for_the_backup_checklist(self):
        chosen = answers() + [["path", "keep"]]
        self.assertNotIn(MIGRATE, self.run_picker(chosen)["links"])
        page = self.run_picker(chosen, tickAll=True)
        self.assertIn(MIGRATE, page["links"])
        self.assertNotIn(STICK, page["links"])
        self.assertIn("trust.html", page["links"])
        self.assertTrue([h for h in page["links"] if h.endswith(".msi")], page["links"])

    def test_changing_an_answer_forgets_the_chosen_path(self):
        page = self.run_picker(answers() + [["path", "keep"], ["disk", "50"]], tickAll=True)
        self.assertNotIn(MIGRATE, page["links"])

    def test_no_safe_option_for_each_starting_system(self):
        for os in ("windows", "macos", "linux"):
            with self.subTest(os):
                page = self.run_picker(answers(os=os), entries=(PLAIN,))
                self.assertNoSafeOption(page)
                self.assertReason(page, "untested")

    def test_evidence_for_one_system_says_nothing_about_another(self):
        for os in ("macos", "linux"):
            with self.subTest(os):
                page = self.run_picker(answers(os=os))
                self.assertNoSafeOption(page)
                self.assertReason(page, "untested")

    def test_a_record_that_is_not_a_complete_safe_claim_is_ignored(self):
        for name, change in (("not claimed", {"newcomerSafe": False}), ("no evidence", {"evidence": None}),
                             ("no memory figure", {"minRamGiB": None}), ("no disk figure", {"minDiskGiB": None}),
                             ("no partition figure", {"minEspMiB": None})):
            with self.subTest(name):
                page = self.run_picker(answers(), entries=(gated({**RECORD, **change}),))
                self.assertNoSafeOption(page)
                self.assertReason(page, "untested")

    def test_hardware_outside_the_evidence(self):
        for name, choose in (("arm", answers(arch="arm64")), ("unknown processor", answers(arch="unsure")),
                             ("nvidia", answers(graphics="nvidia")), ("amd", answers(graphics="amd")),
                             ("unknown graphics", answers(graphics="unsure")), ("little memory", answers(ram="4")),
                             ("small disk", answers(disk="0")), ("secure boot off", answers(secure="off")),
                             ("unknown secure boot", answers(secure="unsure"))):
            with self.subTest(name):
                page = self.run_picker(choose)
                self.assertNoSafeOption(page)
                self.assertReason(page, "hardware")

    def test_disk_sizes_are_compared_in_the_same_unit(self):
        # 50 GB is less than 50 GiB.
        page = self.run_picker(answers(disk="50"), entries=(gated({**RECORD, "minDiskGiB": 50}),))
        self.assertNoSafeOption(page)
        self.assertReason(page, "hardware")

    def test_not_sure_is_answered_when_every_possibility_was_tested(self):
        records = [{**RECORD, "gpu": gpu, "secureBoot": boot}
                   for gpu in ("intel", "amd", "nvidia") for boot in (True, False)]
        choose = answers(graphics="unsure", secure="unsure")
        self.assertEqual(self.run_picker(choose, entries=(gated(*records),))["paths"], ["keep"])
        for missing in range(len(records)):
            with self.subTest(missing=records[missing]):
                page = self.run_picker(choose, entries=(gated(*records[:missing], *records[missing + 1:]),))
                self.assertNoSafeOption(page)

    def test_a_usb_record_is_the_try_path(self):
        entry = gated({**RECORD, "path": "usb"})
        self.assertEqual(self.run_picker(answers(disk="0"), entries=(entry,))["paths"], ["try"])

    def test_the_recommended_listing_comes_first(self):
        other = gated(RECORD, id="other", name="Other Desktop")
        page = self.run_picker(answers(), entries=(other, {**GOOD, "recommended": True}))
        self.assertIn("We recommend Good Desktop", page["text"])
        self.assertNotIn("Other Desktop", page["text"])

    def test_unsafe_desktop_is_never_recommended(self):
        for name, change in (("experimental", {"experimental": True}), ("stale", {"stale": True}),
                             ("hidden", {"hidden": True}), ("failing", {"check": {"ok": False}}),
                             ("pre-alpha", {"summary": "A pre-alpha desktop."})):
            with self.subTest(name):
                page = self.run_picker(answers(), entries=({**GOOD, **change},))
                self.assertNoSafeOption(page)
                self.assertReason(page, "unavailable")

    def test_a_tested_path_without_a_working_button_is_not_offered(self):
        for name, path, eh in (
                ("no move", "keep", {"available": True, "link": STICK}),
                ("replace without installer", "replace",
                 {"available": True, "link": "tunaos-media-writer://build?bootables=o%2Fx"})):
            with self.subTest(name):
                page = self.run_picker(answers(), entries=(gated({**RECORD, "path": path}, escapeHatch=eh),))
                self.assertNoSafeOption(page)
                self.assertReason(page, "unavailable")

    def test_windows_move_is_only_for_intel_and_amd(self):
        entry = gated({**RECORD, "architecture": "arm64"}, architectures=["amd64", "arm64"])
        page = self.run_picker(answers(arch="arm64"), entries=(entry,))
        self.assertNoSafeOption(page)
        self.assertReason(page, "unavailable")

    def test_windows_on_arm_gets_no_bootables_stick_but_linux_on_arm_does(self):
        link = "tunaos-media-writer://build?bootables=o%2Fx"
        for os in ("windows", "linux"):
            with self.subTest(os):
                entry = gated({**RECORD, "startingOS": os, "path": "try", "architecture": "arm64"},
                              architectures=["amd64", "arm64"], escapeHatch={"available": True, "link": link})
                chosen = answers(os=os, arch="arm64") + ([["path", "try"]] if os == "linux" else [])
                page = self.run_picker(chosen, entries=(entry,), tickAll=True)
                if os == "linux":
                    self.assertIn([link, "Make a USB stick"], page["buttons"])
                else:
                    self.assertNoSafeOption(page)
                    self.assertReason(page, "unavailable")

    def test_stick_built_for_another_processor_is_not_offered(self):
        for arch, other in (("arm64", "amd64"), ("amd64", "arm64")):
            for os, path in (("windows", "try"), ("macos", "replace")):
                with self.subTest(f"{os} {path} {arch}"):
                    link = f"tunaos-media-writer://build?target=x%3Agnome%3Alinux%2F{other}"
                    entry = gated({**RECORD, "startingOS": os, "path": path, "architecture": arch},
                                  architectures=["amd64", "arm64"], escapeHatch={"available": True, "link": link})
                    page = self.run_picker(answers(os=os, arch=arch), entries=(entry,))
                    self.assertNoSafeOption(page)
                    self.assertReason(page, "unavailable")

    def test_download_matches_the_picked_processor_not_this_computer(self):
        records = [{**RECORD, "startingOS": "linux", "architecture": arch} for arch in ("amd64", "arm64")]
        entry = gated(*records, architectures=["amd64", "arm64"])
        for arch, file, here in (("amd64", "x86_64", "aarch64"), ("arm64", "aarch64", "x86_64")):
            with self.subTest(arch):
                page = self.run_picker(answers(os="linux", arch=arch) + [["path", "keep"]], entries=(entry,),
                                       tickAll=True, userAgent=f"X11; Linux {here}")
                self.assertEqual([h.rsplit("/", 1)[1] for h in page["links"] if h.endswith(".flatpak")],
                                 [f"TunaOS-Media-Writer-Linux-{file}.flatpak"])

    def test_a_click_on_the_button_shows_how_to_get_the_app_for_the_answers(self):
        # The computer this page is open on differs from the one in the answers.
        for os, arch, file, here in (
                ("windows", "amd64", "Windows-x64.msi", "X11; Linux aarch64"),
                ("macos", "arm64", "macOS.dmg", "Windows NT 10.0"),
                ("linux", "amd64", "Linux-x86_64.flatpak", "X11; Linux aarch64"),
                ("linux", "arm64", "Linux-aarch64.flatpak", "Macintosh; Intel Mac OS X")):
            with self.subTest(f"{os} {arch}"):
                entry = gated({**RECORD, "startingOS": os, "path": "try", "architecture": arch},
                              architectures=["amd64", "arm64"], escapeHatch={"available": True, "link": "tunaos-media-writer://build?target=x"})
                click = self.run_picker(answers(os=os, arch=arch) + [["path", "try"]], entries=(entry,),
                                        tickAll=True, click=True, userAgent=here)["click"]
                self.assertFalse(click["prevented"], "the app must still open")
                self.assertEqual((click["next"], click["slots"], click["titles"]), ("status", 1, 1))
                self.assertEqual(click["links"], [
                    "https://github.com/tuna-os/escape-hatch/releases/latest/download/TunaOS-Media-Writer-" + file,
                    "trust.html", click["href"]])
                self.assertIn("open it once", click["text"])

    def test_the_retry_steps_do_not_outlive_the_choice_they_were_for(self):
        entry = gated(RECORD, {**RECORD, "path": "try"})
        chosen = answers() + [["path", "keep"]]
        for name, change in (("another path", [["path", "try"]]), ("another answer", [["ram", "16"]])):
            with self.subTest(name):
                page = self.run_picker(chosen, entries=(entry,), tickAll=True, click=True, then=change)
                self.assertEqual(page["click"]["titles"], 1)
                self.assertEqual(page["filled"], 0)

    def test_wording_follows_the_chosen_path_not_the_stick(self):
        for os in ("windows", "macos", "linux"):
            for path, label, heading in (("try", "Make a USB stick", "Make the USB stick"),
                                         ("replace", "Write a USB installer", "Install")):
                with self.subTest(f"{os} {path}"):
                    entry = gated({**RECORD, "startingOS": os, "path": path})
                    page = self.run_picker(answers(os=os) + [["path", path]], entries=(entry,), tickAll=True)
                    self.assertIn([STICK, label], page["buttons"])
                    self.assertIn(heading, page["headings"])
                    self.assertEqual("Install" in page["headings"], path == "replace")
                    self.assertEqual("do not run an installer" in page["text"], path == "try")

    def sent(self, choose, **extra):
        calls = self.run_picker(choose, funnel=True, **extra)["sent"]
        # The name of the step and nothing else: no answer, desktop or path.
        self.assertEqual([len(c) for c in calls], [1] * len(calls), calls)
        return [c[0] for c in calls]

    def test_the_first_answer_counts_a_start_and_no_more(self):
        self.assertEqual(self.sent([]), [])
        self.assertEqual(self.sent(answers()[:5] + [["os", "linux"]]), ["picker_start"])

    def test_a_recommendation_and_its_backup_list_are_counted_once(self):
        chosen = answers() + [["path", "keep"], ["disk", "50"], ["path", "keep"]]
        self.assertEqual(self.sent(chosen, tickAll=True),
                         ["picker_start", "picker_complete", "recommendation_shown", "backup_checklist_view"])

    def test_no_safe_option_is_counted_once(self):
        self.assertEqual(self.sent(answers(os="linux") + [["os", "macos"]]),
                         ["picker_start", "picker_complete", "recommendation_none"])

    def test_each_result_that_is_rendered_is_counted_once(self):
        chosen = answers() + [["ram", "4"], ["ram", "8"], ["ram", "4"]]
        self.assertEqual(self.sent(chosen),
                         ["picker_start", "picker_complete", "recommendation_shown", "recommendation_none"])

    def test_a_result_that_waits_for_the_catalog_is_counted(self):
        self.assertEqual(self.sent([], early=answers()),
                         ["picker_start", "picker_complete", "recommendation_shown"])

    def test_the_picker_works_without_the_counter(self):
        page = self.run_picker(answers() + [["path", "keep"]], tickAll=True)
        self.assertIn(MIGRATE, page["links"])
        self.assertEqual(page["sent"], [])

    def test_the_picker_says_what_is_counted(self):
        page = self.run_picker([])
        self.assertNotIn("sent anywhere", page["text"])
        self.assertIn("your answers stay in this browser", page["text"])
        self.assertIn("privacy.html", page["links"])

    def test_the_front_page_loads_the_picker(self):
        index = (SITE / "index.html").read_text()
        for needle in ('id="picker"', 'src="picker.js"', "Bootables.picker()"):
            self.assertIn(needle, index)


if __name__ == "__main__":
    unittest.main()
