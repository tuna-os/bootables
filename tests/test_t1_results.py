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


def collect(targets, results, jobs=None, picked=NOW, retried=None, stats=None):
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
        if retried is not None:
            argv += ["--retried", json.dumps(retried)]
        if stats:
            argv += ["--stats", stats]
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
        self.assertNotIn("::warning::T1 used", summary)


def retry(targets, results):
    """The matrix and count `vmshot.py t1-retry` prints."""
    with tempfile.TemporaryDirectory() as d:
        for name, result in results.items():
            (Path(d) / name).mkdir(parents=True)
            (Path(d) / name / "result.json").write_text(
                result if isinstance(result, str) else json.dumps(result))
        out = dict(line.split("=", 1) for line in run(
            "t1-retry", "--targets", json.dumps(targets), "--results", d).splitlines())
    return json.loads(out["matrix"]), int(out["count"])


class Retry(unittest.TestCase):
    def test_only_targets_with_no_verdict_are_retried(self):
        names = ["pass", "fail", "install", "pull", "none", "missing", "garbled"]
        targets = [target(n) for n in names]
        matrix, count = retry(targets, {
            "pass": {"ok": True, "mode": "desktop"}, "fail": {"ok": False, "mode": "boot"},
            "install": {"ok": False, "mode": "install"}, "pull": {"ok": False, "mode": "pull"},
            "none": {"ok": False, "mode": "none"}, "garbled": "{"})
        self.assertEqual(matrix, targets[3:])
        self.assertEqual(count, 4)

    def test_an_artifact_for_an_id_that_was_not_picked_is_ignored(self):
        self.assertEqual(retry([target("mine")], {
            "mine": {"ok": True}, "other": {"ok": False, "mode": "pull"}}), ([], 0))


class Stats(unittest.TestCase):
    def stats(self, targets, results, retried, jobs):
        with tempfile.TemporaryDirectory() as d:
            records, summary = collect(targets, results, jobs, retried=retried, stats=f"{d}/stats.json")
            return records, summary, json.loads(Path(f"{d}/stats.json").read_text())

    def test_retry_times_minutes_and_stats(self):
        targets = [{**target(n), "cell": f"fedora/{n}/amd64/ostree"} for n in ("first", "again", "lost")]
        records, summary, stats = self.stats(
            targets, {"first": {"ok": True}, "again": {"ok": False, "mode": "boot"},
                      "lost": {"ok": False, "mode": "pull"}},
            targets[1:], [job("acme/first", 10), job("acme/again", 20), job("retry acme/again", 50),
                          job("acme/lost", 5), job("retry acme/lost", 6)])
        self.assertEqual(records["first"]["bootedAt"], "2027-01-20T01:10:00+00:00")
        self.assertEqual(records["again"]["bootedAt"], "2027-01-20T01:50:00+00:00")
        self.assertEqual(stats, {
            "picked": 3, "noVerdict": 2, "recovered": 1, "unrecorded": 1, "jobMinutes": 91,
            "flaked": [{"id": "again", "cell": "fedora/again/amd64/ostree"},
                       {"id": "lost", "cell": "fedora/lost/amd64/ostree"}]})
        self.assertIn("91 boot job-minutes", summary)
        self.assertIn("flake rate 66.7%", summary)
        self.assertIn("::warning::T1 flake rate", summary)

    def test_both_attempts_count_against_the_budget(self):
        _, summary, _ = self.stats([target("x")], {}, [target("x")],
                                   [job("acme/x", 400), job("retry acme/x", 51)])
        self.assertIn("::warning::T1 used 451 boot job-minutes", summary)

    def test_no_flake_no_warning_and_unknown_minutes(self):
        _, summary, stats = self.stats([target("x")], {"x": {"ok": True}}, [], [])
        self.assertEqual((stats["noVerdict"], stats["jobMinutes"], stats["flaked"]), (0, None, []))
        self.assertIn("flake rate 0.0%", summary)
        self.assertNotIn("T1 flake rate", summary)

    def test_a_flake_without_a_retry_still_counts(self):
        """The retry selection can fail; the first attempts still had no verdict."""
        _, _, stats = self.stats([target("x")], {}, [], [job("acme/x", 1)])
        self.assertEqual((stats["noVerdict"], stats["recovered"], stats["unrecorded"]), (1, 0, 1))


def stats_file(picked=10, flaked=(), minutes=300):
    """A t1-stats.json; `flaked` is (id, cell) pairs."""
    return {"picked": picked, "noVerdict": len(flaked), "recovered": 0, "unrecorded": 0,
            "jobMinutes": minutes, "flaked": [{"id": i, "cell": c} for i, c in flaked]}


def ago(days, **extra):
    return (dt.datetime.fromisoformat(NOW) - dt.timedelta(days=days, **extra)).isoformat()


class Window(unittest.TestCase):
    def window(self, *runs):
        """(step summary, printed warnings) of `t1-window` over (time, content) runs."""
        with tempfile.TemporaryDirectory() as d:
            argv = ["t1-window", "--now", NOW, "--summary", f"{d}/summary"]
            for i, (at, content) in enumerate(runs):
                path = Path(d) / str(i)
                if content is not None:
                    path.write_text(content if isinstance(content, str) else json.dumps(content))
                argv += ["--run", at, str(path)]
            printed = run(*argv)
            return (Path(d) / "summary").read_text(), printed

    def test_a_run_14_days_old_counts_and_an_older_one_does_not(self):
        summary, _ = self.window((ago(14), stats_file(minutes=100)),
                                 (ago(14, seconds=1), stats_file(minutes=7)), (ago(0), stats_file(minutes=200)))
        self.assertIn("2 runs on 2 days, 2027-01-06 to 2027-01-20", summary)
        self.assertIn("300 boot job-minutes", summary)

    def test_the_rate_is_of_the_sums_and_warns_above_the_budget(self):
        # Per run 100% and 0%, whose mean is 50%; of the sums, 1 in 20 is at the budget.
        one = (ago(1), stats_file(1, [("x", "f/gnome/amd64/ostree")]))
        summary, printed = self.window(one, (ago(0), stats_file(19)))
        self.assertIn("flake rate 5.0% (1 of 20", summary)
        self.assertNotIn("::warning::", printed)
        summary, printed = self.window(one, (ago(0), stats_file(18)))
        self.assertIn("flake rate 5.3% (1 of 19", summary)
        self.assertIn("::warning::T1 flake rate", printed)

    def test_the_counts_are_summed_and_the_flaky_listed_most_first(self):
        a, b = ("a", "cell-a"), ("b", "cell-b")
        first = {**stats_file(flaked=[a, b]), "recovered": 2, "unrecorded": 1}
        summary, _ = self.window((ago(1), first), (ago(0), {**stats_file(flaked=[b]), "recovered": 1}))
        self.assertIn("20 picked, 3 with no verdict, 3 recovered by a retry, 1 unrecorded", summary)
        self.assertIn("Cells that flaked: cell-b (2), cell-a (1)", summary)
        self.assertIn("Entries that flaked: b (2), a (1)", summary)

    def test_unknown_job_minutes_are_not_zero(self):
        summary, _ = self.window((ago(2), stats_file(minutes=300)), (ago(1), stats_file(minutes=None)),
                                 (ago(0), stats_file(minutes=100)))
        self.assertIn("400 boot job-minutes, mean 200 a night over 2 nights", summary)
        self.assertIn("1 run with unknown job-minutes", summary)
        # A night with one run unknown is left out of the mean, not counted in part.
        summary, _ = self.window((ago(1), stats_file(minutes=300)), (ago(0), stats_file(minutes=90)),
                                 (ago(0, minutes=1), stats_file(minutes=None)))
        self.assertIn("390 boot job-minutes, mean 300 a night over 1 night", summary)
        summary, _ = self.window((ago(0), stats_file(minutes=None)))
        self.assertIn("boot job-minutes unknown", summary)

    def test_bad_inputs_are_ignored_with_a_warning(self):
        bad = ["{", "{}", "[]", "[" * 60_000, None, json.dumps(stats_file()) + " " * 100_000,
               {**stats_file(), "picked": "10"}, {**stats_file(), "picked": True},
               {**stats_file(), "noVerdict": -1}, {**stats_file(), "jobMinutes": float("nan")},
               {**stats_file(), "jobMinutes": 10**400}, {**stats_file(), "flaked": [1]}]
        runs = [(ago(0), content) for content in bad]
        runs += [(ago(-1), stats_file()), ("yesterday", stats_file()), (ago(1), stats_file(picked=4))]
        summary, printed = self.window(*runs)
        self.assertIn("1 run on 1 day", summary)
        self.assertIn("4 picked", summary)
        self.assertEqual(printed.count("::warning::"), len(runs) - 1)

    def test_no_runs_or_nothing_picked_has_no_rate(self):
        summary, printed = self.window()
        self.assertIn("0 runs", summary)
        self.assertIn("less than 14 days", summary)
        self.assertIn("flake rate unknown", summary)
        summary, printed = self.window((ago(0), stats_file(picked=0, minutes=0)))
        self.assertIn("flake rate unknown", summary)
        self.assertNotIn("::warning::", printed)

    def test_short_coverage_is_said_until_14_days_have_runs(self):
        runs = [(ago(n), stats_file()) for n in range(14)]
        self.assertIn("less than 14 days", self.window(*runs[:13])[0])
        self.assertNotIn("less than 14 days", self.window(*runs)[0])
        # Two runs far apart are still two days of data.
        self.assertIn("less than 14 days", self.window(runs[0], runs[13])[0])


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
