"""ARM-only desktops on the site: said plainly, and never suggested to everyone.

The page part runs in Node with the stand-in page of test_site_verify, and is
skipped where Node is missing; CI's runners have it.
"""
import json
import shutil
import subprocess
import unittest

from test_site_verify import APP, ENTRY, PAGE

NOTE = "For ARM (arm64) computers only"
TEXT = PAGE.replace("console.log(JSON.stringify(codes));", "console.log(ids.detail.textContent);")


@unittest.skipUnless(shutil.which("node"), "needs Node")
class ArmOnly(unittest.TestCase):
    def page_text(self, archs):
        entry = {**ENTRY, "architectures": archs, "escapeHatch": {
            "available": True, "architectures": archs, "link": "tunaos-media-writer://build?bootables=o%2Fx"}}
        out = subprocess.run(["node", "-e", TEXT], input=json.dumps([APP.read_text(), entry]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_only_an_arm_only_listing_says_so(self):
        self.assertIn(NOTE, self.page_text(["arm64"]))
        self.assertNotIn(NOTE, self.page_text(["amd64"]))
        self.assertNotIn(NOTE, self.page_text(["amd64", "arm64"]))

    def test_arm_only_is_neither_featured_nor_suggested(self):
        app = APP.read_text()
        self.assertIn("newcomerSafe(e) && !armOnly(e)", app)
        self.assertIn('!armOnly(s) && ehInfo(s).mode !== "none"', app)


if __name__ == "__main__":
    unittest.main()
