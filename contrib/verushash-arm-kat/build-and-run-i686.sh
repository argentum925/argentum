#!/usr/bin/env bash
# arg: try to build the VerusHash 2.2 known-answer cross-check as a NATIVE 32-bit (i686/-m32)
# binary, to show that the build is refused.
#
# Companion to build-and-run.sh (which targets aarch64 under qemu). This one compiles on the x86
# host itself in 32-bit mode -- no emulator. A 32-bit u64 corrupts the VerusHash digest and splits
# consensus from 64-bit peers, so crypto/haraka.h (optimized path) and crypto/haraka_portable.h
# (portable path) each static_assert sizeof(u64) == 8; outside _WIN32, u64 is `unsigned long`,
# which is 32-bit on i686. Expected result: the first compile (crypto/haraka.c, which includes
# crypto/haraka.h) fails on that assert, and set -e stops the script there, so no binary is
# linked or run.
#
# Reuses the shared, architecture-neutral KAT driver verus_kat_arm.cpp (it forces both the opt
# and port paths via ForceCPUVerusOptimized and compares to the vectors from
# src/test/verushash_tests.cpp).
#
# Requires 32-bit gcc/g++ (gcc-multilib / g++-multilib) and 32-bit libstdc++ (/lib32). No qemu.
# Overridable: SRC, OUT, CC, CXX.
#
#   ./build-and-run-i686.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${SRC:-$(cd "$HERE/../../src" && pwd)}"
OUT="${OUT:-$(mktemp -d)}"
CC="${CC:-gcc}"
CXX="${CXX:-g++}"

INC="-I $SRC"
# opt path == the src/Makefile.am verus_opt lib flags, resolved: -mssse3 -msse4.1 -msse4.2
# -maes -mpclmul, plus the mandatory -fno-strict-aliasing. port path == verus_port: baseline
# 32-bit, no SSE/AES emitted, -fno-strict-aliasing only. Both at -O2 (production level; that is
# where the aliasing miscompile the flag guards against would appear).
OPT="-m32 -O2 -fno-strict-aliasing -mssse3 -msse4.1 -msse4.2 -maes -mpclmul $INC"
PORT="-m32 -O2 -fno-strict-aliasing $INC"

echo "src=$SRC"
echo "out=$OUT"
$CC  $OPT             -c "$SRC/crypto/haraka.c"                  -o "$OUT/haraka.o"
$CXX $OPT  -std=c++17 -c "$SRC/crypto/verus_clhash.cpp"          -o "$OUT/verus_clhash.o"
$CC  $PORT            -c "$SRC/crypto/haraka_portable.c"         -o "$OUT/haraka_portable.o"
$CXX $PORT -std=c++17 -c "$SRC/crypto/verus_clhash_portable.cpp" -o "$OUT/verus_clhash_portable.o"
$CXX $OPT  -std=c++17 -c "$SRC/crypto/verus_hash.cpp"            -o "$OUT/verus_hash.o"
$CXX $OPT  -std=c++17 -c "$HERE/verus_kat_arm.cpp"               -o "$OUT/main.o"
$CXX -m32 -o "$OUT/verus_kat_i686" \
    "$OUT/main.o" "$OUT/verus_hash.o" \
    "$OUT/haraka.o" "$OUT/verus_clhash.o" \
    "$OUT/haraka_portable.o" "$OUT/verus_clhash_portable.o"

echo "--- running native 32-bit ($OUT/verus_kat_i686) ---"
file "$OUT/verus_kat_i686"
"$OUT/verus_kat_i686"
