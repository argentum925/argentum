# OpenBSD Build Guide

> ⚠️ **Unexercised on OpenBSD.** Doc reviewed against the tree and accurate; the recipe has not been run end-to-end on an OpenBSD system (pkg_add names, OpenBSD 7.3 baseline, and the resource-limit figures unverified in situ).

**Updated for OpenBSD [7.3](https://www.openbsd.org/73.html)**

This guide describes how to build argentumd, command-line utilities, and GUI on OpenBSD.

## Preparation

### 1. Install Required Dependencies
Run the following as root to install the base dependencies for building.

```bash
pkg_add bash git gmake libevent libtool boost
# Select the newest version of the following packages:
pkg_add autoconf automake python
```

See [dependencies.md](dependencies.md) for a complete overview.

### 2. Clone argentum Repo
Clone the argentum repository to a directory. All build scripts and commands will run from this directory.
``` bash
git clone https://github.com/argentum925/argentum.git
```

### 3. Install Optional Dependencies

#### Wallet Dependencies

It is not necessary to build wallet functionality to run either `argentumd` or `argentum-qt`.

###### Descriptor Wallet Support

`sqlite3` is required to support [descriptor wallets](descriptors.md).

``` bash
pkg_add sqlite3
```

The `sqlite3` package can be a different version from the one in the release binaries (see
[dependencies.md](dependencies.md)). A [depends](/depends) build uses the release version.

###### Legacy Wallet Support
BerkeleyDB is only required to support legacy wallets.

argentum's legacy wallets need **Berkeley DB 5.1.29** (not the Bitcoin/DigiByte 4.8). You cannot use
the BerkeleyDB library from ports; build it yourself [using depends](/depends), which compiles 5.1.29.

New wallets are descriptor wallets backed by **SQLite** and need no Berkeley DB at all, so skip this
entirely unless you have an existing legacy `wallet.dat` to open or migrate.

```bash
gmake -C depends NO_BOOST=1 NO_LIBEVENT=1 NO_QT=1 NO_SQLITE=1 NO_NATPMP=1 NO_UPNP=1 NO_ZMQ=1 NO_USDT=1
...
to: /path/to/argentum/depends/x86_64-unknown-openbsd[release-number]
```

Then set `BDB_PREFIX`:

```bash
export BDB_PREFIX="/path/to/argentum/depends/x86_64-unknown-openbsd[release-number]"
```

#### GUI Dependencies
###### Qt5

argentum includes a GUI built with the cross-platform Qt Framework. To compile the GUI, Qt 5 is required.

```bash
pkg_add qt5
```

## Building argentum

**Important**: Use `gmake` (the non-GNU `make` will exit with an error).

Preparation:
```bash

# Adapt the following for the version you installed (major.minor only):
export AUTOCONF_VERSION=2.71
export AUTOMAKE_VERSION=1.16

./autogen.sh
```

### 1. Configuration

There are many ways to configure argentum, here are a few common examples:

##### Descriptor Wallet and GUI:
This enables the GUI and descriptor wallet support, assuming `sqlite` and `qt5` are installed.

```bash
./configure MAKE=gmake
```

##### Descriptor & Legacy Wallet. No GUI:
This enables support for both wallet types and disables the GUI:

```bash
./configure --with-gui=no \
    BDB_LIBS="-L${BDB_PREFIX}/lib -ldb_cxx-5.1" \
    BDB_CFLAGS="-I${BDB_PREFIX}/include" \
    MAKE=gmake
```

### 2. Compile
**Important**: Use `gmake` (the non-GNU `make` will exit with an error).

```bash
gmake # use "-j N" for N parallel jobs
gmake check # Run tests if Python 3 is available
```

## Resource limits

If the build runs into out-of-memory errors, the instructions in this section
might help.

The standard ulimit restrictions in OpenBSD are very strict:
```bash
data(kbytes)         1572864
```

This is, unfortunately, in some cases not enough to compile some `.cpp` files in the project,
(see issue [#6658](https://github.com/bitcoin/bitcoin/issues/6658)).
If your user is in the `staff` group the limit can be raised with:
```bash
ulimit -d 3000000
```
The change will only affect the current shell and processes spawned by it. To
make the change system-wide, change `datasize-cur` and `datasize-max` in
`/etc/login.conf`, and reboot.
