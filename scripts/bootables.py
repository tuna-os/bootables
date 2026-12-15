#!/usr/bin/env python3
"""Bootables catalog tool.

Commands:
  validate                 Check every listing against the schema and the catalog rules (no network).
  check   LISTING...       Pull-free checks against the registry: tag exists, bootc label, architectures,
                           signature. Writes JSON results (--out).
  policy  --author LOGIN   Decide whether a PR may merge without a catalog maintainer (updates by a listed
                           maintainer only). Reads the changed files from --changed.
  build   --status FILE    Build the static site and catalog.json into --out.
  issue   --body FILE      Turn a submission issue form into image.yml (and print its path).

Listings live at images/<owner>/<id>/image.yml.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "images"
SCHEMA = json.loads((ROOT / "schema" / "image.schema.json").read_text())
MAX_SCREENSHOT = 500 * 1024
CATALOG_VERSION = 1
HIDE_AFTER_DAYS = 30
STALE_AFTER_DAYS = 120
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
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", str(f["id"])):
            errs.append(f"{where}: id must be lower case letters, digits and dashes")
        if f["id"] in ids:
            errs.append(f"{where}: id {f['id']} is used twice")
        ids.add(f["id"])
        for o in f["owners"] if isinstance(f["owners"], list) else []:
            if o in owners:
                errs.append(f"{where}: owner {o} is already in another family")
            owners.add(o)
        if "homepage" in f and not str(f["homepage"]).startswith("https://"):
            errs.append(f"{where}: homepage must be an https address")
    return errs


def family_for(owner: str, families: list[dict]) -> dict:
    for f in families:
        if owner in f["owners"]:
            return {k: f[k] for k in ("id", "name", "summary", "homepage") if k in f}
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
    for e in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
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

    sig = data["signature"]
    if "transparencyLog" in sig and "key" not in sig:
        errs.append(f"{rel(path)}: signature.transparencyLog only applies to key signatures")
    if "keyless" in sig:
        rx = sig["keyless"]["identityRegexp"]
        want = "^https://github\\.com/" + regex_literal(src_owner) + "/"
        if not rx.lower().startswith(want.lower()):
            errs.append(f"{rel(path)}: signature.keyless.identityRegexp must start with {want} so only {src_owner}'s workflows can sign it")
        try:
            re.compile(rx)
        except re.error as e:
            errs.append(f"{rel(path)}: signature.keyless.identityRegexp is not a valid regular expression: {e}")
    else:
        key_owner = sig["key"].split("/")[3]
        if key_owner.lower() != src_owner.lower():
            errs.append(f"{rel(path)}: signature.key must be a file in a {src_owner} repository")

    for shot in data.get("screenshots", []):
        if "url" in shot:
            continue
        f = path.parent / shot["file"]
        if not f.is_file():
            errs.append(f"{rel(path)}: screenshot {shot['file']} is missing")
        elif f.stat().st_size > MAX_SCREENSHOT:
            errs.append(f"{rel(path)}: screenshot {shot['file']} is over 500 KB")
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
    for e in errs:
        print(f"::error::{e}")
    print(f"{len(paths)} listings, {len(errs)} problems")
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
    try:
        info = skopeo_json(["--override-os", "linux", "--override-arch", "amd64", f"docker://{ref}"])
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
        res["warnings"].append("no amd64 build: Escape Hatch can't make an installer for it")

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
    res["ok"] = not res["problems"]
    return res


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

def cmd_policy(args) -> int:
    changed = [l.strip() for l in Path(args.changed).read_text().splitlines() if l.strip()]
    reasons = []
    listings = set()
    for f in changed:
        parts = Path(f).parts
        if len(parts) >= 4 and parts[0] == "images":
            listings.add((parts[1], parts[2]))
        else:
            reasons.append(f"changes {f}, which is outside a listing")
    for owner, id_ in sorted(listings):
        base = Path(args.base_root) / "images" / owner / id_ / "image.yml"
        if not base.is_file():
            reasons.append(f"{owner}/{id_} is a new listing")
            continue
        maint = [m.lower() for m in (load(base).get("maintainers") or [])]
        if args.author.lower() not in maint:
            reasons.append(f"{args.author} is not a maintainer of {owner}/{id_}")
    auto = not reasons and bool(listings)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"automerge={'true' if auto else 'false'}\n")
            f.write("reasons<<EOF\n" + "\n".join(reasons) + "\nEOF\n")
    print("automerge" if auto else "needs review: " + "; ".join(reasons))
    return 0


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
            prev = json.load(r)
        return {e["id"]: e for e in prev.get("entries", [])}
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::the last catalog could not be read ({url}: {exc}); screenshots and history start fresh")
        return {}


DESKTOP_NAMES = {"gnome": "GNOME", "kde": "KDE Plasma", "xfce": "XFCE", "cosmic": "COSMIC", "niri": "Niri",
                 "hyprland": "Hyprland", "sway": "Sway", "budgie": "Budgie", "cinnamon": "Cinnamon", "mate": "MATE",
                 "lxqt": "LXQt", "pantheon": "Pantheon", "tuna": "Tuna Desktop", "gamescope": "Steam Game Mode",
                 "other": "Other", "none": "No desktop"}


HARDWARE = ("nvidia", "handheld", "apple", "arm", "server")


def hardware_for(data: dict) -> list[str]:
    """Hardware the image is made for: the listing's own hardware list, or a guess from its other fields."""
    if "hardware" in data:
        return list(data["hardware"])
    words = " ".join([data["id"], data.get("variant", ""), data.get("name", "")] + data.get("keywords", [])).lower()
    found = set()
    if re.search(r"\b(nvidia|cuda)\b", words) or "nvidia" in data["id"]:
        found.add("nvidia")
    if re.search(r"\b(handheld|deck|ally|legion go)\b", words) or data["desktop"] == "gamescope":
        found.add("handheld")
    if re.search(r"\b(mac|macbook|t2|asahi|apple)\b", words):
        found.add("apple")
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
        if cache[url] is None:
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


ESCAPE_HATCH_CATALOG = "https://iso.tunaos.org/catalog-snapshot.json"
ESCAPE_HATCH_CATALOG_COPY = ("https://raw.githubusercontent.com/tuna-os/escape-hatch/main/"
                             "helper/internal/catalog/embedded/catalog-snapshot.json")
ESCAPE_HATCH_DOWNLOAD = "https://github.com/tuna-os/escape-hatch/releases/latest"
ESCAPE_HATCH_SCHEME = "tunaos-media-writer"


def escape_hatch_targets() -> dict[str, str]:
    """Escape Hatch's own catalog: image reference (repository:tag) -> the target
    id its deep link takes. Escape Hatch's links name only its own targets, so a
    listing gets a link only when Escape Hatch offers that exact image."""
    data, problems = None, []
    # iso.tunaos.org turns away clients with no user agent, so send one. The
    # copy kept in Escape Hatch's repository is the fallback.
    for url in (ESCAPE_HATCH_CATALOG, ESCAPE_HATCH_CATALOG_COPY):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
            break
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{url}: {exc}")
    if data is None:
        print(f"::warning::Escape Hatch's catalog could not be read ({'; '.join(problems)}); no install links this time")
        return {}
    out = {}
    for t in data.get("targets", []):
        key = t.get("targetKey") or ""
        ref = (t.get("publication") or {}).get("ref")
        if ref and key.endswith(":linux/amd64") and (t.get("availability") or {}).get("available"):
            out.setdefault(ref, key)
    return out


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
            data = json.load(r)
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::Escape Hatch's migrate catalog could not be read ({exc}); no move links this time")
        return {}
    return moves_from_catalog(data)


def moves_from_catalog(data: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for entry in data.get("entries", []) if isinstance(data, dict) else []:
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
    prev = fetch_previous(args.previous)
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "site", out)
    (out / "v1").mkdir()
    shutil.copy(ROOT / "schema" / "image.schema.json", out / "v1" / "image.schema.json")
    entries = []
    today = now_iso()
    families = load_families()
    site_root = args.previous.rsplit("/v1/", 1)[0] if args.previous and "/v1/" in args.previous else None
    shot_cache: dict = {}
    eh_targets = escape_hatch_targets()
    eh_moves = escape_hatch_moves()
    key_cache: dict = {}
    for p in listing_paths():
        data = load(p)
        st = status.get(data["id"])
        old = prev.get(data["id"], {})
        e = {k: data[k] for k in ("id", "name", "variant", "summary", "image", "tag", "otherTags", "source", "signature",
                                  "desktop", "base", "backend", "architectures", "homepage", "documentation", "license",
                                  "keywords", "maintainers", "experimental") if k in data}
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
        # The helper reads keyless signatures in the Sigstore bundle format
        # only, until tuna-os/escape-hatch#254 ships in a release.
        classic_keyless = "keyless" in data["signature"] and (e["check"] or {}).get("signatureFormat") == "classic"
        eh_ok = bool(enabled and "amd64" in data["architectures"] and eh_signer and not classic_keyless)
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
                            # Opens Escape Hatch on this image, ready to write a USB installer.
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
            elif classic_keyless:
                why = ("Escape Hatch checks keyless signatures in the Sigstore bundle format only, and this image has "
                       "the older .sig format (tuna-os/escape-hatch#254)")
            else:
                why = "Escape Hatch can't name the signer of this image"
            e["escapeHatch"]["reason"] = why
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
    catalog = {"schemaVersion": CATALOG_VERSION, "generatedAt": today, "families": fam_list, "entries": entries}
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
    source = get("Source repository").removeprefix("https://github.com/").strip("/")
    owner = source.split("/")[0].lower()
    id_ = re.sub(r"[^a-z0-9-]+", "-", get("Listing id").lower()).strip("-")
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
    b = sub.add_parser("build")
    b.add_argument("--status")
    b.add_argument("--previous", help="URL of the last published catalog.json")
    b.add_argument("--out", default="_site")
    b.add_argument("--no-download", action="store_true", help="skip linked screenshots (offline builds)")
    b.add_argument("--vm-shots", help="folder of screenshots taken by the VM screenshots workflow")
    i = sub.add_parser("issue")
    i.add_argument("--body", required=True)
    i.add_argument("--author", required=True)
    i.add_argument("--number", required=True)
    args = ap.parse_args()
    return {"validate": cmd_validate, "check": cmd_check, "policy": cmd_policy, "build": cmd_build, "issue": cmd_issue}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
