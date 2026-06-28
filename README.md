[![Build Status](https://img.shields.io/github/workflow/status/<PLACEHOLDER>/Build%20and%20check/develop)](https://github.com/<PLACEHOLDER>/actions/workflows/ci-coverage.yml)
[![Version](https://img.shields.io/github/v/release/<PLACEHOLDER>?include_prereleases)](https://github.com/<PLACEHOLDER>/releases)
[![Release date](https://img.shields.io/github/release-date/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/releases)
[![Status](https://img.shields.io/badge/status-stable-brightgreen)](https://github.com/<PLACEHOLDER>/tree/develop)
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20Linux%20x86_64%20%7C%20ARM%20Linux%20%7C%20OSX-lightgrey)](https://github.com/<PLACEHOLDER>/releases)
[![Downloads](https://img.shields.io/github/downloads/<PLACEHOLDER>/total?style=social)](https://github.com/<PLACEHOLDER>/releases)
[![Repo size](https://img.shields.io/github/repo-size/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>)
[![Issues](https://img.shields.io/github/issues-raw/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/issues)
[![Open PRs](https://img.shields.io/github/issues-pr/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/pulls)
[![Closed PRs](https://img.shields.io/github/issues-pr-closed/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/pulls)
[![Commits](https://img.shields.io/github/commit-activity/y/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/commits/develop)
[![Contributors](https://img.shields.io/github/contributors/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/graphs/contributors)
[![Last Commit](https://img.shields.io/github/last-commit/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/graphs/commit-activity)
[![License](https://img.shields.io/github/license/<PLACEHOLDER>)](https://github.com/<PLACEHOLDER>/blob/develop/COPYING)
[![Gitter](https://badges.gitter.im/<PLACEHOLDER>/protocol.svg)](https://gitter.im/<PLACEHOLDER>/protocol?utm_source=badge&utm_medium=badge&utm_campaign=pr-badge)

<img width="450" type="image/svg+xml" src="./doc/logo_horizontal_github.svg" />

argentum* integration/staging tree
=====================================

https://<PLACEHOLDER>

For an immediately usable, binary version of the argentum* software, see
https://<PLACEHOLDER>

What is argentum*?
---------------------

argentum\* connects to the argentum\* peer-to-peer network to download and fully
validate blocks and transactions. It also includes a wallet and graphical user
interface, which can be optionally built.

Further information about argentum* is available in the [doc folder](/doc).

## About argentum*

argentum* (ARG) is a proof-of-work cryptocurrency originally launched in 2013. It
uses multiple independent mining algorithms and supports merge-mining (AuxPoW),
and is now re-based on modern Bitcoin Core (by way of DigiByte Core v8.26.2).

## argentum* FAQ

**Launch**: 2013

**Ticker Symbol**: ARG

**Blockchain Type**: Public, decentralized, UTXO-based, multi-algorithm proof-of-work

**Genesis headline**: "Edward Snowden says he's behind NSA leaks - CNN - June 10 2013"

**Maximum money supply**: 64,000,000 ARG

**Block reward**: 3 ARG (since block 1,825,000)

**Block target**: 45 seconds

**Mining algorithms**: Six independent algorithms — SHA256D, Scrypt, Lyra2RE2,
Groestl, Argon2d and Yescrypt. The default mining algorithm is Scrypt.

**Merge-mining (AuxPoW)**: Supported on the SHA256D and Scrypt algorithms.

Mining is spread across six independent algorithms, so no single class of mining
hardware controls block production.

License
-------

argentum* is released under the terms of the MIT license. See [COPYING](COPYING) for more
information or see https://opensource.org/licenses/MIT.

Development Process
-------------------

The `master` branch is regularly built (see `doc/build-*.md` for instructions) and tested, but it is not guaranteed to be
completely stable. [Tags](https://github.com/<PLACEHOLDER>) are created
regularly from release branches to indicate new official, stable release versions of argentum*.

The https://github.com/<PLACEHOLDER> repository is used exclusively for the
development of the GUI. Its master branch is identical in all monotree
repositories. Release branches and tags do not exist, so please do not fork
that repository unless it is for development reasons.

The contribution workflow is described in [CONTRIBUTING.md](CONTRIBUTING.md)
and useful hints for developers can be found in [doc/developer-notes.md](doc/developer-notes.md).

Testing
-------

Testing and code review is the bottleneck for development; we get more pull
requests than we can review and test on short notice. Please be patient and help out by testing
other people's pull requests, and remember this is a security-critical project where any mistake might cost people
lots of money.

### Automated Testing

Developers are strongly encouraged to write [unit tests](src/test/README.md) for new code, and to
submit new unit tests for old code. Unit tests can be compiled and run
(assuming they weren't disabled in configure) with: `make check`. Further details on running
and extending unit tests can be found in [/src/test/README.md](/src/test/README.md).

There are also [regression and integration tests](/test), written
in Python.
These tests can be run (if the [test dependencies](/test) are installed) with: `test/functional/test_runner.py`

The CI (Continuous Integration) systems make sure that every pull request is built for Windows, Linux, and macOS,
and that unit/sanity tests are run automatically.

### Manual Quality Assurance (QA) Testing

Changes should be tested by somebody other than the developer who wrote the
code. This is especially important for large or high-risk changes. It is useful
to add a test plan to the pull request description if testing the changes is
not straightforward.

Translations
------------

Changes to translations as well as new translations can be submitted to
[argentum*'s Transifex page](https://<PLACEHOLDER>).

Translations are periodically pulled from Transifex and merged into the git repository. See the
[translation process](doc/translation_process.md) for details on how this works.

**Important**: We do not accept translation changes as GitHub pull requests because the next
pull from Transifex would automatically overwrite them again.
