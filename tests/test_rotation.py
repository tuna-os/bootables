"""T1 boot rotation: which desktops `vmshot.py targets --rotate` boots tonight."""
import contextlib
import datetime as dt
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import vmshot  # noqa: E402

NOW = dt.datetime(2027, 1, 20, 3, 0, tzinfo=dt.timezone.utc)
OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64


def entry(name, family=None, **changes):
    return {"id": name, "owner": "acme", "image": f"ghcr.io/acme/{name}", "family": {"id": family or name},
            "desktop": "gnome", "architectures": ["amd64"], "check": {"ok": True, "digest": OLD}, **changes}


def booted(days, digest=OLD, ok=True):
    at = (NOW - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"digest": digest, "bootedAt": at, "ok": ok}


def published(days, digest=OLD, ok=True):
    """An entry's `t1`, as the catalog publishes it."""
    record = booted(days, digest, ok)
    return {"result": "pass" if ok else "fail", "checkedAt": record["bootedAt"], "digest": digest, "problems": []}


def targets(entries, *args, history=None):
    """The exact output of `vmshot.py targets`."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "catalog.json").write_text(json.dumps({"entries": entries}))
        argv = ["vmshot.py", "targets", "--catalog", f"{d}/catalog.json", *args]
        if "--rotate" in args:
            if history is not None:
                (Path(d) / "history.json").write_text(json.dumps(history))
            argv += ["--history", f"{d}/history.json", "--now", NOW.isoformat()]
        out, old = io.StringIO(), sys.argv
        sys.argv = argv
        try:
            with contextlib.redirect_stdout(out):
                assert vmshot.main() == 0
        finally:
            sys.argv = old
    return out.getvalue()


def picked(entries, *args, history=None):
    matrix, count = targets(entries, "--rotate", *args, history=history).splitlines()
    items = json.loads(matrix.removeprefix("matrix="))
    assert count == f"count={len(items)}"
    return [x["id"] for x in items]


class Rotation(unittest.TestCase):
    def test_catalog_order_does_not_matter(self):
        entries = [entry(f"e{i:02}", f"f{i % 7}") for i in range(40)]
        history = {f"e{i:02}": booted(14 + i % 3) for i in range(0, 40, 2)}
        first = picked(entries, history=history)
        for seed in range(5):
            random.Random(seed).shuffle(entries)
            self.assertEqual(picked(entries, history=history), first)

    def test_the_cap_holds_and_a_limit_only_lowers_it(self):
        entries = [entry(f"e{i:02}") for i in range(40)]
        for args, size in (((), 15), (("--limit", "4"), 4), (("--limit", "30"), 15)):
            with self.subTest(args=args):
                self.assertEqual(len(picked(entries, *args)), size)

    def test_a_green_digest_is_skipped_until_it_is_13_days_old(self):
        entries = [entry("fresh"), entry("due")]
        self.assertEqual(picked(entries, history={"fresh": booted(12.99), "due": booted(13)}), ["due"])

    def test_changed_then_never_booted_then_oldest(self):
        entries = [entry("a-old"), entry("b-never"), entry("c-older"), entry("d-changed", check={"ok": True, "digest": NEW})]
        history = {"a-old": booted(14), "c-older": booted(20), "d-changed": booted(1)}
        self.assertEqual(picked(entries, history=history), ["d-changed", "b-never", "c-older", "a-old"])

    def test_a_failed_boot_is_not_skipped(self):
        self.assertEqual(picked([entry("a")], history={"a": booted(1, ok=False)}), ["a"])

    def test_a_malformed_record_counts_as_never_booted(self):
        good = booted(1)
        bad = [None, "x", {}, {**good, "digest": 1}, {**good, "ok": "true"}, {**good, "bootedAt": "yesterday"},
               {**good, "bootedAt": "2027-01-19T00:00:00"}, booted(-30)]
        for record in bad:
            with self.subTest(record=record):
                self.assertEqual(picked([entry("a")], history={"a": record}), ["a"])

    def test_each_round_takes_one_per_cell(self):
        entries = [entry("a1", "a"), entry("a2", "a"), entry("a3", "a"), entry("b1", "b"),
                   entry("a4-kde", "a", desktop="kde"), entry("a5-composefs", "a", backend="composefs")]
        self.assertEqual(picked(entries), ["a1", "a4-kde", "a5-composefs", "b1", "a2", "a3"])

    def test_more_cells_than_the_cap_still_rotate(self):
        entries = [entry(f"e{i:02}") for i in range(20)]
        history = {i: booted(1, ok=False) for i in picked(entries)}
        self.assertEqual(picked(entries, history=history)[:5], [f"e{i}" for i in range(15, 20)])

    def test_90_variants_in_37_cells_are_covered_within_7_nights(self):
        cells = ["big"] * 12 + [f"c{i % 36:02}" for i in range(78)]
        entries = [entry(f"e{i:02}", cell) for i, cell in enumerate(cells)]
        self.assertEqual((len(entries), len(set(cells))), (90, 37))
        history = {}
        for night in range(7):
            now = NOW + dt.timedelta(days=night)
            for e in vmshot.select_rotation(entries, history, now, 15):
                history[e["id"]] = {"digest": OLD, "bootedAt": now.isoformat(), "ok": True}
        self.assertEqual(len(history), 90)

    def test_rotation_never_includes_servers_or_unbootable_entries(self):
        entries = [entry("server", desktop="none"), entry("hidden", hidden=True), entry("arm", architectures=["arm64"]),
                   entry("failed", check={"ok": False, "digest": OLD})]
        self.assertEqual(picked(entries, "--include-servers"), [])

    def test_a_green_boot_in_the_catalog_is_skipped_without_a_history_file(self):
        entries = [entry("green", t1=published(1)), entry("failed", t1=published(1, ok=False)),
                   entry("due", t1=published(13)), entry("never", t1=None)]
        self.assertEqual(picked(entries), ["never", "due", "failed"])

    def test_only_a_newer_history_record_overrides_the_catalog(self):
        green, red = entry("a", t1=published(2)), entry("a", t1=published(2, ok=False))
        cases = ((green, booted(1, ok=False), ["a"]), (green, booted(3, ok=False), []), (green, booted(-1, ok=False), []),
                 (green, "x", []), (red, booted(1), []), (red, booted(3), ["a"]))
        for e, record, expected in cases:
            with self.subTest(t1=e["t1"]["result"], record=record):
                self.assertEqual(picked([e], history={"a": record}), expected)

    def test_output_without_rotate_is_unchanged(self):
        entries = [entry("b"), entry("a", backend="composefs"), entry("s", desktop="none")]
        self.assertEqual(targets(entries), (
            'matrix=[{"id": "a", "owner": "acme", "ref": "ghcr.io/acme/a@' + OLD + '", "backend": "composefs", '
            '"desktop": "gnome"}, {"id": "b", "owner": "acme", "ref": "ghcr.io/acme/b@' + OLD + '", '
            '"backend": "ostree", "desktop": "gnome"}]\ncount=2\n'))


if __name__ == "__main__":
    unittest.main()
