#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define XSHA256_CONTEXT_SAVING 0

typedef struct {
  uint32_t q[16 + 1];
  size_t q_size;
  size_t q_exp;
#if XSHA256_CONTEXT_SAVING
  uint32_t state[38];
  bool state_valid;
#endif
} xsha256_ctx_t;

void xsha256_init(xsha256_ctx_t* ctx);

void xsha256_update(xsha256_ctx_t* ctx, const uint8_t* in, size_t inlen);

void xsha256_digest(xsha256_ctx_t* ctx, uint8_t* out);

// optimized combination of update and digest
void xsha256_final(xsha256_ctx_t* ctx, uint8_t* out, const uint8_t* in,
                   size_t inlen);

// Largest input accepted by xsha256_oneshot(): one FIFO fill of 16 words.
#define XSHA256_ONESHOT_MAX_BYTES 64

// Computes SHA-256(in[0..inlen)) from the standard initial value without
// any saved context. Requires inlen <= XSHA256_ONESHOT_MAX_BYTES.
void xsha256_oneshot(uint8_t* out, const uint8_t* in, size_t inlen);

// Largest suffix accepted by xsha256_seeded_final(): one more block.
#define XSHA256_SEEDED_MAX_BYTES 64

// Computes SHA-256(seed_block || in[0..inlen)), where seed_block is one
// full 64-byte block stored as 16 words in memory order. Requires
// 4 <= inlen <= XSHA256_SEEDED_MAX_BYTES. Writes the seed block straight to
// the peripheral, so no midstate is stored or restored.
void xsha256_seeded_final(uint8_t* out, const uint32_t seed_block[16],
                          const uint8_t* in, size_t inlen);
