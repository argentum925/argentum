> ⚠️ **Not yet reviewed for argentum.** Only branding has been updated in this document; its argentum-specific details (versions, dependencies, paths, endpoints, etc.) have not yet been thoroughly reviewed for accuracy.

argentum
========

Setup
---------------------
argentum is a multi-algorithm proof-of-work cryptocurrency. The argentum daemon downloads and, by default, stores the entire history of argentum transactions, which requires a number of gigabytes of disk space. Depending on the speed of your computer and network connection, the synchronization process can take anywhere from a few hours to a day or more.

To download argentum, visit [argentum925.github.io](https://argentum925.github.io).

Running
---------------------
The following are some helpful notes on how to run argentum on your native platform.

### Unix

Unpack the files into a directory and run:

- `bin/argentum-qt` (GUI) or
- `bin/argentumd` (headless)

### Windows

Unpack the files into a directory, and then run argentum-qt.exe.

### macOS

Drag argentum to your applications folder, and then run argentum.

### Need Help?

* See the documentation in this [doc folder](/doc) and on the [project website](https://argentum925.github.io).
* Report a bug or ask a question by opening an issue on [GitHub](https://github.com/argentum925/argentum/issues).

Building
---------------------
The following are developer notes on how to build argentum on your native platform. They are not complete guides, but include notes on the necessary libraries, compile flags, etc.

- [Dependencies](dependencies.md)
- [macOS Build Notes](build-osx.md)
- [Unix Build Notes](build-unix.md)
- [Windows Build Notes](build-windows.md)
- [FreeBSD Build Notes](build-freebsd.md)
- [OpenBSD Build Notes](build-openbsd.md)
- [NetBSD Build Notes](build-netbsd.md)
- [Android Build Notes](build-android.md)
- [Gitian Building Guide](gitian-building.md)

Development
---------------------
The argentum repo's [root README](/README.md) contains relevant information on the development process and automated testing.

- [Developer Notes](developer-notes.md)
- [Productivity Notes](productivity.md)
- [Release Notes](release-notes.md)
- [Release Process](release-process.md)
- [Translation Process](translation_process.md)
- [Translation Strings Policy](translation_strings_policy.md)
- [JSON-RPC Interface](JSON-RPC-interface.md)
- [Unauthenticated REST Interface](REST-interface.md)
- [Shared Libraries](shared-libraries.md)
- [BIPS](bips.md)
- [Dnsseed Policy](dnsseed-policy.md)
- [Benchmarking](benchmarking.md)

### argentum protocol & consensus
- [nVersion bit map / mining & deployment bits](argentum-version-bits.md)
- [argentum oddities — non-obvious, easy-to-break things](argentum-oddities.md)
- [v2 P2P transport — 4-byte packet length (BIP324 deviation)](argentum-v2-transport.md)

### Resources
* Development is coordinated on [GitHub](https://github.com/argentum925/argentum) — issues and pull requests are welcome.

### Miscellaneous

- [Assets Attribution](assets-attribution.md)
- [argentum.conf Configuration File](argentum-conf.md)
- [Files](files.md)
- [Fuzz-testing](fuzzing.md)
- [I2P Support](i2p.md)
- [Init Scripts (systemd/upstart/openrc)](init.md)
- [PSBT support](psbt.md)
- [Reduce Memory](reduce-memory.md)
- [Reduce Traffic](reduce-traffic.md)
- [Tor Support](tor.md)
- [ZMQ](zmq.md)

License
---------------------
Distributed under the [MIT software license](/COPYING).
