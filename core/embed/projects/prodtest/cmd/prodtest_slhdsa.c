/*
 * This file is part of the Trezor project, https://trezor.io/
 *
 * Copyright (c) SatoshiLabs
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <rtl/cli.h>
#include <sys/rng.h>
#include <sec/xsha256.h>
#include <sys/systick.h>

#include "sha2.h"  // trezor-crypto, for sha256_Raw()

#include <../vendor/sphincsplus/ref/api.h>
#include <../vendor/sphincsplus/ref/context.h>
#include <../vendor/sphincsplus/ref/sha2.h>
#include <../vendor/sphincsplus/ref/thash.h>

int g_sha256_perfc_init_calls;
int g_sha256_perfc_inc_blocks_calls;
int g_sha256_perfc_inc_blocks;
int g_sha256_perfc_finalize_calls;
int g_sha256_perfc_finalize_bytes;
int g_sha256_perfc_oneshot_calls;
int g_sha256_perfc_oneshot_bytes;

static void clear_perf_counters() {
  g_sha256_perfc_init_calls = 0;
  g_sha256_perfc_inc_blocks_calls = 0;
  g_sha256_perfc_inc_blocks = 0;
  g_sha256_perfc_finalize_calls = 0;
  g_sha256_perfc_finalize_bytes = 0;
  g_sha256_perfc_oneshot_calls = 0;
  g_sha256_perfc_oneshot_bytes = 0;
}

static void trace_perf_counters(cli_t* cli) {
  cli_trace(cli, "SHA256 performance counters:");
  cli_trace(cli, "  init calls:           %d", g_sha256_perfc_init_calls);
  cli_trace(cli, "  inc blocks calls:     %d", g_sha256_perfc_inc_blocks_calls);
  cli_trace(cli, "  inc blocks processed: %d", g_sha256_perfc_inc_blocks);
  cli_trace(cli, "  finalize calls:       %d", g_sha256_perfc_finalize_calls);
  cli_trace(cli, "  finalize bytes:       %d", g_sha256_perfc_finalize_bytes);
  cli_trace(cli, "  oneshot calls:        %d", g_sha256_perfc_oneshot_calls);
  cli_trace(cli, "  oneshot bytes:        %d", g_sha256_perfc_oneshot_bytes);
}

// Compares xsha256_oneshot() with the trezor-crypto software SHA-256 for
// every input length the one-shot path accepts, at an unaligned offset.
static bool xsha256_oneshot_selftest(cli_t* cli) {
  uint8_t data[1 + XSHA256_ONESHOT_MAX_BYTES];
  for (size_t i = 0; i < sizeof(data); i++) {
    data[i] = (uint8_t)(0x5a ^ (i * 37));
  }

  for (size_t len = 0; len <= XSHA256_ONESHOT_MAX_BYTES; len++) {
    uint8_t hw[32], sw[32];
    xsha256_oneshot(hw, data + 1, len);
    sha256_Raw(data + 1, len, sw);
    if (memcmp(hw, sw, sizeof(hw)) != 0) {
      cli_error(cli, CLI_ERROR_FATAL, "xsha256_oneshot mismatch at length %d",
                (int)len);
      return false;
    }
  }
  cli_trace(cli, "xsha256_oneshot matches software SHA-256 for 0..%d bytes",
            XSHA256_ONESHOT_MAX_BYTES);
  return true;
}

// Compares xsha256_seeded_final() with software SHA-256 of seed || suffix
// for every suffix length it accepts, at an unaligned suffix offset.
static bool xsha256_seeded_selftest(cli_t* cli) {
  uint32_t seed_block[16];
  uint8_t msg[64 + XSHA256_SEEDED_MAX_BYTES + 1];
  for (size_t i = 0; i < sizeof(msg); i++) {
    msg[i] = (uint8_t)(0xa5 ^ (i * 53));
  }
  memcpy(seed_block, msg, sizeof(seed_block));
  const uint8_t* suffix = msg + 64 + 1;
  uint8_t sw_input[64 + XSHA256_SEEDED_MAX_BYTES];
  memcpy(sw_input, msg, 64);
  memcpy(sw_input + 64, suffix, XSHA256_SEEDED_MAX_BYTES);

  for (size_t len = 4; len <= XSHA256_SEEDED_MAX_BYTES; len++) {
    uint8_t hw[32], sw[32];
    xsha256_seeded_final(hw, seed_block, suffix, len);
    sha256_Raw(sw_input, 64 + len, sw);
    if (memcmp(hw, sw, sizeof(hw)) != 0) {
      cli_error(cli, CLI_ERROR_FATAL,
                "xsha256_seeded_final mismatch at length %d", (int)len);
      return false;
    }
  }
  cli_trace(cli, "xsha256_seeded_final matches software SHA-256 for 4..%d bytes",
            XSHA256_SEEDED_MAX_BYTES);
  return true;
}

static void prodtest_test_slhdsa(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  if (!xsha256_oneshot_selftest(cli) || !xsha256_seeded_selftest(cli)) {
    return;
  }

  cli_trace(cli, "crypto_sign_secretkeybytes() -> %d",
            crypto_sign_secretkeybytes());
  cli_trace(cli, "crypto_sign_publickeybytes() -> %d",
            crypto_sign_publickeybytes());
  cli_trace(cli, "crypto_sign_bytes() -> %d", crypto_sign_bytes());
  cli_trace(cli, "crypto_sign_seedbytes() -> %d", crypto_sign_seedbytes());

  unsigned char pub_key[CRYPTO_PUBLICKEYBYTES];
  unsigned char sec_key[CRYPTO_SECRETKEYBYTES];

  unsigned char msg[] = "Test message for SLHDSA signature";

  unsigned char sig[CRYPTO_BYTES];
  unsigned int sig_len = 0;

  crypto_sign_keypair(pub_key, sec_key);

  ticks_t start;
  uint32_t duration;

  cli_trace(cli, "Signing message using SLHDSA...");

  clear_perf_counters();
  start = systick_ms();
  crypto_sign_signature(sig, &sig_len, msg, sizeof(msg), sec_key);
  duration = systick_ms() - start;

  cli_trace(cli, "Signed in %u.%03u s", duration / 1000, duration % 1000);
  trace_perf_counters(cli);

  cli_trace(cli, "Verifying signature using SLHDSA...");

  clear_perf_counters();
  start = systick_ms();
  int rc = crypto_sign_verify(sig, sig_len, msg, sizeof(msg), pub_key);
  duration = systick_ms() - start;

  cli_trace(cli, "Verified in %u.%03u s", duration / 1000, duration % 1000);
  trace_perf_counters(cli);

  cli_trace(cli, "Signature verification result: %s",
            (rc == 0) ? "OK" : "FAIL");

  cli_ok(cli, "");
}

void randombytes(unsigned char* x, unsigned long long xlen) {
  rng_fill_buffer(x, xlen);
}

void prodtest_test_hash(cli_t* cli) {
  const char* test_vec = cli_arg(cli, "test-vector");

  uint8_t digest[32];

  xsha256_ctx_t ctx1;
  xsha256_init(&ctx1);

#if XSHA256_CONTEXT_SAVING
  // Test context saving/restoring
  xsha256_ctx_t ctx2;
  xsha256_init(&ctx2);
#endif

  xsha256_update(&ctx1, (const uint8_t*)test_vec, strlen(test_vec));

#if XSHA256_CONTEXT_SAVING
  const char* test_vec2 =
      "xxx232132130-391oakjdlksjfodkjfssdlkfns<;"
      "fdsfposdfspdofispdofisdopfidspfoisf";
  xsha256_update(&ctx2, (const uint8_t*)test_vec2, strlen(test_vec2));
#endif

  xsha256_digest(&ctx1, digest);

  cli_ok_hexdata(cli, digest, sizeof(digest));
}

// ---------------------------------------------------------------------------
// Cycle benchmarks (DWT CYCCNT)
// ---------------------------------------------------------------------------

#define BENCH_CALLS 100000

static void cyccnt_enable(void) {
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  DWT->CYCCNT = 0;
  DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
}

// Prints cycles per call with one decimal place. Every loop below chains its
// output into its next input, so calls cannot overlap or be optimized out.
static void bench_report(cli_t* cli, const char* name, uint32_t cycles,
                         uint32_t calls, uint32_t loop_overhead) {
  uint32_t net = cycles > loop_overhead ? cycles - loop_overhead : 0;
  uint32_t x10 = (uint32_t)(((uint64_t)net * 10 + calls / 2) / calls);
  cli_trace(cli, "  %-34s %6u.%u cycles/call", name, x10 / 10, x10 % 10);
}

#define BENCH_LOOP(cycles_var, body)            \
  do {                                          \
    uint32_t _t0 = DWT->CYCCNT;                 \
    for (uint32_t _i = 0; _i < BENCH_CALLS; _i++) { \
      body;                                     \
    }                                           \
    cycles_var = DWT->CYCCNT - _t0;             \
  } while (0)

static void prodtest_bench_slhdsa(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  cyccnt_enable();

  spx_ctx ctx;
  rng_fill_buffer(ctx.pub_seed, sizeof(ctx.pub_seed));
  rng_fill_buffer(ctx.sk_seed, sizeof(ctx.sk_seed));
  seed_state(&ctx);

  uint32_t addr[8];
  rng_fill_buffer(addr, sizeof(addr));

  // F suffix (padded): ADRS^c || M; F input (unpadded): pk_seed || ADRS^c || M
  uint32_t suffix_w[(SPX_SHA256_ADDR_BYTES + SPX_N + 3) / 4];
  uint32_t full_w[(SPX_N + SPX_SHA256_ADDR_BYTES + SPX_N + 3) / 4];
  uint8_t* suffix = (uint8_t*)suffix_w;
  uint8_t* full = (uint8_t*)full_w;
  memcpy(suffix, addr, SPX_SHA256_ADDR_BYTES);
  memcpy(full, ctx.pub_seed, SPX_N);
  memcpy(full + SPX_N, addr, SPX_SHA256_ADDR_BYTES);

  uint8_t m[SPX_N] = {0};
  uint8_t digest[32] = {0};
  uint32_t overhead, c;

  cli_trace(cli, "Cycles per call, %u calls each, %u MHz:", BENCH_CALLS,
            (unsigned)(SystemCoreClock / 1000000));

  // Empty loop with the same chaining load/store as the measured loops
  BENCH_LOOP(overhead, { m[0] ^= digest[0]; __asm__ volatile("" ::: "memory"); });

  // Whole F call, as used during signing
  BENCH_LOOP(c, thash_f_padded(m, m, &ctx, addr));
  bench_report(cli, "F padded (thash_f_padded)", c, BENCH_CALLS, overhead);
  BENCH_LOOP(c, thash_f_unpadded(m, m, &ctx, addr));
  bench_report(cli, "F unpadded (thash_f_unpadded)", c, BENCH_CALLS, overhead);

  // Hash part only: the sphincsplus wrapper with its counters plus driver
  BENCH_LOOP(c, {
    sha256_seeded(digest, ctx.seed_block, suffix, SPX_SHA256_ADDR_BYTES + SPX_N);
    suffix[SPX_SHA256_ADDR_BYTES] = digest[0];
  });
  bench_report(cli, "  hash: sha256_seeded, 38 B", c, BENCH_CALLS, overhead);
  BENCH_LOOP(c, {
    sha256(digest, full, SPX_N + SPX_SHA256_ADDR_BYTES + SPX_N);
    full[SPX_N + SPX_SHA256_ADDR_BYTES] = digest[0];
  });
  bench_report(cli, "  hash: sha256 (one-shot), 54 B", c, BENCH_CALLS, overhead);

  // Driver only
  BENCH_LOOP(c, {
    xsha256_seeded_final(digest, ctx.seed_block, suffix,
                         SPX_SHA256_ADDR_BYTES + SPX_N);
    suffix[SPX_SHA256_ADDR_BYTES] = digest[0];
  });
  bench_report(cli, "  driver: xsha256_seeded_final", c, BENCH_CALLS, overhead);
  BENCH_LOOP(c, {
    xsha256_oneshot(digest, full, SPX_N + SPX_SHA256_ADDR_BYTES + SPX_N);
    full[SPX_N + SPX_SHA256_ADDR_BYTES] = digest[0];
  });
  bench_report(cli, "  driver: xsha256_oneshot", c, BENCH_CALLS, overhead);

  cli_trace(cli, "  (loop overhead subtracted: %u.%u cycles/call)",
            overhead / BENCH_CALLS, (overhead * 10 / BENCH_CALLS) % 10);

  cli_ok(cli, "");
}

// Calls memcpy through a volatile pointer so the compiler can neither inline
// it nor see the size: this is the cost of every out-of-line memcpy call.
static void* (*volatile g_memcpy_ptr)(void*, const void*, size_t) = memcpy;

static void prodtest_bench_memcpy(cli_t* cli) {
  if (cli_arg_count(cli) > 0) {
    cli_error_arg_count(cli);
    return;
  }

  cyccnt_enable();

  static uint32_t src_w[80], dst_w[80];
  uint8_t* src = (uint8_t*)src_w;
  uint8_t* dst = (uint8_t*)dst_w;
  for (size_t i = 0; i < sizeof(src_w); i++) {
    src[i] = (uint8_t)i;
  }

  uint32_t overhead, c;
  BENCH_LOOP(overhead, { src[0] ^= dst[0]; __asm__ volatile("" ::: "memory"); });

  cli_trace(cli, "memcpy cycles per copy, %u copies each:", BENCH_CALLS);
  cli_trace(cli, "  %5s %10s %10s %10s", "bytes", "lib", "lib-unal", "inline");

  static const size_t sizes[] = {4, 8, 16, 32, 64, 256};
  for (size_t k = 0; k < sizeof(sizes) / sizeof(sizes[0]); k++) {
    size_t n = sizes[k];
    uint32_t lib, unal, inl = 0;

    BENCH_LOOP(c, { g_memcpy_ptr(dst, src, n); src[0] ^= dst[1]; });
    lib = c;
    BENCH_LOOP(c, { g_memcpy_ptr(dst + 1, src + 3, n); src[3] ^= dst[2]; });
    unal = c;

#define INLINE_CASE(N)                                                     \
  case N:                                                                  \
    BENCH_LOOP(c, { __builtin_memcpy(dst, src, N); src[0] ^= dst[1];       \
                    __asm__ volatile("" ::: "memory"); });                 \
    inl = c;                                                               \
    break;
    switch (n) {
      INLINE_CASE(4)
      INLINE_CASE(8)
      INLINE_CASE(16)
      INLINE_CASE(32)
      INLINE_CASE(64)
      INLINE_CASE(256)
    }
#undef INLINE_CASE

    uint32_t v[3] = {lib, unal, inl};
    uint32_t x10[3];
    for (int j = 0; j < 3; j++) {
      uint32_t net = v[j] > overhead ? v[j] - overhead : 0;
      x10[j] = (uint32_t)(((uint64_t)net * 10 + BENCH_CALLS / 2) / BENCH_CALLS);
    }
    cli_trace(cli, "  %5u %8u.%u %8u.%u %8u.%u", (unsigned)n, x10[0] / 10,
              x10[0] % 10, x10[1] / 10, x10[1] % 10, x10[2] / 10, x10[2] % 10);
  }

  cli_ok(cli, "");
}

// clang-format off
PRODTEST_CLI_CMD(
  .name = "test-slhdsa",
  .func = prodtest_test_slhdsa,
  .info = "Perform SLHDSA self-test",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "test-hash",
  .func = prodtest_test_hash,
  .info = "Test hardware hash unit",
  .args = "<test-vector>"
);

PRODTEST_CLI_CMD(
  .name = "bench-slhdsa",
  .func = prodtest_bench_slhdsa,
  .info = "Cycle counts of padded and unpadded F",
  .args = ""
);

PRODTEST_CLI_CMD(
  .name = "bench-memcpy",
  .func = prodtest_bench_memcpy,
  .info = "Cycle counts of library vs inline memcpy",
  .args = ""
);
