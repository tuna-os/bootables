#!/usr/bin/env python3
"""Systems in the catalog that are not bootc images: systems/<id>.yml.

They sit in their own `systems` list in catalog.json, never in `entries`:
installers such as Escape Hatch read `entries` and install what they find
there with bootc, which cannot work for these.

  systems.py matrix [--only ID,ID] [--changed FILE]
      A GitHub Actions matrix of the systems that have a boot test.

  systems.py fetch ID --out DIR
      Download a system, compare it with the project's checksum, unpack it and
      print the file and how to attach it.

  systems.py look --id ID --qmp SOCKET --frames DIR --out DIR --result FILE
      Wait for the running VM's screen to settle, keep a screenshot, and write
      whether a graphical screen came up.

  systems.py results --matrix MATRIX --results DIR --out FILE
      Record the run's boots: {"<id>": {"bootedAt", "ok", "reason"}}, only for
      the ids in MATRIX whose DIR/<id>/result.json holds a verdict.

  systems.py merge --out FILE RESULTS...
      Keep the newest record of each system from several runs' results.

  systems.py links
      Check that every page, evidence link and boot test download still works.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYSTEMS = ROOT / "systems"
SCHEMA_FILE = ROOT / "schema" / "system.schema.json"
# The folder of these systems' screenshots on the vm-screenshots branch and on
# the site. No GitHub account can have this name, so it never meets a listing's.
SHOTS_OWNER = "_systems"
RULES = ("readOnlyRoot", "imageBased", "sandboxedApps")
USER_AGENT = "bootables-catalog (+https://github.com/tuna-os/bootables)"
CHUNK = 1024 * 1024
RETRY_WAIT = 10  # seconds


def paths(root: Path = SYSTEMS) -> list[Path]:
    return sorted(root.glob("*.yml")) if root.is_dir() else []


def load(path: Path) -> dict:
    import yaml
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: not a YAML mapping")
    return data


def problems(path: Path, taken_ids: dict) -> list[str]:
    import jsonschema
    where = f"systems/{path.name}"
    try:
        data = load(path)
    except Exception as exc:  # noqa: BLE001
        return [f"{where}: cannot read YAML: {exc}"]
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_FILE.read_text()))
    try:
        errs = [f"{where}: {'/'.join(map(str, e.path)) or '(top)'}: {e.message}" for e in validator.iter_errors(data)]
    except RecursionError:
        return [f"{where}: values are nested too deeply"]
    if errs:
        return errs
    if data["id"] != path.stem:
        errs.append(f"{where}: id '{data['id']}' must match its file name")
    if data["id"] in taken_ids:
        errs.append(f"{where}: id '{data['id']}' is already used by an image listing")
    if data.get("boot") == "installer" and "installer" not in data:
        errs.append(f"{where}: boot is `installer`, but there is no installer")
    for key in ("installer", "boot"):
        if not isinstance(data.get(key), dict):
            continue
        part = data[key]
        templated = any("{latest" in u for u in [*part["urls"], part.get("sha256", "")])
        if templated != ("latest" in part):
            errs.append(f"{where}: {key}.latest and {{latest}} in a link go together")
        if "latest" in part:
            try:
                if re.compile(part["latest"]["pattern"]).groups != 1:
                    errs.append(f"{where}: {key}.latest.pattern needs exactly one group")
            except (re.error, OverflowError, RecursionError) as exc:
                errs.append(f"{where}: {key}.latest.pattern is not a valid regular expression: {exc}")
    return errs


def record_of(record, now: dt.datetime) -> tuple[dt.datetime, dict] | None:
    """A boot record and when it booted, or None when malformed or in the future."""
    import vmshot
    try:
        text, ok = record["bootedAt"], record["ok"]
        at = vmshot.parse_time(text)
    except (KeyError, TypeError, ValueError):
        return None
    if not isinstance(ok, bool) or at > now:
        return None
    return at, {"bootedAt": text, "ok": ok, "reason": vmshot.short_reason(record.get("reason"))}


def newest_records(files: list[str], now: dt.datetime) -> dict[str, dict]:
    """The newest record of each system in these results files."""
    import vmshot
    newest_of: dict = {}
    for name in files:
        try:
            items = list(vmshot.read_small_json(Path(name), vmshot.MERGE_BYTES).items())
        except (OSError, ValueError, AttributeError) as exc:
            print(f"::warning::system boot results in {name} are ignored: {exc}")
            continue
        for sid, record in items:
            new = record_of(record, now)
            if new and (sid not in newest_of or newest_of[sid][0] < new[0]):
                newest_of[sid] = new
            elif not new:
                print(f"::warning::{sid!r}: boot result ignored, it is malformed or dated in the future")
    return {sid: record for sid, (_, record) in newest_of.items()}


def t1_of(record: dict | None, published, now: dt.datetime) -> dict | None:
    """A system's `t1` block: the newer of a new record and the published block,
    with its own date. A system has no image, so no digest."""
    import vmshot
    new = record and {"result": "pass" if record["ok"] else "fail", "checkedAt": record["bootedAt"],
                      "digest": None, "problems": [] if record["ok"] else [record["reason"] or "the boot test failed"]}
    try:
        old_at = vmshot.parse_time(published["checkedAt"])
        if published["result"] not in ("pass", "fail") or old_at > now:
            return new
    except (KeyError, TypeError, ValueError):
        return new
    return new if new and vmshot.parse_time(new["checkedAt"]) > old_at else published


def catalog(shots_folder: str | None, out: Path, screenshots, previous: dict | None = None,
            t1_results: str | None = None, now: dt.datetime | None = None) -> list[dict]:
    """The `systems` list for catalog.json. `screenshots` copies one system's VM
    screenshots into the site (bootables.vm_screenshots); `previous` is the last
    published catalog, and `t1_results` a file of new boot records."""
    published = {s["id"]: s for s in (previous or {}).get("systems", [])}
    before = {sid: s.get("installer") for sid, s in published.items()}
    built = now or dt.datetime.now(dt.timezone.utc)
    records = newest_records([t1_results], built) if t1_results and Path(t1_results).is_file() else {}
    listed = []
    for path in paths():
        data = load(path)
        entry = {k: v for k, v in data.items() if k not in ("boot", "installer")}
        entry["screenshots"] = screenshots(shots_folder, SHOTS_OWNER, entry["id"], out)
        entry["installer"] = None
        failed = []
        if "installer" in data and "amd64" in data["architectures"]:
            try:
                entry["installer"] = resolve_installer(data["installer"])
            except Exception as exc:  # noqa: BLE001 - one project's site must not stop the catalog
                print(f"::warning::{entry['id']}: keeping the last installer: {exc}")
                entry["installer"] = before.get(entry["id"])
                failed.append(f"the installer could not be resolved: {exc}")
        try:
            with request(data["download"]):
                pass
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::{entry['id']}: the download page did not answer: {exc}")
            failed.append(f"the download page did not answer: {exc}")
        # T0 (docs/testing-tiers.md). A system has no image, so no digest.
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry["t0"] = {"result": "fail" if failed else "pass", "checkedAt": now, "digest": None, "problems": failed}
        # T1 is published evidence only: it changes no gating or featuring.
        entry["t1"] = (t1_of(records.get(entry["id"]), published.get(entry["id"], {}).get("t1"), built)
                       if "boot" in data else None)
        listed.append(entry)
    return listed


def file_name(url: str) -> str:
    return re.sub(r"\.part\d+$", "", url.rsplit("/", 1)[-1])


def resolve_installer(installer: dict) -> dict:
    """The newest installer, for catalog.json, which is signed: its links, the
    project's checksum file and, when the links name one version, the checksum
    itself. A link that always means the newest build gets no checksum here: the
    project can replace the file before the next catalog."""
    urls, sums = links_of(installer)
    name = file_name(urls[0])
    with request(sums) as r:
        want = expected_sum(r.read(CHUNK).decode(errors="replace"), name)
    if want is None:
        raise RuntimeError(f"the project's checksum file does not name {name}")
    sizes = []
    for url in urls:
        with request(url, "HEAD") as r:
            sizes.append(int(r.headers.get("Content-Length") or 0))
    return {"name": name, "urls": urls, "bytes": sum(sizes) if all(sizes) else None,
            "sha256Url": sums, "sha256": want if "latest" in installer else None, "note": installer.get("note")}


# ---------------------------------------------------------------- boot test

def request(url: str, method: str = "GET", start: int = 0):
    headers = {"User-Agent": USER_AGENT}
    if start:
        headers["Range"] = f"bytes={start}-"
    # GitHub's API turns away anonymous callers after 60 requests an hour, and
    # hosted runners share addresses. No other site ever gets the token.
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers, method=method), timeout=60)


def fill(url: str, latest: str | None) -> str:
    if latest is None:
        return url
    dotted = f"{latest[:4]}.{latest[4:6]}.{latest[6:]}" if re.fullmatch(r"\d{8}", latest) else latest
    return url.replace("{latestDotted}", dotted).replace("{latest}", latest)


def newest(text: str, pattern: str) -> str:
    # Numbers compare as numbers, so 6.0.10 comes after 6.0.8.
    # The split leaves runs of ASCII digits at the odd places; anything else is text.
    found = sorted(set(re.findall(pattern, text)),
                   key=lambda v: [int(p) if i % 2 else p for i, p in enumerate(re.split(r"([0-9]+)", v))])
    if not found:
        raise RuntimeError("no version found where the listing says to look")
    return found[-1]


def expected_sum(text: str, name: str) -> str | None:
    """The checksum of `name` in a sha256sum file, or the only one in it."""
    rows = re.findall(r"(?mi)^([0-9a-f]{64})(?:[ \t]+\*?(\S+))?[ \t]*\r?$", text)
    for digest, file in rows:
        if file.rsplit("/", 1)[-1] == name:
            return digest.lower()
    return rows[0][0].lower() if len(rows) == 1 and not rows[0][1] else None


def boot_of(system: dict) -> dict | None:
    """What the boot test starts."""
    boot = system.get("boot")
    return {**system["installer"], "format": "iso"} if boot == "installer" else boot


def links_of(boot: dict) -> tuple[list[str], str | None]:
    """The files to download, and the checksum file, for the newest version."""
    latest = None
    if "latest" in boot:
        with request(boot["latest"]["url"]) as r:
            latest = newest(r.read(4 * CHUNK).decode(errors="replace"), boot["latest"]["pattern"])
    return [fill(u, latest) for u in boot["urls"]], fill(boot["sha256"], latest) if "sha256" in boot else None


def blocks(url: str, tries: int = 8):
    """The bytes at url. These files are gigabytes, and a connection that
    breaks off looks like the end of the file: go on from there."""
    done, total = 0, None
    for left in reversed(range(tries)):
        broke = None
        try:
            with request(url, start=done) as r:
                # 200: this answer starts again, so pass over what we have.
                skip = done if r.status == 200 else 0
                if total is None and (length := r.headers.get("Content-Length")):
                    # 206: the length of the rest only.
                    total = int(length) + done - skip
                while not broke:
                    try:
                        block = r.read(CHUNK)
                    except http.client.IncompleteRead as e:
                        block, broke = e.partial, e
                    if not block:
                        break
                    block, skip = block[skip:], max(0, skip - len(block))
                    done += len(block)
                    if block:
                        yield block
            if broke:
                raise broke
        except (OSError, http.client.HTTPException) as e:
            if not done or not left:
                raise
            broke = e
            print(e, file=sys.stderr)
        # Without a length, only an error tells that there is more.
        if done >= total if total is not None else not broke:
            return
        print(f"broke off after {done} of {total or 'unknown'} bytes", file=sys.stderr)
        time.sleep(RETRY_WAIT)
    raise RuntimeError(f"{url} kept breaking off")


def fetch(system: dict, out: Path) -> tuple[Path, str]:
    boot = boot_of(system)
    urls, sums = links_of(boot)
    name = file_name(urls[0])
    out.mkdir(parents=True, exist_ok=True)
    file, digest = out / "download", hashlib.sha256()
    with file.open("wb") as f:
        for url in urls:
            print(f"downloading {url}", file=sys.stderr)
            for block in blocks(url):
                f.write(block)
                digest.update(block)
    if sums:
        with request(sums) as r:
            want = expected_sum(r.read(CHUNK).decode(errors="replace"), name)
        if want is None:
            raise RuntimeError(f"the project's checksum file does not name {name}")
        if want != digest.hexdigest():
            raise RuntimeError(f"{name} does not match the project's checksum")
        print(f"{name} matches the project's checksum", file=sys.stderr)
    if "unpack" in boot:
        ready = out / "unpacked"
        with ready.open("wb") as f:
            subprocess.run([{"xz": "xz", "zst": "zstd"}[boot["unpack"]], "-dc", str(file)], stdout=f, check=True)
        file.unlink()
        file = ready
    return file, boot["format"]


def cmd_matrix(args) -> int:
    only = set(args.only.replace(",", " ").split())
    changed = Path(args.changed).read_text().split() if args.changed else None
    ids = []
    for path in paths():
        data = load(path)
        if "boot" not in data or (only and data["id"] not in only):
            continue
        # A change to the boot test itself boots every system.
        if changed is not None and f"systems/{path.name}" not in changed and all(c.startswith("systems/") for c in changed):
            continue
        ids.append({"id": data["id"]})
    print(f"matrix={json.dumps(ids)}")
    print(f"count={len(ids)}")
    return 0


def cmd_fetch(args) -> int:
    file, kind = fetch(load(SYSTEMS / f"{args.id}.yml"), Path(args.out))
    print(f"file={file}")
    print(f"format={kind}")
    return 0


def cmd_look(args) -> int:
    import vmshot
    camera = vmshot.Camera(vmshot.QMP(args.qmp), Path(args.frames))
    shot = camera.settle(15, 4, args.min_seconds, args.max_seconds, "first boot")
    ok, why = vmshot.looks_like_desktop(shot) if shot else (False, "the VM gave no picture")
    print(f"First screen after booting: {why}")
    if ok:
        args.owner, args.ref = SHOTS_OWNER, args.id
        vmshot.save_shots(args, [("First screen after booting", shot)])
    # Dated here, so that collecting the result again cannot renew the boot.
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    vmshot.write_result(args.result, {"ok": ok, "mode": "look", "bootedAt": now,
                                      "reason": "a graphical screen came up" if ok else why})
    return 0


def cmd_results(args) -> int:
    import vmshot
    records = {}
    # Only ids from the matrix: a boot job runs the system it downloaded, so
    # nothing else it left is trusted.
    for item in json.loads(args.matrix):
        path = Path(args.results) / item["id"] / "result.json"
        outcome = vmshot.boot_outcome(path)
        if not outcome:
            continue
        at = vmshot.read_small_json(path, vmshot.RESULT_BYTES).get("bootedAt")
        record = record_of({"bootedAt": at, "ok": outcome[0], "reason": outcome[1]},
                           dt.datetime.now(dt.timezone.utc))
        if record:
            records[item["id"]] = record[1]
    Path(args.out).write_text(json.dumps(records, indent=1) + "\n")
    print(f"boot results for {len(records)} systems")
    return 0


def cmd_merge(args) -> int:
    records = newest_records(args.files, dt.datetime.now(dt.timezone.utc))
    Path(args.out).write_text(json.dumps(records, indent=1) + "\n")
    print(f"boot results for {len(records)} systems")
    return 0


def logo_checks(data: dict) -> list[str]:
    """Why an installer could not show this system's logo."""
    import bootables  # it imports this module
    found = []
    for field in ("logo", "logoDark"):
        if url := data.get(field):
            try:
                found += [f"{field} {url} {p}" for p in bootables.logo_problems(bootables.download_logo(url), url)]
            except Exception as exc:  # noqa: BLE001
                found.append(f"{field} {url} could not be downloaded: {exc}")
    return found


def cmd_links(args) -> int:
    bad = 0
    for path in paths():
        data = load(path)
        links = {data["homepage"], data["download"], data["source"], *(data[r]["evidence"] for r in RULES)}
        for part in (data.get("installer"), boot_of(data)):
            if not part:
                continue
            try:
                urls, sums = links_of(part)
                links |= {*urls, *([sums] if sums else [])}
            except Exception as exc:  # noqa: BLE001
                bad += 1
                print(f"::error::systems/{path.name}: newest version: {exc}")
        for url in sorted(links):
            try:
                with request(url):
                    pass
            except Exception as exc:  # noqa: BLE001
                bad += 1
                print(f"::error::systems/{path.name}: {url}: {exc}")
        for problem in logo_checks(data):
            bad += 1
            print(f"::error::systems/{path.name}: {problem}")
    print(f"{bad} links do not work")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("matrix")
    m.add_argument("--only", default="")
    m.add_argument("--changed", help="file with the changed paths; keeps only the systems they touch")
    f = sub.add_parser("fetch")
    f.add_argument("id")
    f.add_argument("--out", required=True)
    k = sub.add_parser("look")
    for name in ("--id", "--qmp", "--frames", "--out", "--result"):
        k.add_argument(name, required=True)
    k.add_argument("--min-seconds", type=int, default=240)
    k.add_argument("--max-seconds", type=int, default=720)
    r = sub.add_parser("results")
    for name in ("--matrix", "--results", "--out"):
        r.add_argument(name, required=True)
    g = sub.add_parser("merge")
    g.add_argument("--out", required=True)
    g.add_argument("files", nargs="*")
    sub.add_parser("links")
    args = ap.parse_args()
    return {"matrix": cmd_matrix, "fetch": cmd_fetch, "look": cmd_look,
            "results": cmd_results, "merge": cmd_merge, "links": cmd_links}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
