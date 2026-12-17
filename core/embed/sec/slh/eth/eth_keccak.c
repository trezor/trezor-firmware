// Builds the vendored keccak.c under the eth_ names (eth_names.h).
#include "eth_names.h"

#if defined(__thumb2__)
#include <stdint.h>

// The vendored code calls its three assembly routines through these
// pointers, which start at the assembly in flash. prodtest slh-keccak-mem
// points them at a copy in SRAM to time code fetch from there.
void keccakf1600_asm(uint32_t s[50], const uint32_t *rc);
void keccak256_oneblock16_asm(uint32_t out[4], const uint32_t block[16],
                              uint32_t len, const uint32_t *rc);
void keccak256_chain16_asm(uint32_t val[4], const uint32_t head[8], uint32_t p,
                           uint32_t steps, const uint32_t *rc);
void (*eth_keccakf_fn)(uint32_t *, const uint32_t *) = keccakf1600_asm;
void (*eth_oneblock_fn)(uint32_t *, const uint32_t *, uint32_t,
                        const uint32_t *) = keccak256_oneblock16_asm;
void (*eth_chain_fn)(uint32_t *, const uint32_t *, uint32_t, uint32_t,
                     const uint32_t *) = keccak256_chain16_asm;
#define keccakf1600_asm (*eth_keccakf_fn)
#define keccak256_oneblock16_asm (*eth_oneblock_fn)
#define keccak256_chain16_asm (*eth_chain_fn)
#endif

// keccak.c's own declarations of the three routines now redeclare the
// pointers above.
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wredundant-decls"
#include "keccak.c"
#pragma GCC diagnostic pop

#if defined(__thumb2__)
// The RAM copy of the round constants, for callers of the permutation
// pointer (slh_hash_eth.c, keccak_eth-opt2).
const uint32_t *eth_keccak_rc(void) { return g_rc; }
#endif
