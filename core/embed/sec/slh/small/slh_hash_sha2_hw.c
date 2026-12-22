// stm32u5/slh_hash_sha2_hw.c as the multi-variant image's small C signer
// (slh_small_names.h).
#include "slh_small_names.h"
#undef SLH_SMALL
#define SLH_SMALL 1
#undef SLH_RUST
#define SLH_RUST 0
#undef SLH_RUST_MULTI
#define SLH_RUST_MULTI 0
#include "../stm32u5/slh_hash_sha2_hw.c"
