"""The cosign command on image.html, run in Node with a tiny stand-in page.

Skipped where Node is missing; CI's runners have it.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "site" / "app.js"
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY = "^https://github\\.com/o/r/$"
ENTRY = {"id": "x", "name": "X", "summary": "s", "owner": "o", "source": "o/r", "image": "ghcr.io/o/r",
         "tag": "latest", "ref": "ghcr.io/o/r:latest", "desktop": "gnome", "desktopName": "GNOME",
         "base": "Fedora 44", "architectures": ["amd64"], "screenshots": [],
         "signature": {"keyless": {"identityRegexp": IDENTITY}}}

PAGE = r"""
const [app, entry] = JSON.parse(require("fs").readFileSync(0, "utf8"));
function node(tag) {
  const n = { tag, attrs: {}, kids: [], style: {}, dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute(k, v) { n.attrs[k] = String(v); }, getAttribute(k) { return n.attrs[k]; },
    removeAttribute() {}, addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; },
    appendChild(c) { n.kids.push(c); return c; }, insertBefore(c) { n.kids.push(c); return c; },
    get textContent() { return n.kids.map(c => typeof c === "string" ? c : c.textContent).join(""); },
    set textContent(v) { n.kids = v ? [String(v)] : []; } };
  return n;
}
const ids = { detail: node("main") };
const doc = { ...node("#document"), documentElement: node("html"), body: node("body"), head: node("head"),
  createElement: node, createElementNS: (_, t) => node(t), createTextNode: t => String(t),
  getElementById: i => ids[i] || null };
const store = { getItem() { return null; }, setItem() {}, removeItem() {} };
const win = { document: doc, addEventListener() {}, console, localStorage: store, sessionStorage: store,
  matchMedia: () => ({ matches: false, addEventListener() {} }) };
const loc = { search: "?id=" + entry.id, hash: "", pathname: "/image.html", href: "https://bootables.org/image.html" };
win.location = loc;
const fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ entries: [entry] }) });
win.fetch = fetch;
new Function("window", "document", "navigator", "location", "fetch", "localStorage", "sessionStorage", app)(
  win, doc, { userAgent: "X11; Linux x86_64", platform: "" }, loc, fetch, store, store);
win.Bootables.detail();
setTimeout(() => {
  const codes = [];
  (function walk(n) { if (typeof n === "string") return; if (n.tag === "code") codes.push(n.textContent); n.kids.forEach(walk); })(ids.detail);
  console.log(JSON.stringify(codes));
}, 20);
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class VerifyCommand(unittest.TestCase):
    def render_verify_cmd(self, entry):
        out = subprocess.run(["node", "-e", PAGE], input=json.dumps([APP.read_text(), entry]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        cmds = [c for c in json.loads(out.stdout) if c.startswith("cosign verify ")]
        self.assertEqual(len(cmds), 1, out.stdout)
        return cmds[0]

    def run_with_stub_cosign(self, cmd, marker):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            argv_file = tmp / "argv.json"
            stub = tmp / "cosign"
            stub.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                f"open({str(argv_file)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
            )
            stub.chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}:{os.environ.get('PATH', '')}"}
            proc = subprocess.run(["/bin/sh", "-c", cmd], env=env, capture_output=True, text=True, timeout=30)
            argv = json.loads(argv_file.read_text()) if argv_file.exists() else None
            return proc, argv, marker.exists()

    def test_omitted_keyless_issuer_defaults_to_github_actions(self):
        out = subprocess.run(["node", "-e", PAGE], input=json.dumps([APP.read_text(), ENTRY]),
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(f"cosign verify --certificate-oidc-issuer {ISSUER} "
                      f"--certificate-identity-regexp '{IDENTITY}' ghcr.io/o/r:latest", json.loads(out.stdout))

    def test_ordinary_key_command_is_unchanged(self):
        key_url = "https://raw.githubusercontent.com/o/r/main/cosign.pub"
        entry = {**ENTRY, "signature": {"key": key_url}}
        self.assertEqual(self.render_verify_cmd(entry), f"cosign verify --key {key_url} ghcr.io/o/r:latest")

    def _assert_payloads_inert(self, payloads):
        with tempfile.TemporaryDirectory() as tmpdir:
            marker = Path(tmpdir) / "pwned"
            for label, make_case in payloads:
                with self.subTest(label):
                    marker.unlink(missing_ok=True)
                    entry, expected_argv = make_case(marker)
                    cmd = self.render_verify_cmd(entry)
                    proc, argv, created = self.run_with_stub_cosign(cmd, marker)
                    self.assertFalse(created, f"shell payload executed for {label}: {cmd}")
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(argv, expected_argv)

    def test_shell_metacharacters_in_identity_regexp_are_inert(self):
        def case(tmpl):
            def build(marker):
                identity = tmpl.format(marker=marker)
                return (
                    {**ENTRY, "signature": {"keyless": {"identityRegexp": identity}}},
                    ["verify", "--certificate-oidc-issuer", ISSUER,
                     "--certificate-identity-regexp", identity, "ghcr.io/o/r:latest"],
                )
            return build

        self._assert_payloads_inert([
            ("quote_semicolon", case(r"^https://github\.com/o/r/(?:a|';touch {marker};#)$")),
            ("command_sub", case(r"^https://github\.com/o/r/'$(touch {marker})'$")),
            ("backticks", case(r"^https://github\.com/o/r/'`touch {marker}`'$")),
            ("combined", case(r"^https://github\.com/o/r/';$(touch {marker});`touch {marker}`;#$")),
        ])

    def test_shell_metacharacters_in_key_are_inert(self):
        def case(tmpl):
            def build(marker):
                key_url = tmpl.format(marker=marker)
                return (
                    {**ENTRY, "signature": {"key": key_url}},
                    ["verify", "--key", key_url, "ghcr.io/o/r:latest"],
                )
            return build

        self._assert_payloads_inert([
            ("quote_semicolon", case("https://raw.githubusercontent.com/o/r/main/';touch {marker};#/cosign.pub")),
            ("command_sub", case("https://raw.githubusercontent.com/o/r/main/$(touch {marker})/cosign.pub")),
            ("backticks", case("https://raw.githubusercontent.com/o/r/main/`touch {marker}`/cosign.pub")),
            ("combined", case("https://raw.githubusercontent.com/o/r/main/';$(touch {marker});`touch {marker}`;#/cosign.pub")),
        ])

    def test_shell_metacharacters_in_issuer_are_inert(self):
        def case(tmpl):
            def build(marker):
                issuer = tmpl.format(marker=marker)
                return (
                    {**ENTRY, "signature": {"keyless": {"issuer": issuer, "identityRegexp": IDENTITY}}},
                    ["verify", "--certificate-oidc-issuer", issuer,
                     "--certificate-identity-regexp", IDENTITY, "ghcr.io/o/r:latest"],
                )
            return build

        self._assert_payloads_inert([
            ("quote_semicolon", case("https://token.actions.githubusercontent.com/';touch {marker};#")),
            ("command_sub", case("https://token.actions.githubusercontent.com/$(touch {marker})")),
            ("backticks", case("https://token.actions.githubusercontent.com/`touch {marker}`")),
            ("combined", case("https://token.actions.githubusercontent.com/';$(touch {marker});`touch {marker}`;#")),
        ])


if __name__ == "__main__":
    unittest.main()
