UNIX BUILD NOTES
====================
Some notes on how to build argentum* in Unix.

(For BSD specific instructions, see `build-*bsd.md` in this directory.)

## To Build

```bash
./autogen.sh
./configure
make # use "-j N" for N parallel jobs
make install # optional
```

> ## ⚠️ ARGENTUM — have a legacy `wallet.dat` that isn't migrated yet?
>
> The plain `./configure` above builds a **descriptor/SQLite-only** node, which **cannot open or
> migrate an original argentum (Berkeley DB) wallet**. To open and `migratewallet` a legacy
> `wallet.dat`, you must build with Berkeley DB **5.1.29** and `--with-incompatible-bdb`:
>
> ```bash
> # (build libdb 5.1.29 first — see the Berkeley DB section below; it sets $BDB_PREFIX)
> ./configure --with-bdb --with-incompatible-bdb \
>     BDB_CFLAGS="-I${BDB_PREFIX}/include" \
>     BDB_LIBS="-L${BDB_PREFIX}/lib -ldb_cxx-5.1"
> ```
>
> A correct setup prints `with bdb = yes` in the `configure` summary. Full steps:
> [**Berkeley DB**](#berkeley-db). Once your wallets are migrated to the descriptor/SQLite format,
> you no longer need Berkeley DB and can build normally (or `--without-bdb`).

See below for instructions on how to [install the dependencies on popular Linux
distributions](#linux-distribution-specific-instructions), or the
[dependencies](#dependencies) section for a complete overview.

## Memory Requirements

C++ compilers are memory-hungry. It is recommended to have at least 1.5 GB of
memory available when compiling argentum*. On systems with less, gcc can be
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

Berkeley DB is only required for the legacy wallet. Ubuntu and Debian have their own `libdb-dev` and `libdb++-dev` packages,
but these will install Berkeley DB 5.3 or later. This will break binary wallet compatibility with the distributed
executables, which are based on BerkeleyDB 4.8. If you do not care about wallet compatibility, pass
`--with-incompatible-bdb` to configure. Otherwise, you can build Berkeley DB [yourself](#berkeley-db).

> ## ⚠️ ARGENTUM — migrating a legacy wallet needs Berkeley DB **5.1.29**
>
> argentum's v14 client wrote its `wallet.dat` files with **Berkeley DB 5.1.29**,
> **not** the Bitcoin-standard 4.8. To open or migrate a legacy argentum wallet (`migratewallet`)
> you **must** build `--with-bdb` against **libdb 5.1.29** and pass `--with-incompatible-bdb`.
> Matching the original 5.1.29 is what guarantees the wallet is readable — do **not** rely on the
> distro packages or on 4.8. Step-by-step: [**Berkeley DB 5.1.29 (argentum legacy wallets)**](#berkeley-db).
> New descriptor wallets use SQLite and need no Berkeley DB at all.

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

Berkeley DB is only required for the legacy wallet. Fedora releases have only `libdb-devel` and `libdb-cxx-devel` packages, but these will install
Berkeley DB 5.3 or later. This will break binary wallet compatibility with the distributed executables, which
are based on Berkeley DB 4.8. If you do not care about wallet compatibility,
pass `--with-incompatible-bdb` to configure. Otherwise, you can build Berkeley DB [yourself](#berkeley-db).

To build argentum* without wallet, see [*Disable-wallet mode*](#disable-wallet-mode)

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

> ## ⚠️ ARGENTUM: build Berkeley DB **5.1.29** — not 4.8
>
> Legacy argentum wallets were written with **Berkeley DB 5.1.29**. Build that exact version and
> link it with `--with-incompatible-bdb` so `migratewallet` can read the original `wallet.dat`.
> The Bitcoin/DigiByte default of **4.8 does not apply to argentum** — it is for *their* legacy
> wallets. Building against anything other than 5.1.29 risks an unreadable legacy wallet.

Build libdb 5.1.29 from source and configure argentum against it:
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

# 2) Configure argentum --with-bdb against libdb 5.1.29
cd /path/to/argentum
./configure --with-bdb --with-incompatible-bdb \
    BDB_CFLAGS="-I${BDB_PREFIX}/include" \
    BDB_LIBS="-L${BDB_PREFIX}/lib -ldb_cxx-5.1"
```
A correct setup prints `with bdb = yes` in the `configure` summary. After building, migrate a
legacy wallet with the `migratewallet` RPC (see [Managing the Wallet](managing-wallets.md#migrating-legacy-wallets-to-descriptor-wallets)).

**Note**: Make sure that `BDB_PREFIX` is an absolute path.

**Note**: You only need Berkeley DB if the legacy wallet / migration is enabled (see [*Disable-wallet mode*](#disable-wallet-mode)).

Disable-wallet mode
--------------------
When the intention is to only run a P2P node, without a wallet, argentum* can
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
