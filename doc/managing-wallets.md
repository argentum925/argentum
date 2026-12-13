# Managing the Wallet

## 1. Backing Up and Restoring The Wallet

### 1.1 Creating the Wallet

Unlike the v14 (4.14.x) client, which created `wallet.dat` on first start, argentum v5 does not create a default wallet.
Wallets can be created with the `createwallet` RPC or with the `Create wallet` GUI menu item.

In the GUI, the `Create a new wallet` button is displayed on the main screen when there is no wallet loaded. Alternatively, there is the option `File` ->`Create wallet`.

The following command, for example, creates a descriptor wallet. More information about this command may be found by running `argentum-cli help createwallet`.

```
$ argentum-cli createwallet "wallet-01"
```

> ## ⚠️ ARGENTUM — new wallets are SQLite; legacy Berkeley DB wallets still work
>
> The v14 (4.14.x) client wrote every wallet as a **Berkeley DB 5.1.29** `wallet.dat`. v5 switches
> the default: a **new** wallet is a **descriptor wallet backed by SQLite**.
>
> - **`createwallet`** creates a descriptor/SQLite wallet — its `descriptors` argument defaults to
>   `true`.
> - **The GUI creates descriptor/SQLite wallets only.** There is no option to do otherwise.
> - **Creating a new *legacy* BDB wallet is deprecated** and possible only over RPC, with
>   `-deprecatedrpc=create_bdb`. Support for creating and opening legacy wallets will be removed in
>   a future release.
>
> **Your existing wallet is not affected.** The default build ships **both** backends, so it opens a
> legacy argentum `wallet.dat` as-is and can convert it with
> [`migratewallet`](#migrating-legacy-wallets-to-descriptor-wallets). Berkeley DB is needed *only*
> for that; a new SQLite wallet does not use it at all.
>
> **Migrating is not required yet.** A legacy wallet works as it is. Migrate it before a future
> release stops opening legacy wallets.
>
> **The 4.14.x client cannot open a wallet created or migrated here.** Both are SQLite descriptor
> wallets, which 4.14.x does not support.
>
> **Back up `wallet.dat` before you first start this client.** It opens an existing `wallet.dat` at
> startup and, for an unencrypted wallet, adds keys to it. A 4.14.x wallet that this client has
> opened but not migrated still opens in 4.14.x. Migration replaces `wallet.dat` with the new
> wallet, under the same name, and keeps the old file in the wallet directory as
> `<name>-<timestamp>.legacy.bak`, or `default_wallet-<timestamp>.legacy.bak` for an unnamed wallet.
> 4.14.x cannot read the new `wallet.dat` and stops at startup with "wallet.dat corrupt, salvage
> failed". To go back to 4.14.x, move the new `wallet.dat` aside and rename the `.legacy.bak` file
> to `wallet.dat`.

By default, wallets are created in the `wallets` folder of the data directory, which varies by operating system, as shown below. The user can change the default by using the `-datadir` or `-walletdir` initialization parameters.

| Operating System | Default wallet directory                                    |
| -----------------|:------------------------------------------------------------|
| Linux            | `/home/<user>/.argentum/wallets`                             |
| Windows          | `C:\Users\<user>\AppData\Roaming\argentum\wallets`           |
| macOS            | `/Users/<user>/Library/Application Support/argentum/wallets` |

### 1.2 Encrypting the Wallet

The `wallet.dat` file is not encrypted by default and is, therefore, vulnerable if an attacker gains access to the device where the wallet or the backups are stored.

Wallet encryption may prevent unauthorized access. However, this significantly increases the risk of losing coins due to forgotten passphrases. There is no way to recover a passphrase. This tradeoff should be well thought out by the user.

Wallet encryption may also not protect against more sophisticated attacks. An attacker can, for example, obtain the password by installing a keylogger on the user's machine.

After encrypting the wallet or changing the passphrase, a new backup needs to be created immediately. The reason is that the keypool is flushed and a new HD seed is generated after encryption. Any argentums received by the new seed cannot be recovered from the previous backups.

The wallet's private key may be encrypted with the following command:

```
$ argentum-cli -rpcwallet="wallet-01" encryptwallet "passphrase"
```

Once encrypted, the passphrase can be changed with the `walletpassphrasechange` command.

```
$ argentum-cli -rpcwallet="wallet-01" walletpassphrasechange "oldpassphrase" "newpassphrase"
```

The argument passed to `-rpcwallet` is the name of the wallet to be encrypted.

Only the wallet's private key is encrypted. All other wallet information, such as transactions, is still visible.

The wallet's private key can also be encrypted in the `createwallet` command via the `passphrase` argument:

```
$ argentum-cli -named createwallet wallet_name="wallet-01" passphrase="passphrase"
```

Note that if the passphrase is lost, all the coins in the wallet will also be lost forever.

### 1.3 Unlocking the Wallet

If the wallet is encrypted and the user tries any operation related to private keys, such as sending argentums, an error message will be displayed.

```
$ argentum-cli -rpcwallet="wallet-01" sendtoaddress "ag1q5fgkuac9s2ry56jka5s6zqsyfcugcchr29jlte" 0.01
error code: -13
error message:
Error: Please enter the wallet passphrase with walletpassphrase first.
```

To unlock the wallet and allow it to run these operations, the `walletpassphrase` RPC is required.

This command takes the passphrase and an argument called `timeout`, which specifies the time in seconds that the wallet decryption key is stored in memory. After this period expires, the user needs to execute this RPC again.

```
$ argentum-cli -rpcwallet="wallet-01" walletpassphrase "passphrase" 120
```

In the GUI, there is no specific menu item to unlock the wallet. When the user sends argentums, the passphrase will be prompted automatically.

### 1.4 Backing Up the Wallet

To backup the wallet, the `backupwallet` RPC or the `Backup Wallet` GUI menu item must be used to ensure the file is in a safe state when the copy is made.

In the RPC, the destination parameter must include the name of the file. Otherwise, the command will return an error message like "Error: Wallet backup failed!" for descriptor wallets. If it is a legacy wallet, it will be copied and a file will be created with the default file name `wallet.dat`.

A backup never replaces a file. If the destination file already exists, the RPC fails with "Error: Wallet backup failed!" and the log names the reason, and the GUI reports that the file exists. Choose another name, or move the old file away first. Bitcoin Core overwrites the file; argentum does not, because an original argentum data directory keeps its wallet as `wallet.dat` in the directory itself.

```
$ argentum-cli -rpcwallet="wallet-01" backupwallet /home/node01/Backups/backup-01.dat
```

In the GUI, the wallet is selected in the `Wallet` drop-down list in the upper right corner. If this list is not present, the wallet can be loaded in `File` ->`Open Wallet` if necessary. Then, the backup can be done in `File` -> `Backup Wallet…`.

This backup file can be stored on one or multiple offline devices, which must be reliable enough to work in an emergency and be malware free. Backup files can be regularly tested to avoid problems in the future.

If the computer has malware, it can compromise the wallet when recovering the backup file. One way to minimize this is to not connect the backup to an online device.

If both the wallet and all backups are lost for any reason, the argentums related to this wallet will become permanently inaccessible.

### 1.5 Backup Frequency

The original argentum wallet was a collection of unrelated private keys. If a non-HD wallet had received funds to an address and then was restored from a backup made before the address was generated, then any funds sent to that address would have been lost because there was no deterministic mechanism to derive the address again.

Bitcoin Core [version 0.13](https://github.com/bitcoin/bitcoin/blob/master/doc/release-notes/release-notes-0.13.0.md) introduced HD wallets with deterministic key derivation. With HD wallets, users no longer lose funds when restoring old backups because all addresses are derived from the HD wallet seed.

This means that a single backup is enough to recover the coins at any time. It is still recommended to make regular backups (once a week) or after a significant number of new transactions to maintain the metadata, such as labels. Metadata cannot be retrieved from a blockchain rescan, so if the backup is too old, the metadata will be lost forever.

Wallets created by software older than Bitcoin Core 0.13's HD wallet code are not HD and must be backed up every 100 keys used since the previous backup, or even more often to maintain the metadata.

### 1.6 Restoring the Wallet From a Backup

To restore a wallet, the `restorewallet` RPC or the `Restore Wallet` GUI menu item (`File` -> `Restore Wallet…`) must be used.

```
$ argentum-cli restorewallet "restored-wallet" /home/node01/Backups/backup-01.dat
```

After that, `getwalletinfo` can be used to check if the wallet has been fully restored.

```
$ argentum-cli -rpcwallet="restored-wallet" getwalletinfo
```

The restored wallet can also be loaded in the GUI via `File` ->`Open wallet`.

## Migrating Legacy Wallets to Descriptor Wallets

> ## ⚠️ ARGENTUM — requires a Berkeley DB **5.1.29** build
>
> Original argentum wallets are **Berkeley DB 5.1.29** files. `migratewallet` can only open one if
> the node (`argentumd` / `argentum-qt`) was built **`--with-bdb` against libdb 5.1.29**. The default
> (release / `depends`) build already includes BDB 5.1.29, so it opens and migrates a legacy
> `wallet.dat` out of the box; a system-library build needs a from-source 5.1.29 — see
> [Berkeley DB 5.1.29 (build-unix)](build-unix.md#berkeley-db). 5.1.29 is argentum's native version,
> so no `--with-incompatible-bdb` is needed. A descriptor/SQLite-only build (`--without-bdb`)
> **cannot open or migrate a legacy `wallet.dat`**; from such a build, use the `dumpwallet` →
> `importdescriptors` fallback from an original argentum client.

> ## ⚠️ ARGENTUM — load and unlock an original wallet before migrating it
>
> Original argentum wallets use a small **100-key** keypool inherited from their Bitcoin-0.14-era
> base, whereas this client tops the keypool up to a larger default. `migratewallet` rebuilds the
> wallet's HD chains and expects every regenerated key to already exist in the wallet, so migrating
> an original wallet whose keypool has **not been topped up** fails cleanly with
> *"This wallet has fewer derived keys than the current keypool size…"* (the node is **not** harmed,
> and the original is preserved as a `<name>-<timestamp>.legacy.bak`, or
> `default_wallet-<timestamp>.legacy.bak` for an unnamed wallet).
>
> The fix is to top up the keypool first by **loading and unlocking** the wallet, then migrate:
>
> 1. `argentum-cli loadwallet "<name>"`
> 2. If the wallet is encrypted, unlock it (this tops the keypool up to the current default;
>    an unencrypted wallet tops up automatically on load):
>    `argentum-cli -rpcwallet="<name>" walletpassphrase "<passphrase>" 600`
> 3. `argentum-cli migratewallet "<name>" ["<passphrase>"]`
>    For an encrypted wallet the passphrase is required here too: migration opens the wallet again, locked.
>    Leave it out for an unencrypted wallet.
>
> In the graphical wallet, type the step 2 command (`walletpassphrase "<passphrase>" 600`) in
> Window > Console first, then choose File > Migrate Wallet, which asks for the passphrase again.
>
> Migration then completes normally to a descriptor/SQLite wallet with **all keys preserved**.

Legacy wallets (traditional non-descriptor wallets) can be migrated to become Descriptor wallets
through the use of the `migratewallet` RPC. Migrated wallets will have all of their addresses and private keys added to
a newly created Descriptor wallet that has the same name as the original wallet. Because Descriptor
wallets do not support having private keys and watch-only scripts, there may be up to two
additional wallets created after migration. In addition to a descriptor wallet of the same name,
there may also be a wallet named `<name>_watchonly` and `<name>_solvables`. `<name>_watchonly`
contains all of the watchonly scripts. `<name>_solvables` contains any scripts which the wallet
knows but is not watching the corresponding P2(W)SH scripts.

Migrated wallets will also generate new addresses differently. While the same BIP 32 seed will be
used, the BIP 44, 49, 84, and 86 standard derivation paths will be used. After migrating, a new
backup of the wallet(s) will need to be created.

Given that there is an extremely large number of possible configurations for the scripts that
Legacy wallets can know about, be watching for, and be able to sign for, `migratewallet` only
makes a best effort attempt to capture all of these things into Descriptor wallets. There may be
unforeseen configurations which result in some scripts being excluded. If a migration fails
unexpectedly or otherwise misses any scripts, please create an issue on GitHub. A backup of the
original wallet can be found in the wallet directory with the name `<name>-<timestamp>.legacy.bak`,
or `default_wallet-<timestamp>.legacy.bak` for an unnamed wallet.
If that name is taken, because an earlier attempt in the same second kept its backup, the name is
`<name>-<timestamp>-2.legacy.bak`, then `-3`, and so on.

The backup can be restored using the methods discussed in the
[Restoring the Wallet From a Backup](#16-restoring-the-wallet-from-a-backup) section.
