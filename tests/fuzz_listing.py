#!/usr/bin/env python3
"""Fuzz the YAML parsing and validation of a listing (validate_listing).

  pip install -r tests/requirements-fuzz.txt
  python3 tests/fuzz_listing.py -runs=10000            # add -seed=N to repeat a run
  python3 tests/fuzz_listing.py crash-<hash>           # replay a crash it saved

Listings come from anyone's pull request, so whatever the file holds,
validate_listing must return a list of printable problems and never raise.
Arguments go to libFuzzer. Unit test discovery (test*.py) skips this file.
"""
import sys
import tempfile
import warnings
from pathlib import Path

import atheris

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

with atheris.instrument_imports(include=["bootables", "jsonschema", "yaml"]):
    import bootables
    import yaml

BASE = {"id": "acme-os", "name": "Acme OS", "summary": "A desktop for people who like anvils.",
        "image": "ghcr.io/acme/acme-os", "tag": "stable", "source": "acme/acme-os",
        "signature": {"keyless": {"identityRegexp": "^https://github\\.com/acme/acme-os/$"}},
        "desktop": "gnome", "base": "Fedora 44", "backend": "ostree", "architectures": ["amd64"], "maintainers": []}
BASE_YAML = yaml.safe_dump(BASE).encode()
FIELDS = sorted(bootables.SCHEMA["properties"])
REGEXP_PARTS = ["(", ")", "(?:", "[", "]", "{", "}", "|", "*", "+", "?", "\\", "a", "9", "a{99999999999999999999}"]


def fuzz_regexp(fdp) -> str:
    """A regular expression that passes the schema, so signature_problems compiles it."""
    parts = [fdp.PickValueInList(REGEXP_PARTS) * fdp.PickValueInList([1, 1, 1, 2, 5000])
             for _ in range(fdp.ConsumeIntInRange(1, 6))]
    return "^https://github\\.com/acme/" + "".join(parts) + fdp.ConsumeUnicodeNoSurrogates(8) + "$"


def fuzz_value(fdp, parents=()):
    """Any value YAML can hold, including containers that hold themselves."""
    kind = fdp.ConsumeIntInRange(0, 8)
    if kind == 0:
        return fdp.PickValueInList([None, True, False])
    if kind == 1:
        return fdp.ConsumeInt(8)
    if kind == 2:
        return fdp.ConsumeFloat()
    if kind == 3:
        return fdp.ConsumeBytes(8)
    if kind == 4 and parents:
        return fdp.PickValueInList(list(parents))
    if kind in (5, 6) and len(parents) < 4:
        out = []
        out.extend([fuzz_value(fdp, (*parents, out)) for _ in range(fdp.ConsumeIntInRange(0, 3))])
        return out
    if kind in (7, 8) and len(parents) < 4:
        out = {}
        for _ in range(fdp.ConsumeIntInRange(0, 3)):
            key = fdp.PickValueInList(["file", "url", "caption", "credit", "key", "keyless", "tag", "label", None, 1])
            out[key] = fuzz_value(fdp, (*parents, out))
        return out
    return fdp.ConsumeUnicode(16)


def fuzz_document(fdp) -> bytes:
    kind = fdp.ConsumeIntInRange(0, 3)
    if kind == 0:  # raw bytes
        return fdp.ConsumeBytes(fdp.remaining_bytes())
    if kind == 1:  # a valid listing with raw bytes written over part of it
        start = fdp.ConsumeIntInRange(0, len(BASE_YAML))
        end = fdp.ConsumeIntInRange(start, len(BASE_YAML))
        return BASE_YAML[:start] + fdp.ConsumeBytes(fdp.remaining_bytes()) + BASE_YAML[end:]
    if kind == 2:  # a valid listing but for its signing identity
        data = {**BASE, "signature": {"keyless": {"identityRegexp": fuzz_regexp(fdp)}}}
    else:  # a valid listing but for a few fields
        data = dict(BASE)
        for _ in range(fdp.ConsumeIntInRange(1, 3)):
            data[fdp.PickValueInList(FIELDS)] = fuzz_value(fdp)
    return yaml.safe_dump(data).encode("utf-8", "surrogatepass")


def check(path: Path, document: bytes) -> list[str]:
    path.write_bytes(document)
    problems = bootables.validate_listing(path, {})
    for p in problems:
        p.encode()  # cmd_validate prints it
    return problems


def main() -> None:
    warnings.simplefilter("ignore")  # re.compile warns about odd but valid patterns
    with tempfile.TemporaryDirectory() as tmp:
        bootables.ROOT = Path(tmp)
        path = Path(tmp) / "images" / "acme" / "acme-os" / "image.yml"
        path.parent.mkdir(parents=True)
        if problems := check(path, BASE_YAML):
            sys.exit(f"the listing the fuzzer starts from must be valid: {problems}")
        atheris.Setup(sys.argv, lambda data: check(path, fuzz_document(atheris.FuzzedDataProvider(data))))
        atheris.Fuzz()


if __name__ == "__main__":
    main()
