"""Unit tests for the Escape Hatch fields of the catalog (no network)."""
import base64
import contextlib
import io
import json
import subprocess
import sys
import unittest
from unittest import mock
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
        for entries in (None, 3, "bluefin", {"id": "bluefin"}):
            with self.subTest(entries=entries):
                self.assertEqual(bootables.moves_from_catalog({"entries": entries}), {})

    def test_a_malformed_response_does_not_stop_the_build(self):
        for data in ({"entries": None}, {"entries": [{"id": "bluefin", "platforms": ["linux"]}]}):
            with self.subTest(data=data), \
                    mock.patch.object(bootables.urllib.request, "urlopen",
                                      return_value=io.BytesIO(json.dumps(data).encode())), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bootables.escape_hatch_moves(), {})


class SignatureFormat(unittest.TestCase):
    def test_formats(self):
        key = {"signature": {"key": "https://raw.githubusercontent.com/o/r/main/cosign.pub"}}
        keyless = {"signature": {"keyless": {"identityRegexp": "x"}}}
        self.assertEqual(bootables.signature_format(key, {}), "key")
        self.assertEqual(bootables.signature_format(keyless, {"signature": {"detail": "verified"}}), "bundle")
        self.assertEqual(bootables.signature_format(keyless, {"signature": {"detail": "verified (older .sig format)"}}),
                         "classic")


def cosign_output(kind: str) -> str:
    return json.dumps([{"critical": {"identity": {"docker-reference": "ghcr.io/o/r@sha256:" + "a" * 64},
                                     "image": {"docker-manifest-digest": "sha256:" + "a" * 64}, "type": kind},
                        "optional": {}}])


class KeylessFormat(unittest.TestCase):
    """The format is the one that holds an image signature, not any referrer cosign verified."""

    SIG = {"keyless": {"identityRegexp": "^https://github\\.com/o/r/"}}
    SUBJECT = "https://github.com/o/r/.github/workflows/build.yml@refs/heads/main"

    def verify(self, outputs):
        calls = []

        def fake_run(cmd, timeout=300):
            calls.append(cmd)
            out = outputs.get("classic" if "--new-bundle-format=false" in cmd else "bundle")
            if out is None:
                return subprocess.CompletedProcess(cmd, 1, "", "Error: no matching signatures exist")
            return subprocess.CompletedProcess(cmd, 0, out, self.SUBJECT)

        with mock.patch.object(bootables, "run", fake_run):
            return bootables.cosign_verify("ghcr.io/o/r@sha256:" + "a" * 64, self.SIG)

    def test_a_bundle_signature(self):
        ok, _, detail = self.verify({"bundle": cosign_output("https://sigstore.dev/cosign/sign/v1")})
        self.assertTrue(ok)
        self.assertEqual(detail, "verified")

    def test_an_attestation_is_not_a_signature(self):
        out = cosign_output("https://slsa.dev/provenance/v1")
        ok, _, detail = self.verify({"bundle": out, "classic": cosign_output("cosign container image signature")})
        self.assertTrue(ok)
        self.assertEqual(detail, "verified (older .sig format)")
        ok, _, _ = self.verify({"bundle": out})
        self.assertFalse(ok)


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


class TargetsFromCatalog(unittest.TestCase):
    """Mirror the helper's Catalog.Model(): only targets the app offers."""

    @staticmethod
    def docs():
        def target(key, ref, available=True):
            return {"targetKey": key, "publication": {"ref": ref}, "availability": {"available": available}}
        snapshot = {"snapshotDigest": "d", "targets": [
            target("wolffish:gnome:linux/amd64", "ghcr.io/tuna-os/wolffish:gnome"),
            target("wolffish:tuna:linux/amd64", "ghcr.io/tuna-os/wolffish:tuna"),
            target("wolffish:base:linux/amd64", "ghcr.io/tuna-os/wolffish:base"),
            target("bonito:kde:linux/amd64", "ghcr.io/tuna-os/bonito:kde", available=False),
            target("bonito:gnome:linux/arm64", "ghcr.io/tuna-os/bonito:gnome"),
            target("bonito:niri:linux/amd64", "ghcr.io/tuna-os/bonito:niri"),
        ]}
        config = {"selection": {"facets": [{"id": "desktop", "values": [{"id": "gnome"}, {"id": "kde"}, {"id": "niri"}]}]}}

        def leaf(key, desktop, kind="target"):
            return {"id": key, "source": {"kind": kind, "targetKey": key}, "facets": {"desktop": [desktop]}}
        guided = {"snapshotDigest": "d", "leaves": [
            leaf("wolffish:gnome:linux/amd64", "gnome"),
            leaf("wolffish:tuna:linux/amd64", "tuna"),
            leaf("wolffish:base:linux/amd64", "none"),
            leaf("bonito:kde:linux/amd64", "kde"),
            leaf("bonito:gnome:linux/arm64", "gnome"),
        ]}
        return snapshot, config, guided

    def test_only_offered_targets(self):
        out = bootables.targets_from_catalog(*self.docs())
        self.assertEqual(out, {"ghcr.io/tuna-os/wolffish:gnome": "wolffish:gnome:linux/amd64"},
                         "tuna and base are no desktop facet values, kde is unavailable, arm64 is not amd64, "
                         "and niri has no guided leaf")

    def test_broken_documents_give_no_targets(self):
        self.assertEqual(bootables.targets_from_catalog({}, {}, {}), {})
        self.assertEqual(bootables.targets_from_catalog({"targets": [None]}, {"selection": None}, {"leaves": [3]}), {})


if __name__ == "__main__":
    unittest.main()
