"""A stick made from a Bootables listing or a custom image is not an installer.

Only a build?target= link (a TunaOS image) makes one (escape-hatch
helper/PROTOCOL.md). Renders image.html in Node; skipped where Node is missing.
"""
import json
import re
import shutil
import subprocess
import unittest

from test_site_verify import APP, ENTRY, PAGE

# The same stand-in page, but it prints every text on it, and apart from that
# the buttons, links and headings.
DUMP = PAGE[:PAGE.index("  const codes = [];")] + r"""
  const labels = [];
  let note = "", context = "";
  (function walk(n) { if (typeof n === "string") return;
    if (["a", "button", "h2"].includes(n.tag) || n.className === "ehtitle") labels.push(n.textContent);
    if (n.className === "note beforeinstall") note = n.textContent;
    if (n.className === "context") context = n.textContent;
    n.kids.forEach(walk); })(ids.detail);
  console.log(JSON.stringify({ labels, note, context, text: ids.detail.textContent }));
}, 20);
"""
MOVE = {"migrateLink": "tunaos-media-writer://migrate?image=x", "migratePlatforms": ["linux", "windows"]}
BOOTABLES = {"available": True, "link": "tunaos-media-writer://build?bootables=o%2Fx"}
CUSTOM = {"available": True, "imageRef": "ghcr.io/o/r@sha256:0", "signedBy": "o/r"}
TARGET = {"available": True, "link": "tunaos-media-writer://build?target=x"}
PROMISE = re.compile(r"USB install|writes? (a |an )?(USB )?installer", re.I)


@unittest.skipUnless(shutil.which("node"), "needs Node")
class StickWording(unittest.TestCase):
    def render(self, eh):
        out = subprocess.run(["node", "-e", DUMP], input=json.dumps([APP.read_text(), {**ENTRY, "escapeHatch": eh}]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_no_installer_without_a_target_link(self):
        for name, eh in (("bootables", BOOTABLES), ("custom", CUSTOM), ("move", {**BOOTABLES, **MOVE})):
            with self.subTest(name):
                page = self.render(eh)
                self.assertIsNone(PROMISE.search(page["text"]), page["text"])
                labels = [t for t in page["labels"] if "install" in t.lower()]
                # Only the move and a custom image really install, on this computer.
                if name != "bootables":
                    labels = [t for t in labels if t not in ("Install", "Install on this computer", "Install with Escape Hatch")]
                self.assertEqual(labels, [])

    def test_move_without_link_offers_no_stick(self):
        page = self.render({"available": False, **MOVE})
        offer = re.compile(r"(writes?|writing|make) (a )?USB|a USB stick to", re.I)
        self.assertIsNone(offer.search(page["text"]), page["text"])
        for part in ("note", "context"):
            self.assertNotIn("USB", page[part])

    def test_stick_warns_that_its_installer_can_replace_the_system(self):
        for name, eh in (("bootables", BOOTABLES), ("custom", CUSTOM), ("move", {**BOOTABLES, **MOVE})):
            with self.subTest(name):
                self.assertRegex(self.render(eh)["note"], r"(?i)\breplace\b")

    def test_custom_image_covers_its_install_on_this_computer(self):
        page = self.render(CUSTOM)
        self.assertRegex(page["note"], r"(?i)\brestarts\b")
        self.assertRegex(page["context"], r"(?i)\binstalls\b")
        self.assertEqual([t for t in page["labels"] if t.startswith("Try it")], [])

    def test_target_link_is_still_an_installer(self):
        self.assertRegex(self.render(TARGET)["text"], PROMISE)


if __name__ == "__main__":
    unittest.main()
