> ⚠️ **Not yet reviewed for argentum.** Only branding has been updated in this document; its argentum-specific details (versions, dependencies, paths, endpoints, etc.) have not yet been thoroughly reviewed for accuracy.

Deterministic macOS DMG Notes.

Working macOS DMGs are created in Linux by combining a recent clang,
the Apple binutils (ld, ar, etc) and DMG authoring tools.

Apple uses clang extensively for development and has upstreamed the necessary
functionality so that a vanilla clang can take advantage. It supports the use
of -F, -target, -mmacosx-version-min, and --sysroot, which are all necessary
when building for macOS.

Apple's version of binutils (called cctools) contains lots of functionality
missing in the FSF's binutils. In addition to extra linker options for
frameworks and sysroots, several other tools are needed as well such as
install_name_tool, lipo, and nmedit. These do not build under linux, so they
have been patched to do so. The work here was used as a starting point:
[mingwandroid/toolchain4](https://github.com/mingwandroid/toolchain4).

In order to build a working toolchain, the following source packages are needed
from Apple: cctools, dyld, and ld64.

These tools inject timestamps by default, which produce non-deterministic
binaries. The ZERO_AR_DATE environment variable is used to disable that.

This version of cctools has been patched to use the current version of clang's
headers and its libLTO.so rather than those from llvmgcc, as it was
originally done in toolchain4.

To complicate things further, all builds must target an Apple SDK. These SDKs
are free to download, but not redistributable.
To obtain it, register for a developer account, then download [Xcode_12.2.xip](https://download.developer.apple.com/Developer_Tools/Xcode_12.2/Xcode_12.2.xip).

This file is several gigabytes in size, but the build only consumes an
extracted-SDK tarball generated from it by contrib/macdeploy/gen-sdk:
```
Xcode-12.2-12B45b-extracted-SDK-with-libcxx-headers.tar.gz
```

Unfortunately, the usual linux tools (7zip, hpmount, loopback mount) are incapable of opening this file.
To create a tarball suitable for Gitian input, there are two options:

Using macOS, you can extract the `.xip` archive, and then generate the SDK tarball with:
```
  $ xip -x Xcode_12.2.xip
  $ ./contrib/macdeploy/gen-sdk '/path/to/Xcode.app'
```

Alternatively, on Linux you can extract `Xcode.app` from the `.xip` archive
with `extract_xcode.py` from apple-sdk-tools and then run the same script (see
[contrib/macdeploy/README.md](../contrib/macdeploy/README.md) for details).

```bash
python3 apple-sdk-tools/extract_xcode.py -f Xcode_12.2.xip | cpio -d -i
./contrib/macdeploy/gen-sdk '/path/to/Xcode.app'
```

The Gitian descriptors build 2 sets of files: Linux tools, then Apple binaries
which are created using these tools. The build process has been designed to
avoid including the SDK's files in Gitian's outputs. All interim tarballs are
fully deterministic and may be freely redistributed.

xorrisofs is used to create the initial, uncompressed DMG image.

xorrisofs cannot compress DMGs, so afterwards, the 'dmg' tool from the
libdmg-hfsplus project is used to compress the recombined, signed dmg in the
signer step; the unsigned dmg is the raw xorrisofs image. The tool is built
from [planetbeing/libdmg-hfsplus](https://github.com/planetbeing/libdmg-hfsplus)
at a pinned commit (depends/packages/native_libdmg-hfsplus.mk).

The 'dmg' tool has the ability to create DMGs from scratch as well, but this
functionality is broken. Only the compression feature is currently used.

Background images and other features can be added to DMG files by inserting a
.DS_Store before creation. This is generated inside
contrib/macdeploy/macdeployqtplus using the ds_store and mac_alias Python
packages.

As of OS X 10.9 Mavericks, using an Apple-blessed key to sign binaries is a
requirement in order to satisfy the new Gatekeeper requirements. Because this
private key cannot be shared, we'll have to be a bit creative in order for the
build process to remain somewhat deterministic. Here's how it works:

- Builders use Gitian to create an unsigned release. This outputs an unsigned
  dmg which users may choose to bless and run. It also outputs an unsigned app
  structure in the form of a tarball, which also contains all of the tools
  that have been previously (deterministically) built in order to create a
  final dmg.
- The Apple keyholder uses this unsigned app to create a detached signature,
  using the script that is also included there.
- Builders feed the unsigned app + detached signature back into Gitian. It
  uses the pre-built tools to recombine the pieces into a deterministic dmg.
