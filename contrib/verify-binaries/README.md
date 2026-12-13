### Verify Binaries

`verify.py` checks that argentum release files are genuine.

Every argentum release has a file `SHA256SUMS` with the checksum of each release file, and a file
`SHA256SUMS.sig` with a maintainer's SSH signature of that list. The script checks the signature against
the keys in [contrib/builder-keys/allowed_signers](/contrib/builder-keys/allowed_signers), and then checks
the release files against the list.

It needs Python 3 and `ssh-keygen`, which is part of OpenSSH (8.2 or later).

The script trusts the key file in your copy of this repository, so get the repository from a source you trust.
To do the same check by hand, see [contrib/builder-keys/README.md](/contrib/builder-keys/README.md).

#### Usage

Download a release and verify it:

```sh
./contrib/verify-binaries/verify.py pub 5.26.2
```

The script prints `VERIFIED` for each file that passes, and says which folder the files are in. It prints
`MISSING` for a file that is in the checksum list but not in the release. Files with debug symbols are never
part of a release, so it skips those. If the signature, the list or any file is not good, it deletes what it
downloaded.

Download only the files for one platform, by adding a part of the file name:

```sh
./contrib/verify-binaries/verify.py pub 5.26.2-win64
./contrib/verify-binaries/verify.py pub 5.26.2-x86_64-linux-gnu
```

Verify a release, but do not keep the downloaded files:

```sh
./contrib/verify-binaries/verify.py pub --cleanup 5.26.2
```

Verify files that you already have. `SHA256SUMS.sig` must be in the same folder as `SHA256SUMS`:

```sh
./contrib/verify-binaries/verify.py bin ~/Downloads/SHA256SUMS \
    ~/Downloads/argentum-5.26.2-x86_64-linux-gnu.tar.gz
```

Without file names, `bin` checks every listed file that it finds next to `SHA256SUMS`.

Check a folder before you publish it as a release. This fails if a release file is left out, or if the folder
holds a file that does not belong in the release:

```sh
./contrib/verify-binaries/verify.py bin --complete <folder>/SHA256SUMS
```

Get the result as JSON:

```sh
./contrib/verify-binaries/verify.py --json pub 5.26.2
```

The script returns 0 if everything passes the checks. It returns 1 if the signature, the list or a file is not
good. Any other number is another error, such as a failed download.

#### Tests

```sh
./contrib/verify-binaries/test.py
```

The tests need no network. With `--network` they also check one file of the real v5.26.2 release.
