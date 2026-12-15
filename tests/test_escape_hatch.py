"""Unit tests for the Escape Hatch fields of the catalog (no network)."""
import base64
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402


class MovesFromCatalog(unittest.TestCase):
    def test_moves_name_the_entry_and_its_platforms(self):
        data = {"entries": [
            {"id": "bluefin", "platforms": {"windows-x86_64": {"imageRef": "ghcr.io/ublue-os/bluefin:stable"},
                                            "linux": {"imageRef": "ghcr.io/ublue-os/bluefin:stable"}}},
            {"id": "bonito-xfce", "platforms": {"windows-x86_64": {"imageRef": "ghcr.io/tuna-os/bonito:xfce"}}},
            {"id": "pinned", "platforms": {"linux": {"imageRef": "ghcr.io/x/y@sha256:" + "a" * 64}}},
            {"id": "Bad Id", "platforms": {"linux": {"imageRef": "ghcr.io/x/z:1"}}},
            {"id": "asahi", "platforms": {"macos-arm64": {"imageRef": "ghcr.io/tuna-os/bonito:gnome-asahi"}}},
        ]}
        moves = bootables.moves_from_catalog(data)
        self.assertEqual(moves["ghcr.io/ublue-os/bluefin:stable"], {"id": "bluefin", "platforms": ["linux", "windows"]})
        self.assertEqual(moves["ghcr.io/tuna-os/bonito:xfce"], {"id": "bonito-xfce", "platforms": ["windows"]})
        self.assertEqual(len(moves), 2, "digest refs, bad ids and macOS-only entries make no move link")

    def test_a_broken_catalog_gives_no_moves(self):
        self.assertEqual(bootables.moves_from_catalog([]), {})
        self.assertEqual(bootables.moves_from_catalog({"entries": [None, 3]}), {})


class SignatureFormat(unittest.TestCase):
    def test_formats(self):
        key = {"signature": {"key": "https://raw.githubusercontent.com/o/r/main/cosign.pub"}}
        keyless = {"signature": {"keyless": {"identityRegexp": "x"}}}
        self.assertEqual(bootables.signature_format(key, {}), "key")
        self.assertEqual(bootables.signature_format(keyless, {"signature": {"detail": "verified"}}), "bundle")
        self.assertEqual(bootables.signature_format(keyless, {"signature": {"detail": "verified (older .sig format)"}}),
                         "classic")


class BundleCerts(unittest.TestCase):
    def test_reads_new_and_classic_formats(self):
        der = b"\x30\x03\x02\x01\x01"
        b64 = base64.b64encode(der).decode()
        bundle = json.dumps({"verificationMaterial": {"certificate": {"rawBytes": b64}}})
        chain = json.dumps({"verificationMaterial": {"x509CertificateChain": {"certificates": [{"rawBytes": b64}]}}})
        pem = "-----BEGIN CERTIFICATE-----\n" + b64 + "\n-----END CERTIFICATE-----\n"
        classic = json.dumps({"Cert": base64.b64encode(pem.encode()).decode()})
        self.assertEqual(bootables.bundle_certs(bundle), [der])
        self.assertEqual(bootables.bundle_certs(chain), [der])
        self.assertEqual(bootables.bundle_certs(classic), [der])
        self.assertEqual(bootables.bundle_certs("not json"), [])


if __name__ == "__main__":
    unittest.main()
