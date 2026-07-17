#!/usr/bin/env bash
# arg: build + run the VerusHash 2.2 known-answer cross-check as a NATIVE 32-bit (i686/-m32)
# binary.
#
# Companion to build-and-run.sh (which targets aarch64 under qemu). This one runs on the x86
# host itself in 32-bit mode -- no emulator, real i686 codegen -- because the pure-C PORTABLE
# path has miscompiled on 32-bit x86 before (see crypto/haraka_portable.h: the i686
# from-source guard), which would corrupt the VerusHash digest and split the chain when
# verushash activates. This proves the 32-bit optimized (AES/CLMUL) path, the 32-bit portable
# path, and the reference vectors all agree bit-for-bit.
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
