#!/usr/bin/env python3
"""Bootables catalog tool.

Commands:
  validate                 Check every listing against the schema and the catalog rules (no network).
  check   LISTING...       Pull-free checks against the registry: tag exists, bootc label, architectures,
                           signature. Writes JSON results (--out).
  policy  --author LOGIN   Decide whether a PR may merge without a catalog maintainer: updates by a listed
                           maintainer, or listings by someone who provably speaks for the source repository,
                           that pass the boot test and the "not misleading" rules. Reads the changed files
                           from --changed.
  report  --jobs FILE      Write the pull request comment with the boot test and the merge decision.
  build   --status FILE    Build the static site and catalog.json into --out.
  issue   --body FILE      Turn a submission issue form into image.yml (and print its path).

Listings live at images/<owner>/<id>/image.yml.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import jsonschema
import yaml

import systems
import vmshot

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "images"
SCHEMA = json.loads((ROOT / "schema" / "image.schema.json").read_text())
MAX_SCREENSHOT = 500 * 1024
CATALOG_VERSION = 1
HIDE_AFTER_DAYS = 30
STALE_AFTER_DAYS = 120
EVIDENCE_MAX_AGE_DAYS = 180
REBUILD_EVIDENCE_MAX_AGE_DAYS = 30  # on a digest that only a VM booted
T1_MAX_AGE_DAYS = 14  # a boot test result older than this proves nothing
# The check runs nightly; this tolerates one missed run.
CHECK_MAX_AGE_DAYS = 2
ISSUER = "https://token.actions.githubusercontent.com"


# ---------------------------------------------------------------- loading

def listing_paths() -> list[Path]:
    return sorted(IMAGES.glob("*/*/image.yml"))


FAMILY_KEYS = {"id", "name", "summary", "homepage", "owners"}


def load_families() -> list[dict]:
    path = ROOT / "families.yml"
    if not path.is_file():
        return []
    return yaml.safe_load(path.read_text()) or []


def family_problems(families) -> list[str]:
    errs, ids, owners = [], set(), set()
    if not isinstance(families, list):
        return ["families.yml must be a list"]
    for i, f in enumerate(families):
        where = f"families.yml entry {i + 1}"
        if not isinstance(f, dict) or not {"id", "name", "owners"} <= set(f) or set(f) - FAMILY_KEYS:
            errs.append(f"{where}: needs id, name and owners, and may add summary and homepage")
            continue
        if not isinstance(f["id"], str):
            errs.append(f"{where}: id must be a string")
        else:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", f["id"]):
                errs.append(f"{where}: id must be lower case letters, digits and dashes")
            if f["id"] in ids:
                errs.append(f"{where}: id {f['id']} is used twice")
            ids.add(f["id"])
        if not isinstance(f["name"], str):
            errs.append(f"{where}: name must be a string")
        if not isinstance(f["owners"], list):
            errs.append(f"{where}: owners must be a list of strings")
        else:
            bad_owner = False
            for o in f["owners"]:
                if not isinstance(o, str):
                    bad_owner = True
                    continue
                if o in owners:
                    errs.append(f"{where}: owner {o} is already in another family")
                owners.add(o)
            if bad_owner:
                errs.append(f"{where}: owners must be a list of strings")
        if "summary" in f and not isinstance(f["summary"], str):
            errs.append(f"{where}: summary must be a string")
        if "homepage" in f and (not isinstance(f["homepage"], str) or not f["homepage"].startswith("https://")):
            errs.append(f"{where}: homepage must be an https address")
    return errs


def family_for(owner: str, families: list[dict]) -> dict:
    if isinstance(families, list):
        for f in families:
            if not isinstance(f, dict):
                continue
            owners = f.get("owners")
            if not isinstance(owners, list):
                continue
            if not isinstance(f.get("id"), str) or not isinstance(f.get("name"), str):
                continue
            if any(isinstance(o, str) and o == owner for o in owners):
                return {k: f[k] for k in ("id", "name", "summary", "homepage") if isinstance(f.get(k), str)}
    return {"id": "owner-" + owner.lower(), "name": owner}


def load(path: Path) -> dict:
    with path.open() as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: not a YAML mapping")
    return data


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


# ---------------------------------------------------------------- validate

def validate_listing(path: Path, seen_ids: dict[str, Path]) -> list[str]:
    errs: list[str] = []
    try:
        data = load(path)
    except Exception as e:  # noqa: BLE001
        return [f"{rel(path)}: cannot read YAML: {e}"]
    validator = jsonschema.Draft202012Validator(SCHEMA)
    try:
        found = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    except RecursionError:  # a YAML alias can make a value contain itself
        return [f"{rel(path)}: values are nested too deeply"]
    for e in found:
        where = "/".join(str(p) for p in e.path) or "(top)"
        errs.append(f"{rel(path)}: {where}: {e.message}")
    if errs:
        return errs

    folder_owner = path.parent.parent.name
    folder_id = path.parent.name
    if data["id"] != folder_id:
        errs.append(f"{rel(path)}: id '{data['id']}' must match its folder name '{folder_id}'")
    if data["id"] in seen_ids:
        errs.append(f"{rel(path)}: id '{data['id']}' is already used by {rel(seen_ids[data['id']])}")
    seen_ids[data["id"]] = path

    src_owner = data["source"].split("/")[0]
    if folder_owner.lower() != src_owner.lower():
        errs.append(f"{rel(path)}: listing is under images/{folder_owner}/ but its source repository belongs to {src_owner}")

    errs.extend(f"{rel(path)}: {e}" for e in signature_problems(data))
    errs.extend(f"{rel(path)}: {e}" for e in gating_problems(data, dt.datetime.now(dt.timezone.utc).date()))

    for shot in data.get("screenshots", []):
        if "url" in shot:
            continue
        f = path.parent / shot["file"]
        if not f.is_file():
            errs.append(f"{rel(path)}: screenshot {shot['file']} is missing")
        elif f.stat().st_size > MAX_SCREENSHOT:
            errs.append(f"{rel(path)}: screenshot {shot['file']} is over 500 KB")
        else:
            errs.extend(f"{rel(path)}: {e}" for e in screenshot_problems(shot["file"], f.read_bytes()))
    if "icon" in data and not (path.parent / data["icon"]).is_file():
        errs.append(f"{rel(path)}: icon {data['icon']} is missing")

    allowed = {"image.yml", "README.md", "icon.svg", "icon.png", "screenshots"}
    for child in path.parent.iterdir():
        if child.name not in allowed:
            errs.append(f"{rel(path)}: unexpected file {child.name} in the listing folder")
    shots_dir = path.parent / "screenshots"
    if shots_dir.is_dir():
        listed = {s["file"].split("/", 1)[1] for s in data.get("screenshots", []) if "file" in s}
        for f in shots_dir.iterdir():
            if f.name not in listed:
                errs.append(f"{rel(path)}: screenshots/{f.name} is not listed in image.yml")
    return errs


def alternation_problem(rx: str) -> str | None:
    """Why rx may match outside its own prefix: a | outside every group and
    character class, or a [ in a class, which hides where RE2 (cosign's engine)
    ends the class. None if neither."""
    depth, i, in_class = 0, 0, False
    while i < len(rx):
        c = rx[i]
        if c == "\\":
            i += 1
        elif in_class:
            if c == "[":
                return "must not have an unescaped [ inside [...]; write \\[ there, and list characters instead of [:alpha:]"
            in_class = c != "]"
        elif c == "[":
            in_class = True
            # A ] that comes first (after any ^) is part of the class.
            i += rx[i + 1:i + 2] == "^"
            i += rx[i + 1:i + 2] == "]"
        elif c in "()":
            depth += 1 if c == "(" else -1
        elif c == "|" and depth == 0:
            return "must not have a top-level |, which escapes the owner prefix; put alternatives in parentheses after it"
        i += 1
    return None


def signature_problems(data: dict) -> list[str]:
    """The signing identity or key must belong to the source repository's owner."""
    errs = []
    src_owner = data["source"].split("/")[0]
    sig = data["signature"]
    if "transparencyLog" in sig and "key" not in sig:
        errs.append("signature.transparencyLog only applies to key signatures")
    if "keyless" in sig:
        rx = sig["keyless"]["identityRegexp"]
        want = "^https://github\\.com/" + regex_literal(src_owner) + "/"
        if not rx.lower().startswith(want.lower()):
            errs.append(f"signature.keyless.identityRegexp must start with {want} so only {src_owner}'s workflows can sign it")
        if problem := alternation_problem(rx):
            errs.append(f"signature.keyless.identityRegexp {problem}")
        try:
            re.compile(rx)
        except (re.error, OverflowError, RecursionError) as e:
            errs.append(f"signature.keyless.identityRegexp is not a valid regular expression: {e}")
    else:
        key_owner = sig["key"].split("/")[3]
        if key_owner.lower() != src_owner.lower():
            errs.append(f"signature.key must be a file in a {src_owner} repository")
        # GitHub resolves HEAD, but Escape Hatch reads it as a branch of that name.
        ref = sig["key"].split("/")[5:]
        if ref[:1] == ["HEAD"] or ref[:3] == ["refs", "heads", "HEAD"]:
            errs.append("signature.key must name a branch such as main, not HEAD")
    return errs


# One gating record at most for each of these; two could contradict each other.
GATING_COMBINATION = ("startingOS", "path", "architecture", "gpu", "secureBoot")


def gating_record_problems(data: dict, today: dt.date) -> list[list[str]]:
    """What the schema can't say, as one list of problems for each gating record."""
    records = data.get("gating", [])
    combos = [tuple(r[k] for k in GATING_COMBINATION) for r in records]
    out = []
    for i, r in enumerate(records):
        errs = [f"same {', '.join(GATING_COMBINATION)} as gating/{j}"
                for j, other in enumerate(combos) if j != i and other == combos[i]]
        out.append(errs)
        if "evidence" in r:
            try:
                if dt.date.fromisoformat(r["evidence"]["date"]) > today:
                    errs.append("evidence.date is in the future")
            except ValueError:
                errs.append("evidence.date is not a real date")
        if not r.get("newcomerSafe"):
            continue
        need = ["evidence", "minRamGiB", "minDiskGiB"] + (["minEspMiB"] if r["path"] in ("keep", "replace") else [])
        errs.extend(f"newcomerSafe needs {k}" for k in need if k not in r)
        if "evidence" in r and "digest" not in r["evidence"]:
            errs.append("newcomerSafe needs evidence.digest")
        if r["architecture"] not in data.get("architectures", []):
            errs.append(f"newcomerSafe is claimed for {r['architecture']}, which is not in the listing's architectures")
        if r.get("blockers"):
            errs.append("newcomerSafe can't be claimed while there are blockers")
    return out


def gating_problems(data: dict, today: dt.date) -> list[str]:
    return [f"gating/{i}: {e}" for i, errs in enumerate(gating_record_problems(data, today)) for e in errs]


def check_is_green(check: dict | None, today: dt.date) -> bool:
    """Whether the image passed a check recently enough to still count."""
    if not check or not check.get("ok"):
        return False
    try:
        checked = dt.date.fromisoformat(str(check.get("checkedAt"))[:10])
    except ValueError:
        return False
    return (today - checked).days <= CHECK_MAX_AGE_DAYS


def boot_is_recent(boot: dict, today: dt.date) -> bool:
    try:
        booted = dt.date.fromisoformat(str(boot.get("bootedAt"))[:10])
    except ValueError:
        return False
    return (today - booted).days < T1_MAX_AGE_DAYS


def gating_for(data: dict, today: dt.date, check: dict | None, boot: dict | None = None) -> list[dict]:
    """The published gating records. newcomerSafe is true only for a claim that
    passes the rules, whose evidence is not stale, on an image that passed a
    recent check and still has the digest that was tested. An amd64 claim also
    survives a rebuild for a while if the new digest booted in a VM.

    boot is the entry's latest T1 result, {digest, bootedAt, ok}, as
    scripts/vmshot.py reads it. The record then names it in bootedDigest."""
    green = check_is_green(check, today)
    out = []
    for r, errs in zip(data.get("gating", []), gating_record_problems(data, today), strict=True):
        safe, booted = False, {}
        if green and r.get("newcomerSafe") and not errs:
            age = (today - dt.date.fromisoformat(r["evidence"]["date"])).days
            # T1 boots amd64 only, so arm64 keeps the strict digest rule.
            current = boot if r["architecture"] == "amd64" and boot and boot.get("digest") == check.get("digest") else None
            if current and current.get("ok") is not True:
                pass  # a failed boot of this digest ends it at once
            elif r["evidence"]["digest"] == check.get("digest"):
                safe = age <= EVIDENCE_MAX_AGE_DAYS
            elif current and age <= REBUILD_EVIDENCE_MAX_AGE_DAYS and boot_is_recent(current, today):
                safe, booted = True, {"bootedDigest": current["digest"]}
        out.append({**r, **booted, "newcomerSafe": safe, "status": "Newcomer-safe" if safe else "Not tested"})
    return out


def t0_of(entry: dict, st: dict) -> dict:
    """The T0 (contract, no boot) result of a newly checked entry: its check
    passed and what the catalog publishes about it is complete."""
    eh = entry["escapeHatch"]
    complete = {"desktop": entry.get("desktop"), "architectures": entry.get("architectures"),
                # An empty list means general PCs.
                "hardware list": isinstance(entry.get("hardware"), list),
                "installer route": eh.get("available") or eh.get("reason")}
    problems = [*st["problems"], *(f"the entry has no {what}" for what, value in complete.items() if not value)]
    return {"result": "pass" if st["ok"] and not problems else "fail", "checkedAt": st["checkedAt"],
            "digest": st.get("digest"), "problems": problems}


def read_t1_results(path: str | None, now: dt.datetime) -> dict[str, dict]:
    """New boot results from --t1-results, as `t1` blocks by entry id. A record
    that is malformed or dated in the future is left out with a warning."""
    if not path or not Path(path).is_file():
        return {}
    try:
        records = json.loads(Path(path).read_text())
        items = records.items()
    except (OSError, ValueError, AttributeError) as exc:
        print(f"::warning::the T1 results are ignored, {path} is not a JSON object of records: {exc}")
        return {}
    out = {}
    for eid, record in items:
        boot = vmshot.last_boot(record)
        if not boot or boot[1] > now:
            print(f"::warning::{eid!r}: T1 result ignored, it is malformed or dated in the future")
            continue
        digest, _, ok = boot
        out[eid] = {"result": "pass" if ok else "fail", "checkedAt": record["bootedAt"], "digest": digest,
                    "problems": [] if ok else [str(record.get("reason") or "the boot test failed")]}
    return out


def newer_t1(new: dict | None, old: dict | None) -> dict | None:
    """The later of a new boot result and the published one, dates unchanged."""
    if not new or not old:
        return new or old
    return old if vmshot.parse_time(old["checkedAt"]) > vmshot.parse_time(new["checkedAt"]) else new


def t1_is_green(t1: dict | None, check: dict | None, now: dt.datetime) -> bool:
    """Whether the digest now listed booted, recently enough to still count."""
    if not t1 or t1["result"] != "pass" or not check or t1["digest"] != check.get("digest"):
        return False
    return dt.timedelta(0) <= now - vmshot.parse_time(t1["checkedAt"]) <= dt.timedelta(days=T1_MAX_AGE_DAYS)


SHOT_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
SHOT_MIN_SIDE, SHOT_MAX_SIDE = 320, 7680


def screenshot_size(body: bytes) -> tuple[str | None, int, int]:
    """Format, width and height from an image's header (no pixels are decoded)."""
    import io
    from PIL import Image
    try:
        with Image.open(io.BytesIO(body)) as im:
            return im.format, im.width, im.height
    except Exception:  # noqa: BLE001
        return None, 0, 0


def screenshot_problems(name: str, body: bytes) -> list[str]:
    """A screenshot file must be a PNG, JPEG or WebP picture that matches its
    extension, of a sensible size, and must decode."""
    import io
    from PIL import Image
    want = SHOT_FORMATS.get(Path(name).suffix.lower())
    if not want:
        return [f"screenshot {name} must be a .png, .jpg or .webp file"]
    fmt, w, h = screenshot_size(body)
    if fmt is None:
        return [f"screenshot {name} is not a picture that can be read"]
    if fmt != want:
        return [f"screenshot {name} is a {fmt} file, not {want} as its name says"]
    if min(w, h) < SHOT_MIN_SIDE or max(w, h) > SHOT_MAX_SIDE:
        return [f"screenshot {name} is {w}x{h}; each side must be {SHOT_MIN_SIDE} to {SHOT_MAX_SIDE} pixels"]
    try:
        with Image.open(io.BytesIO(body)) as im:
            im.verify()
    except Exception as exc:  # noqa: BLE001
        return [f"screenshot {name} is damaged: {exc}"]
    return []


def cmd_validate(args) -> int:
    errs: list[str] = []
    seen: dict[str, Path] = {}
    errs.extend(family_problems(load_families()))
    paths = listing_paths()
    stray = [p for p in IMAGES.rglob("*") if p.is_file() and len(p.relative_to(IMAGES).parts) < 3]
    for p in stray:
        errs.append(f"{rel(p)}: files must sit inside images/<owner>/<id>/")
    for p in paths:
        errs.extend(validate_listing(p, seen))
    other = systems.paths()
    for p in other:
        errs.extend(systems.problems(p, seen))
    for e in errs:
        print(f"::error::{e}")
    print(f"{len(paths)} listings and {len(other)} other systems, {len(errs)} problems")
    return 1 if errs else 0


# ---------------------------------------------------------------- check

def run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def skopeo_json(args: list[str]) -> dict:
    p = run(["skopeo", "inspect", "--no-tags", "--retry-times", "3", *args])
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip().splitlines()[-1] if (p.stderr or p.stdout).strip() else "skopeo failed")
    return json.loads(p.stdout)


BUNDLE_FORMATS = ([], ["--new-bundle-format=false"])
SUBJECT_RX = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/\.github/workflows/[^\s\"@]+@refs/[A-Za-z0-9_./-]+")


def cosign_verify(ref: str, sig: dict) -> tuple[bool, str | None, str]:
    """Return (ok, signer subject or key, detail)."""
    if "key" in sig:
        base = ["cosign", "verify", "--key", sig["key"]]
        if sig.get("transparencyLog") is False:
            base.append("--insecure-ignore-tlog=true")
    else:
        base = ["cosign", "verify", "--certificate-oidc-issuer", ISSUER,
                "--certificate-identity-regexp", sig["keyless"]["identityRegexp"]]
    detail = ""
    # cosign v3 reads the new Sigstore bundle (an OCI referrer) by default;
    # --new-bundle-format=false reads the older sha256-<digest>.sig tag.
    details = []
    for extra in BUNDLE_FORMATS:
        p = run([*base, *extra, ref])
        if p.returncode == 0 and "keyless" in sig and not extra and not signs_image(p.stdout):
            # Only another kind of referrer verified, such as a provenance
            # attestation: that is not a signature of the image. Try the
            # older .sig format next.
            details.append("no image signature in the Sigstore bundle format")
            continue
        if p.returncode == 0:
            if "key" in sig:
                return True, sig["key"], "verified with key"
            m = SUBJECT_RX.search(p.stdout + p.stderr)
            signer = m.group(0) if m else keyless_signer(ref, sig["keyless"]["identityRegexp"])
            return True, signer, "verified" + (" (older .sig format)" if extra else "")
        lines = (p.stderr or p.stdout).strip().splitlines()
        details.append((lines[-1] if lines else "cosign failed")[:300])
    detail = " / ".join(dict.fromkeys(details))
    # Help the maintainer: who did sign it, if anyone?
    found = None
    for extra in BUNDLE_FORMATS:
        p = run(["cosign", "verify", "--certificate-oidc-issuer-regexp", ".*",
                 "--certificate-identity-regexp", ".*", *extra, ref])
        if p.returncode == 0:
            m = SUBJECT_RX.search(p.stdout + p.stderr)
            found = m.group(0) if m else "a keyless signature with another identity"
            break
    if found:
        detail += f" | actually signed by {found}"
    return False, None, detail


# The payload types of an image signature: the cosign 3 signature predicate
# (Sigstore bundle) and the simple signing type (older .sig format). Any
# other type is an attestation about the image, not a signature of it.
IMAGE_SIGNATURE_TYPES = ("https://sigstore.dev/cosign/sign/v1", "cosign container image signature")


def signs_image(stdout: str) -> bool:
    """Whether `cosign verify` printed at least one image signature."""
    try:
        payloads = json.loads(stdout)
    except ValueError:
        return False
    return isinstance(payloads, list) and any(
        isinstance(x, dict) and ((x.get("critical") or {}).get("type") in IMAGE_SIGNATURE_TYPES) for x in payloads)


def cert_subjects(der: bytes) -> list[str]:
    """The URI subject alternative names of a DER certificate."""
    p = subprocess.run(["openssl", "x509", "-inform", "DER", "-noout", "-ext", "subjectAltName"],
                       input=der, capture_output=True, timeout=60)
    return re.findall(r"URI:([^\s,]+)", p.stdout.decode(errors="replace")) if p.returncode == 0 else []


def bundle_certs(line: str) -> list[bytes]:
    """The signing certificates in one line of `cosign download signature`:
    a Sigstore bundle (new format) or a classic signature with a PEM `Cert`."""
    try:
        d = json.loads(line)
    except ValueError:
        return []
    vm = d.get("verificationMaterial") or {}
    raws = [(vm.get("certificate") or {}).get("rawBytes")]
    raws += [c.get("rawBytes") for c in ((vm.get("x509CertificateChain") or {}).get("certificates") or [])[:1]]
    out = []
    for raw in raws:
        if isinstance(raw, str):
            try:
                out.append(base64.b64decode(raw))
            except ValueError:
                pass
    pem = d.get("Cert")
    if isinstance(pem, str):
        try:
            text = pem if "BEGIN CERTIFICATE" in pem else base64.b64decode(pem).decode()
            body = "".join(l for l in text.splitlines() if l and "CERTIFICATE" not in l)
            out.append(base64.b64decode(body))
        except ValueError:
            pass
    return out


def keyless_signer(ref: str, identity_regexp: str) -> str | None:
    """The workflow that signed ref, when cosign's output does not name it.

    cosign v3 verifies the new bundle format but prints only the signed
    payload, which carries no subject. Read the certificates of the
    signatures, keep the subjects the listing allows, and return the first
    one that `cosign verify` accepts as the exact identity (main first)."""
    p = run(["cosign", "download", "signature", ref])
    if p.returncode != 0:
        return None
    allowed = re.compile(identity_regexp)
    found = []
    for line in p.stdout.splitlines():
        for der in bundle_certs(line):
            for s in cert_subjects(der):
                if SUBJECT_RX.fullmatch(s) and allowed.search(s) and s not in found:
                    found.append(s)
    found.sort(key=lambda s: not s.endswith("@refs/heads/main"))
    for subject in found:
        for extra in BUNDLE_FORMATS:
            if run(["cosign", "verify", "--certificate-oidc-issuer", ISSUER, "--certificate-identity", subject,
                    *extra, ref]).returncode == 0:
                return subject
    return None


def check_listing(path: Path) -> dict:
    data = load(path)
    ref = f"{data['image']}:{data['tag']}"
    res: dict = {"id": data["id"], "ref": ref, "checkedAt": now_iso(), "ok": False, "problems": [], "warnings": []}
    try:
        idx = json.loads(run(["skopeo", "inspect", "--raw", "--retry-times", "3", f"docker://{ref}"]).stdout or "{}")
    except Exception:  # noqa: BLE001
        idx = {}
    if not idx:
        res["problems"].append(f"{ref} could not be found or is not public")
        return res
    archs = []
    if "manifests" in idx:
        for m in idx["manifests"]:
            plat = m.get("platform") or {}
            if plat.get("os") == "linux" and plat.get("architecture"):
                archs.append(plat["architecture"])
    listed = [a for a in data.get("architectures", []) if a in archs]
    probe_arch = "amd64" if "amd64" in archs or not archs else (
        listed[0] if listed else archs[0])
    if data.get("architectures") and "amd64" not in data["architectures"]:
        probe_arch = listed[0] if listed else archs[0]
    try:
        info = skopeo_json([
            "--override-os", "linux", "--override-arch", probe_arch, f"docker://{ref}"])
    except Exception as e:  # noqa: BLE001
        res["problems"].append(f"could not read the image config: {e}")
        return res
    if not archs:
        archs = [info.get("Architecture") or "amd64"]
    res["architectures"] = sorted(set(archs))
    res["digest"] = info.get("Digest")
    res["created"] = info.get("Created")
    labels = info.get("Labels") or {}
    if labels.get("containers.bootc") != "1":
        res["problems"].append("the image has no containers.bootc=1 label, so it is not a bootc image")
    missing = sorted(set(data["architectures"]) - set(res["architectures"]))
    if missing:
        res["problems"].append(f"listed architectures not in the image: {', '.join(missing)}")
    if "amd64" not in res["architectures"]:
        res["warnings"].append("no amd64 build: Escape Hatch can't make a USB stick for it")

    digest_ref = f"{data['image']}@{res['digest']}"
    ok, signer, detail = cosign_verify(digest_ref, data["signature"])
    res["signature"] = {"ok": ok, "signer": signer, "detail": detail}
    if not ok:
        res["problems"].append(f"signature check failed: {detail}")

    if res.get("created"):
        try:
            created = dt.datetime.fromisoformat(res["created"].replace("Z", "+00:00"))
            age = (dt.datetime.now(dt.timezone.utc) - created).days
            res["ageDays"] = age
            if age > STALE_AFTER_DAYS:
                res["warnings"].append(f"the image was last built {age} days ago")
        except ValueError:
            pass
    for s in data.get("screenshots", []):
        if "url" in s:
            try:
                download_image(s["url"])
            except Exception as exc:  # noqa: BLE001
                res["warnings"].append(f"screenshot {s['url']} could not be downloaded: {exc}")
    for field in ("logo", "logoDark"):
        if data.get(field):
            try:
                res["warnings"] += [f"{field} {data[field]} {p}" for p in logo_problems(download_logo(data[field]), data[field])]
            except Exception as exc:  # noqa: BLE001
                res["warnings"].append(f"{field} {data[field]} could not be downloaded: {exc}")
    res["ok"] = not res["problems"]
    return res


# ---------------------------------------------------------------- logos

LOGO_MAX_BYTES = 1024 * 1024


def download_logo(url: str) -> bytes:
    """A logo, read the way an installer reads it. raw.githubusercontent.com
    serves SVG as text/plain, so the type is checked from the bytes instead."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        if not r.geturl().startswith("https://"):
            raise ValueError("redirected away from https")
        body = r.read(LOGO_MAX_BYTES + 1)
    if len(body) > LOGO_MAX_BYTES:
        raise ValueError("over 1 MB")
    return body


_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-f]{1,6})[ \t\n]?|(.?))", re.S)
_CSS_STRING_BODY = {q: re.compile(r"[^\\\n" + q + "]*") for q in "\"'"}
_CSS_URL_BODY = re.compile(r"(?:\\.|[^)\\])*", re.S)  # an escaped ) is part of the token
_CSS_SPACE = re.compile(r"[ \t\n]*")
_CSS_URL_NAME = re.compile(r"(?:^|[^a-z0-9_\-\x80-\U0010ffff])url$")
_CSS_PLAIN = re.compile(r"[^\\/\"'(]+")


def _css_unescape(m: re.Match) -> str:
    if m.group(1) is None:
        return m.group(2)
    code = int(m.group(1), 16)
    return chr(code).lower() if 0 < code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else "\ufffd"


def _css_text(css: str) -> str:
    """css as a parser reads it, for finding url( and @import: newlines made
    one kind, comments dropped, escapes decoded. Quoted strings keep their
    text, and so does an unquoted url( token, because /* is no comment in
    either. Only an escape inside an unquoted url( stays as written."""
    css = re.sub(r"\r\n?|\f", "\n", css)
    out: list[str] = []
    tail = ""
    i, n = 0, len(css)
    while i < n:
        c = css[i]
        if css.startswith("/*", i):
            end = css.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if c == "\\":
            m = _CSS_ESCAPE.match(css, i)
            piece, i = _css_unescape(m), m.end()
        elif c in "\"'":
            parts, i = [c], i + 1
            while True:
                m = _CSS_STRING_BODY[c].match(css, i)
                parts.append(m.group())
                i = m.end()
                if i < n and css[i] == "\\":
                    m = _CSS_ESCAPE.match(css, i)
                    parts.append("" if m.group(2) == "\n" else _css_unescape(m))
                    i = m.end()
                else:
                    break
            if i < n and css[i] == c:
                parts.append(c)
                i += 1
            piece = "".join(parts)
        elif c == "(":
            piece, i = c, i + 1
            if _CSS_URL_NAME.search(tail):
                k = _CSS_SPACE.match(css, i).end()
                if k < n and css[k] not in "\"'":
                    m = _CSS_URL_BODY.match(css, i)
                    piece, i = c + m.group(), m.end()
        elif c == "/":
            piece, i = c, i + 1
        else:
            m = _CSS_PLAIN.match(css, i)
            piece, i = m.group(), m.end()
        out.append(piece)
        tail = (tail + piece)[-4:]
    return "".join(out)


def _xml_unescape(text: str) -> str:
    """text with XML character references and entities expanded, then lowercased
    (a reference can give an uppercase letter, and CSS names ignore case).
    html.unescape raises on a number thousands of digits long. XML allows
    leading zeros, so drop them; what is then 8 digits or more is no character."""
    text = re.sub(r"&#(x?)0+", r"&#\1", text)
    return html.unescape(re.sub(r"&#(?:x[0-9a-f]{8,}|[0-9]{8,})", "&#xfffd", text)).lower()


# One XML markup item: comment, CDATA section, processing instruction,
# declaration, or a tag. A tag's quoted values may hold ">", and a quote or
# tag left open runs to the end of the file, so every item matches and the scan
# is linear.
_XML_ITEM = re.compile(
    r"""<!--.*?(?:-->|\Z)|(<!\[cdata\[)(.*?)(?:\]\]>|\Z)|<\?.*?(?:\?>|\Z)|<!(?!--|\[cdata\[)[^>]*>?"""
    r"""|<(/?)([^\s/>"'=<]+)((?:"[^"]*(?:"|\Z)|'[^']*(?:'|\Z)|[^>"'])*)(?:>|\Z)""", re.S)
# An attribute starts at a token boundary and its name is possessive, so a long
# run of name characters is tried once and not again from every offset in it.
_XML_ATTR = re.compile(r"""(?<![^\s=/"'])([^\s=/"']++)\s*+=\s*+(?:"([^"]*)"|'([^']*)')""")


def _css_contexts(text: str) -> list[str]:
    """The CSS in an SVG, read from its markup the way an XML parser does: each
    attribute value of each tag, and the text of each <style> element (its
    comments dropped, its CDATA kept as written, the rest with references
    expanded). Read on their own, a quote or comment marker elsewhere in the
    file can't hide anything in them."""
    found: list[str] = []
    style: list[str] | None = None
    pos = 0
    for m in _XML_ITEM.finditer(text):
        if style is not None:
            style.append(_xml_unescape(text[pos:m.start()]))
        pos = m.end()
        if m.group(1):
            if style is not None:
                style.append(m.group(2))
        elif m.group(4):
            name = m.group(4).rsplit(":", 1)[-1]
            if m.group(3):
                if name == "style" and style is not None:
                    found.append("".join(style))
                    style = None
                continue
            found += [_xml_unescape(a or b) for _, a, b in _XML_ATTR.findall(m.group(5))]
            if name == "style" and not m.group(5).rstrip().endswith("/"):
                if style is not None:
                    found.append("".join(style))
                style = []
    if style is not None:
        found.append("".join(style) + _xml_unescape(text[pos:]))
    return found


def _animates_href_outside(text: str) -> bool:
    """Whether an SVG animation (<set>, <animate>) points some href at anything
    but the file itself or a data: URL."""
    for m in _XML_ITEM.finditer(text):
        attrs = {name: _xml_unescape(a or b) for name, a, b in _XML_ATTR.findall(m.group(5) or "")}
        if attrs.get("attributename", "").strip().rsplit(":", 1)[-1] != "href":
            continue
        targets = [attrs.get("to", ""), attrs.get("from", ""), *attrs.get("values", "").split(";")]
        if any(t.strip() and not t.strip().startswith(("#", "data:")) for t in targets):
            return True
    return False


def logo_problems(body: bytes, url: str) -> list[str]:
    """Why a logo file can't be shown: not the format its link says, or an SVG
    that runs script or loads anything from another file or site."""
    if url.lower().endswith(".png"):
        return [] if body.startswith(b"\x89PNG\r\n\x1a\n") else ["is not a PNG file"]
    head = body[:4096].lstrip().lower()
    if not (head.startswith(b"<svg") or head.startswith(b"<?xml") or head.startswith(b"<!--")) or b"<svg" not in body[:65536].lower():
        return ["is not an SVG file"]
    text = body.decode("utf-8", "replace").lower()
    # A tag may carry a namespace prefix (<s:script>). Like the unprefixed
    # names, look for it in the raw text, so no markup before it can hide it.
    prefixed = set(re.findall(r"""<[^\s/>"'=<]+:(script|foreignobject)(?=[\s/>])""", text))
    problems = []
    if "<script" in text or "script" in prefixed or re.search(r"\son[a-z]+\s*=", text):
        problems.append("is an SVG with script in it")
    if "<foreignobject" in text or "foreignobject" in prefixed:
        problems.append("is an SVG with HTML in it")
    # CSS is read in the whole file, and again in each place a parser reads it
    # as CSS on its own: <style> text and attribute values. A quote in the
    # file would otherwise hide a comment in them from _css_text.
    css = [_css_text(t) for t in [_xml_unescape(text), *_css_contexts(text)]]
    if (re.search(r"""(?:xlink:)?href\s*=\s*["'](?!#|data:)""", text)
            or _animates_href_outside(text)
            or any("@import" in c or re.search(r"""url\((?!\s*(?:["']\s*)?(?:#|data:))""", c) for c in css)):
        problems.append("is an SVG that loads something from another file or site")
    return problems


def cmd_check(args) -> int:
    paths = [ROOT / p if not Path(p).is_absolute() else Path(p) for p in args.listings] or listing_paths()
    results = {}
    failed = 0
    for p in paths:
        if p.name != "image.yml":
            p = p / "image.yml"
        r = check_listing(p)
        results[r["id"]] = r
        mark = "ok" if r["ok"] else "FAILED"
        print(f"{r['id']}: {mark}")
        for prob in r["problems"]:
            print(f"::error file={rel(p)}::{prob}")
        for w in r["warnings"]:
            print(f"::warning file={rel(p)}::{w}")
        if r.get("signature", {}).get("signer"):
            print(f"  signed by {r['signature']['signer']}")
        failed += not r["ok"]
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2))
    if args.summary:
        with open(args.summary, "a") as f:
            f.write("| Listing | Result | Signed by | Notes |\n|---|---|---|---|\n")
            for r in results.values():
                notes = "; ".join(r["problems"] + r["warnings"]).replace("|", "/")
                f.write(f"| {r['id']} | {'✅' if r['ok'] else '❌'} | {(r.get('signature') or {}).get('signer') or ''} | {notes} |\n")
    return 1 if (failed and args.strict) else 0


# ---------------------------------------------------------------- policy
#
# Decides whether a pull request may merge without a catalog maintainer. It runs
# in "Auto-merge maintainer updates" (workflow_run), with a token that can write,
# so it never runs code from the pull request: it reads the listings of the
# pull request's head commit through the API, as YAML data, and only public
# GitHub data about the people involved.

GITHUB_API = "https://api.github.com"
LOGIN_RX = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
OWNER_RX = re.compile(r"[A-Za-z0-9-]{1,39}")
ID_RX = re.compile(r"[a-z0-9][a-z0-9-]{1,62}")
SOURCE_RX = re.compile(SCHEMA["properties"]["source"]["pattern"])
CONTROL_RX = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
SHOT_FILE_RX = re.compile(r"screenshots/[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}")
CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
MAINTAINERS_PATHS = ("MAINTAINERS", "MAINTAINERS.md", ".github/MAINTAINERS", ".github/MAINTAINERS.md")
BOOTABLES_FILE = ".github/bootables.yml"


class GitHub:
    """A small read-only client for the GitHub REST API. Every call works
    without a token on public data; a token only raises the rate limit."""

    def __init__(self, token: str | None = None, api: str = GITHUB_API):
        self.token, self.api = token, api

    def get(self, path: str, raw: bool = False) -> tuple[int, object]:
        headers = {"User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28",
                   "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            with urllib.request.urlopen(urllib.request.Request(self.api + path, headers=headers), timeout=30) as r:
                status, body = r.status, r.read(4 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception:  # noqa: BLE001
            return 0, None
        if raw:
            return status, body
        try:
            return status, json.loads(body) if body else None
        except ValueError:
            return status, None


def q(part: str) -> str:
    return urllib.parse.quote(part, safe="")


def mentions(text: str, login: str) -> bool:
    """Whether a CODEOWNERS or MAINTAINERS file names @login or github.com/login."""
    lines = [l.split("#", 1)[0] if not l.lstrip().startswith("#") else "" for l in text.splitlines()]
    body = "\n".join(lines)
    pat = r"(?<![\w-])(?:@|github\.com/)" + re.escape(login) + r"(?![\w-])"
    return bool(re.search(pat, body, re.IGNORECASE))


def authority(author: str, source: str, gh: GitHub) -> tuple[str | None, str, str | None]:
    """Public evidence that author can speak for the source repository.

    Returns (evidence, "", owner type) or (None, why not, owner type), where
    the owner type is "User", "Organization" or None if unknown. Each signal needs push access to
    the repository or ownership of it to fake: owning a user repository, public
    membership of the owning organization, or being named in the repository's
    CODEOWNERS, MAINTAINERS or .github/bootables.yml on its default branch."""
    if not LOGIN_RX.fullmatch(author):
        return None, f"{author} is not a GitHub user who can be checked", None
    owner, _, name = source.partition("/")
    st, repo = gh.get(f"/repos/{q(owner)}/{q(name)}")
    if st != 200 or not isinstance(repo, dict):
        return None, f"the source repository {source} could not be read; it must exist and be public", None
    if repo.get("private"):
        return None, f"the source repository {source} is private", None
    full = repo.get("full_name") or ""
    if full.lower() != source.lower():
        return None, f"the source repository {source} has moved to {full}; update source in image.yml", None
    real = (repo.get("owner") or {}).get("login") or owner
    kind = (repo.get("owner") or {}).get("type")
    if kind == "User" and real.lower() == author.lower():
        return f"{author} owns {source}", "", kind
    if kind == "Organization":
        st, _ = gh.get(f"/orgs/{q(real)}/public_members/{q(author)}")
        if st == 204:
            return f"{author} is a public member of the {real} organization", "", kind
    for path in CODEOWNERS_PATHS + MAINTAINERS_PATHS:
        st, body = gh.get(f"/repos/{q(owner)}/{q(name)}/contents/{path}", raw=True)
        if st == 200 and isinstance(body, bytes) and mentions(body.decode(errors="replace"), author):
            return f"{author} is named in {source}'s {path}", "", kind
    st, body = gh.get(f"/repos/{q(owner)}/{q(name)}/contents/{BOOTABLES_FILE}", raw=True)
    if st == 200 and isinstance(body, bytes):
        try:
            names = (yaml.safe_load(body) or {}).get("maintainers") or []
        except Exception:  # noqa: BLE001
            names = []
        if isinstance(names, list) and author.lower() in [str(n).lower().lstrip("@") for n in names]:
            return f"{author} is named in {source}'s {BOOTABLES_FILE}", "", kind
    whose = f"the {real} organization" if kind == "Organization" else f"the user {real}"
    return None, f"{author} could not be shown to speak for {source}, which belongs to {whose}", kind


def authority_advice(author: str, source: str, kind: str | None) -> str | None:
    """How the author can qualify, or None when nothing they can do on GitHub would help."""
    owner = source.split("/")[0]
    if kind is None:
        return None
    first = (f"  - make your membership of the `{owner}` organization public "
             f"(https://github.com/orgs/{owner}/people, then set your membership to Public), or\n"
             if kind == "Organization" else
             f"  - open the pull request from the `{owner}` account, which owns the repository, or\n")
    return (f"To have `{source}` listed without waiting for a maintainer, `{author}` can show they speak for it "
            f"in any one of these ways, then re-run the checks:\n" + first +
            f"  - add `@{author}` to the repository's `CODEOWNERS` on its default branch, or\n"
            f"  - add `{BOOTABLES_FILE}` with `maintainers: [{author}]` on its default branch.")


def submission_author(head_ref: str, head_repo: str, repo: str, gh: GitHub | None) -> tuple[str | None, str]:
    """For a pull request the submission workflow made from an issue, the person
    who opened the issue is the submitter. Only people who can push to this
    repository can make a submission/issue-N branch in it."""
    m = re.fullmatch(r"submission/issue-(\d+)", head_ref or "")
    if not m or not repo or (head_repo or "").lower() != repo.lower():
        return None, ""
    if gh is None:
        return None, f"the submission issue #{m.group(1)} could not be read"
    st, issue = gh.get(f"/repos/{repo}/issues/{m.group(1)}")
    if st != 200 or not isinstance(issue, dict) or issue.get("pull_request"):
        return None, f"the submission issue #{m.group(1)} could not be read"
    labels = [(l or {}).get("name") for l in issue.get("labels") or []]
    login = (issue.get("user") or {}).get("login") or ""
    if "submission" not in labels or not LOGIN_RX.fullmatch(login):
        return None, f"issue #{m.group(1)} is not a submission"
    return login, f"submitted by {login} in issue #{m.group(1)}"


# ---- not misleading

CONFUSABLES = str.maketrans({"0": "o", "1": "l", "i": "l", "!": "l", "|": "l", "3": "e", "4": "a", "@": "a",
                             "5": "s", "$": "s", "7": "t", "8": "b"})
SIMILAR = 0.85
BANNED_WORDS = ("official", "officially", "verified", "certified", "endorsed", "approved", "recommended",
                "bootables", "cracked", "crack", "keygen", "warez", "pirated", "nsfw", "porn", "casino",
                "airdrop", "giveaway", "free download", "#1", "best")
MAX_NAME = 30


def shown(text: str) -> str:
    """Text from a listing, safe to show in a comment."""
    return re.sub(r"[^\w .,:;()'/+&-]", "", str(text))[:80]


def norm(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t.translate(CONFUSABLES))


def protected_names(owner: str, listings: list[tuple[str, dict]], families: list[dict]) -> list[tuple[str, str, str]]:
    """(normalised name, name as shown, whose) for every name another owner has
    in the catalog: listing names and ids, family names and ids, owner logins."""
    out = []
    mine = owner.lower()
    for o, data in listings:
        if o.lower() == mine:
            continue
        for n in (data.get("name"), data.get("id"), o):
            if n:
                out.append((norm(n), str(n), o))
    for f in families:
        owners = [str(x).lower() for x in f.get("owners") or []]
        if mine in owners:
            continue
        whose = f"the {f.get('name')} family"
        for n in [f.get("name"), f.get("id")] + list(f.get("owners") or []):
            if n:
                out.append((norm(n), str(n), whose))
    return out


# Words anyone may use in a name: desktops and common parts of image names.
GENERIC_NAMES = ("linux", "atomic", "bootc", "desktop", "server", "nvidia", "main", "base", "minimal", "hardened")


def generic(term: str) -> bool:
    words = list(DESKTOP_NAMES) + list(DESKTOP_NAMES.values()) + list(GENERIC_NAMES)
    return term in {norm(w) for w in words}


def impersonation_flags(data: dict, owner: str, protected: list[tuple[str, str, str]]) -> list[str]:
    import difflib
    cands = {c for c in (norm(data.get("name", "")), norm(data.get("id", ""))) if c}
    flags, seen = [], set()
    for t, disp, whose in protected:
        if len(t) < 4 or whose in seen or generic(t):
            continue
        for c in cands:
            if c == t or t in c or difflib.SequenceMatcher(None, c, t).ratio() >= SIMILAR:
                seen.add(whose)
                flags.append(f"the name '{shown(data.get('name'))}' ({data.get('id')}) looks like '{shown(disp)}', "
                             f"which belongs to {shown(whose)}")
                break
    return flags


def text_flags(data: dict) -> list[str]:
    flags = []
    name = str(data.get("name", ""))
    if len(name) > MAX_NAME:
        flags.append(f"the name is {len(name)} characters long; names over {MAX_NAME} are checked by hand")
    if any(ord(ch) > 127 for ch in name + str(data.get("variant", ""))):
        flags.append("the name or variant has letters outside plain ASCII, which can imitate other names")
    for field in ("name", "variant", "summary", "description"):
        text = str(data.get(field, ""))
        if not text:
            continue
        low = text.lower()
        for w in BANNED_WORDS:
            if re.search(r"(?<![\w#])" + re.escape(w) + r"(?!\w)", low):
                flags.append(f"the {field} says '{w}', which needs a person to check it is true")
        if field != "description" and re.search(r"https?://|www\.", low):
            flags.append(f"the {field} has a web address in it")
        letters = [ch for ch in text if ch.isalpha()]
        if field in ("name", "summary") and len(letters) > 10 and all(ch.isupper() for ch in letters):
            flags.append(f"the {field} is all in capitals")
        if field != "description" and re.search(r"[!?]{2,}", text):
            flags.append(f"the {field} has repeated punctuation")
    return flags


def host_and_path(url: str) -> tuple[str, str]:
    try:
        parsed = urllib.parse.urlparse(str(url))
        return (parsed.hostname or "").lower(), parsed.path.lower()
    except ValueError:
        return "", ""


def screenshot_flags(data: dict, owner: str, read_file) -> list[str]:
    """Screenshots that need a person to look at them: odd sizes, or linked from
    somewhere other than the project's own GitHub or homepage."""
    flags = []
    home, _ = host_and_path(str(data.get("homepage", "")))
    for s in data.get("screenshots", []) or []:
        if "file" in s:
            name = str(s["file"])
            if not SHOT_FILE_RX.fullmatch(name) or ".." in name:
                flags.append(f"screenshot {shown(name)} has an unusual file name")
                continue
            body = read_file(name)
            if body is None:
                flags.append(f"screenshot {shown(name)} could not be read")
                continue
            fmt, w, h = screenshot_size(body)
            if fmt is None:
                flags.append(f"screenshot {shown(name)} is not a picture")
            elif w < 1024 or not 1.25 <= w / max(h, 1) <= 3.6:
                flags.append(f"screenshot {shown(name)} is {w}x{h}, which does not look like a whole screen")
        elif "url" in s:
            host, path = host_and_path(str(s["url"]))
            own = (host in ("raw.githubusercontent.com", "github.com") and path.startswith(f"/{owner.lower()}/")) \
                or (home and (host == home or host.endswith("." + home)))
            if not own:
                flags.append(f"screenshot {shown(s['url'])} is not on {owner}'s GitHub or the listing's homepage")
    return flags


def own_link(url: str, owner: str, data: dict) -> bool:
    """A link on the owner's GitHub or the listing's homepage (or a subdomain of it)."""
    home, _ = host_and_path(str(data.get("homepage", "")))
    host, path = host_and_path(str(url))
    return (host in ("raw.githubusercontent.com", "github.com") and path.startswith(f"/{owner.lower()}/")) \
        or bool(home and (host == home or host.endswith("." + home)))


def logo_flags(data: dict, owner: str) -> list[str]:
    """Logo links that need a person to look at them: not on the project's own
    GitHub or homepage. The logo is shown as the project's own mark, so a person
    checks that it is the project's and that its licence allows that."""
    return [f"{field} {shown(data[field])} is not on {owner}'s GitHub or the listing's homepage"
            for field in ("logo", "logoDark") if data.get(field) and not own_link(data[field], owner, data)]


# ---- the decision

def changed_listings(changed: list[str]) -> tuple[set[tuple[str, str]], list[str]]:
    listings, reasons = set(), []
    for f in changed:
        parts = Path(f).parts
        if (len(parts) >= 4 and parts[0] == "images" and OWNER_RX.fullmatch(parts[1]) and ID_RX.fullmatch(parts[2])
                and ".." not in parts):
            listings.add((parts[1], parts[2]))
        else:
            reasons.append(f"changes {shown(f)}, which is outside a listing")
    return listings, reasons


# Fields that only change how a listing looks in installers and on the site.
LOOK_FIELDS = ("logo", "logoDark", "color")


def look_only(base: dict | None, head: dict | None, files: list[str]) -> bool:
    """True when a listing's change touches only its logo links and colour in
    image.yml, so the image itself needs no new check or boot test."""
    if not isinstance(base, dict) or not isinstance(head, dict) or any(Path(f).name != "image.yml" for f in files):
        return False
    def strip(d):
        return {k: v for k, v in d.items() if k not in LOOK_FIELDS}
    return strip(base) == strip(head) and any(base.get(k) != head.get(k) for k in LOOK_FIELDS)


# What a listing with gating records may change without a catalog maintainer. Any
# other field may change what was tested, so a new field is held until listed here.
GATING_FREE_FIELDS = ("summary", "description", "screenshots", "icon", "logo", "logoDark", "color", "homepage",
                      "documentation", "license", "keywords", "maintainers", "experimental", "recommended",
                      "variantNote", "otherTags", "escapeHatch")


def files_by_listing(changed: list[str]) -> dict[tuple[str, str], list[str]]:
    out: dict[tuple[str, str], list[str]] = {}
    for f in changed:
        parts = Path(f).parts
        if len(parts) >= 4 and parts[0] == "images":
            out.setdefault((parts[1], parts[2]), []).append(f)
    return out


def cmd_needs_check(args) -> int:
    """Print each changed listing folder whose image needs the check and the boot
    test: every change except one to its logo links and colour alone."""
    changed = [line.strip() for line in Path(args.changed).read_text().splitlines() if line.strip()]
    for (owner, id_), files in sorted(files_by_listing(changed).items()):
        head_path = ROOT / "images" / owner / id_ / "image.yml"
        if not head_path.is_file():
            continue
        shown_base = subprocess.run(["git", "show", f"{args.base}:images/{owner}/{id_}/image.yml"],
                                    capture_output=True, text=True, cwd=ROOT)
        base = yaml.safe_load(shown_base.stdout) if shown_base.returncode == 0 else None
        if look_only(base, load(head_path), files):
            print(f"images/{owner}/{id_}: only its logo or colour changed, so it needs no new check", file=sys.stderr)
            continue
        print(f"images/{owner}/{id_}")
    return 0


def boot_job_name(owner: str, id_: str) -> str:
    """The name PR checks gives the boot test of a listing."""
    return f"boot {owner}/{id_}"


def decide(author: str, changed: list[str], base_root: Path, read_head, read_head_file, gh: GitHub | None,
           jobs: dict[str, str], families: list[dict]) -> dict:
    """Whether a pull request merges by itself.

    read_head(owner, id) returns (listing or None when removed, problem or None);
    read_head_file(owner, id, path) returns the bytes of a file in the listing at
    the pull request's head, or None."""
    listings, reasons = changed_listings(changed)
    by_listing = files_by_listing(changed)
    advice: list[str] = []
    notes: list[str] = []
    base_listings = [(p.parent.parent.name, load(p)) for p in sorted((base_root / "images").glob("*/*/image.yml"))]
    for owner, id_ in sorted(listings):
        where = f"{owner}/{id_}"
        base_path = base_root / "images" / owner / id_ / "image.yml"
        base = load(base_path) if base_path.is_file() else None
        head, problem = read_head(owner, id_)
        if problem:
            reasons.append(f"{where}: {problem}")
            continue
        if head is None and base is None:
            reasons.append(f"{where}: no image.yml before or after this change")
            continue
        if head is not None:
            # The messages below quote the source, so its shape is checked first.
            if "source" in head and not SOURCE_RX.fullmatch(str(head["source"])):
                reasons.append(f"{where}: source must be owner/repository")
                continue
            try:
                bad = [] if str(head.get("id")) == id_ else [f"id must be {id_}"]
                if str(head["source"]).split("/")[0].lower() != owner.lower():
                    bad.append(f"source must be a repository of {owner}")
                bad += signature_problems(head)
            except (KeyError, TypeError, AttributeError, IndexError):
                bad = ["image.yml is missing required fields"]
            if bad:
                reasons += [f"{where}: {b}" for b in bad]
                continue
        maintainers = [str(m).lower() for m in ((base or {}).get("maintainers") or [])]
        is_maint = base is not None and author.lower() in maintainers
        kind = "new listing" if base is None else "removal" if head is None else "update"
        if is_maint:
            notes.append(f"{where}: {kind} by its maintainer {author}")
        else:
            for src in sorted({str(d["source"]) for d in (base, head) if d}):
                evidence, why, owner_type = (authority(author, src, gh) if gh else
                                             (None, f"{author}'s link to {src} was not checked", None))
                if evidence:
                    notes.append(f"{where}: {kind}; {evidence}")
                else:
                    reasons.append(f"{where}: {why}")
                    tip = authority_advice(author, src, owner_type)
                    if tip:
                        advice.append(tip)
        if head is None:
            continue
        if head.get("gating") != (base or {}).get("gating"):
            reasons.append(f"{where}: changes gating data, which a catalog maintainer reviews")
        elif base is not None and head.get("gating"):
            tested = sorted(shown(str(k)) for k in {*base, *head}
                            if k not in GATING_FREE_FIELDS and base.get(k) != head.get(k))
            if tested:
                reasons.append(f"{where}: changes {', '.join(tested)} of a listing with gating data, "
                               "which a catalog maintainer reviews")
        renamed = base is not None and (head.get("name"), head.get("variant")) != (base.get("name"), base.get("variant"))
        if base is None or renamed or not is_maint:
            protected = protected_names(owner, base_listings, families)
            reasons += [f"{where}: {f}" for f in impersonation_flags(head, owner, protected) + text_flags(head)]
        if base is None or not is_maint:
            reasons += [f"{where}: {f}" for f in
                        screenshot_flags(head, owner, lambda name, o=owner, i=id_: read_head_file(o, i, name))]
        # A new or changed logo link is looked at: it is shown as the project's own mark.
        if base is None or any(head.get(k) != base.get(k) for k in ("logo", "logoDark")):
            reasons += [f"{where}: {f}" for f in logo_flags(head, owner)]
        result = jobs.get(boot_job_name(owner, id_))
        if result is None and look_only(base, head, by_listing.get((owner, id_), [])):
            notes.append(f"{where}: only its logo or colour changed, so it needs no boot test")
        elif result == "success":
            notes.append(f"{where}: passed the boot test")
        elif result is None and is_maint and "amd64" not in (head.get("architectures") or []):
            notes.append(f"{where}: not booted, since it has no amd64 build")
        elif result is None:
            reasons.append(f"{where}: the boot test did not run" +
                           (" (the test machines are amd64 and it has no amd64 build)"
                            if "amd64" not in (head.get("architectures") or []) else ""))
        else:
            reasons.append(f"{where}: the boot test did not pass ({result})")
    return {"automerge": not reasons and bool(listings), "author": author, "reasons": reasons,
            "advice": list(dict.fromkeys(advice)), "notes": notes}


def read_jobs(path: str | None) -> dict[str, str]:
    """Job name -> conclusion, from `gh api .../jobs` lines of {"name", "conclusion"}."""
    out: dict[str, str] = {}
    if not path or not Path(path).is_file():
        return out
    for line in Path(path).read_text().splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and isinstance(j.get("name"), str):
            out[j["name"]] = str(j.get("conclusion"))
    return out


def head_readers(args, gh: GitHub | None):
    """Readers for the pull request's version of a listing: from a local folder
    (--head-root, for trying it out) or from the API at --head-sha."""
    if args.head_root:
        root = Path(args.head_root)

        def read_local(owner, id_):
            p = root / "images" / owner / id_ / "image.yml"
            try:
                return (load(p) if p.is_file() else None), None
            except Exception as exc:  # noqa: BLE001
                return None, f"image.yml cannot be read: {exc}"

        def read_local_file(owner, id_, name):
            p = root / "images" / owner / id_ / name
            return p.read_bytes() if p.is_file() else None
        return read_local, read_local_file
    repos = [r for r in dict.fromkeys([args.head_repo, args.repo]) if r]
    sha = args.head_sha
    found = {}

    def repo_with_sha():
        if "repo" not in found:
            found["repo"] = next((r for r in repos if gh and gh.get(f"/repos/{r}/commits/{q(sha)}")[0] == 200), None)
        return found["repo"]

    def get(owner, id_, name):
        r = repo_with_sha()
        if r is None:
            return 0, None
        path = "/".join(q(x) for x in ["images", owner, id_, *name.split("/")])
        return gh.get(f"/repos/{r}/contents/{path}?ref={q(sha)}", raw=True)

    def read_api(owner, id_):
        if not sha or repo_with_sha() is None:
            return None, "the pull request's commit could not be read"
        st, body = get(owner, id_, "image.yml")
        if st == 404:
            return None, None
        if st != 200 or not isinstance(body, bytes):
            return None, "image.yml could not be read"
        try:
            data = yaml.safe_load(body)
        except Exception:  # noqa: BLE001
            return None, "image.yml is not valid YAML"
        return (data, None) if isinstance(data, dict) else (None, "image.yml is not a mapping")

    def read_api_file(owner, id_, name):
        st, body = get(owner, id_, name)
        return body if st == 200 and isinstance(body, bytes) else None
    return read_api, read_api_file


def cmd_policy(args) -> int:
    changed = [l.strip() for l in Path(args.changed).read_text().splitlines() if l.strip()]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    gh = None if args.offline else GitHub(token)
    author, reasons_pre, notes_pre = args.author, [], []
    sub_author, why = submission_author(args.head_ref, args.head_repo, args.repo, gh)
    if sub_author:
        author = sub_author
        notes_pre.append(why)
    elif why:
        reasons_pre.append(why)
    read_head, read_file = head_readers(args, gh)
    d = decide(author, changed, Path(args.base_root), read_head, read_file, gh, read_jobs(args.jobs),
               load_families_from(Path(args.base_root)))
    # Reasons quote the pull request, and a line break in one could set another output.
    d["reasons"] = [CONTROL_RX.sub(" ", r) for r in reasons_pre + d["reasons"]]
    d["notes"] = notes_pre + d["notes"]
    d["automerge"] = d["automerge"] and not reasons_pre
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(d, indent=1) + "\n")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"automerge={'true' if d['automerge'] else 'false'}\n")
            value = "\n".join(d["reasons"])
            delim = f"EOF_{secrets.token_hex(16)}"
            while delim in value:
                delim = f"EOF_{secrets.token_hex(16)}"
            f.write(f"reasons<<{delim}\n{value}\n{delim}\n")
    print("automerge" if d["automerge"] else "needs review: " + "; ".join(d["reasons"]))
    for n in d["notes"]:
        print(f"  {n}")
    return 0


def load_families_from(root: Path) -> list[dict]:
    path = root / "families.yml"
    return (yaml.safe_load(path.read_text()) or []) if path.is_file() else []


# ---------------------------------------------------------------- report
#
# The comment "Auto-merge maintainer updates" leaves on a pull request: the boot
# test of each listing with its screenshots, and the merge decision. The
# artifacts it reads come from the pull request's run, so they are data only:
# screenshots are decoded and saved again as WebP, captions are taken from a
# fixed list and other text is cleaned before it is shown.

REPORT_MARKER = "<!-- bootables-acceptance -->"
KNOWN_CAPTIONS = ("First screen after booting", "Signed in", "After pressing the Super key", "Login prompt",
                  "The screen when the test gave up")


def md_safe(text: str) -> str:
    return re.sub(r"[<>|`\r\n]", "", str(text)).replace("@", "@​")[:300]


def copy_shots(src: Path, dest: Path) -> list[tuple[str, str]]:
    """Re-encode up to 5 screenshots from an artifact; returns (file, caption)."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
    captions = {}
    try:
        meta = json.loads((src / "shots.json").read_text())
        captions = {str(s.get("file")): str(s.get("caption")) for s in meta.get("shots", []) if isinstance(s, dict)}
    except Exception:  # noqa: BLE001
        pass
    out = []
    for n in range(1, 6):
        f = src / f"{n}.webp"
        if not f.is_file() or f.is_symlink() or f.stat().st_size > 4 * 1024 * 1024:
            continue
        try:
            with Image.open(f) as im:
                im = im.convert("RGB")
                im.thumbnail((1600, 1600))
                dest.mkdir(parents=True, exist_ok=True)
                im.save(dest / f"{n}.webp", "WEBP", quality=80)
        except Exception:  # noqa: BLE001
            continue
        cap = captions.get(f"{n}.webp")
        out.append((f"{n}.webp", cap if cap in KNOWN_CAPTIONS else f"Screenshot {n}"))
    return out


def render_report(jobs: dict[str, str], artifacts: Path, shots_out: Path, policy: dict | None,
                  conclusion: str, run_url: str) -> str:
    lines = [REPORT_MARKER, "### Boot test", ""]
    boots = []
    for name, result in sorted(jobs.items()):
        m = re.fullmatch(r"boot ([A-Za-z0-9-]{1,39})/([a-z0-9][a-z0-9-]{1,62})", name)
        if m:
            boots.append((m.group(1), m.group(2), result))
    if boots:
        lines += ["| Listing | Result | Screenshots |", "|---|---|---|"]
        for owner, id_, result in boots:
            reason = ""
            try:
                r = json.loads((artifacts / f"boot-result-{owner}-{id_}" / "result.json").read_text())
                reason = md_safe(r.get("reason", ""))
            except Exception:  # noqa: BLE001
                pass
            mark = "✅" if result == "success" else "❌"
            reason = reason or ("passed" if result == "success" else f"the job ended with {md_safe(result)}")
            shots = copy_shots(artifacts / f"shot-{owner}-{id_}" / owner / id_, shots_out / owner / id_)
            imgs = " ".join(f'<a href="__BASE__/{owner}/{id_}/{f}"><img src="__BASE__/{owner}/{id_}/{f}" '
                            f'width="240" alt="{c}" title="{c}"></a>' for f, c in shots) or "none"
            lines.append(f"| `{owner}/{id_}` | {mark} {reason} | {imgs} |")
    else:
        lines.append("No listing was booted in this run.")
    lines += ["", f"Screenshots, frames and the serial log are in the [run's artifacts]({run_url}).", "",
              "### Merge", ""]
    if conclusion != "success":
        lines.append(f"The checks did not pass ({md_safe(conclusion)}), so this can't merge by itself. "
                     "Fix what the failing job says and push again.")
    elif policy is None:
        lines.append("No merge decision was made.")
    elif policy.get("automerge"):
        lines.append("✅ Every rule for merging by itself holds, so this merges now:")
        lines += [f"- {md_safe(n)}" for n in policy.get("notes", [])]
    else:
        lines.append("🔎 A catalog maintainer will review this, because:")
        lines += [f"- {md_safe(r)}" for r in policy.get("reasons", [])]
        author = str(policy.get("author", ""))
        if policy.get("advice") and LOGIN_RX.fullmatch(author):
            lines += ["", f"@{author}:"]
            lines += [f"- {a}" for a in policy["advice"]]
            lines.append("  Re-run the checks by pushing a commit to the pull request (an empty one is fine), "
                         "or, for a submission made from an issue, by editing the issue.")
    return "\n".join(lines) + "\n"


def cmd_report(args) -> int:
    policy = None
    if args.policy and Path(args.policy).is_file():
        policy = json.loads(Path(args.policy).read_text())
    sys.stdout.write(render_report(read_jobs(args.jobs), Path(args.artifacts), Path(args.shots_out), policy,
                                   args.conclusion, args.run_url))
    return 0


def last_green(old: dict, t1: dict | None) -> dict | None:
    """The digest and date of the newest passing boot the catalog has seen."""
    green = old.get("lastGreen")
    for boot in (old.get("t1"), t1):  # oldest first
        if boot and boot["result"] == "pass":
            green = {"digest": boot["digest"], "date": boot["checkedAt"]}
    return green


def quarantine_of(old: dict, t1: dict | None, check: dict | None) -> dict | None:
    """The entry's quarantine, carried from the last catalog. Two failed boots in
    a row of one digest start it. Only a later passing boot of the digest now
    listed ends it. The caller adds the last green boot."""
    held, before = old.get("quarantine"), old.get("t1")
    if not t1:
        return held
    at = vmshot.parse_time(t1["checkedAt"])
    if t1["result"] == "pass":
        released = (held and check and t1["digest"] == check.get("digest")
                    and at > vmshot.parse_time(held["failedAt"]))
        return None if released else held
    if held:
        again = at > vmshot.parse_time(held["failedAt"])
    else:
        # Strictly later: the same record read again is not a second failure.
        again = bool(before and before["result"] == "fail" and before["digest"] == t1["digest"]
                     and at > vmshot.parse_time(before["checkedAt"]))
    if not again:
        return held
    return {"reason": "; ".join(t1["problems"]), "since": held["since"] if held else t1["checkedAt"],
            "digest": t1["digest"], "failedAt": t1["checkedAt"]}


# ---------------------------------------------------------------- build

def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


USER_AGENT = "bootables-catalog (+https://github.com/tuna-os/bootables)"


def fetch_previous(url: str | None) -> dict:
    if not url:
        return {}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::the last catalog could not be read ({url}: {exc}); screenshots and history start fresh")
        return {}


DESKTOP_NAMES = {"gnome": "GNOME", "kde": "KDE Plasma", "xfce": "XFCE", "cosmic": "COSMIC", "niri": "Niri",
                 "hyprland": "Hyprland", "sway": "Sway", "budgie": "Budgie", "cinnamon": "Cinnamon", "mate": "MATE",
                 "lxqt": "LXQt", "pantheon": "Pantheon", "tuna": "Tuna Desktop", "gamescope": "Steam Game Mode",
                 "other": "Other", "none": "No desktop"}


HARDWARE = ("nvidia", "handheld", "apple", "aurora", "asahi", "arm", "server")


def hardware_for(data: dict) -> list[str]:
    """Hardware and platform support the image is made for: the listing's own hardware list, or a guess from its other fields."""
    if "hardware" in data:
        return list(data["hardware"])
    words = " ".join([data["id"], data.get("variant", ""), data.get("name", "")] + data.get("keywords", [])).lower()
    found = set()
    if re.search(r"\b(nvidia|cuda)\b", words) or "nvidia" in data["id"]:
        found.add("nvidia")
    if re.search(r"\b(handheld|deck|ally|legion go)\b", words) or data["desktop"] == "gamescope":
        found.add("handheld")
    if re.search(r"\b(mac|macbook|t2|asahi|apple|apple-silicon)\b", words):
        found.add("apple")
    # Explicit Apple Silicon boot-stack markers. Bare "aurora" is the Universal
    # Blue desktop and generic arm64 does not boot on Apple Silicon Macs.
    if re.search(r"\baurora-silicon\b", words):
        found.update(("apple", "aurora"))
    if re.search(r"\basahi\b", words):
        found.update(("apple", "asahi"))
    if "arm64" in data.get("architectures", []):
        found.add("arm")
    if data["desktop"] == "none" or re.search(r"\b(server|coreos|homelab)\b", words):
        found.add("server")
    return [h for h in HARDWARE if h in found]


# ---------------------------------------------------------------- linked screenshots

SHOT_MAX_BYTES = 8 * 1024 * 1024
SHOT_MAX_WIDTH = 1600


def download_image(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        if not r.geturl().startswith("https://"):
            raise ValueError("redirected away from https")
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype and not (ctype.startswith("image/") or ctype == "application/octet-stream"):
            raise ValueError(f"not an image ({ctype})")
        body = r.read(SHOT_MAX_BYTES + 1)
    if len(body) > SHOT_MAX_BYTES:
        raise ValueError("over 8 MB")
    return body


def to_webp(body: bytes, dest: Path) -> None:
    """Re-encode a downloaded screenshot as WebP, at most 1600 pixels wide."""
    import io
    import warnings
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        im = Image.open(io.BytesIO(body))
        if im.format not in ("PNG", "JPEG", "WEBP", "GIF"):
            raise ValueError(f"unsupported format {im.format}")
        im.seek(0)
        im = im.convert("RGB")
    if im.width > SHOT_MAX_WIDTH:
        im = im.resize((SHOT_MAX_WIDTH, round(im.height * SHOT_MAX_WIDTH / im.width)), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, "WEBP", quality=82, method=6)


def shot_name(url: str) -> str:
    import hashlib
    return "linked-" + hashlib.sha256(url.encode()).hexdigest()[:12] + ".webp"


def fetch_linked_shot(url: str, dest: Path, fallback: str | None, cache: dict) -> str | None:
    """Download a linked screenshot into dest. On failure reuse the copy on the
    published site, if there is one. Returns None, or a reason it is missing."""
    if url in cache:
        if cache[url] is None and cache["_path:" + url] != dest:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(cache["_path:" + url], dest)
        return cache[url]
    why = None
    try:
        to_webp(download_image(url), dest)
    except Exception as exc:  # noqa: BLE001
        why = f"{url}: {exc}"
        if fallback:
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(download_image(fallback))
                why = None
                print(f"::warning::{url} could not be downloaded ({exc}); kept the copy already on the site")
            except Exception:  # noqa: BLE001
                pass
    cache[url] = why
    cache["_path:" + url] = dest
    return why


def escape_hatch_signed_by(data: dict, signer: str | None) -> str | None:
    """Escape Hatch's helper accepts --signed-by OWNER/REPO for a keyless signature made by a workflow
    in that repository on main. Only offer listings it can check today."""
    if "keyless" not in data["signature"] or not signer:
        return None
    m = re.match(r"^https://github\.com/([^/]+/[^/]+)/\.github/workflows/[^@]+@refs/heads/main$", signer)
    return m.group(1) if m else None


ESCAPE_HATCH_HOSTS = ("ghcr.io", "quay.io")
KEY_URL_RX = re.compile(r"^https://raw\.githubusercontent\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(?:refs/heads/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.][A-Za-z0-9_./-]*)$")
KEYLESS_RX = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/\.github/workflows/[^@]+@refs/heads/([A-Za-z0-9_.-]+)$")


def escape_hatch_signer(data: dict, signer: str | None, key_cache: dict) -> dict | None:
    """The signer as Escape Hatch's helper names it (tuna-os/escape-hatch#236): a keyless signature by
    a workflow on one branch of a repository, or a cosign key file in a repository, pinned by its SHA-256.
    The helper flags are in `args`. None when the signature can't be named that way."""
    if data["image"].split("/")[0] not in ESCAPE_HATCH_HOSTS:
        return None
    if "keyless" in data["signature"]:
        m = KEYLESS_RX.match(signer or "")
        if not m:
            return None
        repo, branch = m.groups()
        name = repo if branch == "main" else f"{repo}@{branch}"
        return {"keyless": name, "args": ["--signed-by", name]}
    m = KEY_URL_RX.match(data["signature"]["key"])
    if not m or ".." in m.group(4).split("/"):
        return None
    owner, repo, branch, path = m.groups()
    url = data["signature"]["key"]
    if url not in key_cache:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as r:
                key_cache[url] = hashlib.sha256(r.read(16384 + 1)).hexdigest()
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::{data['id']}: cosign key {url} could not be read: {exc}")
            key_cache[url] = None
    if not key_cache[url]:
        return None
    name = f"{owner}/{repo}@{branch}:{path}"
    return {"key": name, "keySha256": key_cache[url], "args": ["--signed-by-key", name, "--key-sha256", key_cache[url]]}


# Escape Hatch's catalog is three documents. The helper downloads them from
# iso.tunaos.org and falls back to the copies built into it
# (escape-hatch helper/internal/catalog/catalog.go, DefaultBaseURL and Files).
ESCAPE_HATCH_CATALOG_SOURCES = (
    "https://iso.tunaos.org",
    "https://raw.githubusercontent.com/tuna-os/escape-hatch/main/helper/internal/catalog/embedded",
)
ESCAPE_HATCH_CATALOG_FILES = ("catalog-snapshot.json", "builder-config.json", "guided-catalog.json")
ESCAPE_HATCH_DOWNLOAD = "https://github.com/tuna-os/escape-hatch/releases/latest"
ESCAPE_HATCH_SCHEME = "tunaos-media-writer"


def targets_from_catalog(snapshot, config, guided) -> dict[str, str]:
    """Image reference (repository:tag) -> the target id a build?target= link
    takes, for the targets the helper actually offers. This mirrors the
    helper's Catalog.Model(): a guided leaf naming its own target, available,
    on linux/amd64, whose desktop is one of the builder config's desktop facet
    values. A target outside that (wolffish:tuna, say: "tuna" is no desktop
    facet value) is not offered, so its listing gets a bootables= link instead."""
    try:
        desktops = set()
        for f in (config.get("selection") or {}).get("facets") or []:
            if isinstance(f, dict) and f.get("id") == "desktop":
                desktops |= {v.get("id") for v in f.get("values") or [] if isinstance(v, dict)}
        entries = {t.get("targetKey"): t for t in snapshot.get("targets") or [] if isinstance(t, dict)}
        out = {}
        for leaf in guided.get("leaves") or []:
            if not isinstance(leaf, dict):
                continue
            src = leaf.get("source") or {}
            key = leaf.get("id") or ""
            if src.get("kind") != "target" or src.get("targetKey") != key or not key.endswith(":linux/amd64"):
                continue
            t = entries.get(key)
            if not t or not (t.get("availability") or {}).get("available"):
                continue
            desktop = ((leaf.get("facets") or {}).get("desktop") or [None])[0]
            ref = (t.get("publication") or {}).get("ref")
            if ref and desktop in desktops:
                out.setdefault(ref, key)
        return out
    except AttributeError:
        return {}


def escape_hatch_targets() -> dict[str, str]:
    """Escape Hatch's own targets: a listing gets a build?target= link only
    when the helper offers that exact image (see targets_from_catalog)."""
    problems = []
    # iso.tunaos.org turns away clients with no user agent, so send one. The
    # copy kept in Escape Hatch's repository is the fallback.
    for base in ESCAPE_HATCH_CATALOG_SOURCES:
        try:
            docs = []
            for name in ESCAPE_HATCH_CATALOG_FILES:
                req = urllib.request.Request(f"{base}/{name}", headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=30) as r:
                    docs.append(json.load(r))
            snapshot, config, guided = docs
            if guided.get("snapshotDigest") != snapshot.get("snapshotDigest"):
                raise ValueError("guided-catalog.json does not bind catalog-snapshot.json")
            return targets_from_catalog(snapshot, config, guided)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{base}: {exc}")
    print(f"::warning::Escape Hatch's catalog could not be read ({'; '.join(problems)}); no target links this time")
    return {}


ESCAPE_HATCH_MIGRATE_CATALOG = "https://raw.githubusercontent.com/tuna-os/escape-hatch/main/catalog/catalog.json"
# The migrate catalog's platform blocks that "Move this computer" reads, and
# what the site calls them.
ESCAPE_HATCH_MOVE_PLATFORMS = (("linux", "linux"), ("windows-x86_64", "windows"))


def escape_hatch_moves() -> dict[str, dict]:
    """Escape Hatch's migrate catalog: image reference (repository:tag) -> the
    entry id a migrate link takes and the platforms that offer it. A migrate
    link names an entry; the app installs the entry's own reference, so the
    moved computer follows that tag for updates."""
    try:
        req = urllib.request.Request(ESCAPE_HATCH_MIGRATE_CATALOG, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            return moves_from_catalog(json.load(r))
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::Escape Hatch's migrate catalog could not be read ({exc}); no move links this time")
        return {}


def moves_from_catalog(data: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    entries = data.get("entries") if isinstance(data, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        eid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(eid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", eid):
            continue
        for block, name in ESCAPE_HATCH_MOVE_PLATFORMS:
            ref = ((entry.get("platforms") or {}).get(block) or {}).get("imageRef")
            if not isinstance(ref, str) or "@" in ref:
                continue
            move = out.setdefault(ref, {"id": eid, "platforms": []})
            if move["id"] == eid and name not in move["platforms"]:
                move["platforms"].append(name)
    return out


def signature_format(data: dict, st: dict) -> str:
    """"key", or for a keyless listing the format cosign verified: "bundle"
    (Sigstore bundle, an OCI referrer) or "classic" (the sha256-<hex>.sig tag)."""
    if "key" in data["signature"]:
        return "key"
    return "classic" if "older .sig format" in ((st.get("signature") or {}).get("detail") or "") else "bundle"


def vm_screenshots(folder: str | None, owner: str, listing_id: str, out: Path) -> list:
    """Screenshots the VM screenshots workflow took of a listing, copied into the
    site. They come after any screenshots the project gave."""
    if not folder:
        return []
    base = Path(folder) / owner
    shots = []
    if (base / listing_id / "shots.json").is_file():
        meta = json.loads((base / listing_id / "shots.json").read_text())
        files = [(base / listing_id / s["file"], s["file"], s["caption"]) for s in meta.get("shots", [])]
    elif (base / f"{listing_id}.webp").is_file():
        # The first version of the workflow kept one screenshot per image.
        meta_file = base / f"{listing_id}.json"
        meta = json.loads(meta_file.read_text()) if meta_file.is_file() else {}
        files = [(base / f"{listing_id}.webp", "1.webp", "First screen after booting")]
    else:
        return []
    when = (meta.get("takenAt") or "")[:10]
    for src, name, caption in files:
        if not src.is_file() or "/" in name or name.startswith("."):
            continue
        local = f"images/{owner}/{listing_id}/vm-{name}"
        (out / local).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, out / local)
        shots.append({"url": local, "caption": f"{caption} (virtual machine)",
                      "credit": f"Taken automatically by Bootables{' on ' + when if when else ''}"})
    return shots


def cmd_build(args) -> int:
    status = json.loads(Path(args.status).read_text()) if args.status and Path(args.status).is_file() else {}
    last = fetch_previous(args.previous)
    prev = {e["id"]: e for e in last.get("entries", [])}
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "site", out)
    (out / "v1").mkdir()
    for name in ("image.schema.json", "system.schema.json"):
        shutil.copy(ROOT / "schema" / name, out / "v1" / name)
    entries = []
    today = now_iso()
    families = load_families()
    site_root = args.previous.rsplit("/v1/", 1)[0] if args.previous and "/v1/" in args.previous else None
    shot_cache: dict = {}
    eh_targets = escape_hatch_targets()
    eh_moves = escape_hatch_moves()
    key_cache: dict = {}
    now = dt.datetime.now(dt.timezone.utc)
    t1_results = read_t1_results(args.t1_results, now)
    for p in listing_paths():
        data = load(p)
        st = status.get(data["id"])
        old = prev.get(data["id"], {})
        e = {k: data[k] for k in ("id", "name", "variant", "summary", "image", "tag", "otherTags", "source", "signature",
                                  "desktop", "base", "backend", "architectures", "homepage", "documentation", "license",
                                  "keywords", "maintainers", "experimental", "recommended", "variantNote",
                                  "logo", "logoDark", "color") if k in data}
        e["owner"] = p.parent.parent.name
        e["family"] = family_for(e["owner"], families)
        e["desktopName"] = data.get("desktopName") or DESKTOP_NAMES.get(data["desktop"], data["desktop"])
        e["ref"] = f"{data['image']}:{data['tag']}"
        e["hardware"] = hardware_for(data)
        e["claimed"] = bool(data.get("maintainers"))
        readme = p.parent / "README.md"
        e["description"] = data.get("description") or (readme.read_text()[:4000] if readme.is_file() else "")
        dest = out / "images" / e["owner"] / data["id"]
        assets = [s["file"] for s in data.get("screenshots", []) if "file" in s] + ([data["icon"]] if "icon" in data else [])
        for a in assets:
            (dest / a).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(p.parent / a, dest / a)
        e["screenshots"] = []
        old_shots = {s.get("source"): s["url"] for s in old.get("screenshots", []) if s.get("source")}
        for s in data.get("screenshots", []):
            if "file" in s:
                e["screenshots"].append({"url": f"images/{e['owner']}/{data['id']}/{s['file']}", "caption": s["caption"]})
                continue
            local = f"images/{e['owner']}/{data['id']}/{shot_name(s['url'])}"
            fallback = f"{site_root}/{old_shots[s['url']]}" if site_root and s["url"] in old_shots else None
            if args.no_download:
                continue
            why = fetch_linked_shot(s["url"], out / local, fallback, shot_cache)
            if why:
                print(f"::warning::{rel(p)}: screenshot not shown, {why}")
                continue
            e["screenshots"].append({"url": local, "caption": s["caption"], "credit": s["credit"], "source": s["url"]})
        e["screenshots"] += vm_screenshots(args.vm_shots, e["owner"], data["id"], out)
        if "icon" in data:
            e["icon"] = f"images/{e['owner']}/{data['id']}/{data['icon']}"
        if st:
            e["check"] = {"ok": st["ok"], "checkedAt": st["checkedAt"], "problems": st["problems"], "warnings": st["warnings"],
                          "digest": st.get("digest"), "created": st.get("created"), "ageDays": st.get("ageDays"),
                          "signer": (st.get("signature") or {}).get("signer"), "architecturesFound": st.get("architectures"),
                          "signatureFormat": signature_format(data, st)}
            if st["ok"]:
                e["check"]["failingSince"] = None
            else:
                e["check"]["failingSince"] = (old.get("check") or {}).get("failingSince") or today
        elif old.get("check"):
            e["check"] = old["check"]
        else:
            e["check"] = None
        failing = e["check"] and e["check"].get("failingSince")
        days_failing = 0
        if failing:
            days_failing = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(failing.replace("Z", "+00:00"))).days
        e["hidden"] = bool(failing and days_failing >= HIDE_AFTER_DAYS) or e["check"] is None
        e["stale"] = bool(e["check"] and (e["check"].get("ageDays") or 0) > STALE_AFTER_DAYS)
        signed_by = escape_hatch_signed_by(data, (e["check"] or {}).get("signer"))
        enabled = data.get("escapeHatch", True) and e["check"] and e["check"]["ok"] and not e["hidden"]
        eh_signer = escape_hatch_signer(data, (e["check"] or {}).get("signer"), key_cache) if enabled else None
        # The helper reads keyless signatures in both the Sigstore bundle and
        # the classic .sig format since Escape Hatch 0.13.1 (escape-hatch#254).
        eh_ok = bool(enabled and "amd64" in data["architectures"] and eh_signer)
        ref = f"{data['image']}:{data['tag']}"
        target = eh_targets.get(ref) if enabled else None
        if target:
            # A TunaOS image: Escape Hatch's own qualified installer for it.
            link = f"{ESCAPE_HATCH_SCHEME}://build?target={urllib.parse.quote(target, safe='')}"
        elif eh_ok:
            # Any other listing the helper can check: the app reads this
            # catalog, checks its signature and the image's, then builds.
            link = f"{ESCAPE_HATCH_SCHEME}://build?bootables={urllib.parse.quote(e['owner'] + '/' + data['id'], safe='')}"
        else:
            link = None
        move = eh_moves.get(ref) if enabled else None
        e["escapeHatch"] = {"available": eh_ok, "signedBy": signed_by,
                            "imageRef": f"{data['image']}@{e['check']['digest']}" if eh_ok or eh_signer else None,
                            # How the helper checks this image (escape-hatch#236).
                            "signer": eh_signer,
                            "download": ESCAPE_HATCH_DOWNLOAD,
                            # Opens Escape Hatch on this image, ready to write a USB stick
                            # (an installer only for a target= link).
                            "link": link,
                            # Opens Escape Hatch on "Move this computer" with this image
                            # marked: no USB stick. Only for images Escape Hatch's own
                            # migrate catalog offers, on the platforms it offers them.
                            "migrateLink": (f"{ESCAPE_HATCH_SCHEME}://migrate?image={urllib.parse.quote(move['id'], safe='')}"
                                            if move else None),
                            "migratePlatforms": move["platforms"] if move else []}
        if not eh_ok:
            if not data.get("escapeHatch", True):
                why = "its maintainers turned this off"
            elif not e["check"] or not e["check"]["ok"]:
                why = "the latest check did not pass"
            elif e["hidden"]:
                why = "the listing is hidden"
            elif "amd64" not in data["architectures"]:
                why = "no amd64 build"
            elif data["image"].split("/")[0] not in ESCAPE_HATCH_HOSTS:
                why = "Escape Hatch reads images from ghcr.io and quay.io only"
            else:
                why = "Escape Hatch can't name the signer of this image"
            e["escapeHatch"]["reason"] = why
        # Without a new check, the last result stays, with its own date.
        e["t0"] = t0_of(e, st) if st else old.get("t0")
        e["t1"] = newer_t1(t1_results.get(data["id"]), old.get("t1"))
        e["lastGreen"] = green = last_green(old, e["t1"])
        quarantine = quarantine_of(old, e["t1"], e["check"])
        e["quarantine"] = quarantine and {**quarantine, "lastGreenDigest": green and green["digest"],
                                          "lastGreenDate": green and green["date"]}
        boot = e["t1"] and {"digest": e["t1"]["digest"], "bootedAt": e["t1"]["checkedAt"],
                            "ok": e["t1"]["result"] == "pass"}
        e["gating"] = gating_for(data, dt.date.fromisoformat(today[:10]), e["check"], boot)
        # A T0 pass may only say why there is no route. Nobody can be told to
        # start with an entry that has no button to install it.
        routed = e["escapeHatch"]["link"] or e["escapeHatch"]["migrateLink"]
        tested = ((e["t0"] or {}).get("result") == "pass" and t1_is_green(e["t1"], e["check"], now)
                  and not e["quarantine"])
        # The site features nothing without this.
        e["featurable"] = tested and check_is_green(e["check"], dt.date.fromisoformat(today[:10]))
        proven = tested and bool(routed)
        # T1 boots amd64 only: on a multi-arch image, whose digest covers both,
        # a green boot is still no evidence for arm64.
        e["gating"] = [r if proven and r["architecture"] == "amd64" else
                       {**{k: v for k, v in r.items() if k != "bootedDigest"},
                        "newcomerSafe": False, "status": "Not tested"} for r in e["gating"]]
        entries.append(e)
    # A variant with no screenshots of its own borrows them from a sibling of the
    # same product with the same desktop, so a GNOME variant never shows KDE.
    by_product: dict = {}
    for e in entries:
        by_product.setdefault((e["family"]["id"], e["name"], e["desktop"]), []).append(e)
    for group in by_product.values():
        donor = next((x for x in sorted(group, key=lambda x: bool(x.get("variant"))) if x["screenshots"]), None)
        for e in group:
            if not e["screenshots"] and donor:
                e["screenshots"] = [dict(s) for s in donor["screenshots"]]
                e["screenshotsFrom"] = donor["id"]
                e["screenshotsFromName"] = f"{donor['name']} {donor['variant']}" if donor.get("variant") else donor["name"]
    order = {f["id"]: i for i, f in enumerate(families)}
    fams = {}
    for e in entries:
        fams.setdefault(e["family"]["id"], e["family"])
    fam_list = sorted(fams.values(), key=lambda f: (order.get(f["id"], len(order)), f["name"].lower()))
    catalog = {"schemaVersion": CATALOG_VERSION, "generatedAt": today, "families": fam_list, "entries": entries,
               # Not bootc images: kept apart, because tools install what is in entries.
               "systems": systems.catalog(args.vm_shots, out, vm_screenshots, last,
                                          args.systems_t1, now)}
    (out / "v1" / "catalog.json").write_text(json.dumps(catalog, indent=1))
    (out / ".nojekyll").write_text("")
    visible = sum(not e["hidden"] for e in entries)
    print(f"built {len(entries)} listings ({visible} visible) into {out}")
    return 0


# ---------------------------------------------------------------- issue form

def parse_issue(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    cur = None
    for line in body.splitlines():
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1)
            fields[cur] = ""
        elif cur:
            fields[cur] += line + "\n"
    return {k: ("" if v.strip() == "_No response_" else v.strip()) for k, v in fields.items()}


def regex_literal(text: str) -> str:
    return re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", text)


def cmd_issue(args) -> int:
    f = parse_issue(Path(args.body).read_text())
    def get(name):
        return f.get(name, "").strip()
    image_ref = get("Image")
    if ":" in image_ref.rsplit("/", 1)[-1]:
        image, tag = image_ref.rsplit(":", 1)
    else:
        image, tag = image_ref, "latest"
    source = get("Source repository").removeprefix("https://github.com/")
    if source.endswith("/") and not source.startswith("/"):
        source = source[:-1]
    owner = source.split("/")[0].lower()
    id_ = re.sub(r"[^a-z0-9-]+", "-", get("Listing id").lower()).strip("-")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source):
        print("Invalid source repository; expected owner/repository.", file=sys.stderr)
        return 1
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", owner):
        print("Invalid source repository owner.", file=sys.stderr)
        return 1
    if not id_:
        print("Listing id must not be empty.", file=sys.stderr)
        return 1
    sig_kind = get("How is it signed?")
    if sig_kind.startswith("Keyless"):
        wf = get("Signing workflow") or ".github/workflows/build.yml"
        wf = wf.removeprefix(f"https://github.com/{source}/").lstrip("/")
        sig = {"keyless": {"issuer": ISSUER,
                           "identityRegexp": "^https://github\\.com/" + regex_literal(source) + "/" + regex_literal(wf)
                           + "@refs/heads/main$"}}
    else:
        sig = {"key": get("Public key URL")}
    archs = [a.strip() for a in get("Architectures").split(",") if a.strip()] or ["amd64"]
    data = {
        "id": id_, "name": get("Name"), "summary": get("Summary"), "image": image, "tag": tag, "source": source,
        "signature": sig, "desktop": get("Desktop").lower().split(" ")[0] or "other", "base": get("Base"),
        "backend": get("Backend") or "ostree", "architectures": archs, "maintainers": [args.author],
    }
    if get("Variant"):
        data["variant"] = get("Variant")
    if get("Homepage"):
        data["homepage"] = get("Homepage")
    dest = IMAGES / owner / id_
    images_root = IMAGES.resolve()
    dest = dest.resolve()
    if not dest.is_relative_to(images_root) or dest == images_root:
        print("Listing destination must be inside images/.", file=sys.stderr)
        return 1
    dest.mkdir(parents=True, exist_ok=True)
    with (dest / "image.yml").open("w") as fh:
        fh.write(f"# Submitted by @{args.author} in issue #{args.number}. Add screenshots in a PR to this branch.\n")
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True, width=200)
    if get("About this image"):
        (dest / "README.md").write_text(get("About this image") + "\n")
    print(rel(dest / "image.yml"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    c = sub.add_parser("check")
    c.add_argument("listings", nargs="*")
    c.add_argument("--out")
    c.add_argument("--summary")
    c.add_argument("--strict", action="store_true", help="exit 1 when a listing fails")
    p = sub.add_parser("policy")
    p.add_argument("--author", required=True)
    p.add_argument("--changed", required=True)
    p.add_argument("--base-root", required=True)
    p.add_argument("--head-root", help="read the pull request's listings from this folder (for trying it out)")
    p.add_argument("--repo", default="", help="owner/repo of the catalog, to read the pull request's head")
    p.add_argument("--head-sha", default="")
    p.add_argument("--head-repo", default="")
    p.add_argument("--head-ref", default="")
    p.add_argument("--jobs", help="JSON lines of the PR checks run's jobs: name and conclusion")
    p.add_argument("--json-out")
    p.add_argument("--offline", action="store_true", help="make no GitHub API calls")
    r = sub.add_parser("report")
    r.add_argument("--jobs", required=True)
    r.add_argument("--artifacts", required=True)
    r.add_argument("--shots-out", required=True)
    r.add_argument("--policy")
    r.add_argument("--conclusion", required=True)
    r.add_argument("--run-url", required=True)
    b = sub.add_parser("build")
    b.add_argument("--status")
    b.add_argument("--previous", help="URL of the last published catalog.json")
    b.add_argument("--out", default="_site")
    b.add_argument("--no-download", action="store_true", help="skip linked screenshots (offline builds)")
    b.add_argument("--vm-shots", help="folder of screenshots taken by the VM screenshots workflow")
    b.add_argument("--t1-results", help="JSON file of new boot test results, by entry id")
    b.add_argument("--systems-t1", help="JSON file of new boot test results of systems/*.yml, by id")
    n = sub.add_parser("needs-check", help="print the changed listing folders whose image needs checking and booting")
    n.add_argument("--changed", required=True, help="file of changed paths, one per line")
    n.add_argument("--base", required=True, help="the commit to compare with")
    i = sub.add_parser("issue")
    i.add_argument("--body", required=True)
    i.add_argument("--author", required=True)
    i.add_argument("--number", required=True)
    args = ap.parse_args()
    return {"validate": cmd_validate, "check": cmd_check, "policy": cmd_policy, "report": cmd_report, "build": cmd_build, "issue": cmd_issue,
            "needs-check": cmd_needs_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
