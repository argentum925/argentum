// Copyright (c) 2026 The argentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// arg: standalone aarch64 known-answer cross-check for the VerusHash 2.2 upgrade gate.
// Mirrors the two consensus-critical properties in src/test/verushash_tests.cpp -- (1) the
// AES-NI/CLMUL "optimized" path == the pure-C "portable" path, and (2) fixed inputs hash to
// fixed vectors -- but with no boost/chainparams so it cross-compiles and runs under
// qemu-aarch64. On ARM the optimized path's x86 AES/CLMUL intrinsics are retargeted to NEON
// by crypto/sse2neon.h, which has two modes: hardware AESE/AESMC + PMULL when compiled with
// ARMv8 crypto (-march=armv8-a+crypto), and a table AES + 8-bit-polynomial CLMUL fallback
// otherwise -- the mode a release aarch64 build gets. The banner reports which mode this binary
// was compiled in; build-and-run.sh builds and checks both, so a PASS from each means an ARM node
// computes the same PoW as an x86 node whichever way it was built. See
// contrib/verushash-arm-kat/README.md and build-and-run.sh.
#include <crypto/verus_hash.h>
#include <crypto/verus_clhash.h>

#include <cstdio>
#include <string>
#include <vector>

static std::string hexstr(const unsigned char* p, size_t n) {
    static const char* d = "0123456789abcdef";
    std::string s; s.reserve(n * 2);
    for (size_t i = 0; i < n; i++) { s += d[p[i] >> 4]; s += d[p[i] & 15]; }
    return s;
}

// Identical drive to verushash_tests.cpp::verushash22().
static std::vector<unsigned char> verushash22(const std::vector<unsigned char>& in, bool optimized) {
    ForceCPUVerusOptimized(optimized);
    CVerusHashV2::init();                 // repoint the static haraka fn pointers
    CVerusHashV2 vh(SOLUTION_VERUSHHASH_V2_2);
    vh.Reset();
    vh.Write(in.data(), 80);
    std::vector<unsigned char> out(32);
    vh.Finalize2b(out.data());
    return out;
}
#if defined(__aarch64__) && defined(__ARM_FEATURE_CRYPTO)
static const char* const OPT_MODE = "yes";
static const char* const OPT_LABEL = "opt (NEON hw-AES)";
#elif defined(__aarch64__)
static const char* const OPT_MODE = "no";
static const char* const OPT_LABEL = "opt (sse2neon sw-AES)";
#else
static const char* const OPT_MODE = "n/a (not aarch64)";
static const char* const OPT_LABEL = "opt (AES-NI/CLMUL)";
#endif
static std::vector<unsigned char> filled(unsigned char b) { return std::vector<unsigned char>(80, b); }
static std::vector<unsigned char> patterned() {
    std::vector<unsigned char> v(80);
    for (int i = 0; i < 80; i++) v[i] = (unsigned char)(i * 7 + 1);
    return v;
}

int main() {
    // The reference vectors hard-coded in src/test/verushash_tests.cpp.
    const char* kat[3] = {
        "31b9dc9d3a4ab6fcdc98f19c9ab92e175040857d9193fc7d10a4fffe16454fde", // filled(0x00)
        "274fcc58e9ac414a75daba1cd1beeb9e7f36abf7601dc98603a720df0da98f43", // filled(0xff)
        "c3c8beb0eecf5068867e9e0a756c5389419e809db1770557a4320c4205eaf624", // patterned()
    };
    const char* names[3] = { "filled(0x00)", "filled(0xff)", "patterned()" };
    std::vector<std::vector<unsigned char>> inputs = { filled(0x00), filled(0xff), patterned() };

    std::printf("=== VerusHash 2.2 aarch64 known-answer cross-check ===\n");
    std::printf("IsCPUVerusOptimized() on this host = %d\n", (int)IsCPUVerusOptimized());
    std::printf("compiled with ARMv8 crypto: %s\n\n", OPT_MODE);

    int fails = 0;
    for (int i = 0; i < 3; i++) {
        const auto opt  = verushash22(inputs[i], true);
        const auto port = verushash22(inputs[i], false);
        const std::string ho = hexstr(opt.data(), 32), hp = hexstr(port.data(), 32);
        const bool eq_op = (opt == port);
        const bool eq_ko = (ho == kat[i]);
        const bool eq_kp = (hp == kat[i]);
        std::printf("[%s]\n  %-21s: %s\n  %-21s: %s\n  %-21s: %s\n",
                    names[i], OPT_LABEL, ho.c_str(), "port (pure-C)", hp.c_str(), "ref KAT", kat[i]);
        std::printf("  opt==port: %s | opt==KAT: %s | port==KAT: %s\n\n",
                    eq_op ? "YES" : "NO!!", eq_ko ? "YES" : "NO!!", eq_kp ? "YES" : "NO!!");
        if (!(eq_op && eq_ko && eq_kp)) fails++;
    }

    if (fails == 0) {
        std::printf("RESULT: PASS -- opt==port==KAT for all 3 vectors; no ARM/x86 consensus-split risk.\n");
        return 0;
    }
    std::printf("RESULT: FAIL -- %d/3 vectors diverge; ARM CONSENSUS-SPLIT risk, do NOT activate verushash.\n", fails);
    return 1;
}
