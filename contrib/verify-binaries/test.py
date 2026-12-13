#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Tests for verify.py.

The tests make their own SSH keys and serve a made-up release from this computer, so they need no
network. With --network, the script also checks one file of the real v5.26.2 release.
"""
import contextlib
import functools
import http.server
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from hashlib import sha256
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify  # noqa: E402

LINUX = "argentum-9.1.0-x86_64-linux-gnu.tar.gz"
SETUP = "argentum-9.1.0-win64-setup-unsigned.exe"
DEBUG = "argentum-9.1.0-x86_64-linux-gnu-debug.tar.gz"
SOURCE = "argentum-9.1.0.tar.gz"


class Handler(http.server.SimpleHTTPRequestHandler):
    broken = ""

    def do_GET(self):
        if self.broken and self.path.endswith(self.broken):
            self.send_error(500)
        else:
            super().do_GET()

    def log_message(self, *args):
        pass


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="argentum-verify-test-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.signers = self.dir / "allowed_signers"
        self.key = self.make_key("maintainer")
        self.other_key = self.make_key("stranger")
        self.signers.write_text(f"maintainer {self.public(self.key)}\n", encoding="utf8")

        self.site = self.dir / "site"
        self.release = self.make_release("9.1.0", [LINUX, SETUP])

        handler = functools.partial(Handler, directory=str(self.site))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(setattr, Handler, "broken", "")

        self.addCleanup(setattr, verify, "RELEASES_URL", verify.RELEASES_URL)
        verify.RELEASES_URL = f"http://127.0.0.1:{server.server_port}"
        # The script's own download folders go inside this test's folder.
        self.addCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
        self.downloads = self.dir / "downloads"
        self.downloads.mkdir()
        tempfile.tempdir = str(self.downloads)

    def make_key(self, name):
        path = self.dir / name
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(path)], check=True)
        return path

    def public(self, key):
        return key.with_suffix(".pub").read_text(encoding="utf8").strip()

    def sign(self, sums, key, namespace="file"):
        sums.with_name("SHA256SUMS.sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", namespace, str(sums)],
                       check=True, stderr=subprocess.DEVNULL)

    def make_release(self, version, names, *, unpublished=()):
        folder = self.site / f"v{version}"
        folder.mkdir(parents=True)
        lines = []
        for name in [*names, *unpublished]:
            data = f"contents of {name}\n".encode()
            lines.append(f"{sha256(data).hexdigest()}  {name}\n")
            if name not in unpublished:
                (folder / name).write_bytes(data)
        self.write_sums(folder, "".join(lines))
        return folder

    def write_sums(self, folder, text):
        (folder / "SHA256SUMS").write_text(text, encoding="utf8")
        self.sign(folder / "SHA256SUMS", self.key)

    def run_verify(self, *args):
        """Run the script with a trusted key file; give its exit code and what it printed."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = verify.main(["--allowed-signers", str(self.signers), *map(str, args)])
        self.log = err.getvalue()
        return int(code), out.getvalue()

    def assert_refused(self, expected_code, *args):
        code, out = self.run_verify(*args)
        self.assertEqual(code, expected_code, self.log)
        self.assertNotIn("VERIFIED", out)
        self.assertEqual(list(self.downloads.iterdir()), [], "a refused download was left behind")

    # A published release

    def test_good_release(self):
        code, out = self.run_verify("pub", "9.1.0")
        self.assertEqual(code, 0, self.log)
        self.assertEqual(out, f"VERIFIED: {LINUX}\nVERIFIED: {SETUP}\n")
        folder, = self.downloads.iterdir()
        self.assertTrue((folder / SETUP).exists())

    def test_release_candidate(self):
        name = "argentum-9.2.0-rc1-win64.zip"
        self.make_release("9.2.0-rc1", [name])
        self.assertEqual(self.run_verify("pub", "9.2.0-rc1-win64"), (0, f"VERIFIED: {name}\n"))

    def test_platform(self):
        self.assert_refused(7, "pub", "9.1.0-riscv64")
        self.assertEqual(self.run_verify("pub", "9.1.0-x86_64-linux-gnu"), (0, f"VERIFIED: {LINUX}\n"))

    def test_cleanup(self):
        self.assertEqual(self.run_verify("pub", "--cleanup", "9.1.0")[0], 0)
        self.assertEqual(list(self.downloads.iterdir()), [])

    def test_json(self):
        code, out = self.run_verify("--json", "pub", "9.1.0")
        self.assertEqual(code, 0, self.log)
        result = json.loads(out)
        self.assertEqual(result["signed_by"], "maintainer")
        self.assertEqual(sorted(result["verified_binaries"]), sorted([LINUX, SETUP]))
        self.assertEqual(result["missing_binaries"], [])

    def test_files_that_are_not_published(self):
        """Debug files are left out of a release on purpose. Any other absent file is reported."""
        shutil.rmtree(self.release)
        self.make_release("9.1.0", [LINUX], unpublished=[DEBUG, SOURCE])
        self.assertEqual(self.run_verify("pub", "9.1.0"), (0, f"VERIFIED: {LINUX}\nMISSING: {SOURCE}\n"))

    def test_nothing_published(self):
        shutil.rmtree(self.release)
        self.make_release("9.1.0", [], unpublished=[SOURCE])
        code, out = self.run_verify("pub", "9.1.0")
        self.assertEqual(code, 7)
        self.assertNotIn("VERIFIED", out)

    def test_altered_file(self):
        (self.release / SETUP).write_bytes(b"something else")
        self.assert_refused(1, "pub", "9.1.0")

    def test_altered_checksum_list(self):
        sums = self.release / "SHA256SUMS"
        sums.write_text(sums.read_text(encoding="utf8").replace("0", "1"), encoding="utf8")
        self.assert_refused(1, "pub", "9.1.0")

    def test_unknown_signer(self):
        self.sign(self.release / "SHA256SUMS", self.other_key)
        self.assert_refused(1, "pub", "9.1.0")

    def test_signature_made_for_another_purpose(self):
        """The same key signs commits (namespace "git"). Such a signature must not pass for a release."""
        self.sign(self.release / "SHA256SUMS", self.key, namespace="git")
        self.assert_refused(1, "pub", "9.1.0")

    def test_garbage_signature(self):
        (self.release / "SHA256SUMS.sig").write_text("not a signature\n", encoding="utf8")
        self.assert_refused(1, "pub", "9.1.0")

    def test_missing_signature_or_list(self):
        for name in ("SHA256SUMS.sig", "SHA256SUMS"):
            (self.release / name).unlink()
            self.assert_refused(4, "pub", "9.1.0")

    def test_older_release_under_a_newer_version(self):
        """An older, correctly signed list must not pass for the version that was asked for."""
        for version in ("9.3.0", "9.1", "9.1.0-rc1"):
            shutil.copytree(self.release, self.site / f"v{version}")
            self.assert_refused(1, "pub", version)

    def test_release_candidate_under_the_final_version(self):
        self.make_release("9.2.0-rc1", ["argentum-9.2.0-rc1-win64.zip"]).rename(self.site / "v9.2.0")
        self.assert_refused(1, "pub", "9.2.0")

    def test_unsafe_lines_in_signed_list(self):
        good_list = (self.release / "SHA256SUMS").read_text(encoding="utf8")
        good = "0" * 64
        for line in (f"{good}  ../argentum-9.1.0-evil", f"{good}  /argentum-9.1.0-evil", f"{good}  argentum-9.1.0-a b",
                     f"{good[:-1]}  argentum-9.1.0-short", good, "argentum-9.1.0-x", f"{good}  .."):
            with self.subTest(line=line):
                self.write_sums(self.release, f"{good_list}{line}\n")
                self.assert_refused(1, "pub", "9.1.0")

    def test_empty_signed_list(self):
        self.write_sums(self.release, "\n")
        self.assert_refused(1, "pub", "9.1.0")

    def test_failed_download(self):
        """A server fault is an error, not a file that is missing from the release."""
        Handler.broken = SETUP
        self.assert_refused(10, "pub", "9.1.0")

    def test_bad_version(self):
        self.assert_refused(4, "pub", "0.32")
        for version in ("0.32.awefa.12f9h", "9.1.0/../v9.1.0", "v9.1.0", "", "9.1.0-"):
            with self.subTest(version=version):
                self.assert_refused(11, "pub", version)

    # Files on this computer

    def test_local_files(self):
        sums = self.release / "SHA256SUMS"
        code, out = self.run_verify("bin", sums)
        self.assertEqual((code, out.count("VERIFIED"), out.count("MISSING")), (0, 2, 0), self.log)
        code, out = self.run_verify("bin", sums, self.release / SETUP)
        self.assertEqual((code, out), (0, f"VERIFIED: {self.release / SETUP}\n"))

    def test_local_signature_option(self):
        sums = self.release / "SHA256SUMS"
        moved = self.dir / "moved.sig"
        shutil.move(self.release / "SHA256SUMS.sig", moved)
        self.assert_refused(4, "bin", sums)
        self.assertEqual(self.run_verify("bin", "--sums-sig-file", moved, sums)[0], 0)

    def test_local_altered_file(self):
        (self.release / LINUX).write_bytes(b"something else")
        self.assert_refused(1, "bin", self.release / "SHA256SUMS")
        self.assert_refused(1, "bin", self.release / "SHA256SUMS", self.release / LINUX)

    def test_local_bad_signature(self):
        self.sign(self.release / "SHA256SUMS", self.other_key)
        self.assert_refused(1, "bin", self.release / "SHA256SUMS")

    def test_local_files_absent(self):
        sums = self.release / "SHA256SUMS"
        (self.release / LINUX).unlink()
        code, out = self.run_verify("bin", sums)
        self.assertEqual(code, 0, self.log)
        self.assertIn(f"MISSING: {LINUX}", out)
        # A file that was named must be there, and at least one file must have been checked.
        self.assert_refused(4, "bin", sums, self.release / LINUX)
        (self.release / SETUP).unlink()
        code, out = self.run_verify("bin", sums)
        self.assertEqual(code, 7)
        self.assertNotIn("VERIFIED", out)

    def test_local_file_not_in_list(self):
        extra = self.release / "argentum-9.1.0-win64"
        extra.write_bytes(b"x")
        self.assert_refused(7, "bin", self.release / "SHA256SUMS", self.release / LINUX, extra)

    # A folder that is about to be published

    def make_folder_to_publish(self):
        shutil.rmtree(self.release)
        return self.make_release("9.1.0", [LINUX, SETUP, SOURCE], unpublished=[DEBUG])

    def test_complete_folder(self):
        folder = self.make_folder_to_publish()
        code, out = self.run_verify("bin", "--complete", folder / "SHA256SUMS")
        self.assertEqual(code, 0, self.log)
        self.assertEqual((out.count("VERIFIED"), out.count("MISSING")), (3, 0))

    def test_folder_with_a_file_left_out(self):
        for name in (LINUX, SETUP, SOURCE):
            with self.subTest(name=name):
                folder = self.make_folder_to_publish()
                (folder / name).unlink()
                self.assert_refused(5, "bin", "--complete", folder / "SHA256SUMS")
                self.assertIn(name, self.log)
                self.assertNotIn(DEBUG, self.log)

    def test_folder_with_a_file_that_does_not_belong(self):
        """A file that is not in the signed list, or one that a release leaves out on purpose."""
        for name in ("argentum-9.0.0-win64.zip", "notes.txt", DEBUG):
            with self.subTest(name=name):
                folder = self.make_folder_to_publish()
                (folder / name).write_text(f"contents of {name}\n", encoding="utf8")
                self.assert_refused(5, "bin", "--complete", folder / "SHA256SUMS")
                self.assertIn(name, self.log)

    def test_complete_folder_with_an_altered_file(self):
        folder = self.make_folder_to_publish()
        (folder / SOURCE).write_bytes(b"something else")
        self.assert_refused(1, "bin", "--complete", folder / "SHA256SUMS")

    def test_complete_takes_no_file_names(self):
        folder = self.make_folder_to_publish()
        self.assert_refused(5, "bin", "--complete", folder / "SHA256SUMS", folder / LINUX)

    # The tool and the key file

    def test_no_ssh_keygen(self):
        self.addCleanup(setattr, verify, "SSH_KEYGEN", verify.SSH_KEYGEN)
        verify.SSH_KEYGEN = "no-such-ssh-keygen"
        self.assert_refused(12, "pub", "9.1.0")

    def test_no_key_file(self):
        self.signers.unlink()
        self.assert_refused(4, "pub", "9.1.0")

    def test_default_key_file(self):
        """Without an option, the script trusts the keys in contrib/builder-keys, and only those."""
        self.assertEqual(verify.ALLOWED_SIGNERS, Path(__file__).resolve().parents[1] / "builder-keys" / "allowed_signers")
        self.assertTrue(verify.ALLOWED_SIGNERS.is_file())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(verify.main(["pub", "9.1.0"]), 1)


class RealReleaseTest(unittest.TestCase):
    def test_published_release(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = verify.main(["--json", "pub", "--cleanup", "5.26.2-win64-setup"])
        self.assertEqual(code, 0)
        verified = json.loads(out.getvalue())["verified_binaries"]
        self.assertEqual(list(verified), ["argentum-5.26.2-win64-setup-unsigned.exe"])


if __name__ == "__main__":
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(VerifyTest)
    if "--network" in sys.argv[1:]:
        tests.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(RealReleaseTest))
    sys.exit(not unittest.TextTestRunner(verbosity=1).run(tests).wasSuccessful())
