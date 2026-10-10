UNIX BUILD NOTES
====================
Some notes on how to build argentum in Unix.

(For BSD specific instructions, see `build-*bsd.md` in this directory.)

## To Build

```bash
./autogen.sh
./configure
make # use "-j N" for N parallel jobs
make install # optional
```

That default builds the developer targets too — the unit tests, the GUI tests, the
benchmark runner and the fuzz binary are all **on** unless you turn them off. If you
only want a node and a wallet, skip the three you will never run:

```bash
./autogen.sh
./configure --disable-bench --disable-gui-tests --disable-fuzz-binary
make # use "-j N" for N parallel jobs
```

This is the configuration the release builds use
([`contrib/guix/libexec/build.sh`](/contrib/guix/libexec/build.sh)). `--enable-tests`
is deliberately left on so you can run `make check` against the binary you just
built; add `--disable-tests` as well if you do not want that.

Note that **this is not a debug build either way** — `--enable-debug` is off by
default, so there is no `-O0`/`-g3` and none of the debug defines it adds
(`-DDEBUG_LOCKORDER`, `-DABORT_ON_FAILED_ASSUME` and others): `AssertLockHeld` and
the lock-order checks compile to nothing, and a failed `Assume()` does not abort.
`assert()` and `Assert()` stay on: `src/util/check.h` refuses to compile with
`NDEBUG`. The default `CXXFLAGS` of `-g -O2`
is optimized code carrying a symbol table, which is what makes the binaries large;
`strip` removes it, or see [Memory Requirements](#memory-requirements) to build
without it.

> ## ⚠️ ARGENTUM — opening a legacy `wallet.dat`
>
> Every original argentum wallet is a **Berkeley DB 5.1.29** file. The default build ships **both**
> wallet backends — **BDB 5.1.29** (legacy `wallet.dat`) and **SQLite** (new descriptor wallets) —
> so it opens and can `migratewallet` a legacy wallet out of the box. **5.1.29 is argentum's native
> BDB version**, so a build that finds it enables BDB with **no `--with-incompatible-bdb`**.
>
> - Building with [`depends`](/depends/README.md) (the release path) compiles **BDB 5.1.29 for you**
>   automatically — nothing extra to do.
> - Building against **system libraries** with a plain `./configure`: your distro ships BDB 5.3+, not
>   5.1.29, so you must provide 5.1.29 yourself (build it from source — see [**Berkeley DB**](#berkeley-db))
>   and point `configure` at it:
>
>   ```bash
>   ./configure --with-bdb \
>       BDB_CFLAGS="-I${BDB_PREFIX}/include" \
>       BDB_LIBS="-L${BDB_PREFIX}/lib -ldb_cxx-5.1"
>   ```
>
> Only pass **`--with-incompatible-bdb`** if you deliberately build against a BDB **other than
> 5.1.29** (e.g. the distro's 5.3) — such a build's legacy wallets are **not** compatible with
> argentum's 5.1.29 wallets. A correct setup prints `with bdb = yes` in the `configure` summary.
> New wallets are descriptor wallets backed by **SQLite** and need no Berkeley DB at all —
> `createwallet` defaults to that, and the GUI creates only that kind. Creating a *legacy* BDB
> wallet is deprecated and possible only over RPC with `-deprecatedrpc=create_bdb`. BDB itself will
> be dropped in a future release once users have migrated.

See below for instructions on how to [install the dependencies on popular Linux
distributions](#linux-distribution-specific-instructions), or the
[dependencies](#dependencies) section for a complete overview.

## Memory Requirements

C++ compilers are memory-hungry. It is recommended to have at least 1.5 GB of
memory available when compiling argentum. On systems with less, gcc can be
tuned to conserve memory with additional CXXFLAGS:

    ./configure CXXFLAGS="--param ggc-min-expand=1 --param ggc-min-heapsize=32768"

Alternatively, or in addition, debugging information can be skipped for compilation. The default compile flags are
`-g -O2`, and can be changed with:

    ./configure CXXFLAGS="-O2"

Finally, clang (often less resource hungry) can be used instead of gcc, which is used by default:

    ./configure CXX=clang++ CC=clang

## Linux Distribution Specific Instructions

### Ubuntu & Debian

#### Ubuntu & Debian Dependency Build Instructions

Build requirements:

    sudo apt-get install build-essential libtool autotools-dev automake pkg-config bsdmainutils python3

Now, you can either build from self-compiled [depends](#dependencies) or install the required dependencies:

    sudo apt-get install libevent-dev libboost-dev

SQLite is required for the descriptor wallet:

    sudo apt install libsqlite3-dev

Your distribution's SQLite can be a different version from the one in the release binaries (see
[dependencies.md](dependencies.md)). A [depends](#dependencies) build uses the release version.

Berkeley DB is only required for the legacy wallet. Ubuntu and Debian have their own `libdb-dev` and `libdb++-dev` packages,
but these install Berkeley DB 5.3 or later, **not** argentum's 5.1.29. A build against those cannot open argentum's
legacy wallets and would need `--with-incompatible-bdb` just to configure. For working legacy-wallet support, build
Berkeley DB **5.1.29** [yourself](#berkeley-db), or use [depends](#dependencies), which compiles 5.1.29 for you.

> ## ⚠️ ARGENTUM — legacy wallets need Berkeley DB **5.1.29**
>
> argentum's v14 client wrote its `wallet.dat` files with **Berkeley DB 5.1.29**,
> **not** the Bitcoin-standard 4.8. A [`depends`](/depends/README.md) build compiles 5.1.29 automatically;
> a system-library build must be pointed at a from-source **libdb 5.1.29** ([steps below](#berkeley-db)).
> 5.1.29 is argentum's **native** version, so **no `--with-incompatible-bdb` is needed** — that flag is
> only for deliberately using a *different* (incompatible) BDB. Do **not** rely on the distro packages or
> on 4.8. New descriptor wallets use SQLite and need no Berkeley DB at all.

To build argentum without wallet support, see [*Disable-wallet mode*](#disable-wallet-mode)

Optional port mapping libraries (see: `--with-miniupnpc` and `--with-natpmp`):

    sudo apt install libminiupnpc-dev libnatpmp-dev

ZMQ dependencies (provides ZMQ API):

    sudo apt-get install libzmq3-dev

User-Space, Statically Defined Tracing (USDT) dependencies:

    sudo apt install systemtap-sdt-dev

GUI dependencies:

If you want to build argentum-qt, make sure that the required packages for Qt development
are installed. Qt 5 is necessary to build the GUI.
To build without GUI pass `--without-gui`.

To build with Qt 5 you need the following:

    sudo apt-get install qtbase5-dev qttools5-dev qttools5-dev-tools

Additionally, to support Wayland protocol for modern desktop environments:

    sudo apt install qtwayland5

libqrencode (optional) can be installed with:

    sudo apt-get install libqrencode-dev

Once these are installed, they will be found by configure and an argentum-qt executable will be
built by default.

### Fedora

#### Fedora Dependency Build Instructions

Build requirements:

    sudo dnf install gcc-c++ libtool make autoconf automake python3

Now, you can either build from self-compiled [depends](#dependencies) or install the required dependencies:

    sudo dnf install libevent-devel boost-devel

SQLite is required for the descriptor wallet:

    sudo dnf install sqlite-devel

Your distribution's SQLite can be a different version from the one in the release binaries (see
[dependencies.md](dependencies.md)). A [depends](#dependencies) build uses the release version.

Berkeley DB is only required for the legacy wallet. Fedora releases have only `libdb-devel` and `libdb-cxx-devel` packages, but these install
Berkeley DB 5.3 or later, **not** argentum's 5.1.29 — a build against those cannot open argentum's legacy wallets and
would need `--with-incompatible-bdb` just to configure. For working legacy-wallet support, build Berkeley DB **5.1.29**
[yourself](#berkeley-db), or use [depends](#dependencies), which compiles 5.1.29 for you.

To build argentum without wallet, see [*Disable-wallet mode*](#disable-wallet-mode)

Optional port mapping libraries (see: `--with-miniupnpc` and `--with-natpmp`):

    sudo dnf install miniupnpc-devel libnatpmp-devel

ZMQ dependencies (provides ZMQ API):

    sudo dnf install zeromq-devel

User-Space, Statically Defined Tracing (USDT) dependencies:

    sudo dnf install systemtap-sdt-devel

GUI dependencies:

If you want to build argentum-qt, make sure that the required packages for Qt development
are installed. Qt 5 is necessary to build the GUI.
To build without GUI pass `--without-gui`.

To build with Qt 5 you need the following:

    sudo dnf install qt5-qttools-devel qt5-qtbase-devel

Additionally, to support Wayland protocol for modern desktop environments:

    sudo dnf install qt5-qtwayland

libqrencode (optional) can be installed with:

    sudo dnf install qrencode-devel

Once these are installed, they will be found by configure and an argentum-qt executable will be
built by default.

## Dependencies

See [dependencies.md](dependencies.md) for a complete overview, and
[depends](/depends/README.md) on how to compile them yourself, if you wish to
not use the packages of your Linux distribution.

### Berkeley DB

Berkeley DB is needed **only** to open or migrate a *legacy* `wallet.dat`. New wallets are
descriptor wallets backed by SQLite and require no Berkeley DB (see
[*Disable-wallet mode*](#disable-wallet-mode)).

> ## ⚠️ ARGENTUM: Berkeley DB **5.1.29** — not 4.8
>
> Legacy argentum wallets were written with **Berkeley DB 5.1.29**. The Bitcoin/DigiByte default of
> **4.8 does not apply to argentum** — it is for *their* legacy wallets and cannot read argentum's.
> The easiest path is a [`depends`](/depends/README.md) build, which compiles 5.1.29 for you. To use
> **system libraries** instead, build the exact 5.1.29 from source (below) and point `configure` at
> it. 5.1.29 is argentum's native version, so **no `--with-incompatible-bdb`** — that flag is only
> for deliberately using a different, incompatible BDB.

If you are not using `depends`, the easiest route is the bundled script, which downloads 5.1.29,
verifies its SHA-256, applies the modern-compiler fix and installs it into `<base-dir>/db5`:

```bash
./contrib/install_db5.sh "$(pwd)"
```

It prints the exact `./configure` line to use when it finishes. Extra arguments are forwarded to
Berkeley DB's own `configure` (for example `CC=clang CXX=clang++`).

To do the same by hand instead, and configure argentum against the result:
```bash
# 1) Berkeley DB 5.1.29 (the version the original argentum used), static + C++.
export BDB_PREFIX="$HOME/bdb5"          # absolute path of your choice
tar -xzf db-5.1.29.NC.tar.gz
cd db-5.1.29.NC
# Modern-GCC fix: rename the clashing __atomic_compare_exchange macro
sed -i 's/__atomic_compare_exchange\b/__atomic_compare_exchange_db/g' src/dbinc/atomic.h
cd build_unix
../dist/configure --enable-cxx --disable-shared --disable-replication --prefix="${BDB_PREFIX}"
make -j"$(nproc)" && make install

# 2) Configure argentum --with-bdb against libdb 5.1.29 (no --with-incompatible-bdb needed)
cd /path/to/argentum
./configure --with-bdb \
    BDB_CFLAGS="-I${BDB_PREFIX}/include" \
    BDB_LIBS="-L${BDB_PREFIX}/lib -ldb_cxx-5.1"
```
A correct setup prints `with bdb = yes` in the `configure` summary. After building, migrate a
legacy wallet with the `migratewallet` RPC (see [Managing the Wallet](managing-wallets.md#migrating-legacy-wallets-to-descriptor-wallets)).

**Note**: Make sure that `BDB_PREFIX` is an absolute path.

**Note**: You only need Berkeley DB if the legacy wallet / migration is enabled (see [*Disable-wallet mode*](#disable-wallet-mode)).

Disable-wallet mode
--------------------
When the intention is to only run a P2P node, without a wallet, argentum can
be compiled in disable-wallet mode with:

    ./configure --disable-wallet

In this case there is no dependency on SQLite or Berkeley DB.

Mining is also possible in disable-wallet mode using the `getblocktemplate` RPC call.

A list of additional configure flags can be displayed with:

    ./configure --help

## Setup and Build Example: Arch Linux

Setup and Build Example: Arch Linux
-----------------------------------
This example lists the steps necessary to setup and build a command line only distribution of the latest changes on Arch Linux:

    pacman --sync --needed autoconf automake boost gcc git libevent libtool make pkgconf python sqlite
    git clone https://github.com/argentum925/argentum
    cd argentum/
    ./autogen.sh
    ./configure
    make check
    ./src/argentumd

If you intend to work with legacy Berkeley DB wallets, see [Berkeley DB](#berkeley-db) section.

Arch's `sqlite` package can be a different version from the one in the release binaries (see
[dependencies.md](dependencies.md)). A [depends](#dependencies) build uses the release version.
