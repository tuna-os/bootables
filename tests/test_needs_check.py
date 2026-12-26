"""Tests for selecting changed image listings that need checks and boot tests."""
import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402


class NeedsCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.root, check=True)
        self.base_path = self.write_listing("acme", "acme-os", {"tag": "stable", "logo": "https://example.com/old.svg"})
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=self.root, check=True)
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()

    def write_listing(self, owner, id_, values):
        path = self.root / "images" / owner / id_ / "image.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump({"id": id_, **values}))
        return path

    def run_needs_check(self, changed):
        changed_path = self.root / "changed.txt"
        changed_path.write_text("\n".join(changed))
        stdout, stderr = io.StringIO(), io.StringIO()
        args = SimpleNamespace(changed=str(changed_path), base=self.base)
        with mock.patch.object(bootables, "ROOT", self.root), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = bootables.cmd_needs_check(args)
        self.assertEqual(result, 0)
        return stdout.getvalue().splitlines(), stderr.getvalue()

    def test_logo_only_change_is_not_printed_and_writes_note(self):
        self.write_listing("acme", "acme-os", {"tag": "stable", "logo": "https://example.com/new.svg"})
        out, err = self.run_needs_check(["images/acme/acme-os/image.yml"])
        self.assertEqual(out, [])
        self.assertIn("only its logo or colour changed", err)

    def test_tag_change_is_printed(self):
        self.write_listing("acme", "acme-os", {"tag": "latest", "logo": "https://example.com/old.svg"})
        out, _ = self.run_needs_check(["images/acme/acme-os/image.yml"])
        self.assertEqual(out, ["images/acme/acme-os"])

    def test_new_listing_without_base_file_is_printed(self):
        self.write_listing("new-owner", "new-os", {"tag": "stable"})
        out, _ = self.run_needs_check(["images/new-owner/new-os/image.yml"])
        self.assertEqual(out, ["images/new-owner/new-os"])

    def test_removed_listing_without_head_file_is_skipped(self):
        self.base_path.unlink()
        out, err = self.run_needs_check(["images/acme/acme-os/image.yml"])
        self.assertEqual(out, [])
        self.assertEqual(err, "")

    def test_screenshot_change_with_image_yml_is_printed(self):
        listing = self.root / "images" / "acme" / "acme-os"
        (listing / "screenshots").mkdir()
        (listing / "screenshots" / "desktop.png").write_bytes(b"updated")
        out, _ = self.run_needs_check([
            "images/acme/acme-os/image.yml",
            "images/acme/acme-os/screenshots/desktop.png",
        ])
        self.assertEqual(out, ["images/acme/acme-os"])

    def test_paths_outside_images_are_ignored(self):
        out, err = self.run_needs_check(["README.md", "docs/guide.md"])
        self.assertEqual(out, [])
        self.assertEqual(err, "")

    def test_files_by_listing_groups_image_paths(self):
        changed = [
            "images/acme/acme-os/image.yml",
            "images/acme/acme-os/screenshots/desktop.png",
            "README.md",
            "docs/guide.md",
        ]
        self.assertEqual(
            bootables.files_by_listing(changed),
            {("acme", "acme-os"): [
                "images/acme/acme-os/image.yml",
                "images/acme/acme-os/screenshots/desktop.png",
            ]},
        )


if __name__ == "__main__":
    unittest.main()
