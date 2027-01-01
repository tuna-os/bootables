import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ACTION = Path(__file__).resolve().parent.parent / ".github/actions/boot-image/action.yml"


class PullRetry(unittest.TestCase):
    def pull(self, failures: int) -> tuple[int, int]:
        """Run the pull step with a registry that fails `failures` times."""
        steps = yaml.safe_load(ACTION.read_text())["runs"]["steps"]
        script = next(s["run"] for s in steps if s.get("name") == "Pull the image")
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp, "calls")
            stubs = {
                "sudo": f'echo "$*" >> "{calls}"\n[ "$(wc -l < "{calls}")" -gt {failures} ]',
                "sleep": "exit 0",
            }
            for name, body in stubs.items():
                stub = Path(tmp, name)
                stub.write_text(f"#!/bin/sh\n{body}\n")
                stub.chmod(0o755)
            env = {"PATH": f"{tmp}:{os.environ['PATH']}", "REF": "example.com/os@sha256:0"}
            run = subprocess.run(["bash", "-eo", "pipefail", "-c", script], env=env, capture_output=True)
            return run.returncode, len(calls.read_text().splitlines())

    def test_a_passing_error_is_retried(self):
        self.assertEqual(self.pull(failures=1), (0, 2))

    def test_a_lasting_error_fails(self):
        code, tries = self.pull(failures=99)
        self.assertNotEqual(code, 0)
        self.assertEqual(tries, 3)


class Verdict(unittest.TestCase):
    def verdict(self, require: str) -> tuple[int, str]:
        """Run the verdict step after a boot that left no screenshot."""
        steps = yaml.safe_load(ACTION.read_text())["runs"]["steps"]
        script = next(s["run"] for s in steps if s.get("id") == "verdict")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "boot-result").mkdir()
            Path(tmp, "boot-result/result.json").write_text('{"ok": false, "reason": "no desktop"}')
            summary = Path(tmp, "summary")
            env = {"PATH": os.environ["PATH"], "ID": "os", "OWNER": "me", "REF": "example.com/os@sha256:0",
                   "REQUIRE": require, "GITHUB_OUTPUT": f"{tmp}/output", "GITHUB_STEP_SUMMARY": str(summary)}
            run = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=tmp, env=env, capture_output=True)
            return run.returncode, summary.read_text() if summary.exists() else ""

    def test_no_screenshots_only_warns_when_not_required(self):
        code, summary = self.verdict("false")
        self.assertEqual(code, 0)
        self.assertIn("no desktop | 0 in the", summary)

    def test_no_screenshots_fails_when_required(self):
        code, summary = self.verdict("true")
        self.assertEqual(code, 1)
        self.assertIn("no desktop | 0 in the", summary)

    def test_a_boot_that_left_no_result_is_not_marked_as_a_boot_failure(self):
        """A failed pull or setup leaves no result; T1 must not record it."""
        steps = yaml.safe_load(ACTION.read_text())["runs"]["steps"]
        script = next(s["run"] for s in steps if s.get("id") == "verdict")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "boot-result").mkdir()
            env = {"PATH": os.environ["PATH"], "ID": "os", "OWNER": "me", "REF": "example.com/os@sha256:0",
                   "REQUIRE": "false", "GITHUB_OUTPUT": f"{tmp}/output", "GITHUB_STEP_SUMMARY": f"{tmp}/summary"}
            subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=tmp, env=env, check=True, capture_output=True)
            result = json.loads(Path(tmp, "boot-result/result.json").read_text())
        self.assertEqual((result["ok"], result["mode"]), (False, "none"))


if __name__ == "__main__":
    unittest.main()
