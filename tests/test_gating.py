"""Newcomer-safe gating data: fail closed without fresh real-hardware evidence."""
import copy
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jsonschema
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402

TODAY = dt.date(2026, 12, 31)
DIGEST = "sha256:" + "a" * 64
CHECK = {"ok": True, "checkedAt": "2026-12-31T05:17:00Z", "digest": DIGEST}
RECORD = {"startingOS": "windows", "path": "keep", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
          "minRamGiB": 8, "minDiskGiB": 64, "minEspMiB": 260, "newcomerSafe": True,
          "evidence": {"url": "https://example.org/runs/1", "runId": "1", "installer": "Escape Hatch 1.0",
                       "date": "2026-12-01", "digest": DIGEST}}


LISTING = {"id": "acme-os", "name": "Acme OS", "summary": "A desktop for people who like anvils.",
           "image": "ghcr.io/acme/acme-os", "tag": "stable", "source": "acme/acme-os",
           "signature": {"keyless": {"identityRegexp": "^https://github\\.com/acme/acme-os/$"}},
           "desktop": "gnome", "base": "Fedora 44", "backend": "ostree", "architectures": ["amd64"], "maintainers": []}


def gated(*records):
    return {"architectures": ["amd64"], "gating": list(records)}


def record(**changes):
    r = copy.deepcopy(RECORD)
    r.update(changes)
    return {k: v for k, v in r.items() if v is not None}


class Validation(unittest.TestCase):
    def problems(self, r):
        schema = bootables.SCHEMA["properties"]["gating"]
        found = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors([r])]
        return found or bootables.gating_problems(gated(r), TODAY)

    def test_a_complete_claim_passes(self):
        self.assertEqual(self.problems(record()), [])

    def test_a_claim_without_evidence_links_is_rejected(self):
        self.assertTrue(self.problems(record(evidence=None)))
        for key in RECORD["evidence"]:
            with self.subTest(missing=key):
                self.assertTrue(self.problems(record(evidence={k: v for k, v in RECORD["evidence"].items() if k != key})))

    def test_a_claim_with_blockers_or_without_minimums_is_rejected(self):
        for change in ({"blockers": ["Wi-Fi does not work"]}, {"minRamGiB": None}, {"minDiskGiB": None},
                       {"minEspMiB": None}):
            with self.subTest(change=change):
                self.assertTrue(self.problems(record(**change)))

    def test_impossible_dates_are_rejected(self):
        for date in ("2027-01-01", "2026-13-01"):
            with self.subTest(date=date):
                self.assertTrue(self.problems(record(evidence=dict(RECORD["evidence"], date=date))))

    def test_two_records_for_one_combination_are_rejected(self):
        for other in (record(), record(newcomerSafe=None, evidence=None, blockers=["bricks"])):
            with self.subTest(other=other):
                self.assertTrue(bootables.gating_problems(gated(record(), other), TODAY))

    def test_records_that_differ_in_the_combination_pass(self):
        others = [record(**c) for c in ({"startingOS": "linux"}, {"path": "replace"}, {"gpu": "amd"},
                                        {"secureBoot": False})]
        self.assertEqual(bootables.gating_problems(gated(record(), *others), TODAY), [])

    def test_a_claim_for_an_architecture_the_listing_does_not_build_is_rejected(self):
        self.assertTrue(self.problems(record(architecture="arm64")))

    def test_validate_checks_gating(self):
        def problems(r):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bootables, "ROOT", Path(tmp)):
                path = Path(tmp) / "images" / "acme" / "acme-os" / "image.yml"
                path.parent.mkdir(parents=True)
                path.write_text(yaml.safe_dump({**LISTING, "gating": [r]}))
                return bootables.validate_listing(path, {})

        self.assertEqual(problems(record(evidence=dict(RECORD["evidence"], date="2020-01-01"))), [])
        self.assertIn("newcomerSafe needs evidence", "\n".join(problems(record(evidence=None))))

    def test_an_untested_record_needs_no_evidence(self):
        self.assertEqual(self.problems(record(newcomerSafe=None, evidence=None, blockers=["No installer yet"])), [])


class Published(unittest.TestCase):
    def publish(self, r):
        return bootables.gating_for(gated(r), TODAY, CHECK)[0]

    def test_fresh_evidence_is_newcomer_safe(self):
        out = self.publish(record())
        self.assertEqual((out["newcomerSafe"], out["status"]), (True, "Newcomer-safe"))

    def test_missing_stale_or_blocked_is_not_tested(self):
        stale = dict(RECORD["evidence"], date="2026-01-01")
        for change in ({"newcomerSafe": None}, {"evidence": None}, {"evidence": stale}, {"blockers": ["x"]}):
            with self.subTest(change=change):
                out = self.publish(record(**change))
                self.assertEqual((out["newcomerSafe"], out["status"]), (False, "Not tested"))

    def test_contradicting_records_are_not_tested(self):
        blocked = record(newcomerSafe=None, blockers=["bricks"])
        out = bootables.gating_for(gated(record(), blocked), TODAY, CHECK)
        self.assertEqual([r["status"] for r in out], ["Not tested", "Not tested"])

    def test_an_architecture_the_listing_does_not_build_is_not_tested(self):
        self.assertEqual(self.publish(record(architecture="arm64"))["status"], "Not tested")

    def test_an_image_that_did_not_pass_its_check_is_not_tested(self):
        out = bootables.gating_for(gated(record()), TODAY, {**CHECK, "ok": False})[0]
        self.assertEqual((out["newcomerSafe"], out["status"]), (False, "Not tested"))

    def test_a_digest_that_was_not_tested_is_not_tested(self):
        for change in ({"digest": "sha256:" + "b" * 64}, {"digest": None}):
            with self.subTest(change=change):
                out = bootables.gating_for(gated(record()), TODAY, {**CHECK, **change})[0]
                self.assertEqual((out["newcomerSafe"], out["status"]), (False, "Not tested"))

    def test_a_missing_or_old_check_is_not_tested(self):
        for check, safe in ((None, False), ({**CHECK, "checkedAt": "2026-12-29T05:17:00Z"}, True),
                            ({**CHECK, "checkedAt": "2026-12-28T05:17:00Z"}, False),
                            ({**CHECK, "checkedAt": None}, False)):
            with self.subTest(check=check):
                self.assertIs(bootables.gating_for(gated(record()), TODAY, check)[0]["newcomerSafe"], safe)

    def test_no_gating_publishes_an_empty_list(self):
        self.assertEqual(bootables.gating_for({}, TODAY, CHECK), [])


NEW = "sha256:" + "b" * 64
REBUILT = {**CHECK, "digest": NEW}
PASSED = {"digest": NEW, "bootedAt": "2026-12-30T01:00:00Z", "ok": True}


class Rebuilt(unittest.TestCase):
    """A hardware test lasts 30 days across rebuilds that boot in a VM."""
    def publish(self, boot, check=REBUILT, **changes):
        data = {"architectures": ["amd64", "arm64"], "gating": [record(**changes)]}
        return bootables.gating_for(data, TODAY, check, boot)[0]

    def test_a_passing_boot_keeps_it_and_names_the_booted_digest(self):
        out = self.publish(PASSED)
        self.assertEqual((out["newcomerSafe"], out["evidence"]["digest"], out["bootedDigest"]), (True, DIGEST, NEW))

    def test_no_passing_recent_boot_of_the_current_digest_is_not_safe(self):
        for boot in (None, {}, {**PASSED, "ok": False}, {**PASSED, "ok": "true"}, {**PASSED, "digest": DIGEST},
                     {**PASSED, "bootedAt": "2026-12-17T01:00:00Z"}, {**PASSED, "bootedAt": None}):
            with self.subTest(boot=boot):
                out = self.publish(boot)
                self.assertFalse(out["newcomerSafe"])
                self.assertNotIn("bootedDigest", out)
        self.assertTrue(self.publish({**PASSED, "bootedAt": "2026-12-18T01:00:00Z"})["newcomerSafe"])

    def test_hardware_evidence_lasts_30_days_across_rebuilds(self):
        for date, safe in (("2026-12-01", True), ("2026-11-30", False)):
            with self.subTest(date=date):
                out = self.publish(PASSED, evidence=dict(RECORD["evidence"], date=date))
                self.assertIs(out["newcomerSafe"], safe)

    def test_the_check_must_still_pass(self):
        self.assertFalse(self.publish(PASSED, check={**REBUILT, "ok": False})["newcomerSafe"])

    def test_arm64_needs_the_tested_digest(self):
        self.assertFalse(self.publish(PASSED, architecture="arm64")["newcomerSafe"])
        # T1 boots amd64 only, so its result says nothing about an arm64 record.
        self.assertTrue(self.publish({**PASSED, "digest": DIGEST, "ok": False}, check=CHECK,
                                     architecture="arm64")["newcomerSafe"])

    def test_a_failed_boot_removes_it_and_a_later_pass_brings_it_back(self):
        self.assertFalse(self.publish({**PASSED, "ok": False})["newcomerSafe"])
        self.assertTrue(self.publish(PASSED)["newcomerSafe"])

    def test_an_unchanged_digest_needs_no_boot_but_a_failed_one_removes_it(self):
        old = dict(RECORD["evidence"], date="2026-07-04")  # 180 days
        for boot, safe in ((None, True), ({**PASSED, "digest": DIGEST}, True), ({**PASSED, "ok": False}, True),
                           ({**PASSED, "digest": DIGEST, "ok": False}, False)):
            with self.subTest(boot=boot):
                out = self.publish(boot, check=CHECK, evidence=old)
                self.assertIs(out["newcomerSafe"], safe)
                self.assertNotIn("bootedDigest", out)


if __name__ == "__main__":
    unittest.main()
