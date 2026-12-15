// Host model of the STM32U5 HASH peripheral behind the accessors used by
// stm32u5/slh_hash_sha2_hw.c. It hashes the bytes written, honours NBLW and
// context save/restore, and aborts where the real engine would deadlock:
// waiting for DINIS with exactly a full block queued and no next word.

#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sha2.h"

#define HASH_FLAG_DINIS 1
#define HASH_FLAG_DCIS 2
#define HASH_FLAG_BUSY 4
#define __REV(x) __builtin_bswap32(x)

typedef struct {
  uint8_t buf[4096];
  size_t len;
  uint32_t words;  // data words written since init
} mock_hash_t;

extern mock_hash_t mock_cur;
extern mock_hash_t mock_saved[256];
extern uint32_t mock_nsaved;
extern uint32_t mock_hr[8];
extern uint32_t mock_din_writes;
extern uint32_t mock_blocks;  // SHA-256 blocks the engine compressed
extern void (*mock_after_digest)(uint32_t digest[8]);

static inline void hw_din(uint32_t w) {
  memcpy(mock_cur.buf + mock_cur.len, &w, 4);
  mock_cur.len += 4;
  mock_cur.words++;
  mock_din_writes++;
}

static inline void hw_init(void) {
  mock_cur.len = 0;
  mock_cur.words = 0;
}

static inline void hw_dcal(uint32_t nblw_bits) {
  if (nblw_bits != 0) {
    mock_cur.len -= 4 - nblw_bits / 8;
  }
  uint8_t d[32];
  mock_blocks += (uint32_t)((mock_cur.len + 9 + 63) / 64);
  sha256_Raw(mock_cur.buf, mock_cur.len, d);
  for (int i = 0; i < 8; i++) {
    mock_hr[i] = ((uint32_t)d[4 * i] << 24) | ((uint32_t)d[4 * i + 1] << 16) |
                 ((uint32_t)d[4 * i + 2] << 8) | d[4 * i + 3];
  }
  if (mock_after_digest != NULL) mock_after_digest(mock_hr);
}

static inline uint32_t hw_hr(int i) { return mock_hr[i]; }

static inline bool hw_flag(uint32_t flag) {
  if (flag == HASH_FLAG_DINIS && mock_cur.words > 0 &&
      mock_cur.words % 16 == 0) {
    fprintf(stderr, "mock: DINIS wait with a full block and no next word\n");
    abort();
  }
  return flag != HASH_FLAG_BUSY;
}

static inline uint32_t hw_csr_read(int i) {
  if (i == 0) {
    mock_saved[mock_nsaved % 256] = mock_cur;
    return mock_nsaved++ % 256;
  }
  return 0;
}

static inline void hw_csr_write(int i, uint32_t w) {
  if (i == 0) {
    mock_cur = mock_saved[w];
  }
}

static inline void hw_clock_enable(void) {}
