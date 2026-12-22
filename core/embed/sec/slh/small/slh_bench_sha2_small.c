// bench/slh_bench_sha2_small.c as the multi-variant image's small C signer
// (slh_small_names.h).
#include "slh_small_names.h"
#undef SLH_SMALL
#define SLH_SMALL 1
#undef SLH_RUST
#define SLH_RUST 0
#undef SLH_RUST_MULTI
#define SLH_RUST_MULTI 0
#include "../bench/slh_bench_sha2_small.c"
