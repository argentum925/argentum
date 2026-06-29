#!/usr/bin/env bash
# arg: cross-compile + run the VerusHash 2.2 aarch64 known-answer cross-check.
#
# Proves the ARM NEON-AES (sse2neon) "optimized" path hashes bit-identically to the pure-C
# "portable" path and to the reference vectors in src/test/verushash_tests.cpp -- i.e. an ARM
# node computes the same VerusHash PoW as an x86 node, so there is no architecture split when
# verushash activates. The unit test (src/test/verushash_tests.cpp) proves this on the host
# arch; this script proves it for aarch64 without an ARM machine.
#
# Requires an aarch64 cross toolchain (aarch64-linux-gnu-g++/-gcc). To EXECUTE the result,
# either have qemu-aarch64[-static] (built with ARMv8 crypto) on PATH, set $QEMU to it, or run
# the produced binary on real aarch64 hardware. Overridable: SRC, OUT, CC, CXX, QEMU, QEMU_CPU.
#
#   ./build-and-run.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${SRC:-$(cd "$HERE/../../src" && pwd)}"
OUT="${OUT:-$(mktemp -d)}"
CC="${CC:-aarch64-linux-gnu-gcc}"
CXX="${CXX:-aarch64-linux-gnu-g++}"
QEMU="${QEMU:-$(command -v qemu-aarch64-static || command -v qemu-aarch64 || true)}"

INC="-I $SRC"
# opt path == the src/Makefile.am verus_opt lib flags (AES/CLMUL); port path == baseline, no AES emitted.
OPT="-march=armv8-a+crypto -fno-strict-aliasing -O2 $INC"
PORT="-march=armv8-a -fno-strict-aliasing -O2 $INC"

echo "src=$SRC"
echo "out=$OUT"
$CC  $OPT             -c "$SRC/crypto/haraka.c"                  -o "$OUT/haraka.o"
$CXX $OPT  -std=c++17 -c "$SRC/crypto/verus_clhash.cpp"          -o "$OUT/verus_clhash.o"
$CC  $PORT            -c "$SRC/crypto/haraka_portable.c"         -o "$OUT/haraka_portable.o"
$CXX $PORT -std=c++17 -c "$SRC/crypto/verus_clhash_portable.cpp" -o "$OUT/verus_clhash_portable.o"
$CXX $OPT  -std=c++17 -c "$SRC/crypto/verus_hash.cpp"            -o "$OUT/verus_hash.o"
$CXX $OPT  -std=c++17 -c "$HERE/verus_kat_arm.cpp"               -o "$OUT/main.o"
$CXX -static -o "$OUT/verus_kat_arm" \
    "$OUT/main.o" "$OUT/verus_hash.o" \
    "$OUT/haraka.o" "$OUT/verus_clhash.o" \
    "$OUT/haraka_portable.o" "$OUT/verus_clhash_portable.o"

if [ -z "$QEMU" ]; then
    echo "built $OUT/verus_kat_arm -- no qemu-aarch64 found; run it on an aarch64 host."
    exit 0
fi
echo "--- running under $QEMU (QEMU_CPU=${QEMU_CPU:-max}) ---"
QEMU_CPU="${QEMU_CPU:-max}" "$QEMU" "$OUT/verus_kat_arm"
