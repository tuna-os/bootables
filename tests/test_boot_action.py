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


if __name__ == "__main__":
    unittest.main()
