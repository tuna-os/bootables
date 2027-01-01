"""T1 results: what the nightly boot workflow records, and how publishing merges it."""
import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import vmshot  # noqa: E402

NOW = "2027-01-20T03:00:00+00:00"
A, B = "sha256:" + "a" * 64, "sha256:" + "b" * 64


def run(*argv):
    out, old = io.StringIO(), sys.argv
    sys.argv = ["vmshot.py", *argv]
    try:
        with contextlib.redirect_stdout(out):
            assert vmshot.main() == 0
    finally:
        sys.argv = old
    return out.getvalue()


def target(name, digest=A):
    return {"id": name, "owner": "acme", "ref": f"ghcr.io/acme/{name}@{digest}"}


def collect(targets, results, jobs=None):
    """(records, step summary and warnings) of `vmshot.py t1-results`."""
    with tempfile.TemporaryDirectory() as d:
        for name, result in results.items():
            (Path(d) / "in" / name).mkdir(parents=True)
            (Path(d) / "in" / name / "result.json").write_text(
                result if isinstance(result, str) else json.dumps(result))
        argv = ["t1-results", "--targets", json.dumps(targets), "--results", f"{d}/in",
                "--out", f"{d}/out.json", "--summary", f"{d}/summary", "--now", NOW]
        if jobs is not None:
            (Path(d) / "jobs").write_text("".join(json.dumps(j) + "\n" for j in jobs))
            argv += ["--jobs", f"{d}/jobs"]
        printed = run(*argv)
        return json.loads((Path(d) / "out.json").read_text()), (Path(d) / "summary").read_text() + printed


def job(name, minutes):
    end = dt.datetime(2027, 1, 20, 1, 0) + dt.timedelta(minutes=minutes)
    return {"name": name, "started_at": "2027-01-20T01:00:00Z", "completed_at": end.isoformat() + "Z"}


class Collect(unittest.TestCase):
    def test_a_pass_and_a_boot_failure_are_recorded(self):
        records, summary = collect([target("good"), target("bad", B)], {
            "good": {"ok": True, "mode": "desktop", "reason": "signed in"},
            "bad": {"ok": False, "mode": "boot", "reason": "no desktop"}})
        self.assertEqual(records, {
            "good": {"digest": A, "bootedAt": NOW, "ok": True, "reason": "signed in"},
            "bad": {"digest": B, "bootedAt": NOW, "ok": False, "reason": "no desktop"}})
        self.assertIn("2 booted, 1 passed, 1 failed, 0 not recorded", summary)

    def test_an_install_failure_is_a_failure(self):
        records, _ = collect([target("x")], {"x": {"ok": False, "mode": "install", "reason": "no"}})
        self.assertIs(records["x"]["ok"], False)

    def test_pull_failures_and_missing_results_are_left_out(self):
        names = ["pull", "none", "missing", "garbled", "list", "nook"]
        records, summary = collect([target(n) for n in names], {
            "pull": {"ok": False, "mode": "pull", "reason": "registry 503"},
            "none": {"ok": False, "mode": "none", "reason": "did not finish"},
            "garbled": "{", "list": [], "nook": {"ok": "true", "mode": "boot"}})
        self.assertEqual(records, {})
        self.assertIn("0 booted, 0 passed, 0 failed, 6 not recorded", summary)

    def test_id_and_digest_come_from_the_matrix_only(self):
        records, _ = collect([target("mine")], {
            "mine": {"ok": True, "id": "other", "digest": B, "bootedAt": "2099-01-01T00:00:00Z"},
            "other": {"ok": True}})
        self.assertEqual(records, {"mine": {"digest": A, "bootedAt": NOW, "ok": True, "reason": ""}})

    def test_boot_job_minutes_over_budget_warn(self):
        targets = [target("x"), target("y")]
        _, summary = collect(targets, {}, [job("acme/x", 200), job("acme/y", 251), job("targets", 99)])
        self.assertIn("451 boot job-minutes", summary)
        self.assertIn("::warning::", summary)
        _, summary = collect(targets, {}, [job("acme/x", 450)])
        self.assertNotIn("::warning::", summary)


class Merge(unittest.TestCase):
    def test_the_newest_record_wins_per_id(self):
        def record(day, ok):
            return {"digest": A, "bootedAt": f"2027-01-{day}T03:00:00Z", "ok": ok}
        with tempfile.TemporaryDirectory() as d:
            for name, records in {"new": {"x": record("19", False)},
                                  "old": {"x": record("18", True), "y": record("18", True)},
                                  "future": {"x": record("30", True), "z": {"ok": True}}}.items():
                (Path(d) / name).write_text(json.dumps(records))
            (Path(d) / "broken").write_text("{")
            files = [f"{d}/{n}" for n in ("new", "old", "future", "broken", "absent")]
            printed = run("t1-merge", "--out", f"{d}/out.json", "--now", NOW, *files)
            merged = json.loads((Path(d) / "out.json").read_text())
        self.assertEqual(merged, {"x": record("19", False), "y": record("18", True)})
        self.assertIn("::warning::", printed)


if __name__ == "__main__":
    unittest.main()
