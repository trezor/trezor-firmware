/**
 * Copyright (c) Trezor Company s.r.o.
 *
 * Permission is hereby granted, free of charge, to any person obtaining
 * a copy of this software and associated documentation files (the "Software"),
 * to deal in the Software without restriction, including without limitation
 * the rights to use, copy, modify, merge, publish, distribute, sublicense,
 * and/or sell copies of the Software, and to permit persons to whom the
 * Software is furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included
 * in all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
 * OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
 * THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
 * OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
 * ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR
 * OTHER DEALINGS IN THE SOFTWARE.
 */

#include "lean_sphincs.h"

#include <string.h>

#include "memzero.h"
#include "sha3.h"

// The security parameter: the length of every hash value, PK.seed and node.
#define N 16

// WOTS+C: v chains of 2^w - 1 steps, codewords summing to TARGET_SUM.
#define CHAIN_LEN 4
#define V 64
#define TARGET_SUM 128
#define COUNTER_LEN 4

// The hypertree: three layers of heights 8, 8 and 10, bottom first.
#define LAYERS 3
#define TOP_HEIGHT 10
#define MAX_TREE_HEIGHT 10
static const uint32_t LAYER_HEIGHTS[LAYERS] = {8, 8, TOP_HEIGHT};

// FORS: 24 trees of height 10.
#define FORS_TREES 24
#define FORS_HEIGHT 10

// The message digest (FIPS 205 Algorithm 19): 30 bytes of FORS leaves, 3
// bytes of tree index and 1 byte of bottom leaf index, from two Keccak calls.
#define MD_BYTES 30
#define DIGEST_CALLS 2
#define TREE_INDEX_BITS 18

#define FORS_OPENING_SIZE (N + FORS_HEIGHT * N)
#define LAYER_SIG_SIZE(height) (COUNTER_LEN + V * N + (height) * N)
#define FORS_SIG_OFFSET N
#define LAYERS_SIG_OFFSET (FORS_SIG_OFFSET + FORS_TREES * FORS_OPENING_SIZE)

_Static_assert(LAYERS_SIG_OFFSET + LAYER_SIG_SIZE(8) + LAYER_SIG_SIZE(8) +
                       LAYER_SIG_SIZE(TOP_HEIGHT) ==
                   LEAN_SPHINCS_SIG_SIZE,
               "leanSPHINCS signature size");
_Static_assert(2 * N == LEAN_SPHINCS_PUBKEY_SIZE, "leanSPHINCS key size");

// Address types (FIPS 205 4.2), and WOTS+C's encoding.
#define ADRS_WOTS_HASH 0
#define ADRS_WOTS_PK 1
#define ADRS_TREE 2
#define ADRS_FORS_TREE 3
#define ADRS_FORS_ROOTS 4
#define ADRS_WOTS_PRF 5
#define ADRS_FORS_PRF 6
#define ADRS_WOTS_ENC 7
#define ADRS_LEN 32

// Hashed before SK.seed when deriving PK.seed and SK.prf, and the context of
// PRF_msg's message framing.
static const uint8_t SEED_TAG[] = {'l', 'e', 'a', 'n', 'S', 'P',
                                   'H', 'I', 'N', 'C', 'S'};

// The signer builds the top tree once and keeps its nodes at this height, so
// that the top layer's path costs one subtree of 2^TOP_SPLIT leaves.
#define TOP_SPLIT 4

// Progress units: one per one-time key built, FORS_TREE_UNITS per FORS tree.
#define FORS_TREE_UNITS 12
#define PUBLIC_KEY_UNITS (1u << TOP_HEIGHT)
#define SIGN_UNITS                                                             \
  ((1u << TOP_HEIGHT) + FORS_TREES * FORS_TREE_UNITS + (1u << 8) + (1u << 8) + \
   (1u << TOP_SPLIT))

typedef struct {
  uint8_t sk_seed[LEAN_SPHINCS_SECRET_KEY_SIZE];
  uint8_t sk_prf[32];
  uint8_t pk_seed[N];
  lean_sphincs_progress_fn progress;
  void *progress_ctx;
  uint32_t done;
  uint32_t total;
} ctx_t;

// A one-time key of the hypertree: its layer from the bottom, its tree on
// that layer, and its leaf in that tree.
typedef struct {
  uint32_t layer;
  uint64_t tree;
  uint32_t leaf;
} ots_key;

static void put_u32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)(v >> 24);
  p[1] = (uint8_t)(v >> 16);
  p[2] = (uint8_t)(v >> 8);
  p[3] = (uint8_t)v;
}

static uint32_t get_u32(const uint8_t *p) {
  return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
         ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void report(ctx_t *ctx, uint32_t units) {
  ctx->done += units;
  if (ctx->progress) {
    ctx->progress(ctx->progress_ctx, ctx->done, ctx->total);
  }
}

// ADRS: layer (bytes 0..4), tree (4..16, 64 bits used), type (16..20), then
// the key pair (20..24), the chain or tree height (24..28) and the hash or
// tree index (28..32).
static void adrs_init(uint8_t a[ADRS_LEN], uint32_t layer, uint64_t tree,
                      uint32_t type) {
  memset(a, 0, ADRS_LEN);
  put_u32(a, layer);
  put_u32(a + 8, (uint32_t)(tree >> 32));
  put_u32(a + 12, (uint32_t)tree);
  put_u32(a + 16, type);
}

static void adrs_key(uint8_t a[ADRS_LEN], const ots_key *k, uint32_t type) {
  adrs_init(a, k->layer, k->tree, type);
  put_u32(a + 20, k->leaf);
}

// F, H, T_l and PRF: Trunc_n(Keccak-256(PK.seed || ADRS || M)).
static void thash(const uint8_t pk_seed[N], const uint8_t adrs[ADRS_LEN],
                  const uint8_t *m, size_t m_len, uint8_t out[N]) {
  SHA3_CTX h = {0};
  uint8_t d[32] = {0};
  keccak_256_Init(&h);
  keccak_Update(&h, pk_seed, N);
  keccak_Update(&h, adrs, ADRS_LEN);
  keccak_Update(&h, m, m_len);
  keccak_Final(&h, d);
  memcpy(out, d, N);
  memzero(d, sizeof(d));
}

// PK.seed = Trunc_n(H(tag || SK.seed || 0)), SK.prf = H(tag || SK.seed || 1).
static void expand_key(ctx_t *ctx, const uint8_t sk[32],
                       lean_sphincs_progress_fn progress, void *progress_ctx,
                       uint32_t total) {
  memset(ctx, 0, sizeof(*ctx));
  memcpy(ctx->sk_seed, sk, LEAN_SPHINCS_SECRET_KEY_SIZE);
  uint8_t d[32] = {0};
  for (uint8_t domain = 0; domain < 2; domain++) {
    SHA3_CTX h = {0};
    keccak_256_Init(&h);
    keccak_Update(&h, SEED_TAG, sizeof(SEED_TAG));
    keccak_Update(&h, sk, LEAN_SPHINCS_SECRET_KEY_SIZE);
    keccak_Update(&h, &domain, 1);
    keccak_Final(&h, d);
    if (domain == 0) {
      memcpy(ctx->pk_seed, d, N);
    } else {
      memcpy(ctx->sk_prf, d, sizeof(ctx->sk_prf));
    }
  }
  memzero(d, sizeof(d));
  ctx->progress = progress;
  ctx->progress_ctx = progress_ctx;
  ctx->total = total;
}

// PRF_msg(SK.prf, opt_rand, M') with M' = 0 || len(ctx) || ctx || M, the
// context being the scheme tag.
static void prf_msg(const uint8_t sk_prf[32], const uint8_t opt_rand[N],
                    const uint8_t msg[LEAN_SPHINCS_MESSAGE_SIZE],
                    uint8_t out[N]) {
  const uint8_t frame[2] = {0, (uint8_t)sizeof(SEED_TAG)};
  SHA3_CTX h = {0};
  uint8_t d[32] = {0};
  keccak_256_Init(&h);
  keccak_Update(&h, sk_prf, 32);
  keccak_Update(&h, opt_rand, N);
  keccak_Update(&h, frame, sizeof(frame));
  keccak_Update(&h, SEED_TAG, sizeof(SEED_TAG));
  keccak_Update(&h, msg, LEAN_SPHINCS_MESSAGE_SIZE);
  keccak_Final(&h, d);
  memcpy(out, d, N);
  memzero(d, sizeof(d));
}

// H_msg in counter mode, H(R || PK.seed || PK.root || M || BE32(i)), read as
// the bottom leaf index and the FORS leaves.
static void message_digest(const uint8_t r[N],
                           const uint8_t pk[LEAN_SPHINCS_PUBKEY_SIZE],
                           const uint8_t msg[LEAN_SPHINCS_MESSAGE_SIZE],
                           uint64_t *idx, uint32_t leaves[FORS_TREES]) {
  uint8_t d[32 * DIGEST_CALLS] = {0};
  SHA3_CTX z = {0};
  keccak_256_Init(&z);
  keccak_Update(&z, r, N);
  keccak_Update(&z, pk, LEAN_SPHINCS_PUBKEY_SIZE);
  keccak_Update(&z, msg, LEAN_SPHINCS_MESSAGE_SIZE);
  for (uint32_t i = 0; i < DIGEST_CALLS; i++) {
    SHA3_CTX h = z;
    uint8_t counter[4] = {0};
    put_u32(counter, i);
    keccak_Update(&h, counter, sizeof(counter));
    keccak_Final(&h, d + 32 * i);
  }
  memzero(&z, sizeof(z));

  for (uint32_t c = 0; c < FORS_TREES; c++) {
    uint32_t v = 0;
    for (uint32_t j = 0; j < FORS_HEIGHT; j++) {
      uint32_t p = FORS_HEIGHT * c + j;
      v = (v << 1) | ((d[p / 8] >> (7 - p % 8)) & 1);
    }
    leaves[c] = v;
  }
  uint64_t tree = (((uint64_t)d[MD_BYTES] << 16) |
                   ((uint64_t)d[MD_BYTES + 1] << 8) | d[MD_BYTES + 2]) &
                  ((1u << TREE_INDEX_BITS) - 1);
  *idx = (tree << LAYER_HEIGHTS[0]) | d[MD_BYTES + 3];
}

// The key of `layer` on the way from bottom leaf `idx` up.
static ots_key ots_of_index(uint32_t layer, uint64_t idx) {
  uint32_t shift = 0;
  for (uint32_t l = 0; l < layer; l++) {
    shift += LAYER_HEIGHTS[l];
  }
  uint64_t e = idx >> shift;
  uint32_t height = LAYER_HEIGHTS[layer];
  ots_key k = {.layer = layer,
               .tree = e >> height,
               .leaf = (uint32_t)(e & ((1u << height) - 1))};
  return k;
}

/*
 * WOTS+C
 */

static void wots_secret(const ctx_t *ctx, const ots_key *k, uint32_t i,
                        uint8_t out[N]) {
  uint8_t a[ADRS_LEN] = {0};
  adrs_key(a, k, ADRS_WOTS_PRF);
  put_u32(a + 24, i);
  thash(ctx->pk_seed, a, ctx->sk_seed, LEAN_SPHINCS_SECRET_KEY_SIZE, out);
}

// `steps` steps of chain i from position `start`, in place.
static void wots_chain(const uint8_t pk_seed[N], const ots_key *k, uint32_t i,
                       uint32_t start, uint32_t steps, uint8_t value[N]) {
  uint8_t a[ADRS_LEN] = {0};
  adrs_key(a, k, ADRS_WOTS_HASH);
  put_u32(a + 24, i);
  for (uint32_t from = start; from < start + steps; from++) {
    put_u32(a + 28, from);
    thash(pk_seed, a, value, N, value);
  }
}

static void wots_leaf_hash(const uint8_t pk_seed[N], const ots_key *k,
                           const uint8_t ends[V * N], uint8_t out[N]) {
  uint8_t a[ADRS_LEN] = {0};
  adrs_key(a, k, ADRS_WOTS_PK);
  thash(pk_seed, a, ends, V * N, out);
}

static void wots_public_leaf(const ctx_t *ctx, const ots_key *k,
                             uint8_t out[N]) {
  uint8_t ends[V * N] = {0};
  for (uint32_t i = 0; i < V; i++) {
    wots_secret(ctx, k, i, ends + i * N);
    wots_chain(ctx->pk_seed, k, i, 0, CHAIN_LEN - 1, ends + i * N);
  }
  wots_leaf_hash(ctx->pk_seed, k, ends, out);
}

// The hash of Enc(K, M, c) before its counter: PK.seed || ADRS_enc(K) || M.
static void wots_encoder(const uint8_t pk_seed[N], const ots_key *k,
                         const uint8_t msg[N], SHA3_CTX *enc) {
  uint8_t a[ADRS_LEN] = {0};
  adrs_key(a, k, ADRS_WOTS_ENC);
  keccak_256_Init(enc);
  keccak_Update(enc, pk_seed, N);
  keccak_Update(enc, a, ADRS_LEN);
  keccak_Update(enc, msg, N);
}

// Enc(K, M, c) as 2-bit chunks, most significant first; true if they form a
// codeword, that is if they sum to TARGET_SUM.
static bool wots_encode(const SHA3_CTX *enc, uint32_t counter, uint8_t x[V]) {
  SHA3_CTX h = *enc;
  uint8_t c[4] = {0};
  uint8_t d[32] = {0};
  put_u32(c, counter);
  keccak_Update(&h, c, sizeof(c));
  keccak_Final(&h, d);
  uint32_t sum = 0;
  for (uint32_t i = 0; i < V; i++) {
    x[i] = (d[i / 4] >> (6 - 2 * (i % 4))) & 3;
    sum += x[i];
  }
  return sum == TARGET_SUM;
}

// The least admissible counter, then the chain value each chunk opens. Taking
// the least counter keeps one key to one codeword per message.
static bool wots_sign(const ctx_t *ctx, const ots_key *k, const uint8_t msg[N],
                      uint8_t *out) {
  SHA3_CTX enc = {0};
  uint8_t x[V] = {0};
  wots_encoder(ctx->pk_seed, k, msg, &enc);
  uint32_t counter = 0;
  while (!wots_encode(&enc, counter, x)) {
    if (counter == UINT32_MAX) {
      return false;
    }
    counter++;
  }
  put_u32(out, counter);
  for (uint32_t i = 0; i < V; i++) {
    uint8_t *value = out + COUNTER_LEN + i * N;
    wots_secret(ctx, k, i, value);
    wots_chain(ctx->pk_seed, k, i, 0, x[i], value);
  }
  return true;
}

// The leaf a one-time signature recovers, or false if its counter does not
// encode the message as a codeword.
static bool wots_pk_from_sig(const uint8_t pk_seed[N], const ots_key *k,
                             const uint8_t msg[N], const uint8_t *sig,
                             uint8_t out[N]) {
  SHA3_CTX enc = {0};
  uint8_t x[V] = {0};
  wots_encoder(pk_seed, k, msg, &enc);
  if (!wots_encode(&enc, get_u32(sig), x)) {
    return false;
  }
  uint8_t ends[V * N] = {0};
  for (uint32_t i = 0; i < V; i++) {
    memcpy(ends + i * N, sig + COUNTER_LEN + i * N, N);
    wots_chain(pk_seed, k, i, x[i], CHAIN_LEN - 1 - x[i], ends + i * N);
  }
  wots_leaf_hash(pk_seed, k, ends, out);
  return true;
}

/*
 * Merkle trees
 */

typedef void (*leaf_fn)(void *arg, uint32_t index, uint8_t out[N]);
typedef void (*node_fn)(void *arg, uint32_t z, uint32_t j,
                        const uint8_t children[2 * N], uint8_t out[N]);

/*
 * The subtree of height `height` over leaves start .. start + 2^height - 1,
 * start a multiple of 2^height and node indices counted across the whole tree.
 * Writes its root; if `auth` is set, the siblings of leaf `target` at heights
 * 0 .. height - 1; if `store` is set, its nodes at height `store_level`.
 */
static void treehash(uint32_t height, uint32_t start, uint32_t target,
                     leaf_fn leaf, node_fn node, void *arg, uint8_t root[N],
                     uint8_t *auth, uint32_t store_level, uint8_t *store) {
  uint8_t stack[(MAX_TREE_HEIGHT + 1) * N] = {0};
  uint32_t heights[MAX_TREE_HEIGHT + 1] = {0};
  uint32_t sp = 0;
  for (uint32_t l = 0; l < (1u << height); l++) {
    uint8_t current[N] = {0};
    uint32_t z = 0;
    uint32_t j = start + l;
    leaf(arg, j, current);
    for (;;) {
      if (auth != NULL && z < height && j == ((target >> z) ^ 1)) {
        memcpy(auth + z * N, current, N);
      }
      if (store != NULL && z == store_level) {
        memcpy(store + (j - (start >> z)) * N, current, N);
      }
      if (sp == 0 || heights[sp - 1] != z) {
        break;
      }
      uint8_t children[2 * N] = {0};
      memcpy(children, stack + (sp - 1) * N, N);
      memcpy(children + N, current, N);
      sp--;
      z++;
      j >>= 1;
      node(arg, z, j, children, current);
    }
    memcpy(stack + sp * N, current, N);
    heights[sp] = z;
    sp++;
  }
  memcpy(root, stack, N);
}

// The root that a leaf at `index` and its path reach, in place.
static void path_fold(uint8_t current[N], uint32_t index, const uint8_t *path,
                      uint32_t height, node_fn node, void *arg) {
  uint8_t children[2 * N] = {0};
  for (uint32_t z = 0; z < height; z++) {
    if (((index >> z) & 1) == 0) {
      memcpy(children, current, N);
      memcpy(children + N, path + z * N, N);
    } else {
      memcpy(children, path + z * N, N);
      memcpy(children + N, current, N);
    }
    node(arg, z + 1, (index >> z) >> 1, children, current);
  }
}

// A tree of the hypertree: ctx is NULL when verifying.
typedef struct {
  ctx_t *ctx;
  const uint8_t *pk_seed;
  ots_key key;
} ht_arg;

static void ht_node_hash(const uint8_t pk_seed[N], const ots_key *k, uint32_t z,
                         uint32_t j, const uint8_t children[2 * N],
                         uint8_t out[N]) {
  uint8_t a[ADRS_LEN] = {0};
  adrs_init(a, k->layer, k->tree, ADRS_TREE);
  put_u32(a + 24, z);
  put_u32(a + 28, j);
  thash(pk_seed, a, children, 2 * N, out);
}

static void ht_node(void *arg, uint32_t z, uint32_t j,
                    const uint8_t children[2 * N], uint8_t out[N]) {
  const ht_arg *t = arg;
  ht_node_hash(t->pk_seed, &t->key, z, j, children, out);
}

static void ht_leaf(void *arg, uint32_t index, uint8_t out[N]) {
  ht_arg *t = arg;
  ots_key k = t->key;
  k.leaf = index;
  wots_public_leaf(t->ctx, &k, out);
  report(t->ctx, 1);
}

// One FORS tree of the instance of bottom leaf `idx`: ctx is NULL when
// verifying.
typedef struct {
  ctx_t *ctx;
  const uint8_t *pk_seed;
  uint64_t idx;
  uint32_t tree;
} fors_arg;

static void fors_adrs(uint8_t a[ADRS_LEN], uint64_t idx, uint32_t type) {
  ots_key k = ots_of_index(0, idx);
  adrs_key(a, &k, type);
}

static void fors_node_hash(const uint8_t pk_seed[N], uint64_t idx,
                           uint32_t tree, uint32_t z, uint32_t j,
                           const uint8_t *in, size_t in_len, uint8_t out[N]) {
  uint8_t a[ADRS_LEN] = {0};
  fors_adrs(a, idx, ADRS_FORS_TREE);
  put_u32(a + 24, z);
  put_u32(a + 28, (tree << (FORS_HEIGHT - z)) + j);
  thash(pk_seed, a, in, in_len, out);
}

static void fors_secret(const ctx_t *ctx, uint64_t idx, uint32_t tree,
                        uint32_t s, uint8_t out[N]) {
  uint8_t a[ADRS_LEN] = {0};
  fors_adrs(a, idx, ADRS_FORS_PRF);
  put_u32(a + 28, (tree << FORS_HEIGHT) + s);
  thash(ctx->pk_seed, a, ctx->sk_seed, LEAN_SPHINCS_SECRET_KEY_SIZE, out);
}

static void fors_node(void *arg, uint32_t z, uint32_t j,
                      const uint8_t children[2 * N], uint8_t out[N]) {
  const fors_arg *f = arg;
  fors_node_hash(f->pk_seed, f->idx, f->tree, z, j, children, 2 * N, out);
}

static void fors_leaf(void *arg, uint32_t index, uint8_t out[N]) {
  const fors_arg *f = arg;
  uint8_t secret[N] = {0};
  fors_secret(f->ctx, f->idx, f->tree, index, secret);
  fors_node_hash(f->pk_seed, f->idx, f->tree, 0, index, secret, N, out);
  memzero(secret, sizeof(secret));
}

static void fors_key(const uint8_t pk_seed[N], uint64_t idx,
                     const uint8_t roots[FORS_TREES * N], uint8_t out[N]) {
  uint8_t a[ADRS_LEN] = {0};
  fors_adrs(a, idx, ADRS_FORS_ROOTS);
  thash(pk_seed, a, roots, FORS_TREES * N, out);
}

// The top layer's path: the subtree of 2^TOP_SPLIT leaves around the key's
// leaf for the lower heights, then the stored nodes at height TOP_SPLIT.
static void top_auth_path(ctx_t *ctx, const ots_key *k,
                          uint8_t nodes[(1u << (TOP_HEIGHT - TOP_SPLIT)) * N],
                          uint8_t *auth) {
  ht_arg t = {.ctx = ctx, .pk_seed = ctx->pk_seed, .key = *k};
  uint8_t subtree_root[N] = {0};
  uint32_t start = k->leaf & ~((1u << TOP_SPLIT) - 1);
  treehash(TOP_SPLIT, start, k->leaf, ht_leaf, ht_node, &t, subtree_root, auth,
           0, NULL);
  uint32_t count = 1u << (TOP_HEIGHT - TOP_SPLIT);
  for (uint32_t z = TOP_SPLIT; z < TOP_HEIGHT; z++) {
    memcpy(auth + z * N, nodes + (((k->leaf >> z) ^ 1) * N), N);
    for (uint32_t j = 0; j < count / 2; j++) {
      ht_node_hash(ctx->pk_seed, k, z + 1, j, nodes + 2 * j * N, nodes + j * N);
    }
    count /= 2;
  }
}

void lean_sphincs_public_key(
    const uint8_t secret_key[LEAN_SPHINCS_SECRET_KEY_SIZE],
    uint8_t public_key[LEAN_SPHINCS_PUBKEY_SIZE],
    lean_sphincs_progress_fn progress, void *progress_ctx) {
  ctx_t ctx = {0};
  expand_key(&ctx, secret_key, progress, progress_ctx, PUBLIC_KEY_UNITS);
  ht_arg top = {
      .ctx = &ctx, .pk_seed = ctx.pk_seed, .key = ots_of_index(LAYERS - 1, 0)};
  memcpy(public_key, ctx.pk_seed, N);
  treehash(TOP_HEIGHT, 0, 0, ht_leaf, ht_node, &top, public_key + N, NULL, 0,
           NULL);
  memzero(&ctx, sizeof(ctx));
}

bool lean_sphincs_sign(const uint8_t secret_key[LEAN_SPHINCS_SECRET_KEY_SIZE],
                       const uint8_t message[LEAN_SPHINCS_MESSAGE_SIZE],
                       uint8_t signature[LEAN_SPHINCS_SIG_SIZE],
                       lean_sphincs_progress_fn progress, void *progress_ctx) {
  ctx_t ctx = {0};
  expand_key(&ctx, secret_key, progress, progress_ctx, SIGN_UNITS);

  // The top tree gives PK.root, which the message digest hashes.
  uint8_t pk[LEAN_SPHINCS_PUBKEY_SIZE] = {0};
  uint8_t top_nodes[(1u << (TOP_HEIGHT - TOP_SPLIT)) * N] = {0};
  ht_arg top = {
      .ctx = &ctx, .pk_seed = ctx.pk_seed, .key = ots_of_index(LAYERS - 1, 0)};
  memcpy(pk, ctx.pk_seed, N);
  treehash(TOP_HEIGHT, 0, 0, ht_leaf, ht_node, &top, pk + N, NULL, TOP_SPLIT,
           top_nodes);

  // Deterministic signing: opt_rand = PK.seed.
  prf_msg(ctx.sk_prf, ctx.pk_seed, message, signature);
  uint64_t idx = 0;
  uint32_t leaves[FORS_TREES] = {0};
  message_digest(signature, pk, message, &idx, leaves);

  uint8_t roots[FORS_TREES * N] = {0};
  for (uint32_t c = 0; c < FORS_TREES; c++) {
    uint8_t *opening = signature + FORS_SIG_OFFSET + c * FORS_OPENING_SIZE;
    fors_arg f = {.ctx = &ctx, .pk_seed = ctx.pk_seed, .idx = idx, .tree = c};
    fors_secret(&ctx, idx, c, leaves[c], opening);
    treehash(FORS_HEIGHT, 0, leaves[c], fors_leaf, fors_node, &f, roots + c * N,
             opening + N, 0, NULL);
    report(&ctx, FORS_TREE_UNITS);
  }
  uint8_t signed_value[N] = {0};
  fors_key(ctx.pk_seed, idx, roots, signed_value);

  bool ok = true;
  uint8_t *out = signature + LAYERS_SIG_OFFSET;
  for (uint32_t layer = 0; layer < LAYERS && ok; layer++) {
    ots_key k = ots_of_index(layer, idx);
    uint32_t height = LAYER_HEIGHTS[layer];
    uint8_t *auth = out + COUNTER_LEN + V * N;
    ok = wots_sign(&ctx, &k, signed_value, out);
    if (ok && layer < LAYERS - 1) {
      ht_arg t = {.ctx = &ctx, .pk_seed = ctx.pk_seed, .key = k};
      treehash(height, 0, k.leaf, ht_leaf, ht_node, &t, signed_value, auth, 0,
               NULL);
    } else if (ok) {
      top_auth_path(&ctx, &k, top_nodes, auth);
    }
    out += LAYER_SIG_SIZE(height);
  }
  memzero(&ctx, sizeof(ctx));

  // A fault anywhere above would make the signature fail to verify; releasing
  // it could expose a second message signed by one one-time key.
  if (!ok ||
      !lean_sphincs_verify(pk, message, signature, LEAN_SPHINCS_SIG_SIZE)) {
    memzero(signature, LEAN_SPHINCS_SIG_SIZE);
    return false;
  }
  return true;
}

bool lean_sphincs_verify(const uint8_t public_key[LEAN_SPHINCS_PUBKEY_SIZE],
                         const uint8_t message[LEAN_SPHINCS_MESSAGE_SIZE],
                         const uint8_t *signature, size_t signature_len) {
  if (signature == NULL || signature_len != LEAN_SPHINCS_SIG_SIZE) {
    return false;
  }
  const uint8_t *pk_seed = public_key;
  uint64_t idx = 0;
  uint32_t leaves[FORS_TREES] = {0};
  message_digest(signature, public_key, message, &idx, leaves);

  uint8_t roots[FORS_TREES * N] = {0};
  for (uint32_t c = 0; c < FORS_TREES; c++) {
    const uint8_t *opening =
        signature + FORS_SIG_OFFSET + c * FORS_OPENING_SIZE;
    fors_arg f = {.ctx = NULL, .pk_seed = pk_seed, .idx = idx, .tree = c};
    uint8_t *root = roots + c * N;
    fors_node_hash(pk_seed, idx, c, 0, leaves[c], opening, N, root);
    path_fold(root, leaves[c], opening + N, FORS_HEIGHT, fors_node, &f);
  }
  uint8_t signed_value[N] = {0};
  fors_key(pk_seed, idx, roots, signed_value);

  const uint8_t *in = signature + LAYERS_SIG_OFFSET;
  for (uint32_t layer = 0; layer < LAYERS; layer++) {
    ots_key k = ots_of_index(layer, idx);
    uint32_t height = LAYER_HEIGHTS[layer];
    uint8_t leaf[N] = {0};
    if (!wots_pk_from_sig(pk_seed, &k, signed_value, in, leaf)) {
      return false;
    }
    ht_arg t = {.ctx = NULL, .pk_seed = pk_seed, .key = k};
    path_fold(leaf, k.leaf, in + COUNTER_LEN + V * N, height, ht_node, &t);
    memcpy(signed_value, leaf, N);
    in += LAYER_SIG_SIZE(height);
  }
  return memcmp(signed_value, public_key + N, N) == 0;
}
