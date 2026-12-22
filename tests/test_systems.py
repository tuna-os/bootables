"""Systems that are not bootc images (systems/*.yml)."""
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import systems  # noqa: E402

RULE = {"how": "The system files are one read-only image.", "evidence": "https://acme.example/docs"}
BASE = {"id": "acme", "name": "Acme OS", "summary": "A desktop for people who like anvils.", "desktop": "gnome",
        "base": "Debian", "homepage": "https://acme.example/", "download": "https://acme.example/get",
        "source": "https://acme.example/src", "architectures": ["amd64"],
        "readOnlyRoot": RULE, "imageBased": RULE, "sandboxedApps": RULE,
        "boot": {"urls": ["https://acme.example/acme.iso"], "format": "iso"}}


def problems(data, name="acme.yml", taken=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_text(yaml.safe_dump(data))
        return systems.problems(path, taken or {})


class Rules(unittest.TestCase):
    def test_good_listing_passes(self):
        self.assertEqual(problems(BASE), [])

    def test_every_rule_and_its_evidence_is_needed(self):
        for rule in systems.RULES:
            without = {k: v for k, v in BASE.items() if k != rule}
            self.assertTrue(problems(without), rule)
            unproven = copy.deepcopy(BASE)
            del unproven[rule]["evidence"]
            self.assertTrue(problems(unproven), rule)

    def test_id_must_match_and_be_free(self):
        self.assertTrue(problems(BASE, "other.yml"))
        self.assertTrue(problems(BASE, taken={"acme": Path("images/acme/acme/image.yml")}))

    def test_latest_needs_a_place_and_one_group(self):
        data = copy.deepcopy(BASE)
        data["boot"]["urls"] = ["https://acme.example/{latest}.iso"]
        self.assertTrue(problems(data))
        data["boot"]["latest"] = {"url": "https://acme.example/", "pattern": "acme-([0-9]+)"}
        self.assertEqual(problems(data), [])
        for bad in ("acme", "(a)(b)", "("):
            data["boot"]["latest"]["pattern"] = bad
            self.assertTrue(problems(data), bad)

    def test_the_real_listings_pass(self):
        self.assertTrue(systems.paths())
        for path in systems.paths():
            self.assertEqual(systems.problems(path, {}), [])


class Fetch(unittest.TestCase):
    def fetch(self, boot, files):
        def request(url):
            return io.BytesIO(files[url])
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(systems, "request", request):
            file, kind = systems.fetch({"boot": boot}, Path(tmp))
            return file.read_bytes(), kind

    def test_joins_parts_and_checks_the_whole(self):
        url = "https://acme.example/acme.qcow2"
        boot = {"urls": [url + ".part01", url + ".part02"], "sha256": "https://acme.example/sums", "format": "qcow2"}
        good = hashlib.sha256(b"onetwo").hexdigest()
        files = {url + ".part01": b"one", url + ".part02": b"two",
                 "https://acme.example/sums": f"{'0' * 64}  acme.qcow2.part01\n{good}  acme.qcow2\n".encode()}
        self.assertEqual(self.fetch(boot, files), (b"onetwo", "qcow2"))
        files[url + ".part02"] = b"evil"
        with self.assertRaises(RuntimeError):
            self.fetch(boot, files)

    def test_missing_checksum_is_an_error(self):
        boot = {"urls": ["https://acme.example/a.iso"], "sha256": "https://acme.example/sums", "format": "iso"}
        with self.assertRaises(RuntimeError):
            self.fetch(boot, {"https://acme.example/a.iso": b"x", "https://acme.example/sums": b"0" * 64 + b"  b.iso\n"})

    def test_newest_version_fills_the_links(self):
        self.assertEqual(systems.newest("x_20261201 x_20261205", r"x_(\d{8})"), "20261205")
        self.assertEqual(systems.fill("{latest}/v{latestDotted}", "20261205"), "20261205/v2026.12.05")


class Token(unittest.TestCase):
    def test_only_the_github_api_gets_it(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "secret"}), \
                mock.patch.object(systems.urllib.request, "urlopen") as opened:
            for url, given in (("https://api.github.com/repos/a/b", True), ("https://acme.example/api.github.com/", False),
                               ("https://github.com/a/b", False), ("https://api.github.com.acme.example/", False)):
                systems.request(url)
                self.assertEqual(opened.call_args.args[0].has_header("Authorization"), given, url)


class Catalog(unittest.TestCase):
    def test_kept_apart_from_the_images(self):
        """Installers read `entries` and install them with bootc."""
        listed = systems.catalog(None, Path("unused"), lambda *a: [])
        self.assertEqual({s["id"] for s in listed}, {p.stem for p in systems.paths()})
        for s in listed:
            self.assertNotIn("image", s)
            self.assertNotIn("boot", s)

    def matrix(self, changed):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "changed"
            f.write_text("\n".join(changed))
            with mock.patch("builtins.print") as out:
                systems.cmd_matrix(mock.Mock(only="", changed=str(f)))
        return [x["id"] for x in json.loads(out.call_args_list[0].args[0].split("=", 1)[1])]

    def test_pull_request_boots_what_it_changes(self):
        self.assertEqual(self.matrix(["systems/vanilla-os.yml"]), ["vanilla-os"])
        self.assertGreater(len(self.matrix(["scripts/systems.py"])), 1)


if __name__ == "__main__":
    unittest.main()
