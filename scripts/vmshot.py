#!/usr/bin/env python3
"""Take screenshots of catalog images by booting them in a VM.

Used by .github/workflows/vm-screenshots.yml, t1-boot.yml and publish.yml:

  vmshot.py targets --catalog URL|FILE [--only ID] [--limit N] [--sample] [--include-servers]
      Print a GitHub Actions matrix of images to boot: visible, passing checks,
      amd64 and with a desktop (or, with --include-servers, without one).

  vmshot.py targets --catalog URL|FILE --rotate [--history FILE] [--now RFC3339] [--limit N] [--only ID]
      The T1 rotation (docs/testing-tiers.md): the desktops due a boot tonight,
      at most 15 (--limit can only lower that), never servers. The history is
      each entry's latest boot: its `t1` in the catalog, or a newer record in the
      optional --history file, JSON of {"<id>": {"digest": "sha256:...",
      "bootedAt": RFC 3339, "ok": true}}. With neither, it has never booted.
      Each item also names its `cell`, for the flake stats.

  vmshot.py t1-window [--run CREATED_AT FILE]... [--summary FILE] [--now RFC3339]
      Sum the t1-stats.json of the runs created in the last 14 days: the flake
      rate (warning above the budget), what flaked, and the boot job-minutes.

  vmshot.py t1-retry --targets MATRIX --results DIR
      Print the matrix of the targets in MATRIX whose DIR/<id>/result.json
      holds no verdict (missing, unreadable, or mode "pull" or "none"), to boot
      once more on a fresh runner.

  vmshot.py t1-results --targets MATRIX --results DIR --out FILE [--picked-at RFC3339] [--jobs FILE] [--summary FILE] [--retried MATRIX] [--stats FILE]
      Record the nightly T1 boots (t1-boot.yml) for `bootables.py build
      --t1-results`. The id and digest come from MATRIX, the targets matrix;
      only ok and reason are read from DIR/<id>/result.json. An entry with no
      result, or whose image was not pulled, is left out: that says nothing
      about the image. The boot time is when the entry's boot job ended, from
      --jobs (the run's jobs as JSON lines), or else --picked-at, when the
      targets were picked. With --jobs, also report the boot job-minutes. The
      ids in --retried (the t1-retry matrix) were booted twice: their boot time
      is the retry job's, and both jobs count. With --stats, also write the
      run's flake stats (first attempts with no verdict).

  vmshot.py t1-merge --out FILE [RESULTS...]
      Merge such files from several runs; the newest boot of each id wins.

  vmshot.py credentials --out DIR
      Write the QEMU options that hand the VM a demo account (user demo,
      password bootables) through systemd credentials, so nothing in the disk
      image itself is changed.

  vmshot.py capture --qmp SOCKET --frames DIR --out DIR --id ID --owner OWNER --ref REF
      Wait for the first screen to settle and keep it, sign in to the demo
      account with the keyboard and keep the desktop, then press the Super key
      and keep what that shows. With --show SOCKET, then open the system's own
      file manager, app store, settings and terminal one at a time through the
      helper in scripts/vm-show.sh, and keep each. Text consoles, blank screens
      and repeats of the screen before are left out. With --result FILE, also
      write whether the VM reached a signed-in desktop (the boot test on pull
      requests).

  vmshot.py console --qmp SOCKET --serial FILE --frames DIR --out DIR --id ID --owner OWNER --ref REF --result FILE
      For an image with no desktop: wait for a login prompt on the serial
      console, keep a picture of the screen and write the result.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import socket
import sys
import time
import urllib.request
from pathlib import Path

USER, PASSWORD = "demo", "bootables"
NIGHTLY_CAP = 15
# A day short of the 14 that T1 evidence lasts, to boot again before it expires.
REBOOT_AFTER = dt.timedelta(days=13)
NIGHTLY_MINUTES = 450  # the T1 budget of boot job-minutes (docs/testing-tiers.md)
FLAKE_BUDGET = 0.05  # the share of first boots that may end with no verdict
WINDOW = dt.timedelta(days=14)  # what the flake budget is measured over
# A boot job runs the image as root, so what it leaves is read with limits.
RESULT_BYTES, MERGE_BYTES = 64 * 1024, 1024 * 1024


def read_catalog(where: str) -> dict:
    """The catalog from a URL, or from a file (the one PR checks just built)."""
    if not where.startswith(("https://", "http://")):
        return json.loads(Path(where).read_text())
    req = urllib.request.Request(where, headers={"User-Agent": "bootables-catalog (+https://github.com/tuna-os/bootables)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def parse_time(text: str) -> dt.datetime:
    """An RFC 3339 time; one without a zone is rejected."""
    when = dt.datetime.fromisoformat(text)
    if not when.tzinfo:
        raise ValueError(f"no time zone in {text!r}")
    return when


def last_boot(record) -> tuple[str, dt.datetime, bool] | None:
    """A history record as (digest, booted at, ok), or None when malformed."""
    try:
        digest, at, ok = record["digest"], parse_time(record["bootedAt"]), record["ok"]
    except (KeyError, TypeError, ValueError):
        return None
    return (digest, at, ok) if isinstance(digest, str) and isinstance(ok, bool) else None


def boot_history(entries: list[dict], history: dict, now: dt.datetime) -> dict:
    """Each entry's latest boot: the catalog's `t1`, unless `history` has a newer one."""
    out = {}
    for e in entries:
        t1 = e.get("t1")
        if isinstance(t1, dict):
            out[e["id"]] = {"digest": t1.get("digest"), "bootedAt": t1.get("checkedAt"),
                            "ok": t1.get("result") == "pass"}
    for eid, record in history.items():
        new, old = last_boot(record), last_boot(out.get(eid))
        # A future time proves nothing, so it does not override the catalog.
        if new and (not old or old[1] < new[1] <= now):
            out[eid] = record
    return out


def cell_of(e: dict) -> tuple[str, str, str, str]:
    """family x desktop x architecture x backend."""
    return e["family"]["id"], e["desktop"], "amd64", e.get("backend", "ostree")


def select_rotation(entries: list[dict], history: dict, now: dt.datetime, cap: int) -> list[dict]:
    """The entries to boot tonight, out of bootable desktop entries."""
    due = []
    for e in entries:
        # Changed digest first (0), then never booted (1), then oldest boot (2).
        rank, at = 1, now
        if boot := last_boot(history.get(e["id"])):
            digest, at, ok = boot
            same = digest == e["check"]["digest"]
            # A time in the future proves nothing, so it does not skip a boot.
            if same and ok and dt.timedelta(0) <= now - at < REBOOT_AFTER:
                continue
            rank = 2 if same else 0
        due.append(((rank, at, e["owner"], e["id"]), e))
    cells: dict = {}
    for _, e in sorted(due, key=lambda x: x[0]):
        cells.setdefault(cell_of(e), []).append(e)
    # In rounds: one from each cell, then a second from each, and so on.
    picks = [cell[i] for i in range(max(map(len, cells.values()), default=0)) for cell in cells.values() if i < len(cell)]
    return picks[:cap]


def cmd_targets(args) -> int:
    cat = read_catalog(args.catalog)
    accepted = []
    for e in cat.get("entries", []):
        if args.only and e["id"] not in args.only.replace(",", " ").split():
            continue
        check = e.get("check") or {}
        if e.get("hidden") or not check.get("ok") or not check.get("digest"):
            continue
        servers = args.include_servers and not args.rotate
        if (e.get("desktop") == "none" and not servers) or "amd64" not in e.get("architectures", []):
            continue
        accepted.append(e)
    if args.rotate:
        path = Path(args.history) if args.history else None
        history = json.loads(path.read_text()) if path and path.exists() else {}
        now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
        cap = min(args.limit, NIGHTLY_CAP) if args.limit > 0 else NIGHTLY_CAP
        accepted = select_rotation(accepted, boot_history(accepted, history, now), now, cap)
    out = [{"id": e["id"], "owner": e["owner"], "ref": f"{e['image']}@{e['check']['digest']}",
            "backend": e.get("backend", "ostree"), "desktop": e["desktop"],
            **({"cell": "/".join(cell_of(e))} if args.rotate else {})} for e in accepted]
    if not args.rotate:
        out.sort(key=lambda x: (x["owner"], x["id"]))
    if args.sample:
        # One image per desktop and per backend, so a test run covers the
        # different login screens and both install paths.
        seen: set = set()
        out = [x for x in out if not ((x["desktop"], x["backend"]) in seen or seen.add((x["desktop"], x["backend"])))]
    if args.limit:
        out = out[: args.limit]
    print(f"matrix={json.dumps(out)}")
    print(f"count={len(out)}")
    return 0


def read_small_json(path: Path, limit: int):
    """JSON from a file of at most `limit` bytes; ValueError for anything else."""
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"more than {limit} bytes")
    try:
        return json.loads(data)
    except RecursionError as exc:
        raise ValueError("nested too deeply") from exc


def short_reason(value) -> str:
    return value[:300] if isinstance(value, str) else ""


def boot_outcome(path: Path) -> tuple[bool, str] | None:
    """(ok, reason) from a boot job's result.json, or None when nothing booted."""
    try:
        result = read_small_json(path, RESULT_BYTES)
        ok, mode = result["ok"], result.get("mode")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    # "pull": the registry failed. "none": the job ended without a verdict.
    if not isinstance(ok, bool) or mode in ("pull", "none"):
        return None
    return ok, short_reason(result.get("reason"))


def job_times(path: Path, names: set[str]) -> tuple[dict[str, tuple[dt.datetime, dt.datetime]], bool]:
    """(start and end of each named job, whether all of the file could be read),
    from the Actions API's jobs as JSON lines. A failed API call leaves an
    error body there, or nothing."""
    times, whole = {}, True
    try:
        lines = path.read_text().splitlines()
    except (OSError, ValueError):
        return {}, False
    for line in lines:
        try:
            job = json.loads(line)
            name = job["name"]
            if name in names and job.get("started_at") and job.get("completed_at"):
                times[name] = (parse_time(job["started_at"]), parse_time(job["completed_at"]))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            whole = False
    return times, whole and bool(lines or not names)


def cmd_t1_retry(args) -> int:
    # Only the original targets are looked up and printed: a boot job runs its
    # image as root, so nothing else it left is trusted.
    out = [t for t in json.loads(args.targets)
           if not boot_outcome(Path(args.results) / t["id"] / "result.json")]
    print(f"matrix={json.dumps(out)}")
    print(f"count={len(out)}")
    return 0


def cmd_t1_results(args) -> int:
    targets = json.loads(args.targets)
    names = {t["id"]: f"{t['owner']}/{t['id']}" for t in targets}
    retried = {t["id"] for t in json.loads(args.retried)} & set(names)
    # The job names in t1-boot.yml.
    retries = {eid: f"retry {names[eid]}" for eid in retried}
    wanted = {*names.values(), *retries.values()}
    times, whole = job_times(Path(args.jobs), wanted) if args.jobs else ({}, True)
    records, missing = {}, []
    for t in targets:
        outcome = boot_outcome(Path(args.results) / t["id"] / "result.json")
        if outcome:
            # Never the time of collection: collecting again must not renew a boot.
            # A retried target had no first verdict, so this one is the retry's.
            span = times.get(retries.get(t["id"], names[t["id"]]))
            booted = span[1].isoformat() if span else args.picked_at
            records[t["id"]] = {"digest": t["ref"].partition("@")[2], "bootedAt": booted,
                                "ok": outcome[0], "reason": outcome[1]}
        else:
            missing.append(t["id"])
    Path(args.out).write_text(json.dumps(records, indent=1) + "\n")
    failed = [eid for eid, r in records.items() if not r["ok"]]
    lines = ["### T1 boot results", "",
             f"{len(records)} booted, {len(records) - len(failed)} passed, {len(failed)} failed, "
             f"{len(missing)} not recorded"]
    lines += [f"- {what}: {', '.join(ids)}" for what, ids in (("Failed", failed), ("Not recorded", missing)) if ids]
    minutes = None
    if not whole:
        lines += ["", f"boot job-minutes unknown (budget {NIGHTLY_MINUTES})"]
        print("::warning::the job times could not be read")
    elif args.jobs:
        minutes = sum((end - start).total_seconds() for start, end in times.values()) / 60
        lines += ["", f"{minutes:.0f} boot job-minutes (budget {NIGHTLY_MINUTES})"]
        if minutes > NIGHTLY_MINUTES:
            print(f"::warning::T1 used {minutes:.0f} boot job-minutes, over the budget of {NIGHTLY_MINUTES}")
    # `missing` too: without a retry (its selection failed) they still flaked.
    flaked = [t for t in targets if t["id"] in retried or t["id"] in missing]
    rate = len(flaked) / len(targets) if targets else 0
    flake = f"flake rate {rate:.1%} ({len(flaked)} of {len(targets)} first attempts had no verdict)"
    lines += ["", flake]
    if rate > FLAKE_BUDGET:
        print(f"::warning::T1 {flake}, over the budget of {FLAKE_BUDGET:.0%}")
    if args.stats:
        Path(args.stats).write_text(json.dumps({
            "picked": len(targets), "noVerdict": len(flaked), "recovered": len(retried & set(records)),
            "unrecorded": len(missing), "jobMinutes": None if minutes is None else round(minutes),
            "flaked": [{"id": t["id"], "cell": t.get("cell")} for t in flaked]}, indent=1) + "\n")
    text = "\n".join(lines) + "\n"
    if args.summary:
        with open(args.summary, "a") as f:
            f.write(text)
    else:
        print(text, end="")
    return 0


def count_of(value) -> int | float:
    """A count or minutes from a stats file: a number from 0 to a million."""
    if type(value) not in (int, float) or not 0 <= value <= 1_000_000:  # NaN fails too
        raise ValueError("not a count")
    return value


def read_stats(path: Path) -> dict:
    """A run's t1-stats.json, as `t1-results --stats` writes it."""
    s = read_small_json(path, RESULT_BYTES)
    try:
        out = {k: count_of(s[k]) for k in ("picked", "noVerdict", "recovered", "unrecorded")}
        out["jobMinutes"] = None if s["jobMinutes"] is None else count_of(s["jobMinutes"])
        # Cut short: these go into the step summary.
        out["flaked"] = [(str(f["id"])[:200], str(f.get("cell") or "unknown")[:200]) for f in s["flaked"]]
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"not T1 stats: {exc!r}") from exc
    return out


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def cmd_t1_window(args) -> int:
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    runs = []  # (created at, stats)
    for created, name in args.run:
        try:
            at = parse_time(created).astimezone(dt.timezone.utc)
            if at > now:
                raise ValueError("its run is dated in the future")
            if now - at <= WINDOW:
                runs.append((at, read_stats(Path(name))))
        except (OSError, ValueError) as exc:
            print(f"::warning::T1 stats in {name} are ignored: {exc}")
    total = {k: sum(s[k] for _, s in runs) for k in ("picked", "noVerdict", "recovered", "unrecorded")}
    days = sorted({at.date() for at, _ in runs})
    lines = [f"### T1 over the last {WINDOW.days} days", "",
             f"{plural(len(runs), 'run')} on {plural(len(days), 'day')}"
             + (f", {days[0]} to {days[-1]}" if days else "")]
    if len(days) < WINDOW.days:
        lines.append(f"The data covers less than {WINDOW.days} days.")
    lines.append(f"{total['picked']} picked, {total['noVerdict']} with no verdict, "
                 f"{total['recovered']} recovered by a retry, {total['unrecorded']} unrecorded")
    if total["picked"]:
        rate = total["noVerdict"] / total["picked"]
        flake = f"flake rate {rate:.1%} ({total['noVerdict']} of {total['picked']} first attempts had no verdict)"
        if rate > FLAKE_BUDGET:
            print(f"::warning::T1 {flake} over {WINDOW.days} days, over the budget of {FLAKE_BUDGET:.0%}")
    else:
        flake = "flake rate unknown (nothing was picked)"
    lines.append(flake)
    nights: dict = {}
    for at, s in runs:
        nights.setdefault(at.date(), []).append(s["jobMinutes"])
    known = [s["jobMinutes"] for _, s in runs if s["jobMinutes"] is not None]
    # A night with a run of unknown minutes would pull the mean down.
    whole = [sum(night) for night in nights.values() if None not in night]
    minutes = f"{sum(known):.0f} boot job-minutes" if known else "boot job-minutes unknown"
    if whole:
        minutes += f", mean {sum(whole) / len(whole):.0f} a night over {plural(len(whole), 'night')}"
    lines += [minutes, f"{plural(len(runs) - len(known), 'run')} with unknown job-minutes"]
    flaked = [f for _, s in runs for f in s["flaked"]]
    for what, column in (("Cells", 1), ("Entries", 0)):
        counts: dict = {}
        for f in flaked:
            counts[f[column]] = counts.get(f[column], 0) + 1
        if counts:
            order = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
            lines.append(f"{what} that flaked: " + ", ".join(f"{name} ({n})" for name, n in order))
    # A blank line between, or Markdown runs the lines together.
    text = "\n\n".join(line for line in lines if line) + "\n"
    if args.summary:
        with open(args.summary, "a") as f:
            f.write(text)
    else:
        print(text, end="")
    return 0


def cmd_t1_merge(args) -> int:
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    merged: dict = {}
    for name in args.files:
        try:
            items = list(read_small_json(Path(name), MERGE_BYTES).items())
        except (OSError, ValueError, AttributeError) as exc:
            print(f"::warning::T1 results in {name} are ignored: {exc}")
            continue
        for eid, record in items:
            new, old = last_boot(record), last_boot(merged.get(eid))
            # A future time proves nothing, so it must not hide a real boot.
            if new and new[1] <= now and (not old or old[1] < new[1]):
                merged[eid] = {"digest": new[0], "bootedAt": record["bootedAt"], "ok": new[2],
                               "reason": short_reason(record.get("reason"))}
    Path(args.out).write_text(json.dumps(merged, indent=1) + "\n")
    print(f"T1 results for {len(merged)} entries")
    return 0


def cmd_credentials(args) -> int:
    """systemd reads credentials from SMBIOS type 11 strings in a VM. These make
    a demo account on first boot and skip GNOME's first-run setup for it."""
    import base64
    creds = {
        "sysusers.extra": f'u {USER} 1000 "Bootables demo" /home/{USER} /bin/bash\n',
        # systemd-sysusers only takes a password credential for root, so a
        # small unit sets the demo password before the login screen starts.
        # Systems without systemd-sysusers (NixOS makes its accounts with
        # userborn) skip sysusers.extra, so the unit also makes the account
        # when it is missing. Icefish asks for a first account on a text
        # screen until one exists; this unit runs before it.
        "systemd.extra-unit.bootables-demo-password.service": (
            "[Unit]\nDescription=Set the Bootables demo password\n"
            "After=systemd-sysusers.service userborn.service\n"
            "Before=display-manager.service systemd-user-sessions.service\n"
            "[Service]\nType=oneshot\n"
            "Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/run/current-system/sw/bin\n"
            f"ExecStart=/bin/sh -c \"id {USER} >/dev/null 2>&1 || {{ "
            f"useradd -m -c 'Bootables demo' -s $$(command -v bash || echo /bin/sh) {USER} && "
            f"mkdir -p /home/{USER}/.config && touch /home/{USER}/.config/gnome-initial-setup-done && "
            f"chown -R {USER}: /home/{USER}/.config; }}; "
            f"echo {USER}:{PASSWORD} | chpasswd || usermod -p \\\"$$(openssl passwd -6 {PASSWORD})\\\" {USER}\"\n"),
        "tmpfiles.extra": (f"d /home/{USER} 0700 {USER} {USER} -\n"
                           f"d /home/{USER}/.config 0755 {USER} {USER} -\n"
                           f"f /home/{USER}/.config/gnome-initial-setup-done 0644 {USER} {USER} - yes\n"
                           # Plasma's first-run setup (Fedora KDE, Aurora, Kyanite) runs
                           # before the login screen until this file exists, and asks to
                           # create an account instead of letting the demo account in.
                           "f /etc/plasma-setup-done 0644 root root - yes\n"
                           # Zena and Nizho run their own first-run setup as a setup
                           # account until these exist, and never show the login screen.
                           "f /var/lib/zena-setup.done 0644 root root - yes\n"
                           "f /var/lib/nizho-firstboot-done 0644 root root - yes\n"),
    }
    # The showcase helper (scripts/vm-show.sh) opens apps in the demo
    # session when the screenshot script asks over a virtio port. It reads
    # its script from the system credential of the same name.
    creds["bootables.show"] = Path(__file__).with_name("vm-show.sh").read_text()
    creds["systemd.extra-unit.bootables-show.service"] = (
        "[Unit]\nDescription=Bootables showcase helper\nAfter=bootables-demo-password.service\n"
        "[Service]\nExecStart=/bin/sh /run/credentials/@system/bootables.show\n")
    wants = ["bootables-demo-password.service", "bootables-show.service"]
    if args.debug:
        # Test runs write what happened to the demo account to the serial log.
        report = ("getent passwd demo; getent shadow demo | cut -c1-12; ls -ld /home /home/demo /var/home; "
                  "systemctl status bootables-demo-password --no-pager | tail -15; "
                  "getent passwd | grep -v nologin; getent passwd 1000; grep -h ':1000:' /usr/lib/passwd /usr/share/factory/etc/passwd 2>/dev/null; "
                  "loginctl list-sessions --no-pager; "
                  "ps -eo user:12,pid,ppid,args --sort=pid | grep -v ']$$' | tail -90; "
                  "journalctl -b --no-pager -o short-monotonic | grep -iE 'xfwl4|xfce4-session|gdm-wayland|session-worker|gnome-session' | head -60; "
                  "ls /usr/share/wayland-sessions /usr/share/xsessions; cat /var/lib/AccountsService/users/demo /etc/gdm/custom.conf; "
                  "journalctl -b --no-pager -o short-monotonic _UID=$$(id -u demo) | tail -60; "
                  "readlink -f /etc/systemd/system/display-manager.service; "
                  "journalctl -b --no-pager -o short-monotonic -u systemd-sysusers -u systemd-tmpfiles-setup | tail -40; "
                  "journalctl -b --no-pager -o short-monotonic | grep -iE 'pam|sddm|gdm|greet|lightdm|demo|auth|login' | tail -80; "
                  "ls -l /dev/dri; systemctl --failed --no-pager; "
                  "systemctl status bootables-show --no-pager | tail -20; ls -l /dev/virtio-ports /run/credentials/@system; "
                  "journalctl -b --no-pager -o short-monotonic -u bootables-show | tail -40; cat /tmp/bootables-show.log; "
                  "journalctl -b --no-pager -o short-monotonic -p warning "
                  "| grep -iE 'niri|egl|gbm|drm|gpu|render|mesa|xorg|wayland|composit|seat|session|plasma|xfce' | tail -60")
        creds["systemd.extra-unit.bootables-debug.service"] = (
            # No ordering after the display manager: a debug report is most
            # useful when the display manager never starts.
            "[Unit]\nDescription=Bootables debug report\nDefaultDependencies=no\n"
            "[Service]\nType=oneshot\n"
            f"ExecStart=/bin/sh -c \"sleep 420; {{ echo BOOTABLES-DEBUG-START; {report}; echo BOOTABLES-DEBUG-END; }} > /dev/ttyS0 2>&1\"\n")
        wants.append("bootables-debug.service")
    creds["systemd.unit-dropin.multi-user.target"] = f"[Unit]\nWants={' '.join(wants)}\n"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    opts = []
    for i, (name, value) in enumerate(creds.items()):
        f = out / f"cred-{i}.txt"
        f.write_text(f"io.systemd.credential.binary:{name}={base64.b64encode(value.encode()).decode()}")
        opts += ["-smbios", f"type=11,path={f.resolve()}"]
    print(" ".join(opts))
    return 0


class QMP:
    def __init__(self, path: str):
        self.sock = socket.socket(socket.AF_UNIX)
        for _ in range(60):
            try:
                self.sock.connect(path)
                break
            except OSError:
                time.sleep(1)
        else:
            raise RuntimeError("QEMU's control socket never appeared")
        self.f = self.sock.makefile("rw")
        self._read()  # greeting
        self.call("qmp_capabilities")

    def _read(self) -> dict:
        line = self.f.readline()
        if not line:
            raise RuntimeError("QEMU closed its control socket")
        return json.loads(line)

    def call(self, cmd: str, **arguments) -> dict:
        # A VM that powers off or dies takes the socket with it. That is a
        # RuntimeError like any failed command, so the test still gives a verdict.
        try:
            self.f.write(json.dumps({"execute": cmd, "arguments": arguments}) + "\n")
            self.f.flush()
            while True:
                msg = self._read()
                if "return" in msg:
                    return msg["return"]
                if "error" in msg:
                    raise RuntimeError(msg["error"].get("desc", "QMP error"))
        except (OSError, ValueError) as exc:  # ValueError: an answer cut short
            raise RuntimeError(f"lost QEMU's control socket: {exc}") from exc


def small(path: Path):
    from PIL import Image
    return Image.open(path).convert("L").resize((160, 90))


def difference(a, b) -> float:
    from PIL import ImageChops, ImageStat
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


def looks_like_desktop(path: Path, apps: bool = False) -> tuple[bool, str]:
    """A graphical desktop has many colours; a text console or blank screen has few.

    Pixels are sampled without smoothing, because smoothing blends the
    letters of a console into many in-between colours. A picture of apps the
    showcase opened skips the dark console test, because a dark theme with a
    terminal full of text looks the same to it."""
    from PIL import Image, ImageFilter, ImageStat
    im = Image.open(path).convert("RGB").resize((320, 180), Image.NEAREST)
    pixels = list(im.getdata())
    colours = {(r >> 4, g >> 4, b >> 4) for r, g, b in pixels}
    dark = sum(1 for r, g, b in pixels if r + g + b < 120) / len(pixels)
    spread = ImageStat.Stat(im.convert("L")).stddev[0]
    if spread < 6:
        return False, f"the screen is almost blank (spread {spread:.1f})"
    if len(colours) < 24:
        return False, f"the screen has only {len(colours)} colours, so it is probably a text console"
    # A dark screen covered in fine detail is a console full of boot messages;
    # a dark login screen has a few large shapes.
    edges = Image.open(path).convert("L").resize((640, 360)).filter(ImageFilter.FIND_EDGES)
    busy = sum(1 for p in edges.getdata() if p > 60) / (640 * 360)
    if dark > 0.85 and busy > 0.03 and not apps:
        return False, f"the screen is {dark:.0%} dark and full of small text, so it is probably a text console"
    return True, f"{len(colours)} colours, {dark:.0%} dark, {busy:.1%} detail"


KEYS = {c: c for c in "abcdefghijklmnopqrstuvwxyz0123456789"}
KEYS.update({"\n": "ret", " ": "spc", "/": "slash", ".": "dot", "-": "minus"})


# Characters typed with Shift held.
SHIFTED = {":": "semicolon"}


def type_text(qmp: QMP, text: str) -> None:
    for c in text:
        if c in SHIFTED:
            keys = [{"type": "qcode", "data": "shift"}, {"type": "qcode", "data": SHIFTED[c]}]
        else:
            keys = [{"type": "qcode", "data": KEYS[c]}]
        qmp.call("send-key", keys=keys)
        time.sleep(0.15)


def chord(qmp: QMP, *keys: str) -> None:
    qmp.call("send-key", keys=[{"type": "qcode", "data": k} for k in keys])
    time.sleep(0.15)


def press(qmp: QMP, key: str) -> None:
    qmp.call("send-key", keys=[{"type": "qcode", "data": key}])


def qemu_window_box(display):
    """Where QEMU's window sits on the X screen, as a grab box.

    With no window manager, SDL opens a small window in the middle of the
    screen and grows it to the guest's size from its top-left corner, so
    the guest's screen is not at 0,0. Ask X where the window is now.
    """
    env = dict(os.environ, DISPLAY=display)
    try:
        ids = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "QEMU"],
                             env=env, capture_output=True, text=True, timeout=10).stdout.split()
        if ids:
            out = subprocess.run(["xdotool", "getwindowgeometry", "--shell", ids[-1]],
                                 env=env, capture_output=True, text=True, timeout=10).stdout
            g = dict(line.split("=", 1) for line in out.split() if "=" in line)
            x, y, w, h = (int(g[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
            return (x, y, x + w, y + h)
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        pass
    return (0, 0, 1920, 1080)


class Camera:
    """Takes a frame every few seconds and waits for the screen to settle."""

    def __init__(self, qmp: QMP, frames: Path):
        self.qmp, self.frames, self.n = qmp, frames, 0
        frames.mkdir(parents=True, exist_ok=True)

    def frame(self) -> Path:
        self.n += 1
        f = self.frames / f"frame-{self.n:03d}.png"
        x = os.environ.get("VMSHOT_X11_DISPLAY")
        if x:
            # A 3D screen (virgl) has no surface QEMU can dump, so the frame
            # is read from the X server that shows QEMU's window instead.
            from PIL import ImageGrab
            ImageGrab.grab(bbox=qemu_window_box(x), xdisplay=x).save(f)
        else:
            self.qmp.call("screendump", filename=str(f.resolve()), format="png")
        return f

    def wait_for_change(self, base: Path, max_seconds: float, label: str) -> bool:
        """Wait until the screen differs from base, for up to max_seconds."""
        start, ref = time.monotonic(), small(base)
        while time.monotonic() - start < max_seconds:
            time.sleep(3)
            try:
                d = difference(ref, small(self.frame()))
            except RuntimeError:
                return False
            print(f"{label}: {time.monotonic() - start:5.0f}s waiting for a window: change {d:.2f}")
            if d >= 2.0:
                return True
        return False

    def settle(self, every: int, calm_needed: int, min_seconds: float, max_seconds: float, label: str) -> Path | None:
        start = time.monotonic()
        prev, last, calm = None, None, 0
        while time.monotonic() - start < max_seconds:
            time.sleep(every)
            try:
                f = self.frame()
            except RuntimeError as exc:
                print(f"screendump failed: {exc}")
                return last
            cur = small(f)
            d = difference(prev, cur) if prev is not None else 255.0
            elapsed = time.monotonic() - start
            print(f"{label}: {elapsed:5.0f}s frame {self.n}: change {d:.2f}")
            calm = calm + 1 if d < 1.0 else 0
            prev, last = cur, f
            if elapsed >= min_seconds and calm >= calm_needed:
                break
        return last


class Showcase:
    """Talks to the showcase helper in the VM (scripts/vm-show.sh) over a
    virtio port: "open ROLE" opens the system's own app of that kind in the
    demo session and answers "opened NAME", "none" or "nosession"; "close"
    stops it again."""

    ROLES = (("files", "the file manager", "file"), ("software", "the app store", "store"),
             ("settings", "the settings app", "settings"), ("terminal", "the terminal", "terminal"))

    def __init__(self, path: str, timeout: float = 90):
        self.sock = socket.socket(socket.AF_UNIX)
        # Finding the session and an app can take a while on a busy VM.
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.f = self.sock.makefile("rw")

    def sync(self) -> None:
        """Skip answers left over from a question that timed out, so this
        connection's answers line up with its questions."""
        self.f.write("ping\n")
        self.f.flush()
        for _ in range(10):
            if self.f.readline().strip() == "pong":
                return
        raise OSError("the helper's answers are out of step")

    def ask(self, line: str) -> str:
        self.f.write(line + "\n")
        self.f.flush()
        return self.f.readline().strip()


# Keys that maximize the focused window, by the listing's desktop. The
# terminal picture is taken maximized so system info isn't wrapped.
MAXIMIZE = {"gnome": ("meta_l", "up"), "pantheon": ("meta_l", "up"), "kde": ("meta_l", "pgup"),
            "xfce": ("alt", "f10"), "cosmic": ("meta_l", "m"), "niri": ("meta_l", "f"),
            "tuna": ("meta_l", "up")}


def close_window(qmp: "QMP", cam: "Camera", base: Path) -> None:
    """Close the window from the keyboard while one is open: an app that
    hands off to a service started at login (Thunar, Bazaar) keeps its
    window when its own process stops. Keys go only while the screen still
    differs from the desktop, since Alt+F4 on a bare desktop opens the log
    out dialog (XFCE, Plasma)."""
    for keys in (("alt", "f4"), ("ctrl", "q"), ("ctrl", "w")):
        try:
            if difference(small(base), small(cam.frame())) < 2.0:
                return
        except RuntimeError:
            return
        chord(qmp, *keys)
        time.sleep(3)


def key_steps(qmp: "QMP", steps) -> None:
    """Press keys in turn: a tuple is a chord, ("key", n) presses key n times."""
    for step in steps:
        if isinstance(step, tuple) and len(step) == 2 and isinstance(step[1], int):
            for _ in range(step[1]):
                press(qmp, step[0])
                time.sleep(0.08)
        elif isinstance(step, tuple):
            chord(qmp, *step)
        else:
            press(qmp, step)
        time.sleep(0.6)


# How each window of the medley is placed, by desktop: keys pressed once its
# window has settled. GNOME, Pantheon and Xfce move a window from the
# keyboard with Alt+F7 and resize it with Alt+F8. Plasma is laid out by a
# KWin script and COSMIC by its own tiling, once all are open. Other
# desktops keep their own placement (niri and sway tile).
def kbd_resize(wider: int, taller: int) -> list:
    """Grow the focused window from the keyboard (Alt+F8, then arrows)."""
    return [("alt", "f8"), ("right", max(0, wider)), ("down", max(0, taller)), "ret"]


# The medley terminal grows to at least this size, so a system's own
# fastfetch logo and its longer lines fit without wrapping or scrolling.
TERMINAL_SIZE = (1000, 700)


def kbd_move(right: int, down: int) -> list:
    """Move the focused window by keyboard (Alt+F7, then arrows of 10 pixels)."""
    return [("alt", "f7"), ("right" if right >= 0 else "left", abs(right)),
            ("down" if down >= 0 else "up", abs(down)), "ret"]


# Desktops whose windows the medley moves from the keyboard (Alt+F7, then
# arrows), with how far one arrow moves a window: Mutter (GNOME, Pantheon)
# moves 10 pixels and xfwm4 16. Each window's place is measured on screen
# before and after the move, so a desktop that moves further or places new
# windows somewhere else still ends up right.
MOVE_STEP = {"gnome": 10, "pantheon": 10, "tuna": 10, "xfce": 16}
# Desktops that tile windows side by side on their own.
TILING = {"niri", "sway", "hyprland", "qtile", "river"}
# Keys pressed once every window of the medley is open, and again after the
# picture: COSMIC's own tiling (Super+Y) lays them out side by side.
ARRANGE_ALL = {"cosmic": ("meta_l", "y")}
# The app store goes first, so it sits at the back in the middle; the file
# manager and the terminal come in front of it on either side.
MEDLEY = ("software", "files", "terminal")
# Where windows are measured, the store opens last, so nothing that animates
# (a store's banner) is on screen while the others are measured; it is sent
# to the back afterwards.
MEASURED_ORDER = ("files", "terminal", "software")
# COSMIC's tiling gives the second window opened half the screen and splits
# the other half between the first and third, so the terminal goes second:
# a system's own fastfetch logo needs the width.
TILED_ORDER = {"cosmic": ("software", "terminal", "files")}


def content_box(path: Path) -> tuple[int, int, int, int]:
    """The part of the frame the guest draws on (some sessions pick a
    smaller mode and leave the rest black)."""
    from PIL import Image
    im = Image.open(path).convert("L")
    return im.point(lambda p: 255 if p > 12 else 0).getbbox() or (0, 0, *im.size)


def changed_box(before: Path, after: Path, cell: int = 16, top: int = 40):
    """The box around everything that changed between two frames, below the
    top bar (whose clock can tick in between)."""
    from PIL import Image, ImageChops
    a, b = Image.open(before).convert("L"), Image.open(after).convert("L")
    if a.size != b.size:
        return None
    d = ImageChops.difference(a, b).point(lambda p: 255 if p > 24 else 0)
    gw, gh = d.size[0] // cell, d.size[1] // cell
    g = d.resize((gw, gh), Image.BOX)
    on = [(x, y) for y in range(gh) for x in range(gw) if y * cell >= top and g.getpixel((x, y)) > 24]
    if len(on) < 20:
        return None
    xs, ys = [c[0] for c in on], [c[1] for c in on]
    return (min(xs) * cell, min(ys) * cell, (max(xs) + 1) * cell, (max(ys) + 1) * cell)


def window_box(before: Path, after: Path, cell: int = 16):
    """The box of the largest area that changed between two frames: the
    window that opened or moved in between."""
    from PIL import Image, ImageChops
    a, b = Image.open(before).convert("L"), Image.open(after).convert("L")
    if a.size != b.size:
        return None
    d = ImageChops.difference(a, b).point(lambda p: 255 if p > 24 else 0)
    gw, gh = d.size[0] // cell, d.size[1] // cell
    g = d.resize((gw, gh), Image.BOX)
    on = {(x, y) for y in range(gh) for x in range(gw) if g.getpixel((x, y)) > 24}
    seen: set = set()
    best: list = []
    for start in on:
        if start in seen:
            continue
        seen.add(start)
        stack, comp = [start], []
        while stack:
            x, y = stack.pop()
            comp.append((x, y))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    n = (x + dx, y + dy)
                    if n in on and n not in seen:
                        seen.add(n)
                        stack.append(n)
        if len(comp) > len(best):
            best = comp
    if len(best) < 40:
        return None
    xs, ys = [c[0] for c in best], [c[1] for c in best]
    return (min(xs) * cell, min(ys) * cell, (max(xs) + 1) * cell, (max(ys) + 1) * cell)


def detail(path: Path, box) -> float:
    """How much fine detail a part of the frame holds: an app store that
    loaded shows icons and text, an empty one almost none."""
    from PIL import Image, ImageFilter
    im = Image.open(path).convert("L").crop(box)
    edges = im.filter(ImageFilter.FIND_EDGES)
    return sum(1 for p in edges.getdata() if p > 60) / max(1, im.size[0] * im.size[1])


# A store window with less detail than this stayed empty.
EMPTY_STORE = 0.008


def medley_spot(role: str, box, screen) -> tuple[int, int]:
    """Where a window's top-left corner goes: the store at the upper right,
    the file manager at the left, the terminal low in the middle, each kept
    inside the screen with wallpaper around."""
    x0, y0, x1, y1 = screen
    w, h = box[2] - box[0], box[3] - box[1]
    if role == "software":
        x, y = x1 - w - 40, y0 + 50
    elif role == "files":
        x, y = x0 + 40, y0 + 150
    else:
        x, y = x0 + (x1 - x0 - w) // 2 + 60, y1 - h - 70
    x = max(x0 + 10, min(x, x1 - w - 10))
    y = max(y0 + 40, min(y, y1 - h - 20))
    return x, y


# How far a window is nudged to the right to find it. Only the focused window
# moves, so the change between the frames before and after the nudge is that
# window alone. Measuring a window as it opens also picks up the windows
# behind it, which redraw their title bars as they lose focus.
NUDGE = 5


def nudge_box(qmp: "QMP", cam: "Camera", step: int, label: str):
    """Find the focused window by nudging it: its box, after the nudge, or
    None when the window didn't move."""
    first = cam.frame()
    key_steps(qmp, kbd_move(NUDGE, 0))
    after = cam.settle(2, 2, 3, 15, label)
    # Only the focused window moved, so everything that changed is that
    # window: where it was and where it is now.
    seen = changed_box(first, after) if after else None
    if seen is None or seen[2] - seen[0] < NUDGE * step + 64:
        return None
    return (seen[0] + NUDGE * step, seen[1], seen[2], seen[3])


def alt_tab(qmp: "QMP", times: int) -> None:
    """Hold Alt and press Tab a few times, to raise an older window."""
    def ev(key: str, down: bool) -> dict:
        return {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": key}}}
    qmp.call("input-send-event", events=[ev("alt", True)])
    time.sleep(0.3)
    for _ in range(times):
        qmp.call("input-send-event", events=[ev("tab", True)])
        time.sleep(0.1)
        qmp.call("input-send-event", events=[ev("tab", False)])
        time.sleep(0.5)
    qmp.call("input-send-event", events=[ev("alt", False)])
    time.sleep(1.5)


def medley(qmp: "QMP", cam: "Camera", show: "Showcase", desktop: str, consider) -> None:
    """Open a few of the system's apps together and keep one picture of them
    over its own desktop."""
    base = cam.frame()
    show.ask("mark")
    opened = 0
    reported = False
    if desktop not in MOVE_STEP and desktop not in ARRANGE_ALL and desktop not in TILING and desktop != "kde":
        # The listing names something else (Bazzite's Deck images say
        # gamescope); ask the session which desktop it really is.
        seen = show.ask("desktop").lower()
        for name in ("gnome", "pantheon", "xfce", "cosmic", "kde", "qtile", "river", "niri", "sway", "hyprland"):
            if name in seen:
                print(f"medley: the session is {seen}, so it is laid out as {name}")
                desktop = name
                break
    step = MOVE_STEP.get(desktop)
    screen = content_box(base)
    order = MEASURED_ORDER if step else TILED_ORDER.get(desktop, MEDLEY)
    placed: list[str] = []
    misplaced = False
    for role in order:
        before = cam.frame()
        want = role
        answer = show.ask(f"open {role}")
        print(f"medley {role}: {answer}")
        if answer == "nosession":
            break
        if role == "software" and not answer.startswith("opened"):
            # No store, or its catalogue isn't there: Settings takes its place.
            want = "settings"
            answer = show.ask("open settings")
            print(f"medley software: {answer} in place of the store")
        if not answer.startswith("opened"):
            continue
        words = answer.split(" ", 2)
        extra = words[1] if len(words) > 2 and words[1] in ("fastfetch", "hello") else ""
        cur = cam.frame()
        if not cam.wait_for_change(cur, 90, f"medley {role}"):
            print(f"medley {role}: no window appeared")
            if not opened and not reported:
                # The app started but nothing showed: say what the VM sees.
                reported = True
                print(f"what the VM says: {show.ask('report')}")
            continue
        opened += 1
        cam.settle(5, 3, 45, 150, f"medley {role}") if role == "software" else cam.settle(4, 2, 8, 60, f"medley {role}")
        if role == "software":
            press(qmp, "esc")
            cam.settle(3, 2, 6, 20, "medley software")
        if want == "software":
            now = cam.frame()
            box = window_box(before, now)
            if box and detail(now, box) < EMPTY_STORE:
                print(f"medley software: the store stayed empty ({detail(now, box):.4f}), so Settings takes its place")
                show.ask("close")
                cam.settle(3, 2, 6, 30, "medley software")
                before = cam.frame()
                answer = show.ask("open settings")
                print(f"medley software: {answer} in place of the store")
                if not (answer.startswith("opened") and cam.wait_for_change(before, 90, "medley settings")):
                    opened -= 1
                    continue
                cam.settle(4, 2, 8, 60, "medley settings")
        if step:
            box = nudge_box(qmp, cam, step, f"medley {role}")
            if box and box[2] >= screen[2] - 16:
                # It runs past the right edge, so its width can't be seen:
                # bring its left edge in to the left side and look again.
                key_steps(qmp, kbd_move(round((screen[0] + 20 - box[0]) / step), 0))
                cam.settle(2, 2, 3, 15, f"medley {role}")
                box = nudge_box(qmp, cam, step, f"medley {role}") or box
            print(f"medley {role}: window at {box}")
            if box and role == "terminal" and extra == "fastfetch":
                # Room for the system's own fastfetch logo; the short summary
                # without fastfetch fits the window as it opens.
                w, h = box[2] - box[0], box[3] - box[1]
                grow = (round((TERMINAL_SIZE[0] - w) / step), round((TERMINAL_SIZE[1] - h) / step))
                if grow[0] > 0 or grow[1] > 0:
                    key_steps(qmp, kbd_resize(*grow))
                    cam.settle(2, 2, 3, 15, "medley terminal")
                    box = nudge_box(qmp, cam, step, "medley terminal") or box
                    print(f"medley terminal: grown to {box}")
            if box is None:
                # This desktop didn't move the window from the keyboard.
                print(f"medley {role}: could not be placed, so the medley is left out")
                misplaced = True
            else:
                spot = medley_spot(role, box, screen)
                key_steps(qmp, kbd_move(round((spot[0] - box[0]) / step), round((spot[1] - box[1]) / step)))
                cam.settle(2, 2, 3, 15, f"medley {role}")
                print(f"medley {role}: moved to about {spot[0]},{spot[1]}")
            placed.append(role)
        if role == "terminal":
            # Plain fastfetch, so the system's own logo and settings show (an
            # image's shell can point it at its own branded config). Smaller
            # text lets all of it, logo included, fit a window of normal size.
            for _ in range(2):
                chord(qmp, "ctrl", "minus")
                time.sleep(0.3)
            type_text(qmp, "clear\n")
            type_text(qmp, {"fastfetch": "fastfetch\n", "hello": "sh /tmp/bootables-hello.sh\n"}
                      .get(extra, "cat /etc/os-release\n"))
        cam.settle(3, 2, 6, 30, f"medley {role}")
    if opened >= 2:
        if step and placed and placed[-1] == "software" and len(placed) >= 2:
            # Send the store to the back: raise the older windows over it,
            # the terminal last so it ends on top.
            for _ in placed[:-1]:
                alt_tab(qmp, len(placed) - 1)
            cam.settle(2, 2, 3, 15, "medley order")
        if desktop in ARRANGE_ALL:
            # Wide gaps between the tiles let the wallpaper show.
            print(f"medley gaps: {show.ask('gaps')}")
            chord(qmp, *ARRANGE_ALL[desktop])
            cam.settle(3, 2, 6, 30, "medley tiling")
        elif not step:
            # Plasma places windows from a KWin script the helper runs, also
            # where a listing names another desktop (Bazzite's Deck images
            # sign in to Plasma). Tiling desktops lay windows out themselves;
            # anywhere else they would pile up in the middle.
            arranged = show.ask("arrange")
            print(f"medley arrange: {arranged}")
            cam.settle(3, 2, 6, 30, "medley arrange")
            if arranged != "arranged" and desktop not in TILING:
                print("medley: this desktop can't lay the windows out, so the medley is left out")
                misplaced = True
        shot = cam.settle(3, 2, 6, 30, "medley")
        if misplaced:
            print("::notice::left out 'A few of its apps together' because a window could not be placed")
        else:
            consider(shot, "A few of its apps together", True)
        if desktop in ARRANGE_ALL:
            chord(qmp, *ARRANGE_ALL[desktop])
            print(f"medley gaps: {show.ask('nogaps')}")
            time.sleep(2)
    for _ in range(opened + 1):
        try:
            if difference(small(base), small(cam.frame())) < 2.0:
                break
        except RuntimeError:
            break
        chord(qmp, "alt", "f4")
        time.sleep(2)
    show.ask("closeall")
    cam.settle(3, 2, 6, 30, "closed medley")


def ask_helper(path: str | None, line: str) -> str | None:
    """One question to the showcase helper on its own connection, or None
    when there is no helper or it doesn't answer."""
    if not path:
        return None
    try:
        # Signing in and the report can be slow on a busy VM.
        show = Showcase(path, timeout=180)
        try:
            show.sync()
            return show.ask(line) or None
        finally:
            show.sock.close()
            # The helper opens its port again a moment after the host lets go.
            time.sleep(3)
    except OSError as exc:
        print(f"the showcase helper did not answer '{line}': {exc}")
        return None


def showcase(qmp: "QMP", cam: "Camera", path: str, consider, desktop: str = "") -> None:
    """Open the system's own apps one at a time and keep a picture of each,
    then the app grid and the dark style where the desktop has them."""
    try:
        show = Showcase(path)
        show.sync()
        # Close first-run windows (Plasma's welcome) so they don't sit
        # behind every app picture.
        print(f"tidy: {show.ask('tidy')}")
    except OSError as exc:
        print(f"no showcase helper: {exc}")
        return
    time.sleep(3)
    base = cam.frame()

    def app(role: str, what: str, word: str, caption_suffix: str = "") -> bool:
        nonlocal base
        answer = show.ask(f"open {role}")
        print(f"open {role}: {answer}")
        if not answer.startswith("opened"):
            return answer != "nosession"
        words = answer.split(" ", 2)
        extra = words[1] if len(words) > 2 and words[1] in ("fastfetch", "hello") else ""
        name = words[2] if extra else (answer.split(" ", 1)[1] if " " in answer else role)
        # A first start can be slow, so wait for the window to appear before
        # waiting for it to settle. App stores load their pages from the
        # network after the window shows, so give them longer.
        if not cam.wait_for_change(base, 90, role):
            print(f"{role}: no window appeared")
        if role == "software":
            shot = cam.settle(5, 3, 45, 150, role)
        else:
            shot = cam.settle(5, 2, 10, 60, role)
        if role == "terminal":
            if desktop in MAXIMIZE:
                chord(qmp, *MAXIMIZE[desktop])
                cam.settle(2, 2, 4, 15, role)
            type_text(qmp, {"fastfetch": "fastfetch\n", "hello": "sh /tmp/bootables-hello.sh\n"}
                      .get(extra, "cat /etc/os-release\n"))
            shot = cam.settle(3, 2, 6, 30, role)
        elif shot is not None:
            # Close a first-run or error dialog the app opened over itself,
            # unless Esc closed the app instead.
            press(qmp, "esc")
            after = cam.settle(3, 2, 6, 20, role)
            if after is not None and difference(small(base), small(after)) >= 2.0:
                shot = after
            if role == "software" and shot is not None:
                box = window_box(base, shot)
                if box and detail(shot, box) < EMPTY_STORE:
                    print(f"{role}: the store stayed empty, so its picture is left out")
                    shot = None
        caption = name if word in name.lower() else f"{name}, {what}"
        consider(shot, caption + caption_suffix, True)
        close_window(qmp, cam, base)
        show.ask("close")
        cam.settle(3, 2, 6, 30, f"closed {role}")
        base = cam.frame()
        return True

    try:
        # The medley first: the picture that shows the most of the system.
        medley(qmp, cam, show, desktop, consider)
        base = cam.frame()
        for role, what, word in Showcase.ROLES:
            if not app(role, what, word):
                return
        # GNOME's app grid: the second Super press after the overview.
        if desktop == "gnome":
            press(qmp, "meta_l")
            time.sleep(2)
            press(qmp, "meta_l")
            consider(cam.settle(3, 2, 6, 30, "app grid"), "All apps")
            press(qmp, "esc")
            time.sleep(1)
            press(qmp, "esc")
            cam.settle(3, 2, 6, 20, "closed app grid")
            base = cam.frame()
        # The dark style, shown with the file manager open.
        answer = show.ask("dark")
        print(f"dark: {answer}")
        if answer == "dark":
            cam.settle(3, 2, 6, 20, "dark")
            base = cam.frame()
            app("files", "the file manager", "file", " in the dark style")
    except OSError as exc:
        print(f"showcase helper stopped answering: {exc}")


def cmd_capture(args) -> int:
    from PIL import Image
    qmp = QMP(args.qmp)
    cam = Camera(qmp, Path(args.frames))
    taken: list[tuple[str, Path]] = []

    def consider(path: Path | None, caption: str, apps: bool = False) -> None:
        if path is None:
            return
        ok, why = looks_like_desktop(path, apps)
        print(f"{caption}: {why}")
        if not ok:
            print(f"::notice::{args.owner}/{args.id}: left out '{caption}' because {why}")
            return
        if taken and difference(small(taken[-1][1]), small(path)) < 2.0:
            print(f"::notice::{args.owner}/{args.id}: left out '{caption}' because it looks the same as the one before")
            return
        taken.append((caption, path))

    session_up = False
    first = cam.settle(15, 3, args.min_seconds, args.max_seconds, "first boot")
    consider(first, "First screen after booting")
    if first is not None:
        # Sign in with the keyboard. Typing the user name and then the
        # password works on most login screens: on one that asks for the user
        # first (GDM, tuigreet) both go where they belong; on one that shows
        # a password box (SDDM, LightDM, COSMIC) the user name fails as a
        # password and the second try gets in.
        try:
            press(qmp, "esc")
            time.sleep(2)
            type_text(qmp, USER + "\n")
            time.sleep(6)
            type_text(qmp, PASSWORD + "\n")
            signed_in = cam.settle(10, 3, 45, 240, "signed in")
            # Some login screens are a form with separate boxes and nothing
            # focused (several SDDM themes). If the screen hasn't moved on,
            # fill the boxes with Tab between them.
            for start in ([], ["tab"], ["tab", "tab"]):
                if signed_in is None or difference(small(first), small(signed_in)) >= 2.0:
                    break
                print("still at the login screen, trying the boxes one by one")
                press(qmp, "esc")
                time.sleep(1)
                for key in start:
                    press(qmp, key)
                    time.sleep(0.5)
                chord(qmp, "ctrl", "a")
                type_text(qmp, USER)
                press(qmp, "tab")
                time.sleep(0.5)
                chord(qmp, "ctrl", "a")
                type_text(qmp, PASSWORD + "\n")
                signed_in = cam.settle(10, 3, 45, 240, "signed in")
            # Close a welcome or tour window if one opened.
            press(qmp, "esc")
            time.sleep(3)
            # A login screen can look like a desktop, so ask the VM whether
            # the demo account has a session. Where it has none, sign it in
            # by the display manager's automatic login instead.
            session = ask_helper(args.show, "session")
            if session == "no":
                answer = ask_helper(args.show, f"autologin {args.desktop}")
                print(f"no session after typing the password; automatic login: {answer}")
                if answer and answer.startswith("restarted"):
                    cam.settle(10, 3, 45, 240, "automatic login")
                    press(qmp, "esc")
                    time.sleep(3)
                    session = ask_helper(args.show, "session")
            if session == "no":
                print(f"::notice::{args.owner}/{args.id}: the demo account has no desktop session, so no signed-in pictures")
                print(f"what the VM says: {ask_helper(args.show, 'report')}")
            else:
                consider(cam.settle(5, 2, 10, 60, "signed in"), "Signed in")
                press(qmp, "meta_l")
                time.sleep(3)
                consider(cam.settle(5, 2, 10, 60, "super key"), "After pressing the Super key")
            # A desktop with nothing on it (River before it is set up) is
            # still signed in when the VM says the session is running.
            session_up = session == "yes"
            if args.show and (session_up or signed_in_result(taken)["ok"]):
                press(qmp, "esc")
                time.sleep(3)
                showcase(qmp, cam, args.show, consider, args.desktop)
        except RuntimeError as exc:
            print(f"signing in failed: {exc}")
    if args.preview:
        # Test runs print small previews into the log, since artifacts are not
        # always easy to open from a pull request.
        import base64
        import io
        for caption, f in taken:
            buf = io.BytesIO()
            im = Image.open(f).convert("RGB")
            # The medley is the picture to judge by eye, so it comes at full size.
            if caption.startswith("A few of its apps"):
                im.save(buf, "JPEG", quality=85)
            else:
                im.thumbnail((640, 640))
                im.save(buf, "JPEG", quality=60)
            print(f"PREVIEW {f.name} {base64.b64encode(buf.getvalue()).decode()}")
    result = signed_in_result(taken)
    # Only with a picture from after signing in, so a screen that shows
    # nothing (niri on a plain screen) is still tried again in 3D.
    if session_up and not result["ok"] and any(c != "First screen after booting" for c, _ in taken):
        result = {"ok": True, "mode": "desktop", "reason": "reached a signed-in desktop (the VM reports the session)",
                  "shots": [c for c, _ in taken]}
    write_result(args.result, result)
    if not taken:
        print(f"::warning::{args.owner}/{args.id}: no screenshot looked like a desktop")
        return 0
    save_shots(args, taken)
    return 0


SIGNED_IN = ("Signed in", "After pressing the Super key")


def signed_in_result(taken: list[tuple[str, Path]]) -> dict:
    """Whether the VM reached a signed-in desktop. A screen after signing in is
    kept only when it looks like a desktop and differs from the one before, so
    keeping one of them means the sign-in got past the login screen."""
    captions = [c for c, _ in taken]
    if any(c in SIGNED_IN for c in captions):
        return {"ok": True, "mode": "desktop", "reason": "reached a signed-in desktop", "shots": captions}
    if captions:
        why = "the login screen came up, but signing in to the demo account did not reach a desktop"
    else:
        why = "no screen that looked like a desktop or a login screen came up"
    return {"ok": False, "mode": "desktop", "reason": why, "shots": captions}


def write_result(path: str | None, result: dict) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(result, indent=1) + "\n")
    print(f"result: {'passed' if result['ok'] else 'failed'}: {result['reason']}")


def save_shots(args, taken: list[tuple[str, Path]]) -> None:
    from PIL import Image
    out = Path(args.out) / args.owner / args.id
    out.mkdir(parents=True, exist_ok=True)
    shots = []
    for i, (caption, f) in enumerate(taken, 1):
        im = Image.open(f).convert("RGB")
        if im.width > 1600:
            im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
        name = f"{i}.webp"
        im.save(out / name, "WEBP", quality=82, method=6)
        shots.append({"file": name, "caption": caption})
    meta = {"id": args.id, "owner": args.owner, "ref": args.ref,
            "takenAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "shots": shots}
    (out / "shots.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(f"kept {len(shots)} screenshots in {out}")


LOGIN_PROMPT = re.compile(r"(?m)^\S+ login: *$")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def has_login_prompt(serial_text: str) -> bool:
    """A getty's prompt ("host login: ") on the serial console."""
    return bool(LOGIN_PROMPT.search(ANSI.sub("", serial_text.replace("\r", ""))))


def cmd_console(args) -> int:
    qmp = QMP(args.qmp)
    cam = Camera(qmp, Path(args.frames))
    serial = Path(args.serial)
    start = time.monotonic()
    found = False
    while time.monotonic() - start < args.max_seconds:
        time.sleep(5)
        text = serial.read_text(errors="replace") if serial.is_file() else ""
        if has_login_prompt(text):
            found = True
            break
    elapsed = time.monotonic() - start
    if found:
        # Let the screen's own getty draw its prompt too.
        time.sleep(10)
        result = {"ok": True, "mode": "login", "reason": f"reached a login prompt after {elapsed:.0f} seconds"}
        caption = "Login prompt"
    else:
        result = {"ok": False, "mode": "login",
                  "reason": f"no login prompt on the serial console within {args.max_seconds} seconds"}
        caption = "The screen when the test gave up"
    try:
        taken = [(caption, cam.frame())]
    except RuntimeError as exc:
        print(f"screendump failed: {exc}")
        taken = []
    result["shots"] = [c for c, _ in taken]
    write_result(args.result, result)
    if taken:
        save_shots(args, taken)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("targets")
    t.add_argument("--catalog", required=True)
    t.add_argument("--only", default="")
    t.add_argument("--limit", type=int, default=0)
    pick = t.add_mutually_exclusive_group()
    pick.add_argument("--sample", action="store_true", help="keep one image per desktop and backend")
    pick.add_argument("--rotate", action="store_true", help="keep the desktops due a boot tonight")
    t.add_argument("--history", help="with --rotate: JSON of each entry's latest boot")
    t.add_argument("--now", help="with --rotate: the current time, RFC 3339")
    t.add_argument("--include-servers", action="store_true", help="also boot images with no desktop")
    r = sub.add_parser("t1-results")
    r.add_argument("--targets", required=True, help="the targets matrix, JSON")
    r.add_argument("--results", required=True, help="folder holding <id>/result.json")
    r.add_argument("--out", required=True)
    r.add_argument("--jobs", help="the run's jobs, one JSON object a line")
    r.add_argument("--summary", help="append the summary to this file")
    r.add_argument("--picked-at", default="", help="the boot time for a job with no known end, RFC 3339")
    r.add_argument("--retried", default="[]", help="the t1-retry matrix, JSON")
    r.add_argument("--stats", help="write the run's flake stats to this JSON file")
    q = sub.add_parser("t1-retry")
    q.add_argument("--targets", required=True, help="the targets matrix, JSON")
    q.add_argument("--results", required=True, help="folder holding <id>/result.json")
    w = sub.add_parser("t1-window")
    w.add_argument("--run", nargs=2, action="append", default=[], metavar=("CREATED_AT", "FILE"),
                   help="a run's creation time, RFC 3339, and its t1-stats.json")
    w.add_argument("--summary", help="append the summary to this file")
    w.add_argument("--now", help="the current time, RFC 3339")
    m = sub.add_parser("t1-merge")
    m.add_argument("--out", required=True)
    m.add_argument("--now", help="the current time, RFC 3339")
    m.add_argument("files", nargs="*")
    k = sub.add_parser("credentials")
    k.add_argument("--out", required=True)
    k.add_argument("--debug", action="store_true", help="also report on the demo account in the serial log")
    c = sub.add_parser("capture")
    c.add_argument("--qmp", required=True)
    c.add_argument("--frames", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--id", required=True)
    c.add_argument("--owner", required=True)
    c.add_argument("--ref", required=True)
    c.add_argument("--min-seconds", type=int, default=150)
    c.add_argument("--max-seconds", type=int, default=600)
    c.add_argument("--preview", action="store_true", help="print small JPEG previews into the log")
    c.add_argument("--result", help="write whether the VM reached a signed-in desktop to this JSON file")
    c.add_argument("--show", help="the showcase helper's socket: also open and keep the system's own apps")
    c.add_argument("--desktop", default="", help="the listing's desktop, for keys that differ between desktops")
    s = sub.add_parser("console")
    s.add_argument("--qmp", required=True)
    s.add_argument("--serial", required=True)
    s.add_argument("--frames", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--id", required=True)
    s.add_argument("--owner", required=True)
    s.add_argument("--ref", required=True)
    s.add_argument("--result", required=True)
    s.add_argument("--max-seconds", type=int, default=600)
    args = ap.parse_args()
    return {"targets": cmd_targets, "t1-retry": cmd_t1_retry, "t1-results": cmd_t1_results,
            "t1-merge": cmd_t1_merge, "t1-window": cmd_t1_window, "credentials": cmd_credentials, "capture": cmd_capture,
            "console": cmd_console}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
