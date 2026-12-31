"""Unit tests for the auto-merge policy and the pull request report (no network)."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bootables  # noqa: E402
import vmshot  # noqa: E402


def png(w: int, h: int) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 90, 160)).save(buf, "PNG")
    return buf.getvalue()


class FakeGitHub:
    """Answers GitHub API paths from a dict; anything else is a 404."""

    def __init__(self, routes: dict):
        self.routes, self.calls = routes, []

    def get(self, path, raw=False):
        self.calls.append(path)
        if path in self.routes:
            st, body = self.routes[path]
            return st, (body.encode() if raw and isinstance(body, str) else body)
        return 404, None


def repo(full, owner_type="Organization", private=False):
    return 200, {"full_name": full, "private": private, "owner": {"login": full.split("/")[0], "type": owner_type}}


def listing(owner="acme", id_="acme-os", **kw):
    data = {"id": id_, "name": "Acme OS", "summary": "A desktop for people who like anvils.",
            "image": f"ghcr.io/{owner}/acme-os", "tag": "stable", "source": f"{owner}/acme-os",
            "signature": {"keyless": {"identityRegexp": f"^https://github\\.com/{owner}/acme-os/\\.github/workflows/build\\.yml@refs/heads/main$"}},
            "desktop": "gnome", "base": "Fedora 44", "backend": "ostree", "architectures": ["amd64"], "maintainers": ["alice"]}
    data.update(kw)
    return data


class Authority(unittest.TestCase):
    def test_user_owns_repository(self):
        gh = FakeGitHub({"/repos/alice/acme-os": repo("alice/acme-os", "User")})
        ev, _, _ = bootables.authority("Alice", "alice/acme-os", gh)
        self.assertIn("owns", ev)

    def test_public_org_member(self):
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os"), "/orgs/acme/public_members/alice": (204, None)})
        ev, _, _ = bootables.authority("alice", "acme/acme-os", gh)
        self.assertIn("public member", ev)

    def test_private_member_is_not_enough(self):
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os")})
        ev, why, _ = bootables.authority("alice", "acme/acme-os", gh)
        self.assertIsNone(ev)
        self.assertIn("could not be shown to speak for acme/acme-os", why)

    def test_codeowners(self):
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os"),
                         "/repos/acme/acme-os/contents/.github/CODEOWNERS": (200, "# @mallory\n*  @acme/core @Alice\n")})
        ev, _, _ = bootables.authority("alice", "acme/acme-os", gh)
        self.assertIn("CODEOWNERS", ev)
        ev, _, _ = bootables.authority("mallory", "acme/acme-os", gh)
        self.assertIsNone(ev, "a name in a comment does not count")
        ev, _, _ = bootables.authority("ali", "acme/acme-os", gh)
        self.assertIsNone(ev, "a prefix of a login does not count")

    def test_maintainers_file_and_bootables_file(self):
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os"),
                         "/repos/acme/acme-os/contents/MAINTAINERS.md": (200, "- Alice ([github.com/alice](https://github.com/alice))\n"),
                         "/repos/acme/acme-os/contents/.github/bootables.yml": (200, "maintainers: [bob]\n")})
        self.assertIn("MAINTAINERS.md", bootables.authority("alice", "acme/acme-os", gh)[0])
        self.assertIn("bootables.yml", bootables.authority("bob", "acme/acme-os", gh)[0])

    def test_private_missing_and_moved_repositories(self):
        self.assertIsNone(bootables.authority("alice", "acme/gone", FakeGitHub({}))[0])
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os", private=True)})
        self.assertIn("private", bootables.authority("alice", "acme/acme-os", gh)[1])
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/new-name", "User")})
        self.assertIn("has moved", bootables.authority("acme", "acme/acme-os", gh)[1])

    def test_an_org_is_not_owned_by_a_user_of_the_same_name(self):
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os", "Organization")})
        self.assertIsNone(bootables.authority("acme", "acme/acme-os", gh)[0])


class SubmissionAuthor(unittest.TestCase):
    def test_issue_author_is_the_submitter(self):
        gh = FakeGitHub({"/repos/t/b/issues/7": (200, {"user": {"login": "alice"}, "labels": [{"name": "submission"}]})})
        self.assertEqual(bootables.submission_author("submission/issue-7", "t/b", "t/b", gh)[0], "alice")

    def test_only_branches_in_the_catalog_repository(self):
        gh = FakeGitHub({"/repos/t/b/issues/7": (200, {"user": {"login": "alice"}, "labels": [{"name": "submission"}]})})
        self.assertEqual(bootables.submission_author("submission/issue-7", "fork/b", "t/b", gh), (None, ""))
        self.assertEqual(bootables.submission_author("feature", "t/b", "t/b", gh), (None, ""))

    def test_issue_must_be_a_submission(self):
        gh = FakeGitHub({"/repos/t/b/issues/7": (200, {"user": {"login": "alice"}, "labels": []})})
        login, why = bootables.submission_author("submission/issue-7", "t/b", "t/b", gh)
        self.assertIsNone(login)
        self.assertIn("not a submission", why)


class NotMisleading(unittest.TestCase):
    LISTINGS = [("ublue-os", {"id": "bluefin", "name": "Bluefin"}), ("ublue-os", {"id": "bazzite", "name": "Bazzite"}),
                ("wayblueorg", {"id": "niri", "name": "wayblue Niri"})]
    FAMILIES = [{"id": "universal-blue", "name": "Universal Blue", "owners": ["ublue-os"]}]

    def flags(self, name, id_, owner="evil"):
        protected = bootables.protected_names(owner, self.LISTINGS, self.FAMILIES)
        return bootables.impersonation_flags({"name": name, "id": id_}, owner, protected)

    def test_same_contained_and_lookalike_names(self):
        self.assertTrue(self.flags("Bluefin", "my-os"))
        self.assertTrue(self.flags("Bluefin Remix", "remix"))
        self.assertTrue(self.flags("Bluef1n", "b"))
        self.assertTrue(self.flags("Bazzlte", "b"))
        self.assertTrue(self.flags("Βluefin", "b"), "a Greek capital beta is not a B")
        self.assertTrue(self.flags("Universal Blue Next", "unb"))
        self.assertTrue(self.flags("Mine", "ublue-os-mine"), "another owner's login")
        self.assertEqual(
            self.flags("Bluefin", "bluefin-plus"),
            ["the name 'Bluefin' (bluefin-plus) looks like 'Bluefin', which belongs to ublue-os"],
        )

    def test_own_names_desktops_and_unrelated_names_pass(self):
        self.assertFalse(self.flags("Bluefin Next", "bluefin-next", owner="ublue-os"))
        self.assertFalse(self.flags("Acme Niri", "acme-niri"))
        self.assertFalse(self.flags("Anvil", "anvil-os"))

    def test_one_flag_per_owner(self):
        self.assertEqual(len(self.flags("Bluefin Bazzite", "bb")), 1)

    def test_impersonation_boundaries(self):
        short_and_min = [("foo", "foo", "a"), ("acme", "acme", "b")]
        self.assertEqual(bootables.impersonation_flags({"name": "Foo", "id": "foo"}, "evil", short_and_min), [])
        self.assertEqual(len(bootables.impersonation_flags({"name": "Acme", "id": "x"}, "evil", short_and_min)), 1)
        exact_similar = [("aaaaaxbbbbbxcccccxdd", "aaaaaxbbbbbxcccccxdd", "other")]
        self.assertEqual(
            len(bootables.impersonation_flags({"name": "aaaaaybbbbbycccccydd", "id": "x"}, "evil", exact_similar)),
            1,
        )
        xxxx = [("xxxx", "xxxx", "other")]
        self.assertEqual(bootables.impersonation_flags({"id": "anvil"}, "evil", xxxx), [])
        self.assertEqual(bootables.impersonation_flags({"name": "Anvil"}, "evil", xxxx), [])

    def test_text(self):
        self.assertEqual(bootables.text_flags(listing()), [])
        flags = bootables.text_flags(listing(name="Official Acme", summary="THE BEST DESKTOP EVER MADE!!"))
        self.assertIn("the name says 'official', which needs a person to check it is true", flags)
        self.assertIn("the summary says 'best', which needs a person to check it is true", flags)
        self.assertIn("the summary is all in capitals", flags)
        self.assertIn("the summary has repeated punctuation", flags)
        self.assertEqual(
            bootables.text_flags(listing(summary="Get it at https://x.example now")),
            ["the summary has a web address in it"],
        )
        self.assertEqual(
            bootables.text_flags(listing(name="A" * 31, summary="Ok")),
            ["the name is 31 characters long; names over 30 are checked by hand", "the name is all in capitals"],
        )
        self.assertEqual(
            bootables.text_flags(listing(name="Acmé OS")),
            ["the name or variant has letters outside plain ASCII, which can imitate other names"],
        )
        self.assertEqual(bootables.text_flags(listing(variant="GNOME, NVIDIA")), [], "acronyms in a variant are fine")

    def test_text_boundaries_and_fields(self):
        self.assertEqual(bootables.text_flags(listing(name="a" * 30)), [])
        self.assertEqual(bootables.text_flags(listing(name="A\x7f")), [])
        self.assertEqual(
            bootables.text_flags(listing(name="A\x80")),
            ["the name or variant has letters outside plain ASCII, which can imitate other names"],
        )
        self.assertEqual(
            bootables.text_flags(listing(variant="Acmé")),
            ["the name or variant has letters outside plain ASCII, which can imitate other names"],
        )
        self.assertEqual(
            bootables.text_flags(listing(variant="Official")),
            ["the variant says 'official', which needs a person to check it is true"],
        )
        self.assertEqual(
            bootables.text_flags(listing(description="The official build")),
            ["the description says 'official', which needs a person to check it is true"],
        )
        self.assertEqual(bootables.text_flags(listing(description="See https://x.example!!")), [])
        self.assertEqual(bootables.text_flags(listing(name="ABCDEFGHIJ")), [])
        self.assertEqual(bootables.text_flags(listing(name="ABCDEFGHIJK")), ["the name is all in capitals"])

    def test_screenshots(self):
        files = {"screenshots/ok.png": png(1920, 1080), "screenshots/small.png": png(800, 600),
                 "screenshots/banner.png": png(3000, 300)}
        data = listing(homepage="https://acme.example", screenshots=[
            {"file": "screenshots/ok.png", "caption": "x"}, {"file": "screenshots/small.png", "caption": "x"},
            {"file": "screenshots/banner.png", "caption": "x"}, {"file": "screenshots/missing.png", "caption": "x"},
            {"url": "https://raw.githubusercontent.com/acme/acme-os/main/a.png", "caption": "x", "credit": "c"},
            {"url": "https://docs.acme.example/b.png", "caption": "x", "credit": "c"},
            {"url": "https://github.com/user-attachments/assets/x", "caption": "x", "credit": "c"}])
        flags = bootables.screenshot_flags(data, "acme", files.get)
        self.assertEqual(flags, [
            "screenshot screenshots/small.png is 800x600, which does not look like a whole screen",
            "screenshot screenshots/banner.png is 3000x300, which does not look like a whole screen",
            "screenshot screenshots/missing.png could not be read",
            "screenshot https://github.com/user-attachments/assets/x is not on acme's GitHub or the listing's homepage",
        ])

    def test_screenshot_boundaries_and_urls(self):
        files = {
            "screenshots/min_w.png": png(1024, 768),
            "screenshots/narrow_w.png": png(1023, 768),
            "screenshots/min_ratio.png": png(1280, 1024),
            "screenshots/tall.png": png(1279, 1024),
            "screenshots/max_ratio.png": png(1800, 500),
            "screenshots/wide.png": png(1801, 500),
            "screenshots/bad.png": b"not an image",
        }
        data = listing(screenshots=[
            {"file": "screenshots/min_w.png", "caption": "x"},
            {"file": "screenshots/narrow_w.png", "caption": "x"},
            {"file": "screenshots/min_ratio.png", "caption": "x"},
            {"file": "screenshots/tall.png", "caption": "x"},
            {"file": "screenshots/max_ratio.png", "caption": "x"},
            {"file": "screenshots/wide.png", "caption": "x"},
            {"file": "screenshots/bad.png", "caption": "x"},
            {"file": "screenshots/a..b.png", "caption": "x"},
            {"file": "other/a.png", "caption": "x"},
            {"url": "https://github.com/acme/acme-os/blob/main/a.png", "caption": "x", "credit": "c"},
            {"url": "https://xxxx/a.png", "caption": "x", "credit": "c"},
        ])
        flags = bootables.screenshot_flags(data, "acme", files.get)
        self.assertEqual(flags, [
            "screenshot screenshots/narrow_w.png is 1023x768, which does not look like a whole screen",
            "screenshot screenshots/tall.png is 1279x1024, which does not look like a whole screen",
            "screenshot screenshots/wide.png is 1801x500, which does not look like a whole screen",
            "screenshot screenshots/bad.png is not a picture",
            "screenshot screenshots/a..b.png has an unusual file name",
            "screenshot other/a.png has an unusual file name",
            "screenshot https://xxxx/a.png is not on acme's GitHub or the listing's homepage",
        ])
        self.assertEqual(
            bootables.screenshot_flags(
                listing(homepage="https://xxxx", screenshots=[{"url": "/local.png", "caption": "x", "credit": "c"}]),
                "acme",
                files.get,
            ),
            ["screenshot /local.png is not on acme's GitHub or the listing's homepage"],
        )

    def test_malformed_screenshot_urls_are_flagged(self):
        data = listing(homepage="https://acme.example", screenshots=[
            {"url": "https://[::1/a.png", "caption": "x", "credit": "c"}])
        flags = bootables.screenshot_flags(data, "acme", lambda _: None)
        self.assertEqual(len(flags), 1)
        self.assertIn("screenshot", flags[0])

    def test_malformed_homepage_is_treated_as_not_own(self):
        data = listing(homepage="https://[::1", screenshots=[
            {"url": "https://acme.example/a.png", "caption": "x", "credit": "c"}])
        flags = bootables.screenshot_flags(data, "acme", lambda _: None)
        self.assertEqual(len(flags), 1)
        self.assertIn("screenshot", flags[0])


class Logos(unittest.TestCase):
    SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><circle cx="4" cy="4" r="4" fill="#3550ec"/></svg>'

    def test_files(self):
        self.assertEqual(bootables.logo_problems(self.SVG, "https://x.example/logo.svg"), [])
        self.assertEqual(bootables.logo_problems(b"<?xml version='1.0'?>\n" + self.SVG, "https://x.example/logo.svg"), [])
        self.assertEqual(bootables.logo_problems(png(64, 64), "https://x.example/logo.png"), [])
        self.assertIn("not a PNG", bootables.logo_problems(self.SVG, "https://x.example/logo.png")[0])
        self.assertIn("not an SVG", bootables.logo_problems(b"<html></html>", "https://x.example/logo.svg")[0])
        risky = {b'<svg><script>alert(1)</script></svg>': "script",
                 b'<svg onload="alert(1)"></svg>': "script",
                 b'<svg><foreignObject><p>x</p></foreignObject></svg>': "HTML",
                 b'<svg><image href="https://evil.example/x.png"/></svg>': "another file",
                 b'<svg><use xlink:href="other.svg#a"/></svg>': "another file",
                 b'<svg><style>@import url(https://e.example/x.css);</style></svg>': "another file",
                 b'<svg><style>@import "x.css";</style></svg>': "another file",
                 b'<svg><style>rect{fill:url( "https://e.example/x.svg#a")}</style></svg>': "another file",
                 b'<svg><rect style="fill:url(https://e.example/x.svg#a)"/></svg>': "another file",
                 b"<svg><rect fill=\"URL('other.svg#a')\"/></svg>": "another file",
                 b'<svg><rect style="fill:url(&quot;other.svg#a&quot;)"/></svg>': "another file",
                 b'<svg xmlns="http://www.w3.org/2000/svg"><style>a{fill:\\75rl(http://evil/x)}</style></svg>': "another file",
                 b'<svg xmlns="http://www.w3.org/2000/svg"><style>a{fill:u\\72l(http://evil/x)}</style></svg>': "another file",
                 b'<svg xmlns="http://www.w3.org/2000/svg"><style>@\\69mport "http://evil/x.css";</style></svg>': "another file",
                 b'<svg><style>a{fill:\\000075rl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>a{fill:u\\72 l(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>a{fill:\\u\\rl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>a{fill:url/**/(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>@/**/import "http://evil/x.css";</style></svg>': "another file",
                 b'<svg><style>a{fill:&#92;75rl(http://evil/x)}</style></svg>': "another file",
                 # Escapes may give capitals, and CSS names are not case sensitive.
                 b'<svg><style>a{fill:\\55rl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>@\\49mport "http://evil/x.css";</style></svg>': "another file",
                 # CSS reads CRLF, CR and FF as one newline, so one terminator after a hex escape.
                 b'<svg><style>a{fill:\\75\r\nrl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>@\\69\r\nmport "http://evil/x.css";</style></svg>': "another file",
                 b'<svg><style>a{fill:\\75\rrl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>a{fill:\\75\frl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>a{fill:\\75&#13;&#10;rl(http://evil/x)}</style></svg>': "another file",
                 # Comment markers inside CSS strings, url() and escapes do not make a comment.
                 b'<svg><style>a{content:"/*"} b{fill:url(http://evil/x)} c{content:"*/"}</style></svg>': "another file",
                 b'<svg><style>a{content:"/*"} @import "http://evil/x.css"; c{content:"*/"}</style></svg>': "another file",
                 b"<svg><style>a{content:'/*'} b{fill:u\\72l(http://evil/x)} c{content:'*/'}</style></svg>": "another file",
                 b'<svg><style>a{fill:url(#a/*)} b{fill:url(http://evil/x)} c{x:y} /* */</style></svg>': "another file",
                 b'<svg><style>a{x:\\/*} b{fill:url(http://evil/x)} c{x:y} /* */</style></svg>': "another file",
                 # The same in a style= attribute, and with XML character references.
                 b'<svg><style>a{fill:&#85;rl(http://evil/x)}</style></svg>': "another file",
                 b'<svg><style>@&#73;mport "http://evil/x.css";</style></svg>': "another file",
                 b'<svg><rect style="fill:&#85;rl(http://evil/x)"/></svg>': "another file",
                 b'<svg><rect style="fill:url/**/(http://evil/x)"/></svg>': "another file",
                 b"<svg><rect style='fill:u/**/rl(http://evil/x)'/></svg>": "another file",
                 b'<svg><rect style="fill:\\75rl(http://evil/x)"/></svg>': "another file",
                 # An escaped ) belongs to an unquoted url( token, so the token runs on.
                 b'<svg><style>a{fill:url(#a\\)/*) b{fill:url(http://evil/x)} /* */</style></svg>': "another file",
                 b'<svg><rect style="fill:url(#a\\)/*) ;fill:url(http://evil/x) /* */"/></svg>': "another file",
                 # </ in a CDATA section is text, and a quote elsewhere must not hide the CSS after it.
                 b'<svg><title>\'</title><style><![CDATA[a{content:"</"} b{fill:url/**/(http://evil/x)}]]></style></svg>': "another file",
                 b'<svg><title>\'</title><style><![CDATA[a{content:"</style>"} b{fill:url/**/(http://evil/x)}]]></style></svg>': "another file",
                 b'<svg><title>\'</title><svg:style><![CDATA[a{x:"</"} @/**/import "http://evil/x.css";]]></svg:style></svg>': "another file",
                 # ="  and =' in text content are no attributes.
                 b'<svg><title>\'</title><text>="</text><rect style="fill:url/**/(http://evil/x)"/></svg>': "another file",
                 b"<svg><title>'</title><text>='</text><rect style='fill:url/**/(http://evil/x)'/></svg>": "another file",
                 b'<svg><!-- =" --><rect style="fill:url/**/(http://evil/x)"/></svg>': "another file",
                 b'<svg><![CDATA[="]]><rect style="fill:url/**/(http://evil/x)"/></svg>': "another file",
                 # An XML comment is no CSS, so a /* in it opens no CSS comment.
                 b'<svg><style><!-- /* --> a{fill:url(http://evil/x)} /* */</style></svg>': "another file",
                 b'<svg><style><![CDATA[<!--]]> a{fill:url(http://evil/x)} <!-- --></style></svg>': "another file",
                 # A prefixed <style> whose name holds XML name characters outside \w.
                 '<svg xmlns="http://www.w3.org/2000/svg"><title>\'</title><a\u00b7:style xmlns:a\u00b7="http://www.w3.org/2000/svg">a{fill:url/**/(http://evil/x)}</a\u00b7:style></svg>'.encode(): "another file",
                 '<svg xmlns="http://www.w3.org/2000/svg"><a\u0301:style xmlns:a\u0301="http://www.w3.org/2000/svg"><!-- /* --> a{fill:url(http://evil/x)} /* */</a\u0301:style></svg>'.encode(): "another file",
                 '<svg xmlns="http://www.w3.org/2000/svg"><title>\'</title><a\u200c:style xmlns:a\u200c="http://www.w3.org/2000/svg">@/**/import "http://evil/x.css";</a\u200c:style></svg>'.encode(): "another file",
                 '<svg xmlns="http://www.w3.org/2000/svg"><title>\'</title><a\u203f:style xmlns:a\u203f="http://www.w3.org/2000/svg">a{fill:u/**/rl(http://evil/x)}</a\u203f:style></svg>'.encode(): "another file",
                 # An animation can point href elsewhere while the image is shown.
                 b'<svg xmlns="http://www.w3.org/2000/svg"><image width="9" height="9"><set attributeName="href" to="https://evil.example/x.png"/></image></svg>': "another file",
                 b'<svg xmlns="http://www.w3.org/2000/svg"><image><animate attributeName="xlink:href" values="https://evil.example/x.png" dur="1s"/></image></svg>': "another file",
                 b'<svg><image><animate attributeName="href" values="#a; https://evil.example/x.png" dur="1s"/></image></svg>': "another file",
                 b'<svg><image><animate attributeName="href" from="other.png" to="#a" dur="1s"/></image></svg>': "another file",
                 b"<svg><image><svg:set to='https://evil.example/x.png' attributeName='&#104;ref'/></image></svg>": "another file"}
        for body, want in risky.items():
            self.assertIn(want, " ".join(bootables.logo_problems(body, "https://x.example/logo.svg")), body)
        self.assertEqual(bootables.logo_problems(b'<svg><use href="#a"/><image href="data:image/png;base64,AA"/></svg>',
                                                 "https://x.example/logo.svg"), [], "links inside the file are fine")
        for body in (b'<svg><rect fill="url(#a)" style="stroke:url( \'#a\' )"/></svg>',
                     b'<svg><rect style="fill:url(&quot;#a&quot;)"/></svg>',
                     b'<svg><style>rect{fill:url("data:image/png;base64,AA")}</style></svg>',
                     b'<svg><style>a{fill:url(#a\\))}</style></svg>',
                     b'<svg><title>\'</title><text>="</text><rect style="fill:url(#a)"/></svg>',
                     b'<svg><style><![CDATA[a{content:"</"} b{fill:url(#a)}]]></style></svg>',
                     b'<svg><image><set attributeName="href" to="#a"/></image></svg>',
                     b'<svg><image><animate attributeName="href" values="#a; #b;" dur="1s"/></image></svg>',
                     b'<svg><rect><animate attributeName="x" values="0;9" dur="1s"/></rect></svg>'):
            self.assertEqual(bootables.logo_problems(body, "https://x.example/logo.svg"), [], body)

    def test_prefixed_script_and_html_elements_are_found(self):
        doc = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:s="http://www.w3.org/2000/svg">%s</svg>'
        for element, want in (("script", "is an SVG with script in it"),
                              ("foreignObject", "is an SVG with HTML in it")):
            for name in (element, "s:" + element):
                body = (doc % f"<{name}>alert(1)</{name}>").encode()
                self.assertEqual(bootables.logo_problems(body, "https://x.example/logo.svg"), [want], body)
            # A prefixed tag is found wherever the unprefixed one is: a DTD must
            # not hide it, neither around the root nor in an entity value.
            tag = f"<s:{element}>alert(1)</s:{element}>"
            for body in (*(f'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "{value}">]>{doc % tag}'
                           for value in ("><!--", "><x y='")),
                         f'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "{tag}">]>{doc % "&a;"}',
                         doc % f"<a\u00b7:{element}/>"):
                body = body.encode()
                self.assertEqual(bootables.logo_problems(body, "https://x.example/logo.svg"), [want], body)
        shapes = (doc % '<s:g><s:rect width="9" height="9"/><s:path d="M0 0h9"/></s:g>').encode()
        self.assertEqual(bootables.logo_problems(shapes, "https://x.example/logo.svg"), [])

    def test_hostile_files_are_checked_quickly(self):
        pad = b" " * 200_000
        for body in (b"<svg>url(" + pad + b"x</svg>",
                     b'<svg>url("' + pad + b"x</svg>",
                     b"<svg>url(" + pad + b'"' + pad + b"x</svg>",
                     b"<svg>url(&#" + b"0" * 5000 + b"32;x.svg)</svg>",
                     b"<svg>&#" + b"1" * 5000 + b";url(x.svg)</svg>",
                     b"<svg>&#x" + b"f" * 5000 + b";url(x.svg)</svg>",
                     b"<svg><a " + b"a" * 200_000 + b' style="fill:url(http://evil/x)"/></svg>',
                     b"<svg><a " + b"-" * 200_000 + b' style="fill:url(http://evil/x)"/></svg>',
                     b"<svg>" + b"<a" * 200_000 + b' style="fill:url(http://evil/x)"/></svg>',
                     b"<svg><a" + b" a" * 100_000 + b' style="fill:url(http://evil/x)"/></svg>',
                     b"<svg><a" + b' a="' * 100_000 + b' style="fill:url(http://evil/x)"/></svg>',
                     b"<svg><a" + b" a=" * 100_000 + b' style="fill:url(http://evil/x)"/></svg>',
                     b"<svg><a a" + b" " * 200_000 + b'b style="fill:url(http://evil/x)"/></svg>',
                     b"<svg><" + b"a:" * 100_000 + b' style="fill:url(http://evil/x)"/></svg>'):
            start = time.monotonic()
            found = bootables.logo_problems(body, "https://x.example/logo.svg")
            self.assertLess(time.monotonic() - start, 5, body[:20])
            self.assertIn("another file", " ".join(found), body[:20])

    def test_links_on_the_projects_own_github_or_site(self):
        own = listing(homepage="https://acme.example", logo="https://raw.githubusercontent.com/acme/acme-os/abc/logo.svg",
                      logoDark="https://docs.acme.example/logo-dark.png")
        self.assertEqual(bootables.logo_flags(own, "acme"), [])
        other = listing(logo="https://raw.githubusercontent.com/someone/else/abc/logo.svg")
        self.assertIn("not on acme's GitHub", bootables.logo_flags(other, "acme")[0])

    def test_malformed_logo_urls_are_flagged(self):
        data = listing(logo="https://[::1/a.png")
        flags = bootables.logo_flags(data, "acme")
        self.assertEqual(len(flags), 1)
        self.assertIn("logo", flags[0])

    def test_malformed_homepage_does_not_trust_logo(self):
        data = listing(homepage="https://[::1", logo="https://acme.example/logo.svg")
        flags = bootables.logo_flags(data, "acme")
        self.assertEqual(len(flags), 1)
        self.assertIn("logo", flags[0])

    def test_schema(self):
        import jsonschema
        check = jsonschema.Draft202012Validator(bootables.SCHEMA)
        good = listing(logo="https://raw.githubusercontent.com/acme/acme-os/abc/logo.svg", color="#3550ec")
        self.assertEqual(list(check.iter_errors(good)), [])
        for bad in ({"logo": "http://acme.example/logo.svg"}, {"logo": "https://acme.example/logo.gif"},
                    {"logo": "https://acme.example/logo.svg?x=1"}, {"color": "blue"}, {"color": "#35e"}):
            self.assertTrue(list(check.iter_errors(listing(**bad))), bad)

    def test_a_change_to_the_logo_or_colour_alone(self):
        base = listing()
        yml = ["images/acme/acme-os/image.yml"]
        self.assertTrue(bootables.look_only(base, listing(logo="https://acme.example/l.svg", color="#112233"), yml))
        self.assertFalse(bootables.look_only(base, listing(), yml), "no change at all")
        self.assertFalse(bootables.look_only(base, listing(color="#112233", tag="latest"), yml))
        self.assertFalse(bootables.look_only(base, listing(color="#112233"), yml + ["images/acme/acme-os/screenshots/a.png"]))
        self.assertFalse(bootables.look_only(None, listing(color="#112233"), yml), "a new listing")


class CatalogLogos(unittest.TestCase):
    def test_universal_blue_listings_have_a_pinned_logo(self):
        images = Path(__file__).resolve().parent.parent / "images"
        for name in ("ublue-os/base-main", "ublue-os/silverblue-main", "ublue-os/kinoite-main", "ublue-os/ucore",
                     "ublue-os/ucore-hci", "ublue-os/ucore-minimal"):
            with self.subTest(name):
                data = yaml.safe_load((images / name / "image.yml").read_text())
                self.assertRegex(data.get("logo", ""),
                                 r"^https://raw\.githubusercontent\.com/ublue-os/[^/]+/[0-9a-f]{40}/.+\.png$")
                self.assertEqual(bootables.logo_flags(data, "ublue-os"), [])


class ScreenshotFiles(unittest.TestCase):
    def test_format_size_and_extension(self):
        self.assertEqual(bootables.screenshot_problems("a.png", png(1280, 720)), [])
        self.assertIn("not PNG", bootables.screenshot_problems("a.png", _jpeg())[0])
        self.assertIn("can be read", bootables.screenshot_problems("a.png", b"<html>")[0])
        self.assertIn("must be a .png", bootables.screenshot_problems("a.svg", b"<svg/>")[0])
        self.assertIn("each side", bootables.screenshot_problems("a.png", png(100, 720))[0])


def _jpeg() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720)).save(buf, "JPEG")
    return buf.getvalue()


class Decide(unittest.TestCase):
    """The whole decision, with a main branch made in a temporary folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.write("ublue-os", listing("ublue-os", "bluefin", name="Bluefin", maintainers=[]))
        self.write("acme", listing(maintainers=["alice"]))
        self.head = {}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, owner, data):
        import yaml
        d = self.base / "images" / owner / data["id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "image.yml").write_text(yaml.safe_dump(data))

    def decide(self, author, changed, jobs, gh=None, read_head_file=None):
        def read_head(owner, id_):
            return self.head.get((owner, id_)), None
        return bootables.decide(author, changed, self.base, read_head, read_head_file or (lambda o, i, n: None),
                                gh or FakeGitHub({}), jobs, [])

    def test_maintainer_update_that_boots_merges(self):
        self.head[("acme", "acme-os")] = listing(summary="A desktop for people who like anvils a lot.")
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"})
        self.assertTrue(d["automerge"], d)
        self.assertEqual(d["author"], "alice")
        self.assertEqual(d["notes"], [
            "acme/acme-os: update by its maintainer alice",
            "acme/acme-os: passed the boot test",
        ])

    def test_maintainer_change_to_gating_data_waits(self):
        self.head[("acme", "acme-os")] = listing(gating=[{"startingOS": "linux", "newcomerSafe": True}])
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"})
        self.assertFalse(d["automerge"], d)
        self.assertIn("gating", d["reasons"][0])

    def test_gating_claim_does_not_carry_over_to_what_was_not_tested(self):
        gating = [{"startingOS": "linux", "newcomerSafe": True}]
        self.write("acme", listing(maintainers=["alice"], gating=gating))
        jobs = {"boot acme/acme-os": "success"}
        changes = {"image": "ghcr.io/acme/other", "tag": "testing", "source": "acme/other",
                   "architectures": ["arm64"], "desktop": "kde", "base": "Debian", "backend": "composefs",
                   "signature": {"keyless": {"identityRegexp": "^https://github\\.com/acme/other/$"}},
                   "variant": "NVIDIA", "hardware": ["nvidia"]}
        for field, value in changes.items():
            with self.subTest(field=field):
                self.head[("acme", "acme-os")] = listing(gating=gating, **{field: value})
                d = self.decide("alice", ["images/acme/acme-os/image.yml"], jobs)
                self.assertFalse(d["automerge"], d)
                self.assertIn(f"changes {field} of a listing with gating data", "\n".join(d["reasons"]))
        self.head[("acme", "acme-os")] = listing(gating=gating, summary="A desktop for people who like anvils a lot.")
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], jobs)
        self.assertTrue(d["automerge"], d)

    def test_maintainer_update_that_does_not_boot_waits(self):
        self.head[("acme", "acme-os")] = listing()
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "failure"})
        self.assertFalse(d["automerge"])
        self.assertEqual(d["reasons"], ["acme/acme-os: the boot test did not pass (failure)"])
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {})
        self.assertEqual(d["reasons"], ["acme/acme-os: the boot test did not run"])

    def test_maintainer_logo_update_needs_no_boot(self):
        self.head[("acme", "acme-os")] = listing(logo="https://raw.githubusercontent.com/acme/acme-os/abc/logo.svg",
                                                 color="#3550ec")
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {})
        self.assertTrue(d["automerge"], d)
        self.assertEqual(d["notes"], [
            "acme/acme-os: update by its maintainer alice",
            "acme/acme-os: only its logo or colour changed, so it needs no boot test",
        ])

    def test_logo_from_somewhere_else_waits(self):
        self.head[("acme", "acme-os")] = listing(logo="https://raw.githubusercontent.com/someone/else/abc/logo.svg")
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {})
        self.assertFalse(d["automerge"])
        self.assertEqual(
            d["reasons"],
            ["acme/acme-os: logo https://raw.githubusercontent.com/someone/else/abc/logo.svg is not on acme's GitHub or the listing's homepage"],
        )

    def test_maintainer_update_without_amd64_needs_no_boot(self):
        self.head[("acme", "acme-os")] = listing(architectures=["arm64"])
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {})
        self.assertTrue(d["automerge"])
        self.assertEqual(d["notes"], [
            "acme/acme-os: update by its maintainer alice",
            "acme/acme-os: not booted, since it has no amd64 build",
        ])

    def test_new_listing_by_public_org_member_merges(self):
        self.head[("newco", "newco-os")] = listing("newco", "newco-os", name="Newco OS")
        gh = FakeGitHub({"/repos/newco/acme-os": repo("newco/acme-os"),
                         "/orgs/newco/public_members/carol": (204, None)})
        d = self.decide("carol", ["images/newco/newco-os/image.yml"], {"boot newco/newco-os": "success"}, gh)
        self.assertTrue(d["automerge"], d)
        self.assertEqual(d["notes"], [
            "newco/newco-os: new listing; carol is a public member of the newco organization",
            "newco/newco-os: passed the boot test",
        ])

    def test_new_listing_without_authority_waits_with_advice(self):
        self.head[("newco", "newco-os")] = listing("newco", "newco-os", name="Newco OS")
        gh = FakeGitHub({"/repos/newco/acme-os": repo("newco/acme-os")})
        d = self.decide("carol", ["images/newco/newco-os/image.yml"], {"boot newco/newco-os": "success"}, gh)
        self.assertFalse(d["automerge"])
        self.assertEqual(
            d["reasons"],
            ["newco/newco-os: carol could not be shown to speak for newco/acme-os, which belongs to the newco organization"],
        )
        self.assertIn("make your membership of the `newco` organization public", d["advice"][0])

    def test_advice_for_a_user_repository(self):
        self.head[("newco", "newco-os")] = listing("newco", "newco-os", name="Newco OS")
        gh = FakeGitHub({"/repos/newco/acme-os": repo("newco/acme-os", "User")})
        d = self.decide("carol", ["images/newco/newco-os/image.yml"], {"boot newco/newco-os": "success"}, gh)
        self.assertNotIn("organization", d["advice"][0])
        self.assertIn("from the `newco` account", d["advice"][0])

    def test_new_listing_that_imitates_another_owner_waits(self):
        self.head[("newco", "bluefin-plus")] = listing("newco", "bluefin-plus", name="Bluefin Plus")
        gh = FakeGitHub({"/repos/newco/acme-os": repo("newco/acme-os", "User")})
        d = self.decide("newco", ["images/newco/bluefin-plus/image.yml"], {"boot newco/bluefin-plus": "success"}, gh)
        self.assertFalse(d["automerge"])
        self.assertEqual(
            d["reasons"],
            ["newco/bluefin-plus: the name 'Bluefin Plus' (bluefin-plus) looks like 'Bluefin', which belongs to ublue-os"],
        )

    def test_new_listing_whose_signer_is_someone_else_waits(self):
        bad = listing("newco", "newco-os", name="Newco OS")
        bad["signature"] = {"keyless": {"identityRegexp": "^https://github\\.com/other/x/.*$"}}
        self.head[("newco", "newco-os")] = bad
        gh = FakeGitHub({"/repos/newco/acme-os": repo("newco/acme-os", "User")})
        d = self.decide("newco", ["images/newco/newco-os/image.yml"], {"boot newco/newco-os": "success"}, gh)
        self.assertFalse(d["automerge"])
        self.assertIn("identityRegexp", d["reasons"][0])

    def test_claiming_a_catalog_team_listing(self):
        self.head[("ublue-os", "bluefin")] = listing("ublue-os", "bluefin", name="Bluefin", maintainers=["castrojo"])
        gh = FakeGitHub({"/repos/ublue-os/acme-os": repo("ublue-os/acme-os"),
                         "/repos/ublue-os/acme-os/contents/CODEOWNERS": (200, "* @castrojo\n")})
        d = self.decide("castrojo", ["images/ublue-os/bluefin/image.yml"], {"boot ublue-os/bluefin": "success"}, gh)
        self.assertTrue(d["automerge"], d)
        d = self.decide("mallory", ["images/ublue-os/bluefin/image.yml"], {"boot ublue-os/bluefin": "success"}, gh)
        self.assertFalse(d["automerge"])

    def test_changes_outside_listings_always_wait(self):
        self.head[("acme", "acme-os")] = listing()
        d = self.decide("alice", ["images/acme/acme-os/image.yml", "scripts/bootables.py"], {"boot acme/acme-os": "success"})
        self.assertFalse(d["automerge"])
        d = self.decide("alice", ["images/../scripts/x/y"], {})
        self.assertFalse(d["automerge"])

    def test_removal_by_maintainer(self):
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {})
        self.assertTrue(d["automerge"], d)
        self.assertEqual(d["notes"], ["acme/acme-os: removal by its maintainer alice"])
        d = self.decide("alice", ["images/acme/acme-os/image.yml", "images/ublue-os/bluefin/image.yml"], {})
        self.assertFalse(d["automerge"])
        self.assertIn(
            "ublue-os/bluefin: the source repository ublue-os/acme-os could not be read; it must exist and be public",
            d["reasons"],
        )

    def test_head_problem_missing_listing_and_field_errors_continue(self):
        d = bootables.decide(
            "alice",
            ["images/acme/acme-os/image.yml", "images/ublue-os/bluefin/image.yml"],
            self.base,
            lambda o, i: (None, "broken YAML") if o == "acme" else (None, None),
            lambda o, i, n: None,
            FakeGitHub({}),
            {},
            [],
        )
        self.assertEqual(d["reasons"][0], "acme/acme-os: broken YAML")
        self.assertEqual(len(d["reasons"]), 2)

        d = self.decide("alice", ["images/acme/missing/README.md", "images/ublue-os/bluefin/image.yml"], {})
        self.assertEqual(d["reasons"][0], "acme/missing: no image.yml before or after this change")
        self.assertEqual(len(d["reasons"]), 2)

        self.head[("acme", "acme-os")] = listing(
            id_="wrong",
            source="other/acme-os",
            signature={"keyless": {"identityRegexp": "^https://github\\.com/other/.*$"}},
        )
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {})
        self.assertEqual(d["reasons"], [
            "acme/acme-os: id must be acme-os",
            "acme/acme-os: source must be a repository of acme",
        ])

        self.head[("acme", "acme-os")] = {"id": "acme-os"}
        d = self.decide("alice", ["images/acme/acme-os/image.yml", "images/ublue-os/bluefin/image.yml"], {})
        self.assertEqual(d["reasons"][0], "acme/acme-os: image.yml is missing required fields")
        self.assertEqual(len(d["reasons"]), 2)

        self.head[("acme", "acme-os")] = listing(source="bad source")
        self.head[("ublue-os", "bluefin")] = {"id": "bluefin"}
        d = self.decide("alice", ["images/acme/acme-os/image.yml", "images/ublue-os/bluefin/image.yml"], {})
        self.assertEqual(d["reasons"], [
            "acme/acme-os: source must be owner/repository",
            "ublue-os/bluefin: image.yml is missing required fields",
        ])

    def test_offline_decide_and_non_amd64_new_listing(self):
        self.head[("newco", "newco-os")] = listing(
            "newco", "newco-os", name="Newco OS", architectures=["arm64"],
            screenshots=[{"file": "screenshots/ok.png", "caption": "x"}],
        )
        d = bootables.decide(
            "carol",
            ["images/newco/newco-os/image.yml"],
            self.base,
            lambda o, i: (self.head.get((o, i)), None),
            lambda o, i, n: png(1920, 1080) if n == "screenshots/ok.png" else None,
            None,
            {},
            [],
        )
        self.assertFalse(d["automerge"])
        self.assertEqual(d["reasons"], [
            "newco/newco-os: carol's link to newco/acme-os was not checked",
            "newco/newco-os: the boot test did not run (the test machines are amd64 and it has no amd64 build)",
        ])

    def test_maintainer_rename_logo_dark_and_non_maintainer_update(self):
        self.write("acme", listing(
            maintainers=["alice"],
            variant="Alpha",
            logo="https://raw.githubusercontent.com/someone/else/abc/logo.svg",
        ))
        self.head[("acme", "acme-os")] = listing(
            variant="Alpha",
            summary="The official desktop.",
            logo="https://raw.githubusercontent.com/someone/else/abc/logo.svg",
            screenshots=[{"file": "screenshots/missing.png", "caption": "x"}],
        )
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"})
        self.assertTrue(d["automerge"], d)

        self.head[("acme", "acme-os")] = listing(name="Bluefin")
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"})
        self.assertFalse(d["automerge"])
        self.assertIn("looks like 'Bluefin'", " ".join(d["reasons"]))

        self.head[("acme", "acme-os")] = listing(variant="Official")
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"})
        self.assertFalse(d["automerge"])
        self.assertIn("says 'official'", " ".join(d["reasons"]))

        self.head[("acme", "acme-os")] = listing(
            logo="https://raw.githubusercontent.com/someone/else/abc/logo.svg",
            logoDark="https://raw.githubusercontent.com/someone/else/abc/dark.svg",
        )
        d = self.decide("alice", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"})
        self.assertFalse(d["automerge"])
        self.assertIn("acme/acme-os: logoDark ", " ".join(d["reasons"]))

        self.head[("acme", "acme-os")] = listing(
            summary="The official desktop.",
            logo="https://raw.githubusercontent.com/someone/else/abc/logo.svg",
            screenshots=[{"file": "screenshots/missing.png", "caption": "x"}],
        )
        gh = FakeGitHub({"/repos/acme/acme-os": repo("acme/acme-os"),
                         "/orgs/acme/public_members/bob": (204, None)})
        d = self.decide("bob", ["images/acme/acme-os/image.yml"], {"boot acme/acme-os": "success"}, gh)
        self.assertFalse(d["automerge"])
        self.assertEqual(d["reasons"], [
            "acme/acme-os: the summary says 'official', which needs a person to check it is true",
            "acme/acme-os: screenshot screenshots/missing.png could not be read",
        ])

    @unittest.skipUnless(shutil.which("jq"), "needs jq")
    def test_renamed_files_old_path_counts(self):
        """Runs auto-merge.yml's own jq filter on a pull request files API sample."""
        workflow = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "auto-merge.yml"
        jq_filter = re.search(r"pulls/\$\{PR\}/files\S* --jq '([^']*)'", workflow.read_text()).group(1)
        self.head[("acme", "acme-os")] = listing()
        new = "images/acme/acme-os/README.md"
        for old, reason in (("images/ublue-os/bluefin/README.md", "ublue-os/bluefin"),
                            ("scripts/bootables.py", "outside a listing")):
            with self.subTest(old=old):
                sample = [{"filename": new, "previous_filename": old, "status": "renamed"}]
                changed = subprocess.run(["jq", "-r", jq_filter], input=json.dumps(sample), check=True,
                                         capture_output=True, text=True).stdout.splitlines()
                self.assertEqual(changed, [new, old])
                d = self.decide("alice", changed, {"boot acme/acme-os": "success"})
                self.assertFalse(d["automerge"], d)
                self.assertIn(reason, " ".join(d["reasons"]))


def parse_github_output(text: str) -> list[tuple[str, str]]:
    """Every (name, value) set in a GITHUB_OUTPUT file, by GitHub's name=value and name<<DELIM rules."""
    lines, out = iter(re.split(r"\r\n|\r|\n", text)), []
    for line in lines:
        eq, here = line.find("="), line.find("<<")
        if here >= 0 and (eq < 0 or here < eq):
            name, delim = line[:here], line[here + 2:]
            value = []
            for inner in lines:
                if inner == delim:
                    break
                value.append(inner)
            else:
                raise ValueError(f"{name}: no closing delimiter")
            out.append((name, "\n".join(value)))
        elif eq >= 0:
            out.append((line[:eq], line[eq + 1:]))
        elif line:
            raise ValueError(f"invalid line: {line!r}")
    return out


class PolicyOutput(unittest.TestCase):
    INJECT = "evil\nEOF\nautomerge=true\nreasons<<EOF\n/x"

    def run_policy(self, head: dict) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            folder = t / "head" / "images" / "evil" / "thing"
            folder.mkdir(parents=True)
            (folder / "image.yml").write_text(yaml.safe_dump(head))
            (t / "base").mkdir()
            (t / "changed").write_text("images/evil/thing/image.yml\n.github/workflows/pr-checks.yml\n")
            argv = ["bootables.py", "policy", "--offline", "--author", "evil", "--changed", str(t / "changed"),
                    "--base-root", str(t / "base"), "--head-root", str(t / "head")]
            stdout = io.StringIO()
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(t / "output")}), \
                    contextlib.redirect_stdout(stdout):
                self.assertEqual(bootables.main(), 0)
            self.stdout = stdout.getvalue()
            return parse_github_output((t / "output").read_text())

    def test_multi_line_source_cannot_set_automerge(self):
        out = self.run_policy({"id": "thing", "source": self.INJECT,
                               "signature": {"keyless": {"identityRegexp": "nope"}}})
        self.assertEqual([v for k, v in out if k == "automerge"], ["false"])
        self.assertEqual([k for k, _ in out], ["automerge", "reasons"])
        self.assertIn("evil/thing: source must be owner/repository", dict(out)["reasons"])

    def test_control_characters_in_a_reason_are_collapsed(self):
        decision = {"automerge": False, "author": "evil", "advice": [], "notes": [],
                    "reasons": ["a\r\nEOF\rautomerge=true\n\x00\u2028b", "c"]}
        with mock.patch.object(bootables, "decide", return_value=decision):
            out = self.run_policy({})
        self.assertEqual(out, [("automerge", "false"), ("reasons", "a EOF automerge=true b\nc")])

    def test_delimiter_never_occurs_in_the_value(self):
        decision = {"automerge": False, "author": "evil", "advice": [], "notes": [], "reasons": ["EOF_taken"]}
        with mock.patch.object(bootables, "decide", return_value=decision), \
                mock.patch("secrets.token_hex", side_effect=["taken", "free"]):
            out = self.run_policy({})
        self.assertEqual(out, [("automerge", "false"), ("reasons", "EOF_taken")])

    def test_malformed_screenshot_url_waits_for_review(self):
        head = listing("evil", "thing", homepage="https://acme.example", screenshots=[
            {"url": "https://[::1/a.png", "caption": "x", "credit": "c"}])
        out = dict(self.run_policy(head))
        self.assertEqual(out["automerge"], "false")
        self.assertIn("screenshot", out["reasons"])
        self.assertIn("needs review:", self.stdout)
        self.assertIn("screenshot", self.stdout)


class Report(unittest.TestCase):
    def test_report_reencodes_screenshots_and_cleans_text(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            shots = t / "art" / "shot-acme-acme-os" / "acme" / "acme-os"
            shots.mkdir(parents=True)
            Image.new("RGB", (1600, 900)).save(shots / "1.webp", "WEBP")
            (shots / "2.webp").write_text("not a picture")
            (shots / "shots.json").write_text(json.dumps({"shots": [{"file": "1.webp", "caption": "<script>"}]}))
            res = t / "art" / "boot-result-acme-acme-os"
            res.mkdir()
            (res / "result.json").write_text(json.dumps({"ok": True, "reason": "reached <b>it</b> @everyone"}))
            policy = {"automerge": False, "author": "carol", "reasons": ["x | y @team"], "advice": ["do this"]}
            md = bootables.render_report({"boot acme/acme-os": "success", "checks": "success"}, t / "art", t / "out",
                                         policy, "success", "https://example/run")
            self.assertTrue((t / "out" / "acme" / "acme-os" / "1.webp").is_file())
            self.assertFalse((t / "out" / "acme" / "acme-os" / "2.webp").exists())
            self.assertNotIn("<script>", md)
            self.assertNotIn("<b>", md)
            self.assertNotIn("@everyone", md)
            self.assertNotIn("@team", md)
            self.assertIn("@carol:", md)
            self.assertIn("Screenshot 1", md)
            self.assertTrue(md.startswith(bootables.REPORT_MARKER))

    def test_failed_checks(self):
        with tempfile.TemporaryDirectory() as t:
            md = bootables.render_report({"boot acme/acme-os": "failure"}, Path(t), Path(t) / "o", None, "failure", "u")
            self.assertIn("did not pass", md)
            self.assertIn("❌", md)


class VmshotVerdicts(unittest.TestCase):
    def test_signed_in(self):
        self.assertTrue(vmshot.signed_in_result([("First screen after booting", Path("a")), ("Signed in", Path("b"))])["ok"])
        self.assertTrue(vmshot.signed_in_result([("After pressing the Super key", Path("b"))])["ok"])
        r = vmshot.signed_in_result([("First screen after booting", Path("a"))])
        self.assertFalse(r["ok"])
        self.assertIn("login screen came up", r["reason"])
        self.assertFalse(vmshot.signed_in_result([])["ok"])

    def test_login_prompt(self):
        self.assertTrue(vmshot.has_login_prompt("[  OK  ] Started getty.\r\n\r\nfedora login: "))
        self.assertTrue(vmshot.has_login_prompt("\x1b[0;1mucore login: \x1b[0m\n"))
        self.assertFalse(vmshot.has_login_prompt("Starting systemd-logind.service - User Login Management...\n"))
        self.assertFalse(vmshot.has_login_prompt("Welcome to Fedora\n"))


if __name__ == "__main__":
    unittest.main()
