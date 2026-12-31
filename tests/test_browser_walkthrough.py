"""A first-time visitor on each starting system, from the front page to a result.

Chrome answers every question by clicking, at a desktop width and at a phone
width, and never visits the catalog. Skipped and required as in
test_browser_retry.py. Whole-page screenshots go to BROWSER_SCREENSHOTS.
The gating records here are test fixtures, not evidence about any desktop.
"""
import time
import unittest

import test_browser_retry as retry
from test_browser_retry import Browser, chrome
from test_site_picker import PLAIN, RECORD, answers

# Width, height and whether to emulate a phone.
SCREENS = {"desktop": (1280, 900, False), "mobile": (390, 844, True)}
# Each system takes a different path, so every one of them is walked.
ROUTES = {"windows": ("keep", "Install on this computer"),
          "macos": ("replace", "Write a USB installer"),
          "linux": ("try", "Make a USB stick")}
APP_LINKS = "a[href^='tunaos-media-writer:']"


class Walkthrough(Browser):
    def open(self, screen):
        driver = self.start(chrome)
        self.resize(driver, screen)
        return driver

    def resize(self, driver, screen, height=None):
        width, usual, mobile = SCREENS[screen]
        # A headless window cannot be as narrow as a phone; emulation can.
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height or usual, "deviceScaleFactor": 1, "mobile": mobile})

    def shoot(self, driver, screen, name):
        """Save the whole page, having checked that it is as wide as asked."""
        width = SCREENS[screen][0]
        self.assertEqual(driver.execute_script("return window.innerWidth"), width)
        self.assertLessEqual(driver.execute_script("return document.documentElement.scrollWidth"), width,
                             "the page scrolls sideways")
        driver.execute_script("window.scrollTo(0, 0)")
        self.resize(driver, screen, driver.execute_script("return document.documentElement.scrollHeight"))
        self.assertTrue(driver.save_screenshot(str(self.shots / ("walkthrough-%s-%s.png" % (name, screen)))))
        self.resize(driver, screen)

    def answer(self, driver, os):
        driver.get(self.base)
        for name, value in answers(os=os):
            self.press(driver, "#picker input[name='%s'][value='%s']" % (name, value))

    def headings(self, driver):
        return [h.text for h in driver.find_elements(retry.By.CSS_SELECTOR, "#picker h2")]


class NoGatingRecords(Walkthrough):
    """What the repository has today: no listing has a gating record."""
    entries = [PLAIN]

    def test_each_system_gets_an_honest_no(self):
        for screen in SCREENS:
            driver = self.open(screen)
            for os, start in (("windows", "Windows"), ("macos", "a Mac"), ("linux", "Linux")):
                with self.subTest(f"{os} {screen}"):
                    self.answer(driver, os)
                    retry.WebDriverWait(driver, 20).until(
                        lambda d: "We cannot recommend a desktop for your computer yet" in self.headings(d))
                    picker = driver.find_element(retry.By.ID, "picker")
                    self.assertIn(f"starting from {start}.", picker.text)
                    self.assertNotIn(PLAIN["name"], picker.text)
                    self.assertEqual(picker.find_elements(retry.By.CSS_SELECTOR, APP_LINKS), [])
                    self.assertEqual(picker.find_elements(retry.By.CSS_SELECTOR, "input[name='path']"), [])
                    self.assertEqual(driver.current_url, self.base)
                    self.shoot(driver, screen, os + "-none")


class FixtureRecords(Walkthrough):
    """One made-up record for each system, to walk the rest of the flow."""
    entries = [{**PLAIN, "gating": [{**RECORD, "startingOS": os, "path": path}
                                    for os, (path, _) in ROUTES.items()]},
               {**PLAIN, "id": "other", "name": "Other Desktop"}]

    def test_each_system_reaches_the_install_button(self):
        for screen in SCREENS:
            driver = self.open(screen)
            for os, (path, button) in ROUTES.items():
                with self.subTest(f"{os} {screen}"):
                    self.answer(driver, os)
                    self.find(driver, "#picker input[name='path']")
                    self.assertEqual([h for h in self.headings(driver) if h.startswith("We recommend")],
                                     ["We recommend " + PLAIN["name"]])
                    offered = driver.find_elements(retry.By.CSS_SELECTOR, "#picker input[name='path']")
                    self.assertEqual([i.get_attribute("value") for i in offered], [path])
                    # What a choice means reads under its name, not run into it.
                    name, meaning = driver.find_elements(retry.By.CSS_SELECTOR, "#picker input[name='path'] + span > *")[:2]
                    self.assertGreaterEqual(meaning.rect["y"], name.rect["y"] + name.rect["height"] - 1)
                    self.press(driver, "#picker input[name='path'][value='%s']" % path)
                    self.assertIn("Back up first", self.headings(driver))
                    boxes = driver.find_elements(retry.By.CSS_SELECTOR, "#picker input[name='backup']")
                    self.assertEqual(len(boxes), 3)
                    for box in boxes:
                        self.assertEqual(driver.find_elements(retry.By.CSS_SELECTOR, "#picker " + APP_LINKS), [],
                                         "the button must wait for the whole checklist")
                        driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", box)
                        box.click()
                    link = self.find(driver, "#picker a.btn" + APP_LINKS[1:])
                    self.assertTrue(link.is_displayed())
                    self.assertEqual(link.text, button)
                    self.assertEqual(driver.current_url, self.base)
                    self.shoot(driver, screen, os + "-" + path)


class CatalogTab(Walkthrough):
    def catalog_link(self, driver, css):
        link = self.find(driver, css + " a[data-nav='catalog']")
        retry.WebDriverWait(driver, 20).until(lambda d: link.is_displayed())
        self.assertEqual((link.text, link.get_attribute("href")), ("Catalog", self.base + "catalog.html"))

    def test_the_header_tab_on_a_desktop(self):
        driver = self.open("desktop")
        driver.get(self.base)
        self.catalog_link(driver, ".topnav")
        self.shoot(driver, "desktop", "header")

    def test_the_drawer_on_a_phone(self):
        driver = self.open("mobile")
        driver.get(self.base)
        self.press(driver, "[data-menu-toggle]")
        self.catalog_link(driver, "#drawer")
        drawer = driver.find_element(retry.By.ID, "drawer")
        retry.WebDriverWait(driver, 20).until(lambda d: drawer.value_of_css_property("opacity") == "1")
        time.sleep(0.5)  # the drawer is still sliding open
        self.shoot(driver, "mobile", "drawer")


if __name__ == "__main__":
    unittest.main()
