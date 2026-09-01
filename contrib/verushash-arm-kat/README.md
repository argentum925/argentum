# verushash aarch64 known-answer cross-check

VerusHash 2.2 (argentum's CPU-friendly PoW algo) ships two runtime-selected implementations of its
haraka + CLHASH core: an **optimized** path using hardware AES/CLMUL, and a **portable** pure-C path.
They must produce byte-identical digests, or two nodes on different CPUs would compute different PoW and
split the chain. On ARM the optimized path is the *same* x86-intrinsic source retargeted to NEON by
`src/crypto/sse2neon.h`, and sse2neon itself has two modes:

- compiled with ARMv8 crypto (`-march=armv8-a+crypto`) it emits `AESE`/`AESMC` and `PMULL` — a place a
  bitwise difference could hide, because x86 `AESENC` and ARM `AESE`+`AESMC` decompose the AES round
  differently;
- compiled without it, it falls back to a table AES and an 8-bit-polynomial CLMUL. **This is what a
  release build gets:** `./configure` resolves the `verus_opt` library's five flag variables
  (`-mssse3 -msse4.1 -msse4.2 -maes -mpclmul`) to empty on aarch64, they are x86-only, and nothing adds
  `+crypto`. The runtime dispatch (`IsCPUVerusOptimized`, HWCAP AES+PMULL) still selects this path on
  every modern ARM CPU.

`src/test/verushash_tests.cpp` verifies opt == port == fixed known-answer vectors, but only on the host
architecture. This helper runs the same check for **aarch64** without an ARM machine, once per sse2neon
mode: it cross-compiles a tiny harness against the real crypto sources twice — `hwcrypto` with
`-march=armv8-a+crypto`, `release` with the flags `./configure` resolves — and executes both under
`qemu-aarch64`, comparing each ARM optimized path against the pure-C path and the x86 reference vectors.
Each binary prints the mode it was compiled in, and the script fails if a variant reports the wrong one.

## Run

```sh
./build-and-run.sh
```

Needs an aarch64 cross toolchain (`aarch64-linux-gnu-g++`/`-gcc`). To execute the results, have a
`qemu-aarch64[-static]` with ARMv8 crypto on `PATH` (or set `QEMU=`), or run the two produced binaries
on real aarch64 hardware. `QEMU_CPU=max` (the default) exposes the AES/PMULL extensions the `hwcrypto`
variant needs.

Expected output: each variant prints `compiled with ARMv8 crypto: yes` (`hwcrypto`) or `no` (`release`)
and ends with

```
RESULT: PASS -- opt==port==KAT for all 3 vectors; no ARM/x86 consensus-split risk.
```

and the script ends with

```
RESULT: PASS -- both variants: opt==port==KAT with hardware crypto and with the release build's flags
```

A `FAIL` from either variant (any vector diverging, or a variant not reporting its mode) means an ARM
optimized path is not bit-exact and verushash must not be activated until it is fixed.

## Caveats

- qemu emulates the (deterministic, fully specified) ARMv8 AES/PMULL instructions, so it matches real
  silicon for these ops — but a run on real aarch64 hardware, and inside the guix release build, is the
  final belt-and-suspenders confirmation.
- Only aarch64 is covered; 32-bit ARM is not a shipped target.
