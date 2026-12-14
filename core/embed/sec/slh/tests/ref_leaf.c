// The vendored sphincsplus WOTS leaf (SLH-DSA-SHA2-128s), as the reference
// for slh_wots_leaf with the SHA-2 backends.

#include <string.h>

#include "address.h"
#include "context.h"
#include "hash.h"
#include "params.h"
#include "wotsx1.h"

void ref_wots_leaf(uint8_t out[SPX_N], const uint8_t *pk_seed,
                   const uint8_t *sk_seed, uint32_t layer, uint64_t tree,
                   uint32_t keypair) {
  spx_ctx ctx;
  memcpy(ctx.pub_seed, pk_seed, SPX_N);
  memcpy(ctx.sk_seed, sk_seed, SPX_N);
  initialize_hash_function(&ctx);
  uint32_t addr[8] = {0};
  set_layer_addr(addr, layer);
  set_tree_addr(addr, tree);
  uint32_t steps[SPX_WOTS_LEN];
  struct leaf_info_x1 info;
  INITIALIZE_LEAF_INFO_X1(info, addr, steps);
  set_type(info.pk_addr, SPX_ADDR_TYPE_WOTSPK);
  wots_gen_leafx1(out, &ctx, keypair, &info);
}
