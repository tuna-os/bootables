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
const nav = { userAgent: job.userAgent || "", platform: "" };
const fetch = url => Promise.resolve({ ok: true, json: () => Promise.resolve(
  url.indexOf("catalog") >= 0 ? { entries: job.entries } : { gates: job.gates }) });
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
setTimeout(() => {
  for (const [name, value] of job.choose) choose(name, value);
  if (job.tickAll) all(root, n => n.attrs.name === "backup").forEach(i => { i.checked = true; i.on.change(); });
  console.log(JSON.stringify({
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
GOOD = {**ENTRY, "id": "good", "name": "Good Desktop", "escapeHatch": {
    "available": True, "link": STICK, "migrateLink": MIGRATE, "migratePlatforms": ["windows", "linux"]}}
BOTH = {**GOOD, "architectures": ["amd64", "arm64"]}
GATE = {"id": "good", "os": "windows", "path": "keep", "arch": ["amd64"], "graphics": ["other"],
        "minFreeGB": 50, "why": "It looks like Windows.", "evidence": "https://example.org/test-report"}


def answers(os="windows", arch="amd64", graphics="other", disk="100"):
    return [["os", os], ["arch", arch], ["graphics", graphics], ["disk", disk]]


@unittest.skipUnless(shutil.which("node"), "needs Node")
class Picker(unittest.TestCase):
    def run_picker(self, choose, gates=(GATE,), entries=(GOOD,), **extra):
        job = {"choose": choose, "gates": list(gates), "entries": list(entries), **extra}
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
        reasons = {"untested": "has yet been tested", "hardware": "processor, graphics card and free space",
                   "unavailable": "cannot recommend it right now"}
        self.assertEqual([k for k, v in reasons.items() if v in page["text"]], [reason], page["text"])

    def test_nothing_is_recommended_before_every_question_is_answered(self):
        self.assertNotIn("Good Desktop", self.run_picker(answers()[:3])["text"])

    def test_safe_result_says_why_and_offers_only_gated_paths(self):
        page = self.run_picker(answers())
        self.assertIn("Good Desktop", page["text"])
        self.assertIn("It looks like Windows.", page["text"])
        self.assertIn(GATE["evidence"], page["links"])
        self.assertEqual(page["paths"], ["keep"])

    def test_install_step_waits_for_the_backup_checklist(self):
        chosen = answers() + [["path", "keep"]]
        self.assertNotIn(MIGRATE, self.run_picker(chosen)["links"])
        page = self.run_picker(chosen, tickAll=True)
        self.assertIn(MIGRATE, page["links"])
        self.assertNotIn(STICK, page["links"])
        self.assertTrue([h for h in page["links"] if h.endswith(".msi")], page["links"])

    def test_changing_an_answer_forgets_the_chosen_path(self):
        page = self.run_picker(answers() + [["path", "keep"], ["disk", "50"]], tickAll=True)
        self.assertNotIn(MIGRATE, page["links"])

    def test_no_safe_option_for_each_starting_system(self):
        for os in ("windows", "macos", "linux"):
            with self.subTest(os):
                page = self.run_picker(answers(os=os), gates=())
                self.assertNoSafeOption(page)
                self.assertReason(page, "untested")

    def test_evidence_for_one_system_says_nothing_about_another(self):
        for os in ("macos", "linux"):
            with self.subTest(os):
                page = self.run_picker(answers(os=os))
                self.assertNoSafeOption(page)
                self.assertReason(page, "untested")

    def test_hardware_outside_the_evidence(self):
        for name, choose in (("arm", answers(arch="arm64")), ("unknown processor", answers(arch="unsure")),
                             ("nvidia", answers(graphics="nvidia")), ("unknown graphics", answers(graphics="unsure")),
                             ("small disk", answers(disk="0"))):
            with self.subTest(name):
                page = self.run_picker(choose)
                self.assertNoSafeOption(page)
                self.assertReason(page, "hardware")

    def test_unsafe_desktop_is_never_recommended(self):
        for name, change in (("experimental", {"experimental": True}), ("stale", {"stale": True}),
                             ("hidden", {"hidden": True}), ("failing", {"check": {"ok": False}}),
                             ("pre-alpha", {"summary": "A pre-alpha desktop."})):
            with self.subTest(name):
                page = self.run_picker(answers(), entries=({**GOOD, **change},))
                self.assertNoSafeOption(page)
                self.assertReason(page, "unavailable")

    def test_a_tested_desktop_missing_from_the_catalog_is_not_blamed_on_the_hardware(self):
        page = self.run_picker(answers(), entries=())
        self.assertNoSafeOption(page)
        self.assertReason(page, "unavailable")

    def test_gate_without_evidence_or_working_button_is_ignored(self):
        for name, reason, gate, entry in (
                ("no evidence", "untested", {**GATE, "evidence": ""}, GOOD),
                ("no reason", "untested", {**GATE, "why": ""}, GOOD),
                ("no disk figure", "untested", {k: v for k, v in GATE.items() if k != "minFreeGB"}, GOOD),
                ("no move", "unavailable", GATE, {**GOOD, "escapeHatch": {"available": True, "link": STICK}}),
                ("replace without installer", "unavailable", {**GATE, "path": "replace"},
                 {**GOOD, "escapeHatch": {"available": True, "link": "tunaos-media-writer://build?bootables=o%2Fx"}})):
            with self.subTest(name):
                page = self.run_picker(answers(), gates=(gate,), entries=(entry,))
                self.assertNoSafeOption(page)
                self.assertReason(page, reason)

    def test_windows_move_is_only_for_intel_and_amd(self):
        page = self.run_picker(answers(arch="arm64"), gates=({**GATE, "arch": ["amd64", "arm64"]},), entries=(BOTH,))
        self.assertNoSafeOption(page)
        self.assertReason(page, "unavailable")

    def test_stick_built_for_another_processor_is_not_offered(self):
        for arch, other in (("arm64", "amd64"), ("amd64", "arm64")):
            for os, path in (("windows", "try"), ("macos", "replace")):
                with self.subTest(f"{os} {path} {arch}"):
                    link = f"tunaos-media-writer://build?target=x%3Agnome%3Alinux%2F{other}"
                    entry = {**BOTH, "escapeHatch": {"available": True, "link": link}}
                    gate = {**GATE, "os": os, "path": path, "arch": [arch]}
                    page = self.run_picker(answers(os=os, arch=arch), gates=(gate,), entries=(entry,))
                    self.assertNoSafeOption(page)
                    self.assertReason(page, "unavailable")

    def test_download_matches_the_picked_processor_not_this_computer(self):
        gate = {**GATE, "os": "linux", "arch": ["amd64", "arm64"]}
        for arch, file, here in (("amd64", "x86_64", "aarch64"), ("arm64", "aarch64", "x86_64")):
            with self.subTest(arch):
                page = self.run_picker(answers(os="linux", arch=arch) + [["path", "keep"]], gates=(gate,),
                                       entries=(BOTH,), tickAll=True, userAgent=f"X11; Linux {here}")
                self.assertEqual([h.rsplit("/", 1)[1] for h in page["links"] if h.endswith(".flatpak")],
                                 [f"TunaOS-Media-Writer-Linux-{file}.flatpak"])

    def test_wording_follows_the_chosen_path_not_the_stick(self):
        for os in ("windows", "macos", "linux"):
            for path, label, heading in (("try", "Make a USB stick", "Make the USB stick"),
                                         ("replace", "Write a USB installer", "Install")):
                with self.subTest(f"{os} {path}"):
                    gate = {**GATE, "os": os, "path": path}
                    page = self.run_picker(answers(os=os) + [["path", path]], gates=(gate,), tickAll=True)
                    self.assertIn([STICK, label], page["buttons"])
                    self.assertIn(heading, page["headings"])
                    self.assertEqual("Install" in page["headings"], path == "replace")
                    self.assertEqual("do not run an installer" in page["text"], path == "try")

    def test_shipped_data_is_well_formed_and_the_front_page_loads_the_picker(self):
        for gate in json.loads((SITE / "newcomer-safe.json").read_text())["gates"]:
            self.assertIn(gate["os"], ("windows", "macos", "linux"))
            self.assertIn(gate["path"], ("try", "keep", "replace"))
            self.assertTrue(gate["evidence"].startswith("https://"))
        index = (SITE / "index.html").read_text()
        for needle in ('id="picker"', 'src="picker.js"', "Bootables.picker()"):
            self.assertIn(needle, index)


if __name__ == "__main__":
    unittest.main()
