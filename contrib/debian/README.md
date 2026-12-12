Debian
====================
This directory contains the files used to package argentum for Debian-based Linux systems.
It builds three packages:

- `argentumd`: `argentumd`, `argentum-cli` and `argentum-wallet`
- `argentum-qt`: the GUI
- `argentum-tx`: `argentum-tx` and `argentum-util`

## Building the packages

Work in a separate copy of the source, not in your development tree. From the root of that copy:

	cp -r contrib/debian debian
	sudo apt-get install dpkg-dev
	sudo apt-get build-dep ./
	dpkg-buildpackage -b -us -uc

The packages are written to the parent directory. The build compiles the libraries in
[depends](/depends/README.md) first, so it needs a network connection to download their sources.
The packages are not signed.

For a new release, add an entry with the new version at the top of `changelog`.

## argentum: URI support ##

The `argentum-qt` package and `make install` both install a desktop entry that opens
`argentum:` links in argentum-qt. `make install` takes it from `argentum-qt.desktop` in this directory.

`argentum-qt.protocol` does the same for KDE 4.
