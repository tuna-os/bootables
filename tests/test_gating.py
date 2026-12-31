"""Newcomer-safe gating data: fail closed without fresh real-hardware evidence."""
import copy
import datetime as dt
import sys
import unittest
from pathlib import Path

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402

TODAY = dt.date(2026, 12, 31)
RECORD = {"startingOS": "windows", "path": "keep", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
          "minRamGiB": 8, "minDiskGiB": 64, "minEspMiB": 260, "newcomerSafe": True,
          "evidence": {"url": "https://example.org/runs/1", "runId": "1", "installer": "Escape Hatch 1.0",
                       "date": "2026-12-01"}}


def record(**changes):
    r = copy.deepcopy(RECORD)
    r.update(changes)
    return {k: v for k, v in r.items() if v is not None}


class Validation(unittest.TestCase):
    def problems(self, r):
        schema = bootables.SCHEMA["properties"]["gating"]
        found = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors([r])]
        return found or bootables.gating_problems({"gating": [r]}, TODAY)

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

    def test_an_untested_record_needs_no_evidence(self):
        self.assertEqual(self.problems(record(newcomerSafe=None, evidence=None, blockers=["No installer yet"])), [])


class Published(unittest.TestCase):
    def publish(self, r):
        return bootables.gating_for({"gating": [r]}, TODAY)[0]

    def test_fresh_evidence_is_newcomer_safe(self):
        out = self.publish(record())
        self.assertEqual((out["newcomerSafe"], out["status"]), (True, "Newcomer-safe"))

    def test_missing_stale_or_blocked_is_not_tested(self):
        stale = dict(RECORD["evidence"], date="2026-01-01")
        for change in ({"newcomerSafe": None}, {"evidence": None}, {"evidence": stale}, {"blockers": ["x"]}):
            with self.subTest(change=change):
                out = self.publish(record(**change))
                self.assertEqual((out["newcomerSafe"], out["status"]), (False, "Not tested"))

    def test_no_gating_publishes_an_empty_list(self):
        self.assertEqual(bootables.gating_for({}, TODAY), [])


if __name__ == "__main__":
    unittest.main()
