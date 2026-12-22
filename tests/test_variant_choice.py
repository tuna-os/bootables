"""Optional variant-choice fields (recommended, variantNote) in listings."""
import sys
import unittest
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import bootables  # noqa: E402

SCHEMA = bootables.SCHEMA
BASE = {"id": "acme-os", "name": "Acme OS", "summary": "A desktop for people who like anvils.",
        "image": "ghcr.io/acme/acme-os", "tag": "stable", "source": "acme/acme-os",
        "signature": {"keyless": {"identityRegexp": "^https://github\\.com/acme/acme-os/\\.github/workflows/build\\.yml@refs/heads/main$"}},
        "desktop": "gnome", "base": "Fedora 44", "backend": "ostree", "architectures": ["amd64"], "maintainers": ["a"]}


def errors(data):
    return list(jsonschema.Draft202012Validator(SCHEMA).iter_errors(data))


class Fields(unittest.TestCase):
    def test_without_fields_validates(self):
        self.assertEqual(errors(BASE), [])

    def test_with_fields_validates(self):
        self.assertEqual(errors({**BASE, "recommended": True, "variantNote": "Start here."}), [])

    def test_bad_types_rejected(self):
        self.assertTrue(errors({**BASE, "recommended": "yes"}))
        self.assertTrue(errors({**BASE, "variantNote": "x" * 161}))


class Siblings(unittest.TestCase):
    def listings(self, owner):
        return [yaml.safe_load(p.read_text()) for p in (ROOT / "images" / owner).glob("*/image.yml")]

    def test_secureblue_and_wayblue_summaries_differ(self):
        for owner in ("secureblue", "wayblueorg"):
            s = [d["summary"] for d in self.listings(owner)]
            self.assertEqual(len(s), len(set(s)), owner)

    def test_bazzite_marks_one_recommended_with_note(self):
        ds = [d for d in self.listings("ublue-os") if d["name"] == "Bazzite"]
        rec = [d for d in ds if d.get("recommended")]
        self.assertEqual(len(rec), 1)
        self.assertTrue(rec[0].get("variantNote"))
        for d in ds:
            self.assertEqual(errors(d), [], d["id"])

    def test_variant_families_have_notes(self):
        for owner, name in (("ublue-os", "Aurora"), ("ublue-os", "Bluefin Classic"), ("razorfinos-org", "Razorfin"),
                            ("zena-linux", "Zena"), ("projectbluefin", "Bluefin")):
            for d in self.listings(owner):
                if d["name"] == name and d.get("variant"):
                    self.assertTrue(d.get("variantNote"), d["id"])
                    self.assertEqual(errors(d), [], d["id"])

    def test_bluefin_names_follow_upstream(self):
        # Upstream calls the Dakota image "Bluefin" and the Fedora one "Bluefin Classic".
        # The variant stays in its own field: the site groups a product by name.
        want = {("projectbluefin", "dakota"): ("Bluefin", None),
                ("projectbluefin", "dakota-nvidia"): ("Bluefin", "NVIDIA"),
                ("ublue-os", "bluefin"): ("Bluefin Classic", None),
                ("ublue-os", "bluefin-nvidia-open"): ("Bluefin Classic", "NVIDIA"),
                ("ublue-os", "bluefin-dx"): ("Bluefin Classic", "Developer"),
                ("ublue-os", "bluefin-dx-nvidia-open"): ("Bluefin Classic", "Developer, NVIDIA"),
                ("ublue-os", "bluefin-lts"): ("Bluefin LTS", None)}
        for (owner, id_), names in want.items():
            d = yaml.safe_load((ROOT / "images" / owner / id_ / "image.yml").read_text())
            self.assertEqual((d["name"], d.get("variant")), names, id_)

    def test_no_listing_text_says_dakota(self):
        for p in (ROOT / "images").glob("*/*/image.yml"):
            d = yaml.safe_load(p.read_text())
            text = [d.get(k) or "" for k in ("name", "variant", "summary", "description", "variantNote")]
            text += [s.get(k) or "" for s in d.get("screenshots") or [] for k in ("caption", "credit")]
            self.assertNotIn("dakota", " ".join(text).lower(), d["id"])

    def test_almalinux_summaries_differ(self):
        s = [d["summary"] for d in self.listings("almalinux")]
        self.assertEqual(len(s), len(set(s)))


if __name__ == "__main__":
    unittest.main()
