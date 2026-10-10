# NetBSD Build Guide

> ⚠️ **Unexercised on NetBSD.** Doc reviewed against the tree and accurate; the recipe has not been run end-to-end on a NetBSD system (pkgin names and the NetBSD 9.2 baseline unverified in situ).

Updated for NetBSD [9.2](https://netbsd.org/releases/formal-9/NetBSD-9.2.html).

This guide describes how to build argentumd, command-line utilities, and GUI on NetBSD.

## Preparation

### 1. Install Required Dependencies

Install the required dependencies the usual way you [install software on NetBSD](https://www.netbsd.org/docs/guide/en/chap-boot.html#chap-boot-pkgsrc).
The example commands below use `pkgin`.

```bash
pkgin install autoconf automake libtool pkg-config git gmake boost libevent

```

NetBSD currently ships with an older version of `gcc` than is needed to build. You should upgrade your `gcc` and then pass this new version to the configure script.

For example, grab `gcc9`:
```
pkgin install gcc9
```

Then, when configuring, pass the following:
```bash
./configure
    ...
    CC="/usr/pkg/gcc9/bin/gcc" \
    CXX="/usr/pkg/gcc9/bin/g++" \
    ...
```

See [dependencies.md](dependencies.md) for a complete overview.

### 2. Clone argentum Repo

Clone the argentum repository to a directory. All build scripts and commands will run from this directory.

```bash
git clone https://github.com/argentum925/argentum.git
```

### 3. Install Optional Dependencies

#### Wallet Dependencies

It is not necessary to build wallet functionality to run argentumd or the GUI.

###### Descriptor Wallet Support

`sqlite3` is required to enable support for [descriptor wallets](descriptors.md).

```bash
pkgin install sqlite3
```

The `sqlite3` package can be a different version from the one in the release binaries (see
[dependencies.md](dependencies.md)). A [depends](/depends) build uses the release version.

###### Legacy Wallet Support

Legacy wallets need **Berkeley DB 5.1.29** (not the pkgsrc `db4`/4.x, which cannot open argentum's
wallets). Build 5.1.29 with [depends](/depends) — it compiles 5.1.29 for argentum — and point
`configure` at it (`BDB_CFLAGS`/`BDB_LIBS ... -ldb_cxx-5.1`). New descriptor wallets use SQLite and
need no Berkeley DB.

#### GUI Dependencies

argentum includes a GUI built with the cross-platform Qt Framework. To compile the GUI, we need to install `qt5`.

```bash
pkgin install qt5
```

The GUI can encode addresses in a QR Code. To build in QR support for the GUI, install `qrencode`.

```bash
pkgin install qrencode
```

#### Test Suite Dependencies

There is an included test suite that is useful for testing code changes when developing.
To run the test suite (recommended), you will need to have Python 3 installed:

```bash
pkgin install python39
```

### Building argentum

**Note**: Use `gmake` (the non-GNU `make` will exit with an error).


### 1. Configuration

There are many ways to configure argentum. Here is an example that
explicitly disables the wallet and GUI:

```bash
./autogen.sh
./configure --disable-wallet --with-gui=no \
    CPPFLAGS="-I/usr/pkg/include" \
    MAKE=gmake
```

For a full list of configuration options, see the output of `./configure --help`

### 2. Compile

Build and run the tests:

```bash
gmake # use "-j N" here for N parallel jobs
gmake check # Run tests if Python 3 is available
```
