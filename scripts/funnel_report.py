#!/usr/bin/env python3
"""Weekly funnel report (issue #151) from GoatCounter's GET /api/v0/stats/hits.

Reads a saved response (--file) or the live API, with the site in
GOATCOUNTER_SITE and an API token that may only read statistics in
GOATCOUNTER_TOKEN. Prints Markdown.
"""
import argparse
import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

# The same list as EVENTS in site/funnel.js; a test compares them.
EVENTS = ["catalog_view", "desktop_view", "recommendation_shown", "recommendation_none",
          "backup_checklist_view", "download_click", "deeplink_attempt"]
SIDE = ["recommendation_shown", "recommendation_none", "backup_checklist_view"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token to wherever it points."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def fetch_hits(start, end):
    site = os.environ.get("GOATCOUNTER_SITE", "").rstrip("/")
    token = os.environ.get("GOATCOUNTER_TOKEN", "")
    if not site.startswith("https://") or not token:
        sys.exit("Set GOATCOUNTER_SITE (https://...) and GOATCOUNTER_TOKEN, or pass --file.")
    query = {"start": f"{start}T00:00:00Z", "end": f"{end}T23:59:59Z", "limit": 100}
    hits, seen = [], []
    while True:
        request = urllib.request.Request(
            f"{site}/api/v0/stats/hits?{urllib.parse.urlencode(query)}",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with OPENER.open(request, timeout=30) as response:
                data = json.load(response)
        except (OSError, ValueError) as err:
            sys.exit(f"Could not read the statistics: {err}")
        hits += data["hits"]
        if not data["more"]:
            return hits
        new = [hit["path_id"] for hit in data["hits"] if hit["path_id"] not in seen]
        if not new:
            sys.exit("Could not read the statistics: the API repeats pages.")
        seen += new
        query["exclude_paths"] = ",".join(map(str, seen))


def saved_hits(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if data["more"]:
        sys.exit(f"{path} is only the first page (it says there are more); use the live API.")
    return data["hits"]


def count_events(hits):
    counts = dict.fromkeys(EVENTS, 0)
    for hit in hits:
        prefix, _, name = hit["path"].removeprefix("/").partition("/")
        if prefix == "funnel" and name in counts:
            counts[name] += hit["count"]
    return counts


def drop_off(counts):
    """The lines naming the largest drop between comparable steps."""
    steps = [("`catalog_view`", counts["catalog_view"]), ("`desktop_view`", counts["desktop_view"]),
             ("leaving for the app", counts["download_click"] + counts["deeplink_attempt"])]
    lines, drops = [], []
    for (before, earlier), (after, later) in zip(steps, steps[1:], strict=False):
        pair = f"{before} ({earlier}) to {after} ({later})"
        if not earlier:
            lines.append(f"Not enough data: {pair}.")
        elif later >= earlier:
            lines.append(f"No drop-off: {pair}.")
        else:
            share = (earlier - later) / earlier
            drops.append((share, f"{pair}: {share:.0%} fewer"))
    if drops:
        lines.insert(0, f"Largest drop-off: {max(drops, key=lambda d: d[0])[1]}.")
    return lines


def report(counts, start, end):
    def table(names):
        return ["| Event | Count |", "| --- | ---: |", *(f"| `{n}` | {counts[n]} |" for n in names)]

    return "\n".join([
        f"# Funnel report, {start} to {end}", "",
        "These counts are an opt-in sample of events, not linked visits, so one person can be"
        " counted more than once.", "",
        "## Funnel steps", "", *table(n for n in EVENTS if n not in SIDE), "",
        "Leaving for the app is `download_click` plus `deeplink_attempt`.", "",
        "## Side counts", "", *table(SIDE), "",
        "## Drop-off", "", "\n\n".join(drop_off(counts))])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--start", "--end"):
        parser.add_argument(name, required=True, type=datetime.date.fromisoformat,
                            help="UTC day, YYYY-MM-DD, included")
    parser.add_argument("--file", help="a saved API response, instead of the live API")
    args = parser.parse_args(argv)
    hits = saved_hits(args.file) if args.file else fetch_hits(args.start, args.end)
    print(report(count_events(hits), args.start, args.end))
    return 0


if __name__ == "__main__":
    sys.exit(main())
