"""Systems that are not bootc images (systems/*.yml)."""
import copy
import hashlib
import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import systems  # noqa: E402

RULE = {"how": "The system files are one read-only image.", "evidence": "https://acme.example/docs"}
BASE = {"id": "acme", "name": "Acme OS", "summary": "A desktop for people who like anvils.", "desktop": "gnome",
        "base": "Debian", "homepage": "https://acme.example/", "download": "https://acme.example/get",
        "source": "https://acme.example/src", "architectures": ["amd64"],
        "readOnlyRoot": RULE, "imageBased": RULE, "sandboxedApps": RULE,
        "boot": {"urls": ["https://acme.example/acme.iso"], "format": "iso"}}


def problems(data, name="acme.yml", taken=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_text(yaml.safe_dump(data))
        return systems.problems(path, taken or {})


class Rules(unittest.TestCase):
    def test_good_listing_passes(self):
        self.assertEqual(problems(BASE), [])

    def test_every_rule_and_its_evidence_is_needed(self):
        for rule in systems.RULES:
            without = {k: v for k, v in BASE.items() if k != rule}
            self.assertTrue(problems(without), rule)
            unproven = copy.deepcopy(BASE)
            del unproven[rule]["evidence"]
            self.assertTrue(problems(unproven), rule)

    def test_id_must_match_and_be_free(self):
        self.assertTrue(problems(BASE, "other.yml"))
        self.assertTrue(problems(BASE, taken={"acme": Path("images/acme/acme/image.yml")}))

    def test_latest_needs_a_place_and_one_group(self):
        data = copy.deepcopy(BASE)
        data["boot"]["urls"] = ["https://acme.example/{latest}.iso"]
        self.assertTrue(problems(data))
        data["boot"]["latest"] = {"url": "https://acme.example/", "pattern": "acme-([0-9]+)"}
        self.assertEqual(problems(data), [])
        for bad in ("acme", "(a)(b)", "("):
            data["boot"]["latest"]["pattern"] = bad
            self.assertTrue(problems(data), bad)

    def test_latest_pattern_too_large_to_compile_is_reported(self):
        # Python raises OverflowError for this one, not re.error.
        data = copy.deepcopy(BASE)
        data["boot"]["urls"] = ["https://acme.example/{latest}.iso"]
        data["boot"]["latest"] = {"url": "https://acme.example/", "pattern": "a{99999999999999999999}"}
        errs = problems(data)
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("not a valid regular expression", errs[0])

    def test_boot_can_be_the_installer_only_when_there_is_one(self):
        data = {**BASE, "boot": "installer"}
        self.assertTrue(problems(data))
        data["installer"] = {"urls": ["https://acme.example/acme.iso"], "sha256": "https://acme.example/sums"}
        self.assertEqual(problems(data), [])
        del data["installer"]["sha256"]
        self.assertTrue(problems(data))

    def test_the_real_listings_pass(self):
        self.assertTrue(systems.paths())
        for path in systems.paths():
            self.assertEqual(systems.problems(path, {}), [])


def answer(body, length, status=200):
    r = io.BytesIO(body)
    r.status, r.headers = status, {"Content-Length": str(length)}
    return r


class Fetch(unittest.TestCase):
    def fetch(self, boot, files):
        def request(url, start=0):
            return answer(files[url][start:], len(files[url]) - start, 206 if start else 200)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(systems, "request", request):
            file, kind = systems.fetch({"boot": boot}, Path(tmp))
            return file.read_bytes(), kind

    def test_joins_parts_and_checks_the_whole(self):
        url = "https://acme.example/acme.qcow2"
        boot = {"urls": [url + ".part01", url + ".part02"], "sha256": "https://acme.example/sums", "format": "qcow2"}
        good = hashlib.sha256(b"onetwo").hexdigest()
        files = {url + ".part01": b"one", url + ".part02": b"two",
                 "https://acme.example/sums": f"{'0' * 64}  acme.qcow2.part01\n{good}  acme.qcow2\n".encode()}
        self.assertEqual(self.fetch(boot, files), (b"onetwo", "qcow2"))
        files[url + ".part02"] = b"evil"
        with self.assertRaises(RuntimeError):
            self.fetch(boot, files)

    def test_missing_checksum_is_an_error(self):
        boot = {"urls": ["https://acme.example/a.iso"], "sha256": "https://acme.example/sums", "format": "iso"}
        with self.assertRaises(RuntimeError):
            self.fetch(boot, {"https://acme.example/a.iso": b"x", "https://acme.example/sums": b"0" * 64 + b"  b.iso\n"})

    def test_a_broken_off_download_goes_on_from_there(self):
        whole = b"0123456789"

        def read(answers):
            """answers: (does it resume, where it breaks off) per request"""
            left = iter(answers)

            def request(url, start=0):
                resumes, end = next(left)
                if start and not resumes:
                    start = 0
                return answer(whole[start:end], len(whole) - start, 206 if start else 200)
            with mock.patch.object(systems, "request", request), mock.patch.object(systems, "RETRY_WAIT", 0):
                return b"".join(systems.blocks("https://acme.example/a", tries=len(answers)))
        self.assertEqual(read([(True, 4), (True, 7), (True, 10)]), whole)
        self.assertEqual(read([(True, 4), (False, 3), (False, 6), (True, 10)]), whole)
        with self.assertRaises(RuntimeError):
            read([(True, 4), (True, 5)])

    def test_a_cut_off_chunked_download_goes_on_from_there(self):
        """No Content-Length: only the missing last chunk shows the cut."""
        whole = b"0123456789"

        def read(answers):
            """answers: (does it resume, where it breaks off, is it chunked) per request"""
            left, starts = iter(answers), []

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def do_GET(self):
                    asked = self.headers.get("Range")
                    start = int(asked.removeprefix("bytes=").rstrip("-")) if asked else 0
                    starts.append(start)
                    resumes, end, chunked = next(left)
                    start = start if resumes else 0
                    self.send_response(206 if start else 200)
                    body = whole[start:end]
                    if chunked:
                        self.send_header("Transfer-Encoding", "chunked")
                        body = b"%x\r\n%s\r\n" % (len(body), body)
                        # Cut off inside the next chunk, or end properly.
                        body += b"4\r\nx" if end < len(whole) else b"0\r\n\r\n"
                    else:
                        self.send_header("Content-Length", str(len(whole) - start))
                    self.end_headers()
                    self.wfile.write(body)
                    self.close_connection = True

                def log_message(self, *args):
                    pass
            with HTTPServer(("127.0.0.1", 0), Handler) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    with mock.patch.object(systems, "RETRY_WAIT", 0):
                        url = f"http://127.0.0.1:{server.server_port}/a"
                        return b"".join(systems.blocks(url, tries=len(answers))), starts
                finally:
                    server.shutdown()
        self.assertEqual(read([(True, 4, True), (True, 10, True)]), (whole, [0, 4]))
        # The server starts again, and is cut off before and after what we have.
        self.assertEqual(read([(True, 4, True), (False, 3, True), (False, 6, True), (True, 10, True)]),
                         (whole, [0, 4, 4, 6]))
        # The rest comes with a length, which is not that of the whole.
        self.assertEqual(read([(True, 4, True), (True, 7, False), (True, 10, False)]), (whole, [0, 4, 7]))
        with self.assertRaises(http.client.IncompleteRead):
            read([(True, 4, True), (True, 5, True)])

    def test_newest_version_fills_the_links(self):
        self.assertEqual(systems.newest("x_20261201 x_20261205", r"x_(\d{8})"), "20261205")
        self.assertEqual(systems.newest("v6.0.8 v6.0.10 v6.0.9", r"v([0-9.]+)"), "6.0.10")
        self.assertEqual(systems.fill("{latest}/v{latestDotted}", "20261205"), "20261205/v2026.12.05")

    def test_newest_version_reads_only_ascii_digits_as_numbers(self):
        self.assertEqual(systems.newest("v1.2² v1.3", r"v(\d+\.\d+\S*)"), "1.3")
        # An Arabic-Indic digit is text, so it must not be compared with a number.
        systems.newest("v1.٣ v1.3 v٣ va", r"v(\S+)")


class Token(unittest.TestCase):
    def test_only_the_github_api_gets_it(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "secret"}), \
                mock.patch.object(systems.urllib.request, "urlopen") as opened:
            for url, given in (("https://api.github.com/repos/a/b", True), ("https://acme.example/api.github.com/", False),
                               ("https://github.com/a/b", False), ("https://api.github.com.acme.example/", False)):
                systems.request(url)
                self.assertEqual(opened.call_args.args[0].has_header("Authorization"), given, url)


class Catalog(unittest.TestCase):
    def test_kept_apart_from_the_images(self):
        """Installers read `entries` and install them with bootc."""
        with mock.patch.object(systems, "resolve_installer", return_value={"name": "x.iso"}), \
                mock.patch.object(systems, "request"):
            listed = systems.catalog(None, Path("unused"), lambda *a: [])
        self.assertEqual({s["id"] for s in listed}, {p.stem for p in systems.paths()})
        for s in listed:
            self.assertNotIn("image", s)
            self.assertNotIn("boot", s)

    def resolve(self, installer, files):
        def request(url, method="GET"):
            body = io.BytesIO(files.get(url, b""))
            body.headers = {"Content-Length": "1000"}
            return body
        with mock.patch.object(systems, "request", request):
            return systems.resolve_installer(installer)

    def test_a_rolling_installer_leaves_its_checksum_to_the_reader(self):
        """The project may replace the file before the next catalog."""
        url, sums = "https://acme.example/latest/acme.iso", "https://acme.example/latest/sums"
        files = {sums: b"a" * 64 + b"  acme.iso\n"}
        got = self.resolve({"urls": [url + ".part01", url + ".part02"], "sha256": sums}, files)
        self.assertEqual((got["name"], got["bytes"], got["sha256Url"], got["sha256"]), ("acme.iso", 2000, sums, None))

    def test_a_versioned_installer_is_pinned(self):
        files = {"https://acme.example/latest.txt": b"acme-7", "https://acme.example/7/sums": b"a" * 64 + b"  acme.iso\n"}
        got = self.resolve({"latest": {"url": "https://acme.example/latest.txt", "pattern": "acme-([0-9]+)"},
                            "urls": ["https://acme.example/{latest}/acme.iso"],
                            "sha256": "https://acme.example/{latest}/sums"}, files)
        self.assertEqual((got["urls"], got["sha256"]), (["https://acme.example/7/acme.iso"], "a" * 64))

    def test_an_installer_without_its_checksum_is_not_offered(self):
        with self.assertRaises(RuntimeError):
            self.resolve({"urls": ["https://acme.example/acme.iso"], "sha256": "https://acme.example/sums"},
                         {"https://acme.example/sums": b"a" * 64 + b"  other.iso\n"})

    def test_a_project_site_that_is_down_keeps_the_last_installer(self):
        last = {"name": "last.iso"}
        with mock.patch.object(systems, "resolve_installer", side_effect=OSError("down")), mock.patch("builtins.print"), \
                mock.patch.object(systems, "request"):
            listed = systems.catalog(None, Path("unused"), lambda *a: [],
                                     {"systems": [{"id": "vanilla-os", "installer": last}]})
        got = {s["id"]: s["installer"] for s in listed}
        self.assertEqual((got["vanilla-os"], got["shanios"]), (last, None))

    def t0(self, resolve_error=None, page_error=None):
        """The systems after a build, and what was asked for and printed."""
        with mock.patch.object(systems, "resolve_installer", side_effect=resolve_error, return_value={"name": "x"}), \
                mock.patch.object(systems, "request", side_effect=page_error) as request, \
                mock.patch("builtins.print") as printed:
            listed = systems.catalog(None, Path("unused"), lambda *a: [])
        self.assertEqual({s["id"] for s in listed}, {p.stem for p in systems.paths()})
        warnings = [c.args[0] for c in printed.call_args_list]
        return {s["id"]: s for s in listed}, {c.args[0] for c in request.call_args_list}, warnings

    def test_t0_passes_when_the_installer_resolves_and_the_download_page_answers(self):
        got, asked, warnings = self.t0()
        self.assertEqual(asked, {s["download"] for s in got.values()})
        self.assertEqual(warnings, [])
        for s in got.values():
            self.assertEqual((s["t0"]["result"], s["t0"]["digest"], s["t0"]["problems"]), ("pass", None, []))
            self.assertRegex(s["t0"]["checkedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_t0_fails_when_the_installer_does_not_resolve(self):
        got, _, warnings = self.t0(resolve_error=OSError("down"))
        self.assertEqual(got["vanilla-os"]["t0"]["result"], "fail")
        self.assertEqual(got["vanilla-os"]["t0"]["problems"], ["the installer could not be resolved: down"])
        self.assertTrue(any(w.startswith("::warning::vanilla-os:") for w in warnings))

    def test_t0_fails_when_the_download_page_of_a_system_without_installer_does_not_answer(self):
        without = {p.stem for p in systems.paths() if "installer" not in systems.load(p)}
        self.assertTrue(without)
        got, _, warnings = self.t0(page_error=OSError("404"))
        for id_ in without:
            self.assertEqual(got[id_]["t0"]["result"], "fail")
            self.assertEqual(got[id_]["t0"]["problems"], ["the download page did not answer: 404"])
            self.assertTrue(any(w.startswith(f"::warning::{id_}:") for w in warnings))

    def matrix(self, changed):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "changed"
            f.write_text("\n".join(changed))
            with mock.patch("builtins.print") as out:
                systems.cmd_matrix(mock.Mock(only="", changed=str(f)))
        return [x["id"] for x in json.loads(out.call_args_list[0].args[0].split("=", 1)[1])]

    def test_pull_request_boots_what_it_changes(self):
        self.assertEqual(self.matrix(["systems/vanilla-os.yml"]), ["vanilla-os"])
        self.assertGreater(len(self.matrix(["scripts/systems.py"])), 1)


class ExpectedSum(unittest.TestCase):
    H = "a" * 64
    G = "b" * 64

    def test_named_file_with_lf_and_crlf(self):
        for eol in ("\n", "\r\n"):
            with self.subTest(eol=eol):
                self.assertEqual(systems.expected_sum(f"{self.H}  a.iso{eol}", "a.iso"), self.H)
                rows = f"{self.G}  b.iso{eol}{self.H}  a.iso{eol}"
                self.assertEqual(systems.expected_sum(rows, "a.iso"), self.H)

    def test_binary_marker_and_path_prefix(self):
        self.assertEqual(systems.expected_sum(f"{self.H} *a.iso\n", "a.iso"), self.H)
        self.assertEqual(systems.expected_sum(f"{self.H}  dist/a.iso\r\n", "a.iso"), self.H)

    def test_single_bare_digest(self):
        for eol in ("\n", "\r\n", ""):
            with self.subTest(eol=eol):
                self.assertEqual(systems.expected_sum(f"{self.H}{eol}", "a.iso"), self.H)

    def test_name_absent(self):
        for eol in ("\n", "\r\n"):
            with self.subTest(eol=eol):
                rows = f"{self.H}  x.iso{eol}{self.G}  y.iso{eol}"
                self.assertIsNone(systems.expected_sum(rows, "a.iso"))
        self.assertIsNone(systems.expected_sum(f"{self.H}  x.iso\n", "a.iso"))

    def test_upper_case_is_lowered(self):
        self.assertEqual(systems.expected_sum(f"{self.H.upper()}  a.iso\n", "a.iso"), self.H)


if __name__ == "__main__":
    unittest.main()
