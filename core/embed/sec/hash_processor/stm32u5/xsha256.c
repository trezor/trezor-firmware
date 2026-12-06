#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <sec/xsha256.h>

static void xsha256_write_block(const uint8_t* block, size_t block_size) {
  size_t ofs = 0;

  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DINIS)) {
    // wait until we can write whole block
  };

  while (ofs < block_size) {
    HASH->DIN = ((uint32_t*)block)[ofs / 4];
    ofs += 4;
  }

  // !@# fix: we are reading bytes beyond block_size
}

static void xsha256_save_state(xsha256_ctx_t* ctx) {
  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DINIS)) {
    // wait until we can write whole block
  };

#if XSHA256_CONTEXT_SAVING
  for (size_t i = 0; i < 38; i++) {
    ctx->state[i] = HASH->CSR[i];
  }

  ctx->state_valid = true;
#endif
}

static void xsha256_restore_state(xsha256_ctx_t* ctx) {
  HASH->CR = HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1;
  HASH->CR |= HASH_CR_INIT;

#if XSHA256_CONTEXT_SAVING
  if (ctx->state_valid) {
    for (size_t i = 0; i < 38; i++) {
      HASH->CSR[i] = ctx->state[i];
    }
  }
#endif
}

void xsha256_init(xsha256_ctx_t* ctx) {
  memset(ctx, 0, sizeof(*ctx));

  __HAL_RCC_HASH_CLK_ENABLE();

  ctx->q_exp = 64 + 4;
}

void xsha256_update(xsha256_ctx_t* ctx, const uint8_t* in, size_t inlen) {
  xsha256_restore_state(ctx);

  // if there is any data left in ctx->q, fill it to 64 bytes and process it
  if (ctx->q_size > 0) {
    size_t to_copy = MIN(ctx->q_exp - ctx->q_size, inlen);
    memcpy((uint8_t*)ctx->q + ctx->q_size, in, to_copy);
    in += to_copy;
    inlen -= to_copy;
    ctx->q_size += to_copy;
  }

  if (ctx->q_size == ctx->q_exp) {
    // write ctx->q to HASH->DIN
    xsha256_write_block((uint8_t*)ctx->q, ctx->q_size);
    ctx->q_exp = 64;
    ctx->q_size = 0;
  }

  while (inlen >= ctx->q_exp) {
    xsha256_write_block(in, ctx->q_exp);
    in += ctx->q_exp;
    inlen -= ctx->q_exp;
    ctx->q_exp = 64;
  }

  if (inlen > 0) {
    // store remaining data in ctx->q
    memcpy((uint8_t*)ctx->q, in, inlen);
    ctx->q_size = inlen;
  }

  while (__HAL_HASH_GET_FLAG(HASH_FLAG_BUSY)) {
    // wait until processing is done
  }

  if (ctx->q_exp == 64) {
    // Save state only if we have processed at least one full block
    xsha256_save_state(ctx);
  }
}

void xsha256_digest(xsha256_ctx_t* ctx, uint8_t* out) {
  xsha256_restore_state(ctx);

  xsha256_write_block((uint8_t*)ctx->q, ctx->q_size);

  uint32_t last_word_bits = 8 * (ctx->q_size % sizeof(uint32_t));

  ctx->q_size = 0;

  HASH->STR =
      (HASH->STR & ~HASH_STR_NBLW_Msk) | (last_word_bits << HASH_STR_NBLW_Pos);
  HASH->STR |= HASH_STR_DCAL;

  // Wait until digest calculation is complete
  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DCIS)) {
    // wait
  }

  // Read the digest
  uint32_t* out_alias = (uint32_t*)out;
  out_alias[0] = __REV(HASH->HR[0]);
  out_alias[1] = __REV(HASH->HR[1]);
  out_alias[2] = __REV(HASH->HR[2]);
  out_alias[3] = __REV(HASH->HR[3]);
  out_alias[4] = __REV(HASH->HR[4]);
  out_alias[5] = __REV(HASH_DIGEST->HR[5]);
  out_alias[6] = __REV(HASH_DIGEST->HR[6]);
  out_alias[7] = __REV(HASH_DIGEST->HR[7]);
}

void xsha256_final(xsha256_ctx_t* ctx, uint8_t* out, const uint8_t* in,
                   size_t inlen) {
  xsha256_restore_state(ctx);

  // if there is any data left in ctx->q, fill it to 64 bytes and process it
  if (ctx->q_size > 0) {
    size_t to_copy = MIN(ctx->q_exp - ctx->q_size, inlen);
    memcpy((uint8_t*)ctx->q + ctx->q_size, in, to_copy);
    in += to_copy;
    inlen -= to_copy;
    ctx->q_size += to_copy;
  }

  if (ctx->q_size == ctx->q_exp) {
    // write ctx->q to HASH->DIN
    xsha256_write_block((uint8_t*)ctx->q, ctx->q_size);
    ctx->q_exp = 64;
    ctx->q_size = 0;
  }

  while (inlen >= ctx->q_exp) {
    xsha256_write_block(in, ctx->q_exp);
    in += ctx->q_exp;
    inlen -= ctx->q_exp;
    ctx->q_exp = 64;
  }

  if (inlen > 0) {
    // store remaining data in ctx->q
    memcpy((uint8_t*)ctx->q, in, inlen);
    ctx->q_size = inlen;
  }

  while (__HAL_HASH_GET_FLAG(HASH_FLAG_BUSY)) {
    // wait until processing is done
  }

  xsha256_write_block((uint8_t*)ctx->q, ctx->q_size);

  uint32_t last_word_bits = 8 * (ctx->q_size % sizeof(uint32_t));

  ctx->q_size = 0;

  HASH->STR =
      (HASH->STR & ~HASH_STR_NBLW_Msk) | (last_word_bits << HASH_STR_NBLW_Pos);
  HASH->STR |= HASH_STR_DCAL;

  // Wait until digest calculation is complete
  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DCIS)) {
    // wait
  }

  // Read the digest
  uint32_t* out_alias = (uint32_t*)out;
  out_alias[0] = __REV(HASH->HR[0]);
  out_alias[1] = __REV(HASH->HR[1]);
  out_alias[2] = __REV(HASH->HR[2]);
  out_alias[3] = __REV(HASH->HR[3]);
  out_alias[4] = __REV(HASH->HR[4]);
  out_alias[5] = __REV(HASH_DIGEST->HR[5]);
  out_alias[6] = __REV(HASH_DIGEST->HR[6]);
  out_alias[7] = __REV(HASH_DIGEST->HR[7]);
}

static inline __attribute__((always_inline)) void xsha256_hw_start(void) {
  static bool clock_enabled = false;
  if (!clock_enabled) {
    __HAL_RCC_HASH_CLK_ENABLE();
    clock_enabled = true;
  }

  HASH->CR = HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1;
  HASH->CR |= HASH_CR_INIT;
}

// Writes inlen bytes (inlen <= 64) to DIN: full words with inlined loads
// (unaligned input is fine), then the 1-3 tail bytes packed into one word.
// Builds use -ffreestanding (implies -fno-builtin), so plain memcpy() is
// never inlined and would cost an out-of-line call per word.
// __builtin_memcpy() with a constant size compiles to a single LDR.
static inline __attribute__((always_inline)) void xsha256_hw_write(
    const uint8_t* in, size_t inlen) {
  size_t full_words = inlen / 4;
  size_t tail_bytes = inlen % 4;
  uint32_t w;

  for (size_t i = 0; i < full_words; i++) {
    __builtin_memcpy(&w, in + 4 * i, 4);
    HASH->DIN = w;
  }

  if (tail_bytes > 0) {
    const uint8_t* tail = in + 4 * full_words;
    w = 0;
    for (size_t i = 0; i < tail_bytes; i++) {
      w |= (uint32_t)tail[i] << (8 * i);
    }
    HASH->DIN = w;
  }
}

// Sets the number of valid bits in the last word, starts the final
// computation, waits for it and reads the digest.
static inline __attribute__((always_inline)) void xsha256_hw_finish(
    uint8_t* out, size_t inlen) {
  HASH->STR = (8 * (inlen % 4)) << HASH_STR_NBLW_Pos;
  HASH->STR |= HASH_STR_DCAL;

  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DCIS)) {
  }

  uint32_t digest[8];
  digest[0] = __REV(HASH->HR[0]);
  digest[1] = __REV(HASH->HR[1]);
  digest[2] = __REV(HASH->HR[2]);
  digest[3] = __REV(HASH->HR[3]);
  digest[4] = __REV(HASH->HR[4]);
  digest[5] = __REV(HASH_DIGEST->HR[5]);
  digest[6] = __REV(HASH_DIGEST->HR[6]);
  digest[7] = __REV(HASH_DIGEST->HR[7]);
  __builtin_memcpy(out, digest, sizeof(digest));
}

void xsha256_oneshot(uint8_t* out, const uint8_t* in, size_t inlen) {
  // inlen <= 64 means the whole message fits in the input FIFO, so no block
  // processing starts before DCAL and no waiting on DINIS is needed between
  // words.
  if (inlen > XSHA256_ONESHOT_MAX_BYTES) {
    error_shutdown("xsha256_oneshot: input too long");
  }

  xsha256_hw_start();
  xsha256_hw_write(in, inlen);
  xsha256_hw_finish(out, inlen);
}

void xsha256_seeded_final(uint8_t* out, const uint32_t seed_block[16],
                          const uint8_t* in, size_t inlen) {
  if (inlen < 4 || inlen > XSHA256_SEEDED_MAX_BYTES) {
    error_shutdown("xsha256_seeded_final: bad input length");
  }

  xsha256_hw_start();

  // The peripheral starts processing the first block when the 17th word is
  // written, because only then does it know the block is not the last one.
  for (size_t i = 0; i < 16; i++) {
    HASH->DIN = seed_block[i];
  }
  uint32_t w;
  __builtin_memcpy(&w, in, 4);
  HASH->DIN = w;

  // Wait until the FIFO can take the rest of the second block.
  while (!__HAL_HASH_GET_FLAG(HASH_FLAG_DINIS)) {
  }

  xsha256_hw_write(in + 4, inlen - 4);
  xsha256_hw_finish(out, inlen);
}
