"""Screenshots of each starting system's section of switch.html, in a real Chrome.

Each section is captured whole, from its heading to the next system's, on a
desktop, on a phone and as printed, for a person to look at. The test itself
only checks that the page fits its width, keeps checklist text beside its
checkboxes, shows the three headings and prints without the top bar and footer.

Skipped and required as in test_browser_retry.py. Screenshots go to
BROWSER_SCREENSHOTS.
"""
import base64
import functools
import http.server
import math
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

import test_browser_retry as retry
from test_site_verify import APP

SYSTEMS = ("windows", "mac", "linux")
# Name: CSS width, CSS height, phone, media. 794px is the width of an A4 sheet.
VIEWS = {"desktop": (1280, 1000, False, "screen"),
         "phone": (390, 844, True, "screen"),
         "print": (794, 1123, False, "print")}
PART = 1600  # CSS px; a taller image is hard to read
OVERLAP = 40  # CSS px; so a line cut at the end of one part is whole in the next
# Checklist items with a line of text that starts under the checkbox, not beside it.
UNDER_BOX = """
return [...document.querySelectorAll(".checklist label")].filter(label => {
  const box = label.querySelector("input"), text = document.createRange();
  text.setStartAfter(box);
  text.setEndAfter(label.lastChild);
  return [...text.getClientRects()].some(r => r.left < box.getBoundingClientRect().right);
}).map(label => label.textContent.trim())
"""


class BeforeYouSwitch(unittest.TestCase):
    start = retry.MissingApp.start

    @classmethod
    def setUpClass(cls):
        if retry.webdriver is None:
            if retry.REQUIRED:
                raise RuntimeError("Selenium is not installed; see tests/requirements-browser.txt")
            raise unittest.SkipTest("needs Selenium")
        if not retry.REQUIRED:
            # Use a browser that is here already; never download one.
            os.environ.setdefault("SE_OFFLINE", "true")
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        site = Path(tmp.name) / "site"
        shutil.copytree(APP.parent, site)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                                 functools.partial(retry.Quiet, directory=str(site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.url = "http://127.0.0.1:%d/switch.html" % server.server_address[1]
        cls.shots = Path(os.environ.get("BROWSER_SCREENSHOTS") or Path(tmp.name) / "shots")
        cls.shots.mkdir(parents=True, exist_ok=True)

    def capture(self, driver, width, top, bottom, name):
        parts = math.ceil((bottom - top) / PART)
        height = (bottom - top) / parts
        for part in range(parts):
            start = max(top, top + part * height - OVERLAP)
            clip = {"x": 0, "y": start, "width": width, "height": top + (part + 1) * height - start, "scale": 1}
            image = driver.execute_cdp_cmd("Page.captureScreenshot",
                                           {"clip": clip, "captureBeyondViewport": True})
            (self.shots / ("%s-%d.png" % (name, part + 1))).write_bytes(base64.b64decode(image["data"]))

    def test_each_section(self):
        driver = self.start(retry.chrome)
        for view, (width, height, phone, media) in VIEWS.items():
            with self.subTest(view):
                driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",
                                       {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": phone})
                driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": media})
                driver.get(self.url)
                # The set width, not innerWidth: a phone widens that to fit what overflows.
                self.assertLessEqual(driver.execute_script("return document.documentElement.scrollWidth"), width)
                self.assertEqual(driver.execute_script(UNDER_BOX), [])
                for system in SYSTEMS:
                    heading = driver.find_element(retry.By.CSS_SELECTOR, "#%s h2" % system)
                    self.assertTrue(heading.is_displayed(), system)
                if media == "print":
                    for css in (".topbar", ".sitefoot"):
                        self.assertFalse(driver.find_element(retry.By.CSS_SELECTOR, css).is_displayed(), css)
                # Where each section starts, then where the last one ends.
                edges = driver.execute_script(
                    "return arguments[0].map(id => document.getElementById(id).getBoundingClientRect().top + scrollY)"
                    ".concat(document.getElementById('main').getBoundingClientRect().bottom + scrollY)",
                    list(SYSTEMS))
                for system, top, bottom in zip(SYSTEMS, edges, edges[1:], strict=False):
                    self.capture(driver, width, top, bottom, "switch-%s-%s" % (system, view))


if __name__ == "__main__":
    unittest.main()
