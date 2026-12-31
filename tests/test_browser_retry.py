"""A click on an app link with no Escape Hatch, in a real Chrome and Firefox.

Each browser starts with a new, empty profile, so nothing handles
tunaos-media-writer://. The test clicks as a person does and blocks nothing:
the page must stay where it is and show what to do next.

Skipped where Selenium or a browser is missing, unless BROWSER_TESTS=required
(the pull request check), where that is a failure. Screenshots go to
BROWSER_SCREENSHOTS. Safari is not covered.
"""
import functools
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from test_site_picker import MIGRATE, PLAIN, RECORD, answers
from test_site_verify import APP

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
except ImportError:
    webdriver = None

REQUIRED = os.environ.get("BROWSER_TESTS") == "required"
STICK = "tunaos-media-writer://build?target=x"
# Both browsers here run on Linux, so the listing and the records are for Linux.
ENTRY = {**PLAIN, "escapeHatch": {"available": True, "link": STICK, "migrateLink": MIGRATE,
                                  "migratePlatforms": ["linux"]},
         "gating": [{**RECORD, "startingOS": "linux"}]}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def chrome(profile):
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--window-size=1280,1000")
    options.add_argument("--user-data-dir=" + profile)
    return webdriver.Chrome(options=options)


def firefox(profile):
    options = webdriver.FirefoxOptions()
    options.add_argument("-headless")
    options.add_argument("-profile")
    options.add_argument(profile)
    driver = webdriver.Firefox(options=options)
    driver.set_window_size(1280, 1000)
    return driver


class Browser(unittest.TestCase):
    """A copy of the site, served with `entries` as its catalog, for a real browser."""
    entries = [ENTRY]

    @classmethod
    def setUpClass(cls):
        if webdriver is None:
            if REQUIRED:
                raise RuntimeError("Selenium is not installed; see tests/requirements-browser.txt")
            raise unittest.SkipTest("needs Selenium")
        if not REQUIRED:
            # Use a browser that is here already; never download one.
            os.environ.setdefault("SE_OFFLINE", "true")
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        site = Path(tmp.name) / "site"
        shutil.copytree(APP.parent, site)
        (site / "v1").mkdir()
        (site / "v1" / "catalog.json").write_text(json.dumps({"entries": cls.entries, "systems": []}))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.base = "http://127.0.0.1:%d/" % server.server_address[1]
        cls.shots = Path(os.environ.get("BROWSER_SCREENSHOTS") or Path(tmp.name) / "shots")
        cls.shots.mkdir(parents=True, exist_ok=True)

    def start(self, browser):
        profile = tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        try:
            driver = browser(profile.name)
        except Exception as error:
            if REQUIRED:
                raise
            self.skipTest("cannot start %s: %s" % (browser.__name__, error))
        self.addCleanup(driver.quit)  # runs before the profile is removed
        return driver

    def find(self, driver, css):
        return WebDriverWait(driver, 20).until(lambda d: d.find_element(By.CSS_SELECTOR, css))

    def press(self, driver, css):
        element = self.find(driver, css)
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", element)
        element.click()
        return element


class MissingApp(Browser):
    def check(self, driver, link, name):
        url = driver.current_url
        href = link.get_attribute("href")
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", link)
        link.click()
        time.sleep(3)  # long enough for a browser to leave for an error page
        driver.save_screenshot(str(self.shots / (name + ".png")))
        self.assertEqual(driver.current_url, url)
        self.assertEqual(len(driver.window_handles), 1)
        blocks = [b for b in driver.find_elements(By.CSS_SELECTOR, ".ehretry") if b.is_displayed() and b.text]
        self.assertEqual(len(blocks), 1)
        self.assertIn("Nothing happened?", blocks[0].text)
        for wanted in (href, self.base + "trust.html"):
            found = [a for a in blocks[0].find_elements(By.TAG_NAME, "a") if a.get_attribute("href") == wanted]
            self.assertEqual(len(found), 1, wanted)
            self.assertTrue(found[0].is_displayed(), wanted)
        # Show the steps themselves in the screenshot.
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", blocks[0])
        driver.save_screenshot(str(self.shots / (name + ".png")))

    def test_a_listing_link(self):
        for browser in (chrome, firefox):
            with self.subTest(browser.__name__):
                driver = self.start(browser)
                driver.get(self.base + "image.html?id=" + ENTRY["id"])
                link = self.find(driver, "a.install[href^='tunaos-media-writer:']")
                self.check(driver, link, browser.__name__ + "-listing")

    def test_the_picker_button(self):
        for browser in (chrome, firefox):
            with self.subTest(browser.__name__):
                driver = self.start(browser)
                driver.get(self.base)
                for name, value in answers(os="linux") + [["path", "keep"]]:
                    self.press(driver, "#picker input[name='%s'][value='%s']" % (name, value))
                for box in driver.find_elements(By.CSS_SELECTOR, "#picker input[name='backup']"):
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", box)
                    box.click()
                link = self.find(driver, "#picker a.btn[href^='tunaos-media-writer:']")
                self.check(driver, link, browser.__name__ + "-picker")


if __name__ == "__main__":
    unittest.main()
