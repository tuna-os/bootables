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


class IdentityRegexpAlternation(unittest.TestCase):
    PREFIX = "^https://github\\.com/"
    BUILD = "/\\.github/workflows/build\\.yml@refs/heads/main$"

    def both(self, rx: str) -> tuple[list[str], list[str]]:
        data = {**BASE, "signature": {"keyless": {"identityRegexp": rx}}}
        return problems(yaml.safe_dump(data)), bootables.signature_problems(data)

    def test_top_level_alternative_is_refused(self):
        own = self.PREFIX + "acme/acme-os" + self.BUILD
        other = self.PREFIX + "victim/secret" + self.BUILD
        for rx in (f"{own}|{other}",
                   f"{own}|{own}",
                   self.PREFIX + "acme/(a|b)|victim/secret$",
                   self.PREFIX + "acme/[(]|victim/secret$",
                   self.PREFIX + "acme/\\(|victim/secret$",
                   self.PREFIX + "acme/x\\\\|victim/secret$",
                   # RE2, which cosign uses, reads [[:alpha:](] as one class.
                   self.PREFIX + "acme/[[:alpha:](]|victim/secret|[[:alpha:])]$"):
            with self.subTest(rx=rx):
                for errs in self.both(rx):
                    self.assertEqual(len(errs), 1, errs)
                    self.assertIn("top-level |", errs[0])

    def test_other_pipes_are_accepted(self):
        for tail in ("(tunaOS|icefish)" + self.BUILD,
                     "acme-os/\\.github/workflows/build\\.yml@refs/heads/(main|testing)$",
                     "((a|b)|c)$", "a\\|b$", "a[|]b$", "a[]|]b$", "a[^]|]b$", "a[\\]|]b$",
                     "a[[:alpha:]|]b$"):
            with self.subTest(tail=tail):
                self.assertEqual(self.both(self.PREFIX + "acme/" + tail), ([], []))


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
