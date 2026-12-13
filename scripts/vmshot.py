#!/usr/bin/env python3
"""Take screenshots of catalog images that have none, by booting them in a VM.

Used by .github/workflows/vm-screenshots.yml:

  vmshot.py targets --catalog URL [--only ID] [--limit N]
      Print a GitHub Actions matrix of images to boot: visible, passing checks,
      amd64, with a desktop, and with no screenshots of their own (or only ones
      this workflow took before).

  vmshot.py capture --qmp SOCKET --frames DIR --out DIR --id ID --owner OWNER --ref REF
      Take a frame every 15 seconds until the screen settles, then keep the
      last frame if it looks like a desktop rather than a text console.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import socket
import sys
import time
import urllib.request
from pathlib import Path

VM_CREDIT_PREFIX = "Taken automatically by Bootables"


def is_vm_shot(s: dict) -> bool:
    return str(s.get("credit", "")).startswith(VM_CREDIT_PREFIX)


def cmd_targets(args) -> int:
    with urllib.request.urlopen(args.catalog, timeout=30) as r:
        cat = json.load(r)
    out = []
    for e in cat.get("entries", []):
        if args.only and e["id"] not in args.only.replace(",", " ").split():
            continue
        check = e.get("check") or {}
        if e.get("hidden") or not check.get("ok") or not check.get("digest"):
            continue
        if e.get("desktop") == "none" or "amd64" not in e.get("architectures", []):
            continue
        shots = e.get("screenshots") or []
        if e.get("screenshotsFrom") or any(not is_vm_shot(s) for s in shots):
            continue
        out.append({"id": e["id"], "owner": e["owner"], "ref": f"{e['image']}@{check['digest']}",
                    "backend": e.get("backend", "ostree"),
                    "_key": ((e.get("family") or {}).get("id"), e["name"], e["desktop"]),
                    "_rank": (bool(e.get("variant")), "nvidia" in (e.get("variant") or "").lower(),
                              len(e.get("variant") or ""), e["id"])})
    # Variants of one product with the same desktop look the same, and the site
    # shares a screenshot between them, so boot only one: the plainest.
    best: dict = {}
    for x in out:
        if x["_key"] not in best or x["_rank"] < best[x["_key"]]["_rank"]:
            best[x["_key"]] = x
    out = [{k: v for k, v in x.items() if not k.startswith("_")} for x in best.values()]
    if args.sample:
        # One image per backend, so a test run covers both install paths.
        seen: set = set()
        out = [x for x in out if not (x["backend"] in seen or seen.add(x["backend"]))]
    if args.limit:
        out = out[: args.limit]
    print(f"matrix={json.dumps(out)}")
    print(f"count={len(out)}")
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
        self.f.write(json.dumps({"execute": cmd, "arguments": arguments}) + "\n")
        self.f.flush()
        while True:
            msg = self._read()
            if "return" in msg:
                return msg["return"]
            if "error" in msg:
                raise RuntimeError(msg["error"].get("desc", "QMP error"))


def small(path: Path):
    from PIL import Image
    return Image.open(path).convert("L").resize((160, 90))


def difference(a, b) -> float:
    from PIL import ImageChops, ImageStat
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


def looks_like_desktop(path: Path) -> tuple[bool, str]:
    """A graphical desktop has many colours; a text console or blank screen has few.

    Pixels are sampled without smoothing, because smoothing blends the
    letters of a console into many in-between colours."""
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
    if dark > 0.85 and busy > 0.03:
        return False, f"the screen is {dark:.0%} dark and full of small text, so it is probably a text console"
    return True, f"{len(colours)} colours, {dark:.0%} dark, {busy:.1%} detail"


def cmd_capture(args) -> int:
    from PIL import Image
    frames = Path(args.frames)
    frames.mkdir(parents=True, exist_ok=True)
    qmp = QMP(args.qmp)
    start = time.monotonic()
    prev = None
    calm = 0
    last = None
    n = 0
    while time.monotonic() - start < args.max_seconds:
        time.sleep(15)
        n += 1
        f = frames / f"frame-{n:03d}.png"
        try:
            qmp.call("screendump", filename=str(f.resolve()), format="png")
        except RuntimeError as exc:
            print(f"screendump failed: {exc}")
            break
        cur = small(f)
        d = difference(prev, cur) if prev is not None else 255.0
        elapsed = time.monotonic() - start
        print(f"{elapsed:5.0f}s frame {n}: change {d:.2f}")
        calm = calm + 1 if d < 1.0 else 0
        prev, last = cur, f
        if elapsed >= args.min_seconds and calm >= 3:
            break
    if last is None:
        print("::warning::no frames were captured")
        return 0
    if args.preview:
        # Test runs print small previews into the log, since artifacts are not
        # always easy to open from a pull request.
        import base64
        import io
        for f in sorted(frames.glob("frame-*.png"))[:1] + [last]:
            buf = io.BytesIO()
            im = Image.open(f).convert("RGB")
            im.thumbnail((640, 640))
            im.save(buf, "JPEG", quality=60)
            print(f"PREVIEW {f.name} {base64.b64encode(buf.getvalue()).decode()}")
    ok, why = looks_like_desktop(last)
    print(f"last frame: {why}")
    if not ok:
        print(f"::warning::{args.owner}/{args.id}: not keeping the screenshot because {why}")
        return 0
    out = Path(args.out) / args.owner
    out.mkdir(parents=True, exist_ok=True)
    im = Image.open(last).convert("RGB")
    if im.width > 1600:
        im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
    im.save(out / f"{args.id}.webp", "WEBP", quality=82, method=6)
    meta = {"id": args.id, "owner": args.owner, "ref": args.ref,
            "takenAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    (out / f"{args.id}.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(f"kept {out / (args.id + '.webp')}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("targets")
    t.add_argument("--catalog", required=True)
    t.add_argument("--only", default="")
    t.add_argument("--limit", type=int, default=0)
    t.add_argument("--sample", action="store_true", help="keep one image per backend")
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
    args = ap.parse_args()
    return {"targets": cmd_targets, "capture": cmd_capture}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
