# verushash aarch64 known-answer cross-check

VerusHash 2.2 (argentum's CPU-friendly PoW algo) ships two runtime-selected implementations of its
haraka + CLHASH core: an **optimized** path using hardware AES/CLMUL, and a **portable** pure-C path.
They must produce byte-identical digests, or two nodes on different CPUs would compute different PoW and
split the chain. On ARM the optimized path is the *same* x86-intrinsic source retargeted to NEON
(`AESE`/`AESMC`/`PMULL`) by `src/crypto/sse2neon.h` — a place a bitwise difference could hide, because
x86 `AESENC` and ARM `AESE`+`AESMC` decompose the AES round differently.

`src/test/verushash_tests.cpp` verifies opt == port == fixed known-answer vectors, but only on the host
architecture. This helper runs the same check for **aarch64** without an ARM machine: it cross-compiles a
tiny harness against the real crypto sources and executes it under `qemu-aarch64`, comparing the ARM
NEON-AES path against the pure-C path and the x86 reference vectors.

## Run

```sh
./build-and-run.sh
```

Needs an aarch64 cross toolchain (`aarch64-linux-gnu-g++`/`-gcc`). To execute the result, have a
`qemu-aarch64[-static]` with ARMv8 crypto on `PATH` (or set `QEMU=`), or run the produced binary on real
aarch64 hardware. `QEMU_CPU=max` (the default) exposes the AES/PMULL extensions the optimized path needs.

Expected output ends with:

```
RESULT: PASS -- opt==port==KAT for all 3 vectors; no ARM/x86 consensus-split risk.
```

A `FAIL` (any vector diverging) means the ARM optimized path is not bit-exact and verushash must not be
activated until it is fixed.

## Caveats

- qemu emulates the (deterministic, fully specified) ARMv8 AES/PMULL instructions, so it matches real
  silicon for these ops — but a run on real aarch64 hardware, and inside the guix release build, is the
  final belt-and-suspenders confirmation.
- Only aarch64 is covered; 32-bit ARM is not a shipped target.
