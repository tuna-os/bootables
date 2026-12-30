"""Hostile listing YAML must be reported as a problem, never crash the check.

tests/fuzz_listing.py looks for more inputs like these."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402

BASE = {"id": "acme-os", "name": "Acme OS", "summary": "A desktop for people who like anvils.",
        "image": "ghcr.io/acme/acme-os", "tag": "stable", "source": "acme/acme-os",
        "signature": {"keyless": {"identityRegexp": "^https://github\\.com/acme/acme-os/$"}},
        "desktop": "gnome", "base": "Fedora 44", "backend": "ostree", "architectures": ["amd64"], "maintainers": []}


def problems(text: str) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bootables, "ROOT", Path(tmp)):
        path = Path(tmp) / "images" / "acme" / "acme-os" / "image.yml"
        path.parent.mkdir(parents=True)
        path.write_text(text)
        return bootables.validate_listing(path, {})


def with_regexp(rx: str) -> str:
    return yaml.safe_dump({**BASE, "signature": {"keyless": {"identityRegexp": f"^https://github\\.com/acme/{rx}$"}}})


class HostileYaml(unittest.TestCase):
    def test_base_is_valid(self):
        self.assertEqual(problems(yaml.safe_dump(BASE)), [])

    def test_huge_regexp_repetition(self):
        errs = problems(with_regexp("a{99999999999999999999}"))
        self.assertEqual(len(errs), 1)
        self.assertIn("not a valid regular expression", errs[0])

    def test_deeply_nested_regexp(self):
        errs = problems(with_regexp("(" * 5000 + ")" * 5000))
        self.assertEqual(len(errs), 1)
        self.assertIn("not a valid regular expression", errs[0])

    def test_self_referencing_aliases(self):
        rest = yaml.safe_dump({k: v for k, v in BASE.items() if k != "architectures"})
        errs = problems(rest + "architectures: [&a {x: *a}, &b {x: *b}]\n")
        self.assertEqual(len(errs), 1)
        self.assertIn("nested too deeply", errs[0])


class KeyUrlBranch(unittest.TestCase):
    def errors(self, ref: str) -> list[str]:
        key = f"https://raw.githubusercontent.com/acme/acme-os/{ref}/cosign.pub"
        return problems(yaml.safe_dump({**BASE, "signature": {"key": key}}))

    def test_head_is_refused(self):
        for ref in ("HEAD", "refs/heads/HEAD"):
            with self.subTest(ref=ref):
                errs = self.errors(ref)
                self.assertEqual(len(errs), 1)
                self.assertIn("not HEAD", errs[0])

    def test_a_branch_is_accepted(self):
        for ref in ("main", "refs/heads/main"):
            with self.subTest(ref=ref):
                self.assertEqual(self.errors(ref), [])


if __name__ == "__main__":
    unittest.main()
