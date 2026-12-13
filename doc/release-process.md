> ⚠️ **Parts of this process are not yet available for argentum.** The steps below have been reviewed
> and adjusted for argentum's actual infrastructure: there is no translation platform, binaries are
> published as GitHub releases, and **code signing is not yet possible** (see
> [Codesigning](#codesigning)). Version numbers and dependency details have not been re-verified
> line by line.

Release Process
====================

## Branch updates

### Before every release candidate

* Update release candidate version in `configure.ac` (`CLIENT_VERSION_RC`).
* Update manpages (after rebuilding the binaries), see [gen-manpages.py](https://github.com/argentum925/argentum/blob/master/contrib/devtools/README.md#gen-manpagespy).
* Update argentum.conf and commit, see [gen-argentum-conf.sh](https://github.com/argentum925/argentum/blob/master/contrib/devtools/README.md#gen-argentum-confsh).

### Before every major and minor release

* Update [bips.md](bips.md) to account for changes since the last release.
* Update version in `configure.ac` (don't forget to set `CLIENT_VERSION_RC` to `0`).
* Update manpages (see previous section)
* Write release notes (see "Write the release notes" below).

### Before every major release

* On both the master branch and the new release branch:
  - update `CLIENT_VERSION_MAJOR` in [`configure.ac`](../configure.ac)
* On the new release branch in [`configure.ac`](../configure.ac):
  - set `CLIENT_VERSION_MINOR` to `0`
  - set `CLIENT_VERSION_BUILD` to `0`
  - set `CLIENT_VERSION_IS_RELEASE` to `true`

#### Before branch-off

* Update hardcoded [seeds](/contrib/seeds/README.md), see [this pull request](https://github.com/bitcoin/bitcoin/pull/27488) for an example.
* Update the following variables in [`src/kernel/chainparams.cpp`](/src/kernel/chainparams.cpp) for mainnet and testnet (argentum ships no signet network; leave the signet values unchanged):
  - `m_assumed_blockchain_size` and `m_assumed_chain_state_size` with the current size plus some overhead (see
    [this](#how-to-calculate-assumed-blockchain-and-chain-state-size) for information on how to calculate them).
  - The following updates should be reviewed with `reindex-chainstate` and `assumevalid=0` to catch any defect
    that causes rejection of blocks in the past history.
  - `chainTxData` with statistics about the transaction count and rate. Use the output of the `getchaintxstats` RPC with an
    `nBlocks` of 4096 (about 2 days at 45-second blocks) and a `bestblockhash` of RPC `getbestblockhash`; see
    [this pull request](https://github.com/bitcoin/bitcoin/pull/28591) for an example. Reviewers can verify the results by running
    `getchaintxstats <window_block_count> <window_final_block_hash>` with the `window_block_count` and `window_final_block_hash` from your output.
  - `defaultAssumeValid` with the output of RPC `getblockhash` using the `height` of `window_final_block_height` above
    (and update the block height comment with that height), taking into account the following:
    - On mainnet, the selected value must not be orphaned, so it may be useful to set the height two blocks back from the tip.
    - Testnet should be set with a height some tens of thousands back from the tip, due to reorgs there.
  - `nMinimumChainWork`: not on argentum. Mainnet and testnet keep it at 0 by design (see the comment above it in `chainparams.cpp`).
* Consider updating the headers synchronization tuning parameters to account for the chainparams updates.
  The optimal values change very slowly, so this isn't strictly necessary every release, but doing so doesn't hurt.
  - Update configuration variables in [`contrib/devtools/headerssync-params.py`](/contrib/devtools/headerssync-params.py):
    - Set `TIME` to the software's expected supported lifetime -- after this time, its ability to defend against a high bandwidth timewarp attacker will begin to degrade.
    - Set `MINCHAINWORK_HEADERS` to the height used for the `nMinimumChainWork` calculation above. **Not on argentum** -- its mainnet `nMinimumChainWork` is zero; follow the comment above `MINCHAINWORK_HEADERS` in the script instead.
    - Check that the other variables still look reasonable.
  - Run the script. It works fine in CPython, but PyPy is much faster (seconds instead of minutes): `pypy3 contrib/devtools/headerssync-params.py`.
  - Paste the output defining `HEADER_COMMITMENT_PERIOD` and `REDOWNLOAD_BUFFER_SIZE` into the top of [`src/headerssync.cpp`](/src/headerssync.cpp).

#### After branch-off (on the major release branch)

- Update the versions.
- Create a pinned meta-issue for testing the release candidate (see [this issue](https://github.com/bitcoin/bitcoin/issues/27621) for an example) and provide a link to it in the release announcements where useful.
- Prune inputs from the fuzzing seed corpus: **not set up yet** -- argentum has no
  `argentum925/qa-assets`; see [fuzzing.md](fuzzing.md#fuzzing-corpora).

#### Before final release

- Finalise the release notes on the release branch.
- Ensure the "Needs release note" label is removed from all relevant pull requests and issues.

#### Tagging a release (candidate)

To tag the version (or release candidate) in git, use the `make-tag.py` script from [bitcoin-maintainer-tools](https://github.com/bitcoin-core/bitcoin-maintainer-tools). From the root of the repository run:

    ../bitcoin-maintainer-tools/make-tag.py v(new version, e.g. 5.26.2)

This will perform a few last-minute consistency checks in the build system files, and if they pass, create a signed tag.

## Building

### First time / New builders

Install Guix using one of the installation methods detailed in
[contrib/guix/INSTALL.md](/contrib/guix/INSTALL.md).

Check out the source code in the following directory hierarchy.

    cd /path/to/your/toplevel/build
    git clone https://github.com/argentum925/guix.sigs.git
    git clone https://github.com/argentum925/argentum-detached-sigs.git
    git clone https://github.com/argentum925/argentum.git

`guix.sigs` and `argentum-detached-sigs` do not exist yet (see [Codesigning](#codesigning)), so for now
clone only `argentum`.

### Write the release notes

Edit the release notes directly on the release branch (`doc/release-notes.md`).

Generate list of authors:

    git log --format='- %aN' v(current version, e.g. 5.26.2)..v(new version, e.g. 5.26.3) | grep -v 'merge-script' | sort -fiu

### Setup and perform Guix builds

Checkout the argentum version you'd like to build:

```sh
pushd ./argentum
SIGNER='(your builder key, ie bluematt, sipa, etc)'
VERSION='(new version without v-prefix, e.g. 5.26.2)'
git fetch origin "v${VERSION}"
git checkout "v${VERSION}"
popd
```

Ensure your guix.sigs are up-to-date if you wish to `guix-verify` your builds
against other `guix-attest` signatures.

```sh
git -C ./guix.sigs pull
```

### Create the macOS SDK tarball (first time, or when SDK version changes)

Create the macOS SDK tarball, see the [macdeploy
instructions](/contrib/macdeploy/README.md#deterministic-macos-app-notes) for
details.

### Build and attest to build outputs

Follow the relevant Guix README.md sections:
- [Building](/contrib/guix/README.md#building)
- [Attesting to build outputs](/contrib/guix/README.md#attesting-to-build-outputs)

### Verify other builders' signatures to your own (optional)

- [Verifying build output attestations](/contrib/guix/README.md#verifying-build-output-attestations)

### Commit your non codesigned signature to guix.sigs

```sh
pushd ./guix.sigs
git add "${VERSION}/${SIGNER}"/noncodesigned.SHA256SUMS{,.asc}
git commit -m "Add attestations by ${SIGNER} for ${VERSION} non-codesigned"
popd
```

Then open a Pull Request to the [guix.sigs repository](https://github.com/argentum925/guix.sigs) (not available yet; see [Codesigning](#codesigning)).

## Codesigning

> ⚠️ **Not available yet.** argentum has no macOS or Windows code-signing certificates, and neither
> `argentum925/guix.sigs` nor `argentum925/argentum-detached-sigs` exists. The released programs
> therefore carry no code signature (the checksums file is signed, see below): the steps in this
> section, and the guix attestation flow they depend on, cannot be performed until those certificates
> and repositories are in place. They are kept here because the mechanics are correct and will be
> needed unchanged once they are.


### macOS codesigner only: Create detached macOS signatures (assuming [signapple](https://github.com/achow101/signapple/) is installed and up to date with master branch)

    tar xf argentum-${VERSION}-${HOST}-unsigned.tar.gz
    ./detached-sig-create.sh /path/to/codesign.p12
    Enter the keychain password and authorize the signature
    signature-osx.tar.gz will be created

### Windows codesigner only: Create detached Windows signatures

    tar xf argentum-${VERSION}-win64-unsigned.tar.gz
    ./detached-sig-create.sh -key /path/to/codesign.key
    Enter the passphrase for the key when prompted
    signature-win.tar.gz will be created

### Windows and macOS codesigners only: test code signatures
It is advised to test that the code signature attaches properly prior to tagging by performing the `guix-codesign` step.
However if this is done, once the release has been tagged in the argentum-detached-sigs repo, the `guix-codesign` step must be performed again in order for the guix attestation to be valid when compared against the attestations of non-codesigner builds.

### Windows and macOS codesigners only: Commit the detached codesign payloads

```sh
pushd ./argentum-detached-sigs
# checkout the appropriate branch for this release series
rm -rf ./*
tar xf signature-osx.tar.gz
tar xf signature-win.tar.gz
git add -A
git commit -m "point to ${VERSION}"
git tag -s "v${VERSION}" HEAD
git push the current branch and new tag
popd
```

### Non-codesigners: wait for Windows and macOS detached signatures

- Once the Windows and macOS builds each have 3 matching signatures, they will be signed with their respective release keys.
- Detached signatures will then be committed to the [argentum-detached-sigs](https://github.com/argentum925/argentum-detached-sigs) repository, which can be combined with the unsigned apps to create signed binaries.

### Create the codesigned build outputs

- [Codesigning build outputs](/contrib/guix/README.md#codesigning-build-outputs)

### Verify other builders' signatures to your own (optional)

- [Verifying build output attestations](/contrib/guix/README.md#verifying-build-output-attestations)

### Commit your codesigned signature to guix.sigs (for the signed macOS/Windows binaries)

```sh
pushd ./guix.sigs
git add "${VERSION}/${SIGNER}"/all.SHA256SUMS{,.asc}
git commit -m "Add attestations by ${SIGNER} for ${VERSION} codesigned"
popd
```

Then open a Pull Request to the [guix.sigs repository](https://github.com/argentum925/guix.sigs) (not available yet; see [Codesigning](#codesigning)).

## After 3 or more people have guix-built and their results match

Combine the `all.SHA256SUMS.asc` file from all signers into `SHA256SUMS.asc`:

```bash
cat "$VERSION"/*/all.SHA256SUMS.asc > SHA256SUMS.asc
```

### Until the guix.sigs flow exists: one maintainer signs with the SSH key

argentum has no `guix.sigs` repository yet, so the steps above cannot be done. Until they can, the maintainer who
made the Guix build joins the per-host checksum files into one `SHA256SUMS` and signs it with the SSH key that signs
the commits and tags (see [contrib/builder-keys/README.md](/contrib/builder-keys/README.md)):

```bash
cat guix-build-${VERSION}/output/*/SHA256SUMS.part | sort -u | sort -k2 \
    | sed -E 's@(^[[:xdigit:]]{64}[[:space:]]+).+/([^/]+$)@\1\2@' > SHA256SUMS
ssh-keygen -Y sign -f <signing key> -n file SHA256SUMS
```

This writes `SHA256SUMS.sig`. Check it with the "Verify a signed release file" command in that README before
publishing.


- Publish the binaries as a **GitHub release** at
  <https://github.com/argentum925/argentum/releases/new>, attaching:

    1. The contents of each `./argentum/guix-build-${VERSION}/output/${HOST}/` directory, **except**
       the `*-debug*` files.

       Guix writes its results into per-host subdirectories, but `SHA256SUMS` does not include those
       subdirectories, so every attached file must sit at the same level as `SHA256SUMS` for
       verification to work without editing paths.

       The `*-debug*` files hold debug symbols for developers. Anyone who needs them can run the guix
       build to regenerate them. Leaving them out avoids end-user confusion about which file to pick
       and keeps the release small.

    2. The source archive, `./argentum/guix-build-${VERSION}/output/dist-archive/argentum-${VERSION}.tar.gz`.

    3. The `SHA256SUMS` file.

    4. The signature file created above: `SHA256SUMS.sig` (SSH), or the combined `SHA256SUMS.asc` once the
       guix.sigs flow exists.

  Put all these files in one folder and check it **before** you publish. A published release is locked, so a
  file that was left out cannot be added later:

  ```sh
  ./contrib/verify-binaries/verify.py bin --complete <folder>/SHA256SUMS
  ```

  Publish only if every file shows `VERIFIED`. If a file is left out, or a file is there that does not belong,
  the command fails and names it.

- Update other repositories and websites for the new version

  - Delete post-EOL [release branches](https://github.com/argentum925/argentum/branches/all) and create a tag `v${branch_name}-final`.

  - Delete ["Needs backport" labels](https://github.com/argentum925/argentum/labels?q=backport) for non-existing branches.

  - Update the packaging repositories

      - Flatpak: **not set up yet** -- argentum has no flathub application. When it exists it will be
        pushed the way upstream projects do (e.g. `flathub/org.<domain>.<app>`).

      - Snap: **not set up yet** -- argentum has no snap or packaging repository.

  - This repo

      - Archive the release notes: **move** `doc/release-notes.md` to `doc/argentum-release-notes/` as
        `release-notes-<version>.md` (branch `master` and branch of the release). Move, not copy -- the
        notes are kept, under the version they describe, and the next release starts a fresh
        `doc/release-notes.md` because this one has been moved out. Never delete or empty the notes.
        Not `doc/release-notes/`: that is the inherited Bitcoin Core archive, which argentum keeps unchanged.

- Announce the release:

  - The GitHub release itself is the announcement channel for now: publish it at
    <https://github.com/argentum925/argentum/releases> with the release notes, and open a pinned issue
    if the release needs discussion. argentum has no mailing list, blog or social account set up.

## Additional information

#### <a name="how-to-calculate-assumed-blockchain-and-chain-state-size"></a>How to calculate `m_assumed_blockchain_size` and `m_assumed_chain_state_size`

Both variables are used as a guideline for how much space the user needs on their drive in total, not just strictly for the blockchain.
Note that all values should be taken from a **fully synced** node and have an overhead of 5-10% added on top of its base value.

To calculate `m_assumed_blockchain_size`, take the size in GiB of these directories:
- For `mainnet` -> the data directory, excluding the `/testnet4`, `/signet`, and `/regtest` directories and any overly large files, e.g. a huge `debug.log`
- For `testnet` -> `/testnet4`
- For `signet` -> `/signet`

To calculate `m_assumed_chain_state_size`, take the size in GiB of these directories:
- For `mainnet` -> `/chainstate`
- For `testnet` -> `/testnet4/chainstate`
- For `signet` -> `/signet/chainstate`

Notes:
- When taking the size for `m_assumed_blockchain_size`, there's no need to exclude the `/chainstate` directory since it's a guideline value and an overhead will be added anyway.
- The expected overhead for growth may change over time. Consider whether the percentage needs to be changed in response; if so, update it here in this section.
