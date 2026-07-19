## Signing keys of maintainers and builders

argentum tags, commits, and release checksums are signed with **SSH signatures**
(OpenSSH `ssh-keygen -Y` / git SSH signing). The maintainer signing keys are
listed, one per line, in `allowed_signers`, in the OpenSSH allowed-signers
format:

```
<principal> <key-type> <public-key> [comment]
```

where `<principal>` is the signer's committer identity (the
`<id>+<user>@users.noreply.github.com` address).

### Verify a signed commit or tag

```sh
git config gpg.ssh.allowedSignersFile contrib/builder-keys/allowed_signers
git verify-commit <commit>
git verify-tag <tag>
```

### Verify a signed release file (e.g. `SHA256SUMS`)

```sh
ssh-keygen -Y verify -f contrib/builder-keys/allowed_signers \
  -I <principal> -n file -s SHA256SUMS.sig < SHA256SUMS
```

### Adding a key

Maintainers add their SSH signing **public** key (never the private key) to
`allowed_signers`. Use a signing key that is separate from your authentication
key, and register the public key on your GitHub account as a *Signing Key* so
signatures also verify there.

---

`keys.txt` is the legacy PGP fingerprint list. Nothing in this repository reads
it — the Guix attestation flow takes builder keys from a separate `guix.sigs`
repository — so it is kept purely as a record. It holds no argentum entries yet;
the inherited upstream fingerprints were removed.
