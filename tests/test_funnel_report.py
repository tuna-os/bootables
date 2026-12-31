"""The weekly funnel report (issue #151), on fixture data; no network."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import funnel_report  # noqa: E402

ENV = {"GOATCOUNTER_SITE": "https://example.goatcounter.com/", "GOATCOUNTER_TOKEN": "s3cret-token"}
DATES = ["--start", "2026-12-21", "--end", "2026-12-27"]


def page(counts, more=False, first_id=1):
    return {"hits": [{"path_id": first_id + i, "path": p, "count": c} for i, (p, c) in enumerate(counts.items())],
            "more": more}


def run(args, pages=None, env=ENV):
    """Runs main(); with pages, the API is a stand-in that serves them in turn."""
    asked, out, err = [], io.StringIO(), io.StringIO()
    served = iter(pages or [])

    def fetch(request, **_):
        asked.append(request)
        reply = next(served)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply).encode())

    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(funnel_report.OPENER, "open", fetch), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = funnel_report.main(DATES + args)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), f"{err.getvalue()}{code}", asked


def saved(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "hits.json"
        path.write_text(json.dumps(data))
        return run(["--file", str(path)], env={})


def row(name, count):
    return f"| `{name}` | {count} |"


class FunnelReport(unittest.TestCase):
    def test_counts_and_largest_drop(self):
        code, out, _, _ = saved(page({"funnel/catalog_view": 100, "/funnel/desktop_view": 80,
                                      "funnel/download_click": 6, "funnel/deeplink_attempt": 2,
                                      "funnel/recommendation_shown": 30, "/funnel/unknown": 7,
                                      "/catalog_view": 999}))
        self.assertEqual(code, 0)
        for name, count in [("catalog_view", 100), ("desktop_view", 80), ("download_click", 6),
                            ("deeplink_attempt", 2), ("recommendation_shown", 30)]:
            self.assertIn(row(name, count), out)
        self.assertNotIn("999", out)
        self.assertNotIn("unknown", out)
        self.assertIn("2026-12-21 to 2026-12-27", out)
        self.assertIn("Largest drop-off: `desktop_view` (80) to leaving for the app (8): 90% fewer", out)
        self.assertIn("opt-in sample", out)
        self.assertIn("not linked visits", out)
        self.assertIn("counted more than once", out)

    def test_missing_events_are_zero_and_a_rise_is_not_a_drop(self):
        _, out, _, _ = saved(page({"funnel/catalog_view": 10, "funnel/desktop_view": 25}))
        for name in ("recommendation_none", "backup_checklist_view", "download_click"):
            self.assertIn(row(name, 0), out)
        self.assertIn("Largest drop-off: `desktop_view` (25) to leaving for the app (0): 100% fewer", out)

        _, out, _, _ = saved(page({"funnel/catalog_view": 5, "funnel/desktop_view": 8, "funnel/download_click": 9}))
        self.assertIn("No drop-off", out)
        self.assertNotRegex(out, r"-\d+%")
        self.assertNotIn("Largest drop-off:", out)

    def test_all_zero_week(self):
        code, out, _, _ = saved({"hits": [], "more": False})
        self.assertEqual(code, 0)
        for name in funnel_report.EVENTS:
            self.assertIn(row(name, 0), out)
        self.assertIn("Not enough data", out)
        self.assertNotIn("Largest drop-off:", out)

    def test_saved_file_with_more_pages_is_refused(self):
        code, out, err, _ = saved(page({"funnel/catalog_view": 1}, more=True))
        self.assertNotEqual(code, 0)
        self.assertEqual(out, "")
        self.assertIn("more", err)

    def test_live_api_follows_pages(self):
        code, out, err, asked = run([], [page({"funnel/catalog_view": 12, "/other": 3}, more=True),
                                         page({"funnel/desktop_view": 4}, first_id=3)])
        self.assertEqual(code, 0)
        self.assertIn(row("catalog_view", 12), out)
        self.assertIn(row("desktop_view", 4), out)
        urls = [urllib.parse.urlsplit(r.full_url) for r in asked]
        self.assertEqual([u.netloc + u.path for u in urls], ["example.goatcounter.com/api/v0/stats/hits"] * 2)
        first, second = [dict(urllib.parse.parse_qsl(u.query)) for u in urls]
        self.assertEqual(first, {"start": "2026-12-21T00:00:00Z", "end": "2026-12-27T23:59:59Z", "limit": "100"})
        self.assertEqual(second["exclude_paths"], "1,2")
        self.assertEqual(asked[0].get_header("Authorization"), "Bearer s3cret-token")
        self.assertNotIn("s3cret", out + err)

    def test_live_api_failures_do_not_print_the_token(self):
        code, out, err, _ = run([], [OSError("boom")])
        self.assertNotEqual(code, 0)
        self.assertNotIn("s3cret", out + err)
        # Never send the token in the clear, or ask at all without both settings.
        for env in ({}, {**ENV, "GOATCOUNTER_SITE": "http://example.goatcounter.com"}):
            code, _, err, asked = run([], env=env)
            self.assertNotEqual(code, 0)
            self.assertEqual(asked, [])
            self.assertNotIn("s3cret", err)

    def test_event_list_matches_the_site(self):
        source = (ROOT / "site" / "funnel.js").read_text()
        listed = re.search(r"var EVENTS = (\[.*?\]);", source, re.S).group(1)
        self.assertEqual(funnel_report.EVENTS, json.loads(listed))


if __name__ == "__main__":
    unittest.main()
