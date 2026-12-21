"""Tests for converting issue forms into image listings."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import bootables  # noqa: E402


def issue_body(source="acme/acme-os", listing_id="acme-os"):
    return f"""### Name
Acme OS

### Listing id
{listing_id}

### Summary
A desktop for people who like anvils.

### Image
ghcr.io/acme/acme-os:stable

### Source repository
{source}

### How is it signed?
Keyless

### Signing workflow

### Public key URL

### Architectures
amd64

### Desktop
GNOME

### Base
Fedora 44

### Backend
ostree
"""


class ParseIssue(unittest.TestCase):
    def test_parses_fields_and_no_response(self):
        body = "### Name\nAcme OS\n\n### About\n_No response_\n"
        self.assertEqual(bootables.parse_issue(body), {"Name": "Acme OS", "About": ""})

    def test_repeated_headers_replace_prior_field(self):
        body = "### Name\nOld name\n### Name\nNew name\n"
        self.assertEqual(bootables.parse_issue(body), {"Name": "New name"})


class CmdIssue(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = self.root / "images"
        self.images.mkdir()

    def run_issue(self, source="acme/acme-os", listing_id="acme-os"):
        body = self.root / "body.md"
        body.write_text(issue_body(source, listing_id))
        args = mock.Mock(body=str(body), author="submitter", number="1")
        with mock.patch.object(bootables, "ROOT", self.root), \
                mock.patch.object(bootables, "IMAGES", self.images), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return bootables.cmd_issue(args)

    def test_writes_valid_listing(self):
        self.assertEqual(self.run_issue(), 0)
        listing = self.images / "acme" / "acme-os" / "image.yml"
        self.assertTrue(listing.is_file())
        data = yaml.safe_load(listing.read_text())
        self.assertEqual(data["source"], "acme/acme-os")
        self.assertEqual(data["id"], "acme-os")

    def test_rejects_unsafe_source_without_writing_outside_images(self):
        for source in ("../x", "/x/y", ""):
            with self.subTest(source=source):
                self.assertNotEqual(self.run_issue(source=source), 0)
                self.assertEqual(list(self.images.rglob("*")), [])
                self.assertFalse((self.root / "acme-os" / "image.yml").exists())

    def test_rejects_empty_listing_id(self):
        self.assertNotEqual(self.run_issue(listing_id=""), 0)
        self.assertEqual(list(self.images.rglob("*")), [])

    def test_rejects_owner_that_does_not_match_allowed_format(self):
        self.assertNotEqual(self.run_issue(source="bad_owner/repository"), 0)
        self.assertEqual(list(self.images.rglob("*")), [])

    def test_rejects_destination_resolving_outside_images(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.images / "acme").symlink_to(outside, target_is_directory=True)
        self.assertNotEqual(self.run_issue(), 0)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
