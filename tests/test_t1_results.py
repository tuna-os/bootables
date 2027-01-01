"""T1 results: what the nightly boot workflow records, and how publishing merges it."""
import contextlib
import datetime as dt
import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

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


def collect(targets, results, jobs=None, picked=NOW):
    """(records, step summary and warnings) of `vmshot.py t1-results`."""
    with tempfile.TemporaryDirectory() as d:
        for name, result in results.items():
            (Path(d) / "in" / name).mkdir(parents=True)
            (Path(d) / "in" / name / "result.json").write_text(
                result if isinstance(result, str) else json.dumps(result))
        argv = ["t1-results", "--targets", json.dumps(targets), "--results", f"{d}/in",
                "--out", f"{d}/out.json", "--summary", f"{d}/summary", "--picked-at", picked]
        if jobs is not None:
            (Path(d) / "jobs").write_text("".join((j if isinstance(j, str) else json.dumps(j)) + "\n" for j in jobs))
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
        names = ["pull", "none", "missing", "garbled", "list", "nook", "deep", "huge"]
        records, summary = collect([target(n) for n in names], {
            "pull": {"ok": False, "mode": "pull", "reason": "registry 503"},
            "none": {"ok": False, "mode": "none", "reason": "did not finish"},
            "garbled": "{", "list": [], "nook": {"ok": "true", "mode": "boot"},
            "deep": "[" * 60_000, "huge": {"ok": True, "reason": "x" * 100_000}})
        self.assertEqual(records, {})
        self.assertIn("0 booted, 0 passed, 0 failed, 8 not recorded", summary)

    def test_id_and_digest_come_from_the_matrix_only(self):
        records, _ = collect([target("mine")], {
            "mine": {"ok": True, "id": "other", "digest": B, "bootedAt": "2099-01-01T00:00:00Z"},
            "other": {"ok": True}})
        self.assertEqual(records, {"mine": {"digest": A, "bootedAt": NOW, "ok": True, "reason": ""}})

    def test_a_reason_that_is_not_text_is_dropped(self):
        records, _ = collect([target("x")], {"x": {"ok": False, "mode": "boot", "reason": [["no"]]}})
        self.assertEqual(records["x"]["reason"], "")

    def test_the_boot_time_is_when_the_boot_job_ended(self):
        """Collecting the same boot again later must not make it look newer."""
        args = [target("x")], {"x": {"ok": True}}, [job("acme/x", 30)]
        first, _ = collect(*args)
        self.assertEqual(first["x"]["bootedAt"], "2027-01-20T01:30:00+00:00")
        self.assertEqual(collect(*args)[0], first)

    def test_unreadable_job_data_only_warns(self):
        error_body = {"message": "Server Error", "status": "502"}
        for bad in (error_body, "<html>502</html>", '{"name": "acme/x"', [], "[" * 60_000,
                    {"name": "acme/x", "started_at": 1, "completed_at": "soon"}):
            with self.subTest(bad=str(bad)[:40]):
                records, summary = collect([target("x")], {"x": {"ok": True}}, [bad])
                # With no job time, the time the targets were picked stands in.
                self.assertEqual(records["x"]["bootedAt"], NOW)
                self.assertIn("boot job-minutes unknown", summary)
                self.assertIn("::warning::", summary)

    def test_a_jobs_call_that_printed_nothing_is_not_zero_minutes(self):
        _, summary = collect([target("x")], {}, [])
        self.assertIn("boot job-minutes unknown", summary)

    def test_a_missing_jobs_file_only_warns(self):
        with tempfile.TemporaryDirectory() as d:
            printed = run("t1-results", "--targets", "[]", "--results", d, "--out", f"{d}/out.json",
                          "--jobs", f"{d}/absent")
        self.assertIn("boot job-minutes unknown", printed)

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
            return {"digest": A, "bootedAt": f"2027-01-{day}T03:00:00Z", "ok": ok, "reason": ""}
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

    def test_one_bad_file_or_record_does_not_stop_the_rest(self):
        good = {"digest": A, "bootedAt": "2027-01-19T03:00:00Z", "ok": True, "reason": "signed in"}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "deep").write_text("[" * 200_000)
            (Path(d) / "huge").write_text(json.dumps({"h": good}) + " " * 2_000_000)
            # Only the four fields are copied, so nothing nested reaches the output.
            nested = "[" * 900 + "]" * 900
            (Path(d) / "extra").write_text(json.dumps({"x": good})[:-2] + f', "more": {nested}}}}}')
            run("t1-merge", "--out", f"{d}/out.json", "--now", NOW, f"{d}/deep", f"{d}/huge", f"{d}/extra")
            merged = json.loads((Path(d) / "out.json").read_text())
        self.assertEqual(merged, {"x": good})


class LostVM(unittest.TestCase):
    """A VM that goes away after QEMU answered is a boot failure, not "no verdict"."""

    def capture(self, serve):
        with tempfile.TemporaryDirectory() as d:
            server = socket.socket(socket.AF_UNIX)
            server.bind(f"{d}/qmp")
            server.listen(1)
            thread = threading.Thread(target=serve, args=(server,), daemon=True)
            thread.start()
            with mock.patch.dict(sys.modules, {"PIL": mock.MagicMock()}), mock.patch.object(vmshot.time, "sleep"):
                run("capture", "--qmp", f"{d}/qmp", "--frames", f"{d}/frames", "--out", f"{d}/shots",
                    "--id", "x", "--owner", "acme", "--ref", "r", "--result", f"{d}/result.json")
            thread.join(5)
            server.close()
            return json.loads((Path(d) / "result.json").read_text())

    @staticmethod
    def handshake(server):
        conn, _ = server.accept()
        f = conn.makefile("rw")
        f.write('{"QMP": {}}\n')
        f.flush()
        f.readline()
        f.write('{"return": {}}\n')
        f.flush()
        return conn, f

    def test_qemu_exits_between_commands(self):
        def serve(server):
            conn, f = self.handshake(server)
            f.close()
            conn.close()
        result = self.capture(serve)
        self.assertEqual((result["ok"], result["mode"]), (False, "desktop"))

    def test_qemu_dies_in_the_middle_of_an_answer(self):
        def serve(server):
            conn, f = self.handshake(server)
            f.readline()
            f.write('{"ret')
            f.close()
            conn.close()
        self.assertIs(self.capture(serve)["ok"], False)


if __name__ == "__main__":
    unittest.main()
