"""Unit tests for `bootables.py build` and its helpers (no network)."""
import argparse
import contextlib
import datetime as dt
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402

WORKFLOW = "https://github.com/o/r/.github/workflows/build.yml@refs/heads/"
KEY_URL = "https://raw.githubusercontent.com/o/r/main/cosign.pub"
KEYLESS = {"keyless": {"identityRegexp": "x"}}


def listing(id_: str, **extra) -> dict:
    return {"id": id_, "name": id_, "summary": "s", "image": f"ghcr.io/o/{id_}", "tag": "stable", "source": "o/r",
            "signature": KEYLESS, "desktop": "gnome", "architectures": ["amd64"], **extra}


def status(ok: bool = True, **extra) -> dict:
    return {"ok": ok, "checkedAt": days_ago(0), "problems": [], "warnings": [], "digest": "sha256:abc",
            "signature": {"signer": WORKFLOW + "main"}, **extra}


def days_ago(days: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()


def booted(ok: bool = True, days: float = 0, digest: str = "sha256:abc", **extra) -> dict:
    """A record of the --t1-results file."""
    return {"digest": digest, "bootedAt": days_ago(days), "ok": ok, **extra}


def temp_dir(test: unittest.TestCase) -> Path:
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class Build(unittest.TestCase):
    def build(self, listings: list[dict], statuses: dict, previous: tuple = (), no_download: bool = True,
              t1=None) -> dict:
        catalog = self.build_catalog(listings, statuses, previous, no_download,
                                     mock.patch.object(bootables.systems, "catalog", return_value=[]), t1)
        return {e["id"]: e for e in catalog["entries"]}

    def build_catalog(self, listings, statuses, previous, no_download, systems_patch, t1=None) -> dict:
        root = self.root = temp_dir(self)
        (root / "site").mkdir()
        (root / "schema").mkdir()
        for name in ("image.schema.json", "system.schema.json"):
            (root / "schema" / name).write_text("{}")
        for data in listings:
            folder = root / "images" / "o" / data["id"]
            folder.mkdir(parents=True)
            (folder / "image.yml").write_text(json.dumps(data))  # JSON is valid YAML
            for shot in data.get("screenshots", []):
                if "file" in shot:
                    (folder / shot["file"]).write_bytes(b"png")
        (root / "status.json").write_text(json.dumps(statuses))
        (root / "v1").mkdir()
        (root / "v1" / "catalog.json").write_text(json.dumps({"entries": list(previous)}))
        # A str is the file's text; without t1 there is no file.
        if t1 is not None:
            (root / "t1.json").write_text(t1 if isinstance(t1, str) else json.dumps(t1))
        args = argparse.Namespace(t1_results=str(root / "t1.json"), status=str(root / "status.json"), previous=(root / "v1" / "catalog.json").as_uri(),
                                  out=str(root / "out"), no_download=no_download, vm_shots=None,
                                  systems_t1=str(root / "systems-t1.json"))
        with mock.patch.multiple(bootables, ROOT=root, IMAGES=root / "images",
                                 escape_hatch_targets=lambda: {}, escape_hatch_moves=lambda: {}), \
                systems_patch, \
                contextlib.redirect_stdout(io.StringIO()) as self.log:
            self.assertEqual(bootables.cmd_build(args), 0)
        return json.loads((root / "out" / "v1" / "catalog.json").read_text())

    def test_failing_since_is_kept_and_hides_after_30_days(self):
        old = {"old": days_ago(30), "recent": days_ago(29)}
        out = self.build([listing(i) for i in ("old", "recent", "new", "fixed", "unchecked")],
                         {"old": status(False), "recent": status(False), "new": status(False), "fixed": status()},
                         [{"id": i, "check": {"failingSince": since}} for i, since in {**old, "fixed": days_ago(90)}.items()])
        for id_, since in old.items():
            self.assertEqual(out[id_]["check"]["failingSince"], since)
        self.assertIsNotNone(out["new"]["check"]["failingSince"])
        self.assertIsNone(out["fixed"]["check"]["failingSince"])
        self.assertEqual({i for i, e in out.items() if e["hidden"]}, {"old", "unchecked"})

    def test_gating_is_published_only_as_far_as_it_holds(self):
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        record = {"startingOS": "linux", "path": "usb", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
                  "minRamGiB": 8, "minDiskGiB": 64, "newcomerSafe": True,
                  "evidence": {"url": "https://example.org/1", "runId": "1", "installer": "i", "date": today,
                               "digest": "sha256:abc"}}
        out = self.build([listing("good", gating=[record]), listing("bad", gating=[record]),
                          listing("unchecked", gating=[record]), listing("none")],
                         {"good": status(), "bad": status(False), "none": status()},
                         t1={i: booted() for i in ("good", "bad", "unchecked", "none")})
        self.assertEqual({i: [r["status"] for r in e["gating"]] for i, e in out.items()},
                         {"good": ["Newcomer-safe"], "bad": ["Not tested"], "unchecked": ["Not tested"], "none": []})

    def test_a_broken_image_loses_newcomer_safe_until_the_tested_digest_is_green_again(self):
        record = {"startingOS": "linux", "path": "usb", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
                  "minRamGiB": 8, "minDiskGiB": 64, "newcomerSafe": True,
                  "evidence": {"url": "https://example.org/1", "runId": "1", "installer": "i",
                               "date": days_ago(0)[:10], "digest": "sha256:abc"}}
        nights = ((status(), True), (status(False), False), (status(digest="sha256:new"), False), (status(), True))
        previous: tuple = ()
        for night, (result, safe) in enumerate(nights):
            with self.subTest(night=night):
                out = self.build([listing("aa", gating=[record])], {"aa": result}, previous, t1={"aa": booted()})
                self.assertIs(out["aa"]["gating"][0]["newcomerSafe"], safe)
                previous = (out["aa"],)
        # No check this run: the old result is carried over, but not for ever.
        old = {"id": "aa", "check": {**previous[0]["check"], "checkedAt": days_ago(3)}}
        self.assertFalse(self.build([listing("aa", gating=[record])], {}, (old,))["aa"]["gating"][0]["newcomerSafe"])

    def newcomer(self, t1=None, previous: tuple = (), digest: str = "sha256:abc", tested: str = ""):
        """Builds one entry that is newcomer-safe but for its T1 evidence."""
        record = {"startingOS": "linux", "path": "usb", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
                  "minRamGiB": 8, "minDiskGiB": 64, "newcomerSafe": True,
                  "evidence": {"url": "https://example.org/1", "runId": "1", "installer": "i",
                               "date": days_ago(0)[:10], "digest": tested or digest}}
        e = self.build([listing("aa", gating=[record])], {"aa": status(digest=digest)}, previous,
                       t1=None if t1 is None else {"aa": t1})["aa"]
        safe = e["gating"][0]["newcomerSafe"]
        self.assertEqual(e["gating"][0]["status"], "Newcomer-safe" if safe else "Not tested")
        return safe, e

    def test_a_green_boot_of_the_current_digest_is_published_and_keeps_newcomer_safe(self):
        record = booted(reason="ignored on a pass")
        safe, e = self.newcomer(record)
        self.assertTrue(safe)
        self.assertEqual(e["t1"], {"result": "pass", "checkedAt": record["bootedAt"], "digest": "sha256:abc",
                                   "problems": []})

    def test_no_newcomer_safe_without_t1_evidence(self):
        safe, e = self.newcomer()
        self.assertEqual((safe, e["t1"]), (False, None))

    def test_a_broken_boot_loses_newcomer_safe_until_a_newer_green_one_of_the_current_digest(self):
        _, first = self.newcomer(booted(days=3))
        safe, broken = self.newcomer(booted(False, days=2, reason="no login screen"), (first,))
        self.assertFalse(safe)
        self.assertEqual((broken["t1"]["result"], broken["t1"]["problems"]), ("fail", ["no login screen"]))
        nights = (("no new result", None), ("an older green boot", booted(days=2.5)),
                  ("a green boot of another digest", booted(days=1, digest="sha256:other")))
        previous = broken
        for name, record in nights:
            with self.subTest(name):
                safe, previous = self.newcomer(record, (previous,))
                self.assertFalse(safe)
        self.assertTrue(self.newcomer(booted(), (previous,))[0])

    def test_a_failure_without_a_reason_still_names_a_problem(self):
        _, e = self.newcomer(booted(False))
        self.assertEqual(e["t1"]["problems"], ["the boot test failed"])

    # `newcomer` builds the deliberately broken fixture entry of these tests.
    def standing(self, e: dict) -> tuple[bool, bool, bool]:
        """(newcomer-safe, featurable, quarantined)."""
        return e["gating"][0]["newcomerSafe"], e["featurable"], e["quarantine"] is not None

    def quarantined(self) -> tuple[dict, dict, dict]:
        """A green night, then two failed boots of the same digest."""
        green = booted(days=5)
        _, first = self.newcomer(green)
        _, once = self.newcomer(booted(False, days=4, reason="no login screen"), (first,))
        _, twice = self.newcomer(booted(False, days=3, reason="still none"), (once,))
        return green, once, twice

    def test_two_failed_boots_quarantine_and_remove_newcomer_safe_and_featured(self):
        green, once, twice = self.quarantined()
        self.assertEqual(self.standing(once), (False, False, False))
        self.assertEqual(once["lastGreen"], {"digest": "sha256:abc", "date": green["bootedAt"]})
        self.assertEqual(self.standing(twice), (False, False, True))
        self.assertEqual(twice["quarantine"], {
            "reason": "still none", "since": twice["t1"]["checkedAt"], "digest": "sha256:abc",
            "failedAt": twice["t1"]["checkedAt"], "lastGreenDigest": "sha256:abc",
            "lastGreenDate": green["bootedAt"]})
        # A later failure keeps the entry date and names the newest failure.
        _, thrice = self.newcomer(booted(False, days=2, reason="third"), (twice,))
        self.assertEqual((thrice["quarantine"]["since"], thrice["quarantine"]["failedAt"],
                          thrice["quarantine"]["reason"], thrice["quarantine"]["lastGreenDate"]),
                         (twice["t1"]["checkedAt"], thrice["t1"]["checkedAt"], "third", green["bootedAt"]))

    def test_a_quarantine_with_no_known_green_boot_says_so(self):
        _, once = self.newcomer(booted(False, days=2))
        _, twice = self.newcomer(booted(False, days=1), (once,))
        self.assertEqual((twice["quarantine"]["lastGreenDigest"], twice["quarantine"]["lastGreenDate"],
                          twice["lastGreen"]), (None, None, None))

    def test_reading_one_failure_again_does_not_quarantine(self):
        failure = booted(False, days=2)
        _, once = self.newcomer(failure)
        _, again = self.newcomer(failure, (once,))
        self.assertIsNone(again["quarantine"])
        _, without = self.newcomer(previous=(again,))
        self.assertIsNone(without["quarantine"])

    def test_failures_of_two_digests_or_around_a_pass_do_not_quarantine(self):
        _, once = self.newcomer(booted(False, days=3))
        _, other = self.newcomer(booted(False, days=2, digest="sha256:new"), (once,), digest="sha256:new")
        self.assertIsNone(other["quarantine"])
        _, passed = self.newcomer(booted(days=2), (once,))
        _, failed = self.newcomer(booted(False, days=1), (passed,))
        self.assertIsNone(failed["quarantine"])

    def test_a_rebuild_or_a_missing_result_does_not_release_a_quarantine(self):
        _, _, twice = self.quarantined()
        nights = (("no new result", None, "sha256:abc"), ("a rebuild alone", None, "sha256:new"),
                  ("a green boot of another digest", booted(days=2), "sha256:new"),
                  ("an older green boot of the current digest", booted(days=4, digest="sha256:new"), "sha256:new"))
        previous = twice
        for name, record, digest in nights:
            with self.subTest(name):
                _, previous = self.newcomer(record, (previous,), digest=digest, tested="sha256:abc")
                self.assertEqual(self.standing(previous), (False, False, True))
        # Nor does a build with no check at all.
        out = self.build([listing("aa")], {}, (previous,))["aa"]
        self.assertEqual(out["quarantine"], previous["quarantine"])

    def test_a_green_boot_of_the_current_digest_releases_and_restores_both(self):
        _, _, twice = self.quarantined()
        for digest in ("sha256:abc", "sha256:new"):
            with self.subTest(digest=digest):
                record = booted(digest=digest)
                _, e = self.newcomer(record, (twice,), digest=digest, tested="sha256:abc")
                self.assertEqual(self.standing(e), (True, True, False))
                self.assertEqual(e["lastGreen"], {"digest": digest, "date": record["bootedAt"]})

    def test_featurable_needs_t0_a_recent_check_and_a_green_boot(self):
        _, first = self.newcomer(booted())
        self.assertIs(first["featurable"], True)
        for name, previous in (("no boot", {**first, "t1": None}), ("failed t0", {**first, "t0": None}),
                               ("old check", {**first, "check": {**first["check"], "checkedAt": days_ago(3)}})):
            with self.subTest(name):
                self.assertIs(self.build([listing("aa")], {}, (previous,))["aa"]["featurable"], False)

    def test_a_changed_digest_loses_newcomer_safe(self):
        _, first = self.newcomer(booted())
        self.assertFalse(self.newcomer(previous=(first,), digest="sha256:new")[0])

    def test_a_published_boot_keeps_a_rebuilt_image_newcomer_safe(self):
        _, first = self.newcomer(booted(digest="sha256:new"), digest="sha256:new", tested="sha256:abc")
        self.assertEqual(first["gating"][0]["bootedDigest"], "sha256:new")
        # The next night has no new result: the published t1 still counts.
        safe, e = self.newcomer(previous=(first,), digest="sha256:new", tested="sha256:abc")
        self.assertEqual((safe, e["gating"][0].get("bootedDigest")), (True, "sha256:new"))

    def test_t1_evidence_expires_after_14_days(self):
        for days, safe in ((13.9, True), (14.1, False)):
            with self.subTest(days=days):
                self.assertIs(self.newcomer(booted(days=days))[0], safe)

    def test_old_t1_is_carried_forward_with_its_own_date(self):
        _, first = self.newcomer(booted(days=5))
        for previous, safe in ((first, True), ({**first, "t1": {**first["t1"], "checkedAt": days_ago(20)}}, False)):
            with self.subTest(safe=safe):
                got, e = self.newcomer(previous=(previous,))
                self.assertEqual((got, e["t1"]), (safe, previous["t1"]))

    def test_a_malformed_or_future_t1_record_is_ignored_with_a_warning(self):
        good = booted()
        bad = [None, "x", [], {}, {**good, "digest": 1}, {**good, "ok": "true"}, {**good, "bootedAt": "yesterday"},
               {**good, "bootedAt": "2027-01-19T00:00:00"}, booted(days=-1)]
        _, failed = self.newcomer(booted(False, days=1))
        for record in bad:
            with self.subTest(record=record):
                out = self.build([listing("aa")], {"aa": status()}, (failed,), t1={"aa": record})
                safe, e = False, out["aa"]
                self.assertEqual((safe, e["t1"]), (False, failed["t1"]))
                self.assertIn("::warning::", self.log.getvalue())

    def test_an_unreadable_t1_file_does_not_stop_the_build(self):
        for text in ("{", "[]", "null"):
            with self.subTest(text=text):
                out = self.build([listing("aa")], {"aa": status()}, t1=text)
                self.assertIsNone(out["aa"]["t1"])
                self.assertIn("::warning::", self.log.getvalue())

    def test_an_amd64_boot_does_not_make_an_arm64_record_newcomer_safe(self):
        record = {"startingOS": "linux", "path": "usb", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
                  "minRamGiB": 8, "minDiskGiB": 64, "newcomerSafe": True,
                  "evidence": {"url": "https://example.org/1", "runId": "1", "installer": "i",
                               "date": days_ago(0)[:10], "digest": "sha256:abc"}}
        data = listing("aa", gating=[record, {**record, "architecture": "arm64"}], architectures=["amd64", "arm64"])
        out = self.build([data], {"aa": status()}, t1={"aa": booted()})
        self.assertEqual([(r["architecture"], r["newcomerSafe"], r["status"]) for r in out["aa"]["gating"]],
                         [("amd64", True, "Newcomer-safe"), ("arm64", False, "Not tested")])

    def test_t0_passes_only_with_a_green_check_and_complete_metadata(self):
        out = self.build([listing("good"), listing("pc", hardware=[]), listing("arm", architectures=["arm64"]),
                          listing("nodesk", desktop=""), listing("noarch", architectures=[])],
                         {i: status() for i in ("good", "pc", "arm", "nodesk", "noarch")})
        for id_ in ("good", "pc", "arm"):
            self.assertEqual(out[id_]["t0"], {"result": "pass", "checkedAt": out[id_]["check"]["checkedAt"],
                                              "digest": "sha256:abc", "problems": []}, id_)
        for id_, what in (("nodesk", "desktop"), ("noarch", "architectures")):
            self.assertEqual(out[id_]["t0"]["result"], "fail", id_)
            self.assertEqual(out[id_]["t0"]["problems"], [f"the entry has no {what}"], id_)

    def test_a_broken_entry_fails_t0_and_loses_newcomer_safe_until_green_again(self):
        record = {"startingOS": "linux", "path": "usb", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
                  "minRamGiB": 8, "minDiskGiB": 64, "newcomerSafe": True,
                  "evidence": {"url": "https://example.org/1", "runId": "1", "installer": "i",
                               "date": days_ago(0)[:10], "digest": "sha256:abc"}}
        good, broken = listing("aa", gating=[record]), listing("aa", gating=[record], desktop="")
        previous: tuple = ()
        for data, result, expected in ((good, status(), "pass"), (broken, status(), "fail"),
                                       (good, status(False, problems=["gone"]), "fail"), (good, status(), "pass")):
            with self.subTest(expected=expected):
                e = self.build([data], {"aa": result}, previous, t1={"aa": booted()})["aa"]
                self.assertEqual(e["t0"]["result"], expected)
                self.assertEqual((e["gating"][0]["newcomerSafe"], e["gating"][0]["status"]),
                                 (True, "Newcomer-safe") if expected == "pass" else (False, "Not tested"))
                previous = (e,)
        # A green check alone is not enough without a T0 pass.
        for t0 in (None, {**previous[0]["t0"], "result": "fail"}):
            old = {**previous[0], "t0": t0}
            self.assertFalse(self.build([good], {}, (old,))["aa"]["gating"][0]["newcomerSafe"])

    def test_no_newcomer_safe_without_a_button_that_installs_the_entry(self):
        """A `reason` completes the T0 metadata, but it is not a way to install."""
        record = {"startingOS": "linux", "path": "usb", "architecture": "amd64", "gpu": "intel", "secureBoot": True,
                  "minRamGiB": 8, "minDiskGiB": 64, "newcomerSafe": True,
                  "evidence": {"url": "https://example.org/1", "runId": "1", "installer": "i",
                               "date": days_ago(0)[:10], "digest": "sha256:abc"}}
        listings = [listing("routed", gating=[record]), listing("off", gating=[record], escapeHatch=False),
                    listing("hub", gating=[record], image="docker.io/o/hub"),
                    listing("arm", gating=[{**record, "architecture": "arm64"}], architectures=["arm64"])]
        out = self.build(listings, {d["id"]: status() for d in listings}, t1={d["id"]: booted() for d in listings})
        self.assertTrue(out["routed"]["gating"][0]["newcomerSafe"])
        for id_ in ("off", "hub", "arm"):
            with self.subTest(id_):
                e = out[id_]
                self.assertEqual((e["escapeHatch"]["link"], e["escapeHatch"]["migrateLink"]), (None, None))
                self.assertEqual(e["t0"]["result"], "pass")
                self.assertEqual((e["gating"][0]["newcomerSafe"], e["gating"][0]["status"]), (False, "Not tested"))

    def test_t0_fails_for_each_missing_piece_of_metadata(self):
        """cmd_build always sets some of these, so t0_of is asked directly."""
        entry = {"desktop": "gnome", "architectures": ["amd64"], "hardware": [],
                 "escapeHatch": {"available": False, "reason": "no amd64 build"}}
        self.assertEqual(bootables.t0_of(entry, status())["result"], "pass")
        for change, what in (({"hardware": None}, "hardware list"),
                             ({"escapeHatch": {"available": False, "reason": ""}}, "installer route")):
            with self.subTest(what):
                got = bootables.t0_of({**entry, **change}, status())
                self.assertEqual((got["result"], got["problems"]), ("fail", [f"the entry has no {what}"]))

    def test_t0_without_a_new_status_is_carried_over_unchanged(self):
        t0 = {"result": "pass", "checkedAt": days_ago(5), "digest": "sha256:old", "problems": []}
        out = self.build([listing("kept"), listing("never")], {},
                         ({"id": "kept", "t0": t0, "check": {"ok": True, "checkedAt": t0["checkedAt"]}},))
        self.assertEqual((out["kept"]["t0"], out["never"]["t0"]), (t0, None))
        self.assertIn("t0", out["never"])

    def test_every_entry_and_system_has_a_t0_key(self):
        def offline(url, method="GET", start=0):
            raise OSError("offline")
        with mock.patch.object(bootables.systems, "request", offline):
            catalog = self.build_catalog([listing("aa"), listing("bb")], {"aa": status()}, (), True,
                                         contextlib.nullcontext())
        self.assertTrue(catalog["systems"])
        for item in catalog["entries"] + catalog["systems"]:
            self.assertIn("t0", item, item["id"])

    def test_a_system_boot_result_is_published_from_the_systems_t1_file(self):
        def offline(url, method="GET", start=0):
            raise OSError("offline")
        at = days_ago(1)
        records = json.dumps({"vanilla-os": {"bootedAt": at, "ok": True, "reason": "a graphical screen came up"}})

        def write_records(*_):
            (Path(self.root) / "systems-t1.json").write_text(records)
            return {}
        with mock.patch.object(bootables.systems, "request", offline), \
                mock.patch.object(bootables, "fetch_previous", write_records):
            catalog = self.build_catalog([listing("aa")], {"aa": status()}, (), True, contextlib.nullcontext())
        got = {s["id"]: s["t1"] for s in catalog["systems"]}
        self.assertEqual(got["vanilla-os"], {"result": "pass", "checkedAt": at, "digest": None, "problems": []})
        self.assertIsNone(got["steamos"])

    def test_stale_only_after_120_days(self):
        out = self.build([listing("aa"), listing("bb")], {"aa": status(ageDays=121), "bb": status(ageDays=120)})
        self.assertEqual((out["aa"]["stale"], out["bb"]["stale"]), (True, False))

    def test_escape_hatch_link_signer_and_reason(self):
        out = self.build([listing("good"), listing("off", escapeHatch=False), listing("bad"),
                          listing("arm", architectures=["arm64"]), listing("hub", image="docker.io/o/hub")],
                         {"good": status(), "off": status(), "bad": status(False), "arm": status(), "hub": status()})
        good = out["good"]["escapeHatch"]
        self.assertEqual((good["available"], good["signedBy"], good["imageRef"]),
                         (True, "o/r", "ghcr.io/o/good@sha256:abc"))
        self.assertEqual(good["signer"], {"keyless": "o/r", "args": ["--signed-by", "o/r"]})
        self.assertEqual(good["link"], "tunaos-media-writer://build?bootables=o%2Fgood")
        self.assertNotIn("reason", good)
        reasons = {"off": "its maintainers turned this off", "bad": "the latest check did not pass",
                   "arm": "no amd64 build", "hub": "Escape Hatch reads images from ghcr.io and quay.io only"}
        for id_, reason in reasons.items():
            eh = out[id_]["escapeHatch"]
            self.assertEqual((eh["available"], eh["link"], eh["reason"]), (False, None, reason), id_)

    def test_variants_inherit_screenshots_from_a_sibling_with_the_same_desktop(self):
        shots = [{"file": "a.png", "caption": "c"}]
        out = self.build([listing("plain", name="P", screenshots=shots), listing("nv", name="P", variant="NVIDIA"),
                          listing("kde", name="P", desktop="kde"),
                          listing("dx", name="Q", variant="DX", screenshots=shots), listing("qq", name="Q")], {})
        for id_, donor, name in (("nv", "plain", "P"), ("qq", "dx", "Q DX")):
            self.assertEqual(out[id_]["screenshots"], out[donor]["screenshots"])
            self.assertEqual((out[id_]["screenshotsFrom"], out[id_]["screenshotsFromName"]), (donor, name))
        self.assertEqual(out["kde"]["screenshots"], [])
        self.assertNotIn("screenshotsFrom", out["kde"])

    def test_the_same_linked_screenshot_url_twice_builds(self):
        url = "https://example.org/shot.png"
        shots = [{"url": url, "caption": c, "credit": "o"} for c in ("one", "two")]
        png = io.BytesIO()
        Image.new("RGB", (800, 600)).save(png, "PNG")
        with mock.patch.object(bootables, "download_image", return_value=png.getvalue()):
            out = self.build([listing("aa", screenshots=shots)], {"aa": status()}, no_download=False)
        self.assertEqual([s["caption"] for s in out["aa"]["screenshots"]], ["one", "two"])


    def test_apple_silicon_hardware_categories_are_published_in_catalog(self):
        out = self.build([
            listing("aurora-demo", architectures=["arm64"], hardware=["apple", "aurora"]),
            listing("asahi-demo", architectures=["arm64"], hardware=["apple", "asahi"]),
            listing("ublue-aurora", architectures=["arm64"], keywords=["aurora"]),
        ], {i: status() for i in ("aurora-demo", "asahi-demo", "ublue-aurora")})
        self.assertEqual(out["aurora-demo"]["hardware"], ["apple", "aurora"])
        self.assertEqual(out["asahi-demo"]["hardware"], ["apple", "asahi"])
        self.assertEqual(out["ublue-aurora"]["hardware"], ["arm"])


class Helpers(unittest.TestCase):
    def test_hardware_is_inferred_unless_listed(self):
        data = listing("x-nvidia", keywords=["handheld", "t2"], architectures=["arm64"], desktop="none")
        self.assertEqual(bootables.hardware_for(data), ["nvidia", "handheld", "apple", "arm", "server"])
        self.assertEqual(bootables.hardware_for(listing("plain")), [])
        self.assertEqual(bootables.hardware_for({**data, "hardware": []}), [])

    def test_apple_silicon_boot_stacks_are_explicit_hardware_categories(self):
        self.assertEqual(bootables.hardware_for(listing("x-aurora", keywords=["aurora-silicon"], architectures=["arm64"])),
                         ["apple", "aurora", "arm"])
        self.assertEqual(bootables.hardware_for(listing("x-asahi", keywords=["asahi"], architectures=["arm64"])),
                         ["apple", "asahi", "arm"])
        self.assertEqual(bootables.hardware_for(listing("x-apple-silicon", keywords=["apple-silicon"], architectures=["arm64"])),
                         ["apple", "arm"])
        self.assertEqual(bootables.hardware_for(listing("aurora", keywords=["aurora"], architectures=["amd64"])), [])
        self.assertEqual(bootables.hardware_for(listing("x-explicit", architectures=["arm64"], hardware=["apple", "asahi"])),
                         ["apple", "asahi"])

    def test_check_probes_the_architecture_of_an_arm64_only_listing(self):
        root = temp_dir(self)
        path = root / "image.yml"
        data = listing("arm-only", architectures=["arm64"])
        import yaml
        path.write_text(yaml.safe_dump(data))
        index = {"manifests": [{"platform": {"os": "linux", "architecture": "arm64"}}]}
        completed = subprocess.CompletedProcess([], 0, stdout=json.dumps(index), stderr="")
        info = {"Architecture": "arm64", "Digest": "sha256:abc",
                "Created": days_ago(0), "Labels": {"containers.bootc": "1"}}
        with mock.patch.object(bootables, "run", return_value=completed) as run, \
                mock.patch.object(bootables, "skopeo_json", return_value=info) as skopeo, \
                mock.patch.object(bootables, "cosign_verify", return_value=(True, "o/r", "verified")):
            result = bootables.check_listing(path)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["architectures"], ["arm64"])
        self.assertEqual(
            skopeo.call_args.args[0],
            ["--override-os", "linux", "--override-arch", "arm64", "docker://ghcr.io/o/arm-only:stable"])
        run.assert_called_once()

        # A single-architecture manifest has no manifests list in --raw output.
        single = subprocess.CompletedProcess([], 0, stdout=json.dumps({"schemaVersion": 2}), stderr="")
        single_info = {"Architecture": "arm64", "Digest": "sha256:abc",
                       "Created": days_ago(0), "Labels": {"containers.bootc": "1"}}
        with mock.patch.object(bootables, "run", return_value=single), \
                mock.patch.object(bootables, "skopeo_json", return_value=single_info) as skopeo, \
                mock.patch.object(bootables, "cosign_verify", return_value=(True, "o/r", "verified")):
            result = bootables.check_listing(path)
        self.assertTrue(result["ok"], result)
        self.assertEqual(
            skopeo.call_args.args[0],
            ["--override-os", "linux", "--override-arch", "arm64", "docker://ghcr.io/o/arm-only:stable"])

    def test_signed_by_needs_a_keyless_signature_from_main(self):
        self.assertEqual(bootables.escape_hatch_signed_by(listing("x"), WORKFLOW + "main"), "o/r")
        for data, signer in ((listing("x"), WORKFLOW + "dev"), (listing("x"), None),
                             (listing("x", signature={"key": KEY_URL}), WORKFLOW + "main")):
            self.assertIsNone(bootables.escape_hatch_signed_by(data, signer))

    def test_signer_names_a_branch_or_pins_a_key(self):
        self.assertEqual(bootables.escape_hatch_signer(listing("x"), WORKFLOW + "dev", {})["keyless"], "o/r@dev")
        self.assertIsNone(bootables.escape_hatch_signer(listing("x"), None, {}))
        data, cache = listing("x", signature={"key": KEY_URL}), {}
        digest = hashlib.sha256(b"key").hexdigest()
        with mock.patch.object(bootables.urllib.request, "urlopen", return_value=io.BytesIO(b"key")) as urlopen:
            for _ in range(2):
                signer = bootables.escape_hatch_signer(data, None, cache)
                self.assertEqual((signer["key"], signer["keySha256"]), ("o/r@main:cosign.pub", digest))
        urlopen.assert_called_once()
        with mock.patch.object(bootables.urllib.request, "urlopen", side_effect=OSError), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(bootables.escape_hatch_signer(data, None, {}))

    def test_vm_screenshots(self):
        root = temp_dir(self)
        shots, out = root / "shots", root / "out"
        (shots / "o" / "new").mkdir(parents=True)
        (shots / "o" / "new" / "1.webp").write_bytes(b"new")
        (shots / "o" / "new" / ".hidden").write_bytes(b"no")
        (shots / "o" / "new" / "shots.json").write_text(json.dumps(
            {"takenAt": "2026-01-02T03:04:05Z",
             "shots": [{"file": f, "caption": "Signed in"} for f in ("1.webp", ".hidden", "gone.webp")]}))
        (shots / "o" / "first.webp").write_bytes(b"first")
        self.assertEqual(bootables.vm_screenshots(str(shots), "o", "new", out),
                         [{"url": "images/o/new/vm-1.webp", "caption": "Signed in (virtual machine)",
                           "credit": "Taken automatically by Bootables on 2026-01-02"}])
        first = bootables.vm_screenshots(str(shots), "o", "first", out)
        self.assertEqual([s["url"] for s in first], ["images/o/first/vm-1.webp"])
        self.assertEqual((out / first[0]["url"]).read_bytes(), b"first")
        self.assertEqual(bootables.vm_screenshots(str(shots), "o", "none", out), [])
        self.assertEqual(bootables.vm_screenshots(None, "o", "new", out), [])


if __name__ == "__main__":
    unittest.main()
