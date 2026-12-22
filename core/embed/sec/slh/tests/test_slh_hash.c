// Host test: prints F, H, PRF, streamed T, a chain and a WOTS leaf for every
// backend, including the HASH peripheral backend on a mock peripheral.
// check_slh_hash.py recomputes them with hashlib and compares. The SHA-2
// leaves are also checked against the vendored sphincsplus here.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <sec/slh_bench.h>
#include <sec/slh_hash.h>

#include "slh_hw_mock.h"

void ref_wots_leaf(uint8_t out[16], const uint8_t *pk_seed,
                   const uint8_t *sk_seed, uint32_t layer, uint64_t tree,
                   uint32_t keypair);

static void hex(const char *name, unsigned n, const char *kind,
                const uint8_t *v) {
  printf("%s %u %s ", name, n, kind);
  for (unsigned i = 0; i < n; i++) printf("%02x", v[i]);
  printf("\n");
}

static void run(const slh_hash_vt *vt, uint8_t n) {
  uint8_t pk[SLH_MAX_N], sk[SLH_MAX_N], in[53 * SLH_MAX_N], out[SLH_MAX_N];
  for (unsigned i = 0; i < sizeof(in); i++) in[i] = (uint8_t)(7 * i + 1);
  for (unsigned i = 0; i < n; i++) {
    pk[i] = (uint8_t)i;
    sk[i] = (uint8_t)(0x80 + i);
  }
  slh_hash_ctx hc;
  slh_hash_init(&hc, vt, n, pk, sk);

  slh_adrs a;
  slh_adrs_init(&a, vt->adrs_layout);
  slh_adrs_set_layer(&a, 3);
  slh_adrs_set_tree(&a, 0x0102030405060708ull);
  slh_adrs_set_type(&a, SLH_ADRS_FORS_TREE);
  slh_adrs_set_word(&a, 1, 7);
  slh_adrs_set_word(&a, 2, 9);
  slh_adrs_set_word(&a, 3, 0x1234);

  uint32_t din = mock_din_writes;
  slh_thash(&hc, out, &a, in, n);
  hex(vt->name, n, "F", out);
  uint32_t f_din = mock_din_writes - din;
  slh_thash(&hc, out, &a, in, 2 * n);
  hex(vt->name, n, "H", out);
  slh_prf(&hc, out, &a);
  hex(vt->name, n, "PRF", out);

  // T over 35 nodes in uneven pieces, to cross block boundaries.
  static const size_t pieces[] = {1, 5, 17, 64, 3, 128, 63, 0, 200};
  slh_stream st;
  slh_t_begin(&st, &hc, &a);
  size_t done = 0, total = 35u * n;
  for (unsigned i = 0; done < total; i = (i + 1) % 9) {
    size_t take = pieces[i] < total - done ? pieces[i] : total - done;
    slh_t_absorb(&st, in + done, take);
    done += take;
  }
  slh_t_finish(&st, out);
  hex(vt->name, n, "T35", out);

  // Chain: hash addresses 3..17 from `in`, and the backend slot against
  // the generic loop.
  slh_adrs c;
  slh_adrs_init(&c, vt->adrs_layout);
  slh_adrs_set_layer(&c, 2);
  slh_adrs_set_tree(&c, 0x1122334455667788ull);
  slh_adrs_set_type(&c, SLH_ADRS_WOTS_HASH);
  slh_adrs_set_word(&c, 1, 5);
  slh_adrs_set_word(&c, 2, 6);
  din = mock_din_writes;
  slh_chain(&hc, out, in, &c, 3, 15);
  uint32_t chain_din = mock_din_writes - din;
  hex(vt->name, n, "CHAIN", out);
  uint8_t gen[SLH_MAX_N];
  slh_chain_generic(&hc, gen, in, &c, 3, 15);
  if (memcmp(gen, out, n) != 0) {
    printf("FAIL %s n=%u chain slot differs from generic loop\n", vt->name, n);
  }

  slh_wots_params p = n == 16 ? (slh_wots_params){35, 16, 0, 0, 0}
                              : (slh_wots_params){53, 8, 0, 0, 0};
  slh_wots_leaf(&hc, out, &p, 4, 0x0a0b0c0d0eull, 77);
  hex(vt->name, n, "LEAF", out);
  if (n == 16 && strncmp(vt->name, "sha2", 4) == 0) {
    uint8_t ref[16];
    ref_wots_leaf(ref, pk, sk, 4, 0x0a0b0c0d0eull, 77);
    printf("%s sphincsplus leaf %s\n", vt->name,
           memcmp(ref, out, 16) == 0 ? "match" : "MISMATCH");
  }
  if (vt == &slh_hash_sha2_hw_reseed) {
    printf("busstats %s n=%u F %u DIN writes, chain %u per step\n", vt->name, n,
           f_din, chain_din / 15);
  }
}

int main(void) {
  const slh_hash_vt *vts[] = {
      &slh_hash_sha2,     &slh_hash_sha2_opt, &slh_hash_sha2_small,
      &slh_hash_shake,    &slh_hash_shake128, &slh_hash_keccak,
      &slh_hash_keccak_c, &slh_hash_blake2,   &slh_hash_sha2_hw_reseed};
  for (unsigned i = 0; i < sizeof(vts) / sizeof(vts[0]); i++) {
    run(vts[i], 16);
    run(vts[i], 20);
  }
#if SLH_HASH_BLAKE2S
  run(&slh_hash_blake2s, 16);  // Starknet L1's BLAKE2s: n = 16 only
#endif
  // The device benchmarks' fixtures must give the same answers.
  for (size_t i = 0; i < slh_bench_variant_count; i++) {
    const slh_bench_variant *v = &slh_bench_variants[i];
    static const char *kinds[] = {"F", "H", "PRF", "T35", "CHAIN", "LEAF"};
    for (int op = SLH_OP_F; op <= SLH_OP_LEAF; op++) {
      uint8_t out[SLH_MAX_N];
      slh_bench_run(v, op, 2, out);
      hex(v->name, v->n, kinds[op], out);
    }
  }
  for (size_t i = 0; i < slh_bench_variant_count; i++) {
    slh_bench_op op = slh_bench_kat(&slh_bench_variants[i]);
    printf("kat %s %s\n", slh_bench_variants[i].name,
           op == SLH_OP_COUNT ? "ok" : "FAIL");
  }
  printf("sizeof slh_hash_ctx %zu slh_stream %zu\n", sizeof(slh_hash_ctx),
         sizeof(slh_stream));
  return 0;
}
