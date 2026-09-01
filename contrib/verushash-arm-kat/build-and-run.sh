#!/usr/bin/env bash
# arg: cross-compile + run the VerusHash 2.2 aarch64 known-answer cross-check, once per way the
# optimized path can be compiled on aarch64.
#
# VerusHash ships an "optimized" path (x86 AES/CLMUL intrinsics, retargeted to NEON on ARM by
# crypto/sse2neon.h) and a pure-C "portable" path; a node picks one at runtime and they must hash
# bit-identically or ARM and x86 nodes split the chain. src/test/verushash_tests.cpp proves
# opt == port == reference vectors on the host arch; this script proves it for aarch64 without an
# ARM machine, for both modes sse2neon can be compiled in:
#
#   hwcrypto  -march=armv8-a+crypto   sse2neon emits AESE/AESMC + PMULL: a self-built node with
#                                     -march=native, or any build that adds +crypto.
#   release   no -march extension     what ./configure resolves for the verus_opt library on
#                                     aarch64 -- its five flag variables (-mssse3 -msse4.1 -msse4.2
#                                     -maes -mpclmul) are x86-only and come out empty -- so sse2neon
#                                     falls back to its table AES and 8-bit-polynomial CLMUL. This
#                                     is the path the guix aarch64 release runs.
#
# Each binary reports the mode it was compiled in, and this script fails if a variant does not
# report the mode it is for, so the two runs can never silently cover the same code.
#
# Requires an aarch64 cross toolchain (aarch64-linux-gnu-g++/-gcc). To EXECUTE the results,
# either have qemu-aarch64[-static] (built with ARMv8 crypto) on PATH, set $QEMU to it, or run
# the produced binaries on real aarch64 hardware. Overridable: SRC, OUT, CC, CXX, QEMU, QEMU_CPU.
#
#   ./build-and-run.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${SRC:-$(cd "$HERE/../../src" && pwd)}"
OUT="${OUT:-$(mktemp -d)}"
mkdir -p "$OUT"
CC="${CC:-aarch64-linux-gnu-gcc}"
CXX="${CXX:-aarch64-linux-gnu-g++}"
QEMU="${QEMU:-$(command -v qemu-aarch64-static || command -v qemu-aarch64 || true)}"

# port path == the verus_port lib flags: baseline, no AES/CLMUL emitted. The same for both variants.
PORT=(-march=armv8-a -fno-strict-aliasing -O2 -I "$SRC")

# build <variant> [opt -march flag]: the opt path gets the given -march (if any) plus the verus_opt
# lib's mandatory -fno-strict-aliasing, at -O2 (production level).
build() {
    local v=$1; shift
    local opt=("$@" -fno-strict-aliasing -O2 -I "$SRC")
    $CC  "${opt[@]}"      -c "$SRC/crypto/haraka.c"                  -o "$OUT/$v-haraka.o"
    $CXX "${opt[@]}" -std=c++17 -c "$SRC/crypto/verus_clhash.cpp"          -o "$OUT/$v-verus_clhash.o"
    $CC  "${PORT[@]}"     -c "$SRC/crypto/haraka_portable.c"         -o "$OUT/$v-haraka_portable.o"
    $CXX "${PORT[@]}" -std=c++17 -c "$SRC/crypto/verus_clhash_portable.cpp" -o "$OUT/$v-verus_clhash_portable.o"
    $CXX "${opt[@]}" -std=c++17 -c "$SRC/crypto/verus_hash.cpp"            -o "$OUT/$v-verus_hash.o"
    $CXX "${opt[@]}" -std=c++17 -c "$HERE/verus_kat_arm.cpp"               -o "$OUT/$v-main.o"
    $CXX -static -o "$OUT/verus_kat_arm-$v" \
        "$OUT/$v-main.o" "$OUT/$v-verus_hash.o" \
        "$OUT/$v-haraka.o" "$OUT/$v-verus_clhash.o" \
        "$OUT/$v-haraka_portable.o" "$OUT/$v-verus_clhash_portable.o"
}

echo "src=$SRC"
echo "out=$OUT"
build hwcrypto -march=armv8-a+crypto
build release

if [ -z "$QEMU" ]; then
    echo "built $OUT/verus_kat_arm-hwcrypto and $OUT/verus_kat_arm-release -- no qemu-aarch64 found;"
    echo "run both on an aarch64 host: each must end with RESULT: PASS, and report"
    echo "'compiled with ARMv8 crypto: yes' (hwcrypto) / 'no' (release)."
    exit 0
fi
fails=0
for v in hwcrypto release; do
    want=yes; [ "$v" = release ] && want=no
    echo "--- $v: running under $QEMU (QEMU_CPU=${QEMU_CPU:-max}) ---"
    log="$OUT/$v.log"
    if ! QEMU_CPU="${QEMU_CPU:-max}" "$QEMU" "$OUT/verus_kat_arm-$v" | tee "$log"; then
        fails=$((fails + 1))
    fi
    if ! grep -qx "compiled with ARMv8 crypto: $want" "$log"; then
        echo "!! $v: binary does not report 'compiled with ARMv8 crypto: $want' -- it did not test the path it is for"
        fails=$((fails + 1))
    fi
done
if [ "$fails" -ne 0 ]; then
    echo "RESULT: FAIL -- $fails check(s) failed across the two variants"
    exit 1
fi
echo "RESULT: PASS -- both variants: opt==port==KAT with hardware crypto and with the release build's flags"
