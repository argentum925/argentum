#!/usr/bin/env python3
# Copyright (c) 2020-2021 The DigiByte Core developers
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Script for verifying argentum release binaries.

arg: rewritten for argentum, which signs its releases with an SSH key. The script this replaces
checked PGP signatures and downloaded DigiByte releases.

An argentum release has a file SHA256SUMS with the checksum of every release file, and a file
SHA256SUMS.sig with a maintainer's SSH signature of that list. This script checks the signature
against the maintainer keys in contrib/builder-keys/allowed_signers, and then checks the release
files against the list. It needs ssh-keygen, which is part of OpenSSH.

The script returns 0 if everything passes the checks. It returns 1 if the signature, the list or a
file is not good. If another error occurs the return value is >= 2.

Logging output goes to stderr and final binary verification data goes to stdout.

JSON output can be obtained by setting env BINVERIFY_JSON=1.
"""
import argparse
import enum
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import typing as t
import urllib.error
import urllib.request
from hashlib import sha256
from pathlib import Path

RELEASES_URL = "https://github.com/argentum925/argentum/releases/download"
ALLOWED_SIGNERS = Path(__file__).resolve().parents[1] / "builder-keys" / "allowed_signers"
SSH_KEYGEN = "ssh-keygen"
SUMS_FILENAME = "SHA256SUMS"
SIGNATURE_SUFFIX = ".sig"
# The namespace given to "ssh-keygen -Y sign" for a file. Commit signatures use another one, "git".
SIGNATURE_NAMESPACE = "file"
# Listed in SHA256SUMS but left out of a published release on purpose (doc/release-process.md).
UNPUBLISHED_FRAGMENT = "-debug"
DOWNLOAD_TIMEOUT = 60  # seconds without any data


class ReturnCode(enum.IntEnum):
    SUCCESS = 0
    INTEGRITY_FAILURE = 1
    FILE_GET_FAILED = 4
    NOT_COMPLETE = 5
    NO_BINARIES_MATCH = 7
    BINARY_DOWNLOAD_FAILED = 10
    BAD_VERSION = 11
    NO_SSH_KEYGEN = 12


class VerifyError(Exception):
    def __init__(self, code: ReturnCode, message: str):
        super().__init__(message)
        self.code = code


log = logging.getLogger(__name__)

VERSION_FORMAT = "<major>.<minor>[.<patch>][-rc<N>][-<platform>]"
VERSION_EXAMPLE = "5.26.2 or 5.26.2-x86_64-linux-gnu"


def bool_from_env(key: str) -> bool:
    raw = os.environ.get(key, "0").lower()
    if raw in ("1", "true"):
        return True
    if raw in ("0", "false"):
        return False
    raise ValueError(f"Unrecognized environment value {key}={raw!r}")


def parse_version_string(version_str: str) -> t.Tuple[str, str]:
    """Split "<version>[-rcN][-platform]" into the version, with its -rcN, and the platform."""
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+){1,2}(?:-rc[0-9]+)?)(?:-([A-Za-z0-9_-]+))?", version_str)
    if not match:
        raise VerifyError(
            ReturnCode.BAD_VERSION,
            f"unable to parse version; expected format is {VERSION_FORMAT}, e.g. {VERSION_EXAMPLE}")
    return match[1], match[2] or ""


def download(url: str, path: Path) -> bool:
    """Save a file. Returns False if the server says that it does not exist."""
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as response, open(path, "wb") as file:
            shutil.copyfileobj(response, file)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise
    log.info(f"got file {url}")
    return True


def run_ssh_keygen(args: t.List[str], data: bytes) -> t.Tuple[bool, str]:
    try:
        result = subprocess.run([SSH_KEYGEN, *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        raise VerifyError(ReturnCode.NO_SSH_KEYGEN, "ssh-keygen was not found; install OpenSSH 8.2 or later")
    return result.returncode == 0, result.stdout.decode("utf8", "replace").strip()


def verify_signature(sums: bytes, signature: Path, allowed_signers: Path) -> str:
    """Check the signature of the checksum list. Returns the name of the maintainer who signed it."""
    if not allowed_signers.is_file():
        raise VerifyError(ReturnCode.FILE_GET_FAILED, f"no file with trusted keys at {allowed_signers}")

    found, output = run_ssh_keygen(
        ["-Y", "find-principals", "-s", str(signature), "-f", str(allowed_signers)], sums)
    if not found or not output:
        raise VerifyError(
            ReturnCode.INTEGRITY_FAILURE,
            f"the signature was not made with a key in {allowed_signers}\nssh-keygen output: {output}")
    signer = output.splitlines()[0]

    good, output = run_ssh_keygen(
        ["-Y", "verify", "-f", str(allowed_signers), "-I", signer, "-n", SIGNATURE_NAMESPACE, "-s", str(signature)], sums)
    if not good:
        raise VerifyError(ReturnCode.INTEGRITY_FAILURE, f"BAD SIGNATURE\nssh-keygen output: {output}")
    log.info(f"GOOD SIGNATURE: {output}")
    return signer


def parse_sums(sums: bytes) -> t.Dict[str, str]:
    """Get the checksum of every file in the list. A line of any other form makes the whole list bad."""
    hashes = {}
    for line in sums.decode("utf8", "replace").splitlines():
        if not line.strip():
            continue
        # File names are used as local paths, so none may hold a path separator or start with a dot.
        match = re.fullmatch(r"([0-9a-f]{64}) [ *]([A-Za-z0-9_+-][A-Za-z0-9._+-]*)", line)
        if not match:
            raise VerifyError(ReturnCode.INTEGRITY_FAILURE, f"unexpected line in the checksum list: {line!r}")
        hashes[match[2]] = match[1]
    if not hashes:
        raise VerifyError(ReturnCode.INTEGRITY_FAILURE, "the checksum list is empty")
    return hashes


def check_hashes(files: t.List[t.Tuple[str, Path, str]]) -> t.Dict[str, str]:
    """Check (name, path, expected checksum) for every file. Returns the checksums by name."""
    verified = {}
    bad = []
    for name, path, expected in files:
        digest = sha256()
        with open(path, "rb") as file:
            for chunk in iter(lambda: file.read(1 << 20), b""):
                digest.update(chunk)
        if digest.hexdigest() == expected:
            verified[name] = expected
        else:
            bad.append(name)
    if bad:
        raise VerifyError(ReturnCode.INTEGRITY_FAILURE, "Hashes don't match.\nOffending files:\n" + "\n".join(bad))
    if not verified:
        raise VerifyError(ReturnCode.NO_BINARIES_MATCH, "none of the listed files were found, so nothing was verified")
    return verified


def print_result(args: argparse.Namespace, signer: str, verified: t.Dict[str, str], missing: t.List[str]) -> None:
    if args.json:
        print(json.dumps({
            "signed_by": signer,
            "verified_binaries": verified,
            "missing_binaries": missing,
        }, indent=2))
        return
    for name in verified:
        print(f"VERIFIED: {name}")
    for name in missing:
        print(f"MISSING: {name}")


def verify_published(args: argparse.Namespace, folder: Path) -> None:
    version, platform = parse_version_string(args.version)
    url = f"{RELEASES_URL}/v{version}"
    sums_path = folder / SUMS_FILENAME
    signature_path = folder / (SUMS_FILENAME + SIGNATURE_SUFFIX)
    for path in (sums_path, signature_path):
        if not download(f"{url}/{path.name}", path):
            raise VerifyError(ReturnCode.FILE_GET_FAILED, f"there is no file {url}/{path.name}")

    sums = sums_path.read_bytes()
    signer = verify_signature(sums, signature_path, args.allowed_signers)
    hashes = parse_sums(sums)

    # The signature does not say which release it is for. The file names do: without this check an
    # older signed list, or that of a release candidate, could be passed off as this version.
    own_name = re.compile(rf"argentum-{re.escape(version)}(?!-rc[0-9])(?:-|\.[a-z])")
    for name in hashes:
        if not own_name.match(name):
            raise VerifyError(ReturnCode.INTEGRITY_FAILURE, f"the checksum list is not for version {version}: it has {name}")

    wanted = [name for name in hashes if platform in name and UNPUBLISHED_FRAGMENT not in name]
    if not wanted:
        raise VerifyError(ReturnCode.NO_BINARIES_MATCH, "no files matched the platform specified")

    files = []
    missing = []
    for name in wanted:
        log.info(f"downloading {name} to {folder}")
        try:
            found = download(f"{url}/{name}", folder / name)
        except OSError as e:
            raise VerifyError(ReturnCode.BINARY_DOWNLOAD_FAILED, f"failed to download {name}: {e}")
        if found:
            files.append((name, folder / name, hashes[name]))
        else:
            log.warning(f"{name} is in the checksum list but not in the release")
            missing.append(name)

    print_result(args, signer, check_hashes(files), missing)


def verify_published_handler(args: argparse.Namespace) -> None:
    folder = Path(tempfile.mkdtemp(prefix="argentum_verify_binaries."))
    keep = False
    try:
        verify_published(args, folder)
        keep = not args.cleanup
    finally:
        if keep:
            log.info(f"the files are in {folder}")
        else:
            shutil.rmtree(folder)


def check_complete(sums_file: Path, signature: Path, hashes: t.Dict[str, str]) -> None:
    """Check that the folder holds every file of the release, and no other file."""
    expected = {name for name in hashes if UNPUBLISHED_FRAGMENT not in name} | {sums_file.name, signature.name}
    present = {path.name for path in sums_file.parent.iterdir()}
    problems = [f"left out: {name}" for name in sorted(expected - present)]
    problems += [f"does not belong in the release: {name}" for name in sorted(present - expected)]
    if problems:
        raise VerifyError(ReturnCode.NOT_COMPLETE, "this folder is not ready to publish\n" + "\n".join(problems))


def verify_binaries_handler(args: argparse.Namespace) -> None:
    if args.complete and args.binary:
        raise VerifyError(ReturnCode.NOT_COMPLETE, "--complete checks a whole folder, so do not name any files")
    signature_path = args.sums_sig_file or Path(str(args.sums_file) + SIGNATURE_SUFFIX)
    if not signature_path.is_file():
        raise VerifyError(ReturnCode.FILE_GET_FAILED, f"there is no signature file {signature_path}")
    sums = args.sums_file.read_bytes()
    signer = verify_signature(sums, signature_path, args.allowed_signers)
    hashes = parse_sums(sums)

    files = []
    missing = []
    if args.binary:
        for path in args.binary:
            if path.name not in hashes:
                raise VerifyError(ReturnCode.NO_BINARIES_MATCH, f"{path.name} is not in {args.sums_file}")
            files.append((str(path), path, hashes[path.name]))
    else:
        log.info(f"No binaries specified, looking for the files next to {args.sums_file}")
        for name, expected in hashes.items():
            path = args.sums_file.parent / name
            if path.exists():
                files.append((name, path, expected))
            else:
                missing.append(name)

    verified = check_hashes(files)
    if args.complete:
        check_complete(args.sums_file, signature_path, hashes)
        missing = []  # only the files that a release leaves out on purpose
    print_result(args, signer, verified, missing)


def main(argv: t.Optional[t.List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('-q', '--quiet', action='store_true', default=bool_from_env('BINVERIFY_QUIET'))
    parser.add_argument(
        '--allowed-signers', type=Path, default=ALLOWED_SIGNERS,
        help='file with the trusted SSH keys (default: contrib/builder-keys/allowed_signers)',
    )
    parser.add_argument(
        '--json', action='store_true', default=bool_from_env('BINVERIFY_JSON'),
        help='If set, output the result as JSON',
    )

    subparsers = parser.add_subparsers(title="Commands", required=True, dest="command")

    pub_parser = subparsers.add_parser("pub", help="Download and verify a published release.")
    pub_parser.set_defaults(func=verify_published_handler)
    pub_parser.add_argument(
        'version', help=f'version of the argentum release to download; of the format {VERSION_FORMAT}. Example: {VERSION_EXAMPLE}')
    pub_parser.add_argument(
        '--cleanup', action='store_true', default=bool_from_env('BINVERIFY_CLEANUP'),
        help='if specified, clean up files afterwards')

    bin_parser = subparsers.add_parser("bin", help="Verify local binaries.")
    bin_parser.set_defaults(func=verify_binaries_handler)
    bin_parser.add_argument(
        "--sums-sig-file", "-s", type=Path, help="Path to the signature file (default: the SHA256SUMS path with .sig added)")
    bin_parser.add_argument(
        "--complete", action="store_true",
        help="for a folder that is about to be published: fail if a release file is left out, or if another file is there")
    bin_parser.add_argument("sums_file", type=Path, help="Path to the SHA256SUMS file to verify")
    bin_parser.add_argument(
        "binary", nargs="*", type=Path,
        help="Path to a binary distribution file to verify. Can be specified multiple times for multiple files to verify.")

    args = parser.parse_args(argv)
    logging.basicConfig(format="[%(levelname)s] %(message)s", stream=sys.stderr, force=True)
    log.setLevel(logging.WARNING if args.quiet else logging.INFO)

    try:
        args.func(args)
    except VerifyError as e:
        log.error(str(e))
        return e.code
    except OSError as e:
        log.error(str(e))
        return ReturnCode.FILE_GET_FAILED
    return ReturnCode.SUCCESS


if __name__ == '__main__':
    sys.exit(main())
