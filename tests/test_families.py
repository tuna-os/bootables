"""Unit tests for family_problems() and family_for() in scripts/bootables.py."""
import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402


def valid_family(**overrides) -> dict:
    return {"id": "universal-blue", "name": "Universal Blue", "owners": ["ublue-os"], **overrides}


class FamilyProblems(unittest.TestCase):
    def test_valid_entries_pass(self):
        families = [
            valid_family(summary="Community images", homepage="https://universal-blue.org"),
            {"id": "tunaos", "name": "TunaOS", "owners": ["tuna-os"]},
        ]
        self.assertEqual(bootables.family_problems(families), [])

    def test_real_families_yml_passes(self):
        self.assertEqual(bootables.family_problems(bootables.load_families()), [])

    def test_malformed_owners_return_errors_without_raising(self):
        for bad_owners in ([{"nested": "mapping"}], None, "ublue-os", 123, ["ublue-os", 123]):
            with self.subTest(owners=bad_owners):
                errs = bootables.family_problems([valid_family(owners=bad_owners)])
                self.assertTrue(errs, f"expected errors for owners={bad_owners!r}")
                self.assertTrue(all(isinstance(e, str) for e in errs))

    def test_non_string_id_name_homepage_and_summary_return_errors(self):
        cases = [
            {"id": 123},
            {"id": None},
            {"id": {"nested": "mapping"}},
            {"name": 123},
            {"name": None},
            {"name": ["Universal Blue"]},
            {"homepage": 123},
            {"homepage": None},
            {"homepage": ["https://universal-blue.org"]},
            {"homepage": "http://universal-blue.org"},
            {"summary": 123},
            {"summary": ["a", "b"]},
        ]
        for override in cases:
            with self.subTest(override=override):
                errs = bootables.family_problems([valid_family(**override)])
                self.assertTrue(errs, f"expected errors for {override!r}")
                self.assertTrue(all(isinstance(e, str) for e in errs))

    def test_duplicate_id_and_owner_and_bad_top_level(self):
        self.assertTrue(bootables.family_problems({"not": "a list"}))
        self.assertTrue(bootables.family_problems(["not a dict"]))
        self.assertTrue(bootables.family_problems([
            valid_family(id="dup-id", owners=["owner-a"]),
            valid_family(id="dup-id", owners=["owner-b"]),
        ]))
        self.assertTrue(bootables.family_problems([
            valid_family(id="fam-one", owners=["shared-owner"]),
            valid_family(id="fam-two", owners=["shared-owner"]),
        ]))

    def test_cmd_validate_reports_error_lines_for_malformed_families(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "images").mkdir()
            (root / "families.yml").write_text("- id: ublue\n  name: Universal Blue\n  owners:\n    - nested: mapping\n")
            buf = io.StringIO()
            with mock.patch.multiple(bootables, ROOT=root, IMAGES=root / "images"), \
                    mock.patch.object(bootables.systems, "paths", return_value=[]), \
                    contextlib.redirect_stdout(buf):
                rc = bootables.cmd_validate(argparse.Namespace())
        self.assertEqual(rc, 1)
        self.assertIn("::error::", buf.getvalue())


class FamilyFor(unittest.TestCase):
    def test_valid_owners_group_correctly(self):
        families = [
            valid_family(summary="Community images", homepage="https://universal-blue.org"),
            {"id": "tunaos", "name": "TunaOS", "owners": ["tuna-os", "tuna-mirror"]},
        ]
        self.assertEqual(
            bootables.family_for("ublue-os", families),
            {
                "id": "universal-blue",
                "name": "Universal Blue",
                "summary": "Community images",
                "homepage": "https://universal-blue.org",
            },
        )
        self.assertEqual(
            bootables.family_for("tuna-mirror", families),
            {"id": "tunaos", "name": "TunaOS"},
        )
        self.assertEqual(
            bootables.family_for("SomeOwner", families),
            {"id": "owner-someowner", "name": "SomeOwner"},
        )

    def test_tolerates_malformed_entries_and_avoids_substring_match(self):
        families = [
            "not-a-dict",
            {"id": "bad-none", "name": "Bad None", "owners": None},
            {"id": "bad-str", "name": "Bad Str", "owners": "ublue-os"},
            {"id": "bad-dict", "name": "Bad Dict", "owners": [{"nested": "mapping"}]},
            {"id": 123, "name": "Bad Id", "owners": ["acme"]},
            {"id": "bad-name", "name": 123, "owners": ["acme"]},
            valid_family(id="acme-fam", name="Acme", owners=["acme"]),
        ]
        self.assertEqual(
            bootables.family_for("ublue", families),
            {"id": "owner-ublue", "name": "ublue"},
        )
        self.assertEqual(
            bootables.family_for("ublue-os", families),
            {"id": "owner-ublue-os", "name": "ublue-os"},
        )
        self.assertEqual(
            bootables.family_for("acme", families),
            {"id": "acme-fam", "name": "Acme"},
        )
        self.assertEqual(
            bootables.family_for("other", None),
            {"id": "owner-other", "name": "other"},
        )


if __name__ == "__main__":
    unittest.main()
