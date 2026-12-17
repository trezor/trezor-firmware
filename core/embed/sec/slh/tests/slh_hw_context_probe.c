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

#include <string.h>

#include <trezor_bsp.h>
#include <trezor_rtl.h>

#include <sec/slh_bench.h>

#include "sha2.h"

// The HASH context probes of the benchmarks (SLH_HW_PROBES).
#if SLH_HW_PROBES

// On-device checks of how a HASH digest is started after the seed block
// (benchmark firmware only). Software SHA-256 is the oracle throughout, and
// every wait on the engine is bounded, so a stalled engine is reported
// instead of hanging the device (the assembly digests wait without a
// bound: they run only after the bounded checks passed).
//
//   slh_hw_context_test   the start methods on a matrix of first words,
//                         tail lengths and predecessor states, then the
//                         assembly digests themselves
//   slh_hw_liveness_test  which context registers a restore has to write
//   slh_hw_start_bench    cycles of the assembly digests, results checked

enum {
  SEED_WORDS = 16,
  FULL_WORDS = 38,
  SHORT_WORDS = 22,
  MAX_SHORT_TAIL = 131,
  MAX_TAIL = 582,
  POLL_LIMIT = 16384,
  FIRST_WORDS = 48,
  ROUTINE_ROUNDS = 4,
  DEFAULT_SEED = 0xa2d06c4e,
};

typedef enum {
  REPLAY,
  FULL_UNCHANGED,
  FULL_SUBSTITUTED,
  SHORT_UNCHANGED,
  SHORT_SUBSTITUTED,
  DRIVER_SUBSTITUTED,
  OMITTED_REGISTER,
  // The driver's restore over CSR22..37 that all hold other values: what
  // production runs (CSR1 substituted, 22 registers) with the worst case
  // in the registers it leaves alone.
  DRIVER_POISONED,
  METHODS,
  // The assembly digests (result.method while they run).
  ROUTINE_CHAIN = 16,
  ROUTINE_H,
  ROUTINE_FORS_LEAF,
} restore_method;

typedef enum {
  CAPTURE_PREFIX,
  SET_HISTORY,
  WAIT_INPUT,
  WAIT_DIGEST,
  COMPARE_DIGEST,
} test_phase;

// What the engine was doing before the digest under test starts.
typedef enum {
  H_COMPLETED,      // the previous digest finished
  H_PARTIAL,        // another message two words into its second block,
                    // NBLW left at 24
  H_LONG,           // another message 35 words past the seed block
  H_OTHER_CONTEXT,  // all 38 registers of another message restored
  H_MDMAT,          // CR as a multi-part DMA hash leaves it
  H_CLOCK,          // the HASH clock gated off and on
  H_RESET,          // the peripheral reset
  HISTORIES,
} test_history;

typedef struct {
  uint32_t imr, str, cr;
  uint32_t csr[FULL_WORDS];
} hash_snapshot;

typedef struct {
  uint32_t silicon_id;
  uint32_t checked;  // digests of the start-method matrix compared
  uint32_t method;
  uint32_t first_word;
  uint32_t tail_bytes;
  uint32_t omitted_register;
  uint32_t phase;
  uint32_t history;
  uint32_t seed;
  uint32_t routines;  // results of the assembly digests compared
  // Other values written into registers the short restore leaves alone:
  // how many read back as written, how many did not, and how many were
  // still there after INIT.
  uint32_t poison_kept;
  uint32_t poison_lost;
  uint32_t poison_survived;
} test_result;

#define HASH_SHA256_BYTES (HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1)

// The driver's digests (slh_hash_sha2_hw.c, slh_hw_chain_thumb2.S).
void slh_hw_restore_ctx(const uint32_t ctx[SHORT_WORDS], uint32_t first_word,
                        uintptr_t hash);
void slh_hw_chain16(uint32_t d[4], const uint32_t aw[6],
                    const uint32_t seed[16], uint32_t h, uint32_t steps,
                    uintptr_t hash);
void slh_hw_chain16_ctx(uint32_t d[4], const uint32_t aw[6],
                        const uint32_t ctx[22], uint32_t h, uint32_t steps,
                        uintptr_t hash);
void slh_hw_fors_leaf16(uint32_t out[4], const uint32_t prf_aw[6],
                        const uint32_t leaf_aw[6], const uint32_t sk[4],
                        const uint32_t seed[16], uint32_t idx, uintptr_t hash);
void slh_hw_fors_leaf16_ctx(uint32_t out[4], const uint32_t prf_aw[6],
                            const uint32_t leaf_aw[6], const uint32_t sk[4],
                            const uint32_t ctx[22], uint32_t idx,
                            uintptr_t hash);
void slh_hw_h16(uint32_t out[4], const uint32_t aw[6], const uint32_t pair[8],
                const uint32_t seed[16], uint32_t h, uintptr_t hash);
void slh_hw_h16_ctx(uint32_t out[4], const uint32_t aw[6],
                    const uint32_t pair[8], const uint32_t ctx[22], uint32_t h,
                    uintptr_t hash);

static bool wait_status(uint32_t mask, uint32_t expected) {
  for (unsigned i = 0; i < POLL_LIMIT; i++) {
    if ((HASH->SR & mask) == expected) return true;
  }
  return false;
}

static void start_prefix(const uint32_t message[], uint32_t first_word) {
  HASH->IMR = 0;
  HASH->CR = HASH_SHA256_BYTES;
  HASH->CR = HASH_SHA256_BYTES | HASH_CR_INIT;
  for (unsigned i = 0; i < SEED_WORDS; i++) HASH->DIN = message[i];
  HASH->DIN = first_word;
}

static bool capture_snapshot(const uint32_t message[], uint32_t first_word,
                             hash_snapshot *snapshot) {
  start_prefix(message, first_word);
  if (!wait_status(HASH_SR_BUSY | HASH_SR_DINIS, HASH_SR_DINIS)) return false;

  snapshot->imr = HASH->IMR & (HASH_IMR_DINIE | HASH_IMR_DCIE);
  snapshot->str = HASH->STR & HASH_STR_NBLW;
  snapshot->cr = HASH->CR & (HASH_CR_DATATYPE | HASH_CR_ALGO | HASH_CR_MODE |
                             HASH_CR_LKEY | HASH_CR_DMAE | HASH_CR_MDMAT);
  for (unsigned i = 0; i < FULL_WORDS; i++) snapshot->csr[i] = HASH->CSR[i];
  return true;
}

// The documented restore (IMR, STR, CR, INIT, then the registers) of the
// registers with their bit in `written`; the others are left as INIT left
// them.
static void restore_masked(const hash_snapshot *snapshot, uint64_t written) {
  HASH->IMR = snapshot->imr;
  HASH->STR = snapshot->str;
  HASH->CR = snapshot->cr;
  HASH->CR = snapshot->cr | HASH_CR_INIT;
  for (unsigned i = 0; i < FULL_WORDS; i++) {
    if ((written >> i & 1) != 0) HASH->CSR[i] = snapshot->csr[i];
  }
}

static void restore_context(const hash_snapshot *snapshot, unsigned words,
                            uint32_t first_word, bool substitute,
                            unsigned omitted_register, uint32_t poison,
                            test_result *result) {
  HASH->IMR = snapshot->imr;
  HASH->STR = snapshot->str;
  HASH->CR = snapshot->cr;
  HASH->CR = snapshot->cr | HASH_CR_INIT;
  // Install a differing value in an omitted register after INIT. This
  // distinguishes a register that is ignored at this boundary from one
  // whose value merely happened to match after reset. Read it back: a
  // write that did not land would test nothing.
  if (omitted_register < FULL_WORDS) {
    HASH->CSR[omitted_register] = poison;
    if (HASH->CSR[omitted_register] == poison) {
      result->poison_kept++;
    } else {
      result->poison_lost++;
    }
  }
  for (unsigned i = 0; i < words; i++) {
    HASH->CSR[i] = substitute && i == 1 ? first_word : snapshot->csr[i];
  }
}

// Other values in all the registers the short restore leaves alone, put
// there before the restore's own INIT, as the previous digest would.
static void poison_omitted(const hash_snapshot *snapshot, test_result *result) {
  HASH->CR = HASH_SHA256_BYTES;
  HASH->CR = HASH_SHA256_BYTES | HASH_CR_INIT;
  for (unsigned i = SHORT_WORDS; i < FULL_WORDS; i++) {
    HASH->CSR[i] = ~snapshot->csr[i];
  }
  for (unsigned i = SHORT_WORDS; i < FULL_WORDS; i++) {
    if (HASH->CSR[i] == ~snapshot->csr[i]) {
      result->poison_kept++;
    } else {
      result->poison_lost++;
    }
  }
  // Whether INIT, which every restore starts with, clears them.
  HASH->CR = HASH_SHA256_BYTES;
  HASH->CR = HASH_SHA256_BYTES | HASH_CR_INIT;
  for (unsigned i = SHORT_WORDS; i < FULL_WORDS; i++) {
    if (HASH->CSR[i] == ~snapshot->csr[i]) result->poison_survived++;
    HASH->CSR[i] = ~snapshot->csr[i];
  }
}

static bool finish_digest(const uint32_t message[], const uint32_t expected[8],
                          test_result *result) {
  const size_t tail_bytes = result->tail_bytes;
  const size_t words = SEED_WORDS + (tail_bytes + 3) / 4;
  result->phase = WAIT_INPUT;
  if (!wait_status(HASH_SR_DINIS, HASH_SR_DINIS)) return false;
  for (size_t i = SEED_WORDS + 1; i < words; i++) {
    HASH->DIN = message[i];
    if ((i - SEED_WORDS) % 16 == 0 &&
        !wait_status(HASH_SR_DINIS, HASH_SR_DINIS)) {
      return false;
    }
  }
  const uint32_t valid_bits = 8 * (tail_bytes % 4);
  HASH->STR = valid_bits;
  HASH->STR = valid_bits | HASH_STR_DCAL;
  result->phase = WAIT_DIGEST;
  if (!wait_status(HASH_SR_DCIS, HASH_SR_DCIS)) return false;

  uint32_t digest[8];
  for (unsigned i = 0; i < 8; i++) digest[i] = __REV(HASH_DIGEST->HR[i]);
  result->phase = COMPARE_DIGEST;
  return memcmp(digest, expected, sizeof(digest)) == 0;
}

// Leave a different message partially fed and a stale NBLW behind. Each
// candidate must restart or restore its own state after this history.
static bool leave_partial_digest(const uint32_t message[]) {
  start_prefix(message, ~message[SEED_WORDS]);
  if (!wait_status(HASH_SR_DINIS, HASH_SR_DINIS)) return false;
  HASH->DIN = 0x01234567u;
  HASH->STR = 24;
  return true;
}

static void reset_engine(void) {
  __HAL_RCC_HASH_FORCE_RESET();
  __HAL_RCC_HASH_RELEASE_RESET();
  HASH->IMR = 0;
}

static bool set_history(unsigned history, const uint32_t message[],
                        const hash_snapshot *other) {
  switch (history) {
    case H_PARTIAL:
      return leave_partial_digest(message);
    case H_LONG:
      start_prefix(message, ~message[SEED_WORDS]);
      if (!wait_status(HASH_SR_DINIS, HASH_SR_DINIS)) return false;
      for (unsigned i = 1; i < 35; i++) {
        HASH->DIN = 0x5a5a0000u + i;
        if (i % 16 == 0 && !wait_status(HASH_SR_DINIS, HASH_SR_DINIS)) {
          return false;
        }
      }
      return true;
    case H_OTHER_CONTEXT:
      restore_masked(other, UINT64_MAX);
      return wait_status(HASH_SR_DINIS, HASH_SR_DINIS);
    case H_MDMAT:
      HASH->CR = HASH_SHA256_BYTES | HASH_CR_MDMAT;
      return true;
    case H_CLOCK:
      __HAL_RCC_HASH_CLK_DISABLE();
      __HAL_RCC_HASH_CLK_ENABLE();
      return true;
    case H_RESET:
      reset_engine();
      return true;
    default:
      return true;
  }
}

static uint32_t next_word(uint32_t *state) {
  uint32_t x = *state;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  *state = x;
  return x;
}

static bool check_digest(const uint32_t message[], const hash_snapshot *native,
                         const hash_snapshot *dummy, const hash_snapshot *other,
                         unsigned poison_index, const uint32_t expected[8],
                         uint32_t *state, test_result *result) {
  const uint32_t first_word = message[SEED_WORDS];
  result->first_word = first_word;
  result->omitted_register = poison_index;
  for (unsigned method = REPLAY; method < METHODS; method++) {
    result->method = method;
    result->phase = SET_HISTORY;
    result->history = next_word(state) % HISTORIES;
    if (!set_history(result->history, message, other)) return false;
    switch (method) {
      case REPLAY:
        start_prefix(message, first_word);
        break;
      case FULL_UNCHANGED:
        restore_context(native, FULL_WORDS, first_word, false, FULL_WORDS, 0,
                        result);
        break;
      case FULL_SUBSTITUTED:
        restore_context(dummy, FULL_WORDS, first_word, true, FULL_WORDS, 0,
                        result);
        break;
      case SHORT_UNCHANGED:
        restore_context(native, SHORT_WORDS, first_word, false, FULL_WORDS, 0,
                        result);
        break;
      case SHORT_SUBSTITUTED:
        restore_context(dummy, SHORT_WORDS, first_word, true, FULL_WORDS, 0,
                        result);
        break;
      case DRIVER_SUBSTITUTED:
        slh_hw_restore_ctx(dummy->csr, first_word, (uintptr_t)HASH);
        break;
      case OMITTED_REGISTER:
        restore_context(native, SHORT_WORDS, first_word, false, poison_index,
                        ~native->csr[poison_index], result);
        break;
      case DRIVER_POISONED:
        poison_omitted(native, result);
        slh_hw_restore_ctx(dummy->csr, first_word, (uintptr_t)HASH);
        break;
    }
    if (!finish_digest(message, expected, result)) return false;
    result->checked++;
  }
  return true;
}

// SHA-256(seed block || ADRSc with hash address h || data), its first 16
// bytes as little-endian words: what the n = 16 digests compute. ADRSc is
// aw[0..3], the low half of aw[4], then h big-endian.
static void oracle16(const uint32_t seed[SEED_WORDS], const uint32_t aw[6],
                     uint32_t h, const uint32_t *data, size_t data_words,
                     uint32_t out[4]) {
  uint8_t buf[4 * SEED_WORDS + 22 + 32];
  uint8_t digest[SHA256_DIGEST_LENGTH];
  memcpy(buf, seed, 4 * SEED_WORDS);
  memcpy(buf + 4 * SEED_WORDS, aw, 18);
  buf[4 * SEED_WORDS + 18] = (uint8_t)(h >> 24);
  buf[4 * SEED_WORDS + 19] = (uint8_t)(h >> 16);
  buf[4 * SEED_WORDS + 20] = (uint8_t)(h >> 8);
  buf[4 * SEED_WORDS + 21] = (uint8_t)h;
  memcpy(buf + 4 * SEED_WORDS + 22, data, 4 * data_words);
  sha256_Raw(buf, 4 * SEED_WORDS + 22 + 4 * data_words, digest);
  memcpy(out, digest, 16);
}

// The assembly digests the signer runs (a chain, a tree node, a FORS leaf),
// from the seed block, from the driver's kind of context (first word
// substituted) and from a context captured with this first word, each
// after a different predecessor state.
static bool check_routines(const uint32_t message[], uint32_t first_word,
                           const hash_snapshot *native,
                           const hash_snapshot *dummy,
                           const hash_snapshot *other, uint32_t *state,
                           test_result *result) {
  const uintptr_t hash = (uintptr_t)HASH;
  const uint32_t *seed = message;  // its first 16 words
  result->first_word = first_word;
  result->phase = COMPARE_DIGEST;
  for (unsigned round = 0; round < ROUTINE_ROUNDS; round++) {
    uint32_t aw[6], leaf_aw[6], value[4], pair[8], want[4], got[4];
    aw[0] = leaf_aw[0] = first_word;
    for (unsigned i = 1; i < 6; i++) {
      aw[i] = next_word(state);
      leaf_aw[i] = next_word(state);
    }
    for (unsigned i = 0; i < 4; i++) value[i] = next_word(state);
    for (unsigned i = 0; i < 8; i++) pair[i] = next_word(state);
    // Hash addresses of every width, and chains that carry out of the low
    // half of the address or wrap around.
    uint32_t h = next_word(state) >> (8 * (round % 4));
    uint32_t steps = 1 + next_word(state) % 3;
    if (round == 1) h = 0x0000fffe, steps = 3;
    if (round == 3) h = 0xfffffffe, steps = 3;
    result->tail_bytes = steps;

    result->method = ROUTINE_CHAIN;
    memcpy(want, value, sizeof(want));
    for (uint32_t i = 0; i < steps; i++) {
      uint32_t in[4];
      memcpy(in, want, sizeof(in));
      oracle16(seed, aw, h + i, in, 4, want);
    }
    for (unsigned kind = 0; kind < 3; kind++) {
      result->history = next_word(state) % HISTORIES;
      result->omitted_register = kind;
      if (!set_history(result->history, message, other)) return false;
      memcpy(got, value, sizeof(got));
      if (kind == 0) {
        slh_hw_chain16(got, aw, seed, h, steps, hash);
      } else {
        slh_hw_chain16_ctx(got, aw, kind == 1 ? dummy->csr : native->csr, h,
                           steps, hash);
      }
      if (memcmp(got, want, sizeof(got)) != 0) return false;
      result->routines++;
    }

    result->method = ROUTINE_H;
    oracle16(seed, aw, h, pair, 8, want);
    for (unsigned kind = 0; kind < 3; kind++) {
      result->history = next_word(state) % HISTORIES;
      result->omitted_register = kind;
      if (!set_history(result->history, message, other)) return false;
      if (kind == 0) {
        slh_hw_h16(got, aw, pair, seed, h, hash);
      } else {
        slh_hw_h16_ctx(got, aw, pair, kind == 1 ? dummy->csr : native->csr, h,
                       hash);
      }
      if (memcmp(got, want, sizeof(got)) != 0) return false;
      result->routines++;
    }

    result->method = ROUTINE_FORS_LEAF;
    uint32_t secret[4];
    oracle16(seed, aw, h, value, 4, secret);
    oracle16(seed, leaf_aw, h, secret, 4, want);
    for (unsigned kind = 0; kind < 3; kind++) {
      result->history = next_word(state) % HISTORIES;
      result->omitted_register = kind;
      if (!set_history(result->history, message, other)) return false;
      if (kind == 0) {
        slh_hw_fors_leaf16(got, aw, leaf_aw, value, seed, h, hash);
      } else {
        slh_hw_fors_leaf16_ctx(got, aw, leaf_aw, value,
                               kind == 1 ? dummy->csr : native->csr, h, hash);
      }
      if (memcmp(got, want, sizeof(got)) != 0) return false;
      result->routines++;
    }
  }
  return true;
}

static void leave_engine(void) {
  HASH->IMR = 0;
  HASH->STR = 0;
  HASH->CR = HASH_SHA256_BYTES | HASH_CR_INIT;
}

// work in: a seed for the inputs in its first word (0: the fixed default,
// so a run can be repeated; any other value gives other seed blocks, first
// words, tails and predecessor states). work out: the record, also when a
// digest mismatches or the engine stalls.
bool slh_hw_context_test(uint8_t *work, size_t work_len) {
  if (work == NULL || work_len < sizeof(test_result)) return false;

  uint32_t message[SEED_WORDS + (MAX_TAIL + 3) / 4];
  uint32_t state;
  memcpy(&state, work, sizeof(state));
  if (state == 0) state = DEFAULT_SEED;
  test_result result = {.silicon_id = DBGMCU->IDCODE, .seed = state};
  bool ok = false;

  __HAL_RCC_HASH_CLK_ENABLE();
  // Another message's context, for the predecessor states.
  hash_snapshot other;
  for (unsigned i = 0; i < SEED_WORDS; i++) message[i] = ~next_word(&state);
  result.phase = CAPTURE_PREFIX;
  if (!capture_snapshot(message, 0x6f746872, &other)) goto done;

  for (unsigned seed = 0; seed < 2; seed++) {
    for (unsigned i = 0; i < SEED_WORDS; i++) {
      message[i] = i < 4 ? next_word(&state) : 0;
    }
    hash_snapshot dummy;
    result.method = FULL_UNCHANGED;
    result.phase = CAPTURE_PREFIX;
    result.first_word = 0;
    result.tail_bytes = 0;
    if (!capture_snapshot(message, 0, &dummy)) goto done;

    for (unsigned i = 0; i < FIRST_WORDS; i++) {
      // Walk all bits, cover all-zeros and all-ones, then vary byte order
      // and the upper bytes used by compressed SLH addresses.
      uint32_t first_word = i < 32 ? UINT32_C(1) << i : next_word(&state);
      if (i == 32) first_word = 0;
      if (i == 33) first_word = UINT32_MAX;
      if (i >= 34 && i < 41) first_word = 0x56341200u | (i - 34);

      hash_snapshot native;
      result.method = FULL_UNCHANGED;
      result.phase = CAPTURE_PREFIX;
      result.first_word = first_word;
      result.tail_bytes = 0;
      if (!capture_snapshot(message, first_word, &native)) goto done;

      message[SEED_WORDS] = first_word;
      for (size_t j = SEED_WORDS + 1; j < ARRAY_LENGTH(message); j++) {
        message[j] = next_word(&state);
      }
      // All byte lengths through two full suffix blocks and a partial
      // word, plus a long WOTS T_len. Each suffix starts with one word.
      for (size_t tail = 4; tail <= MAX_SHORT_TAIL + 1; tail++) {
        uint32_t expected[8];
        result.tail_bytes = tail <= MAX_SHORT_TAIL ? tail : MAX_TAIL;
        sha256_Raw((const uint8_t *)message, 4 * SEED_WORDS + result.tail_bytes,
                   (uint8_t *)expected);
        const unsigned poison =
            SHORT_WORDS + (i + tail) % (FULL_WORDS - SHORT_WORDS);
        if (!check_digest(message, &native, &dummy, &other, poison, expected,
                          &state, &result)) {
          goto done;
        }
      }
      if (!check_routines(message, first_word, &native, &dummy, &other, &state,
                          &result)) {
        goto done;
      }
    }
  }
  ok = true;

done:
  leave_engine();
  memcpy(work, &result, sizeof(result));
  return ok;
}

// Which context registers a restore has to write, found without putting a
// wrong value anywhere: on a Safe 7 (silicon 0x10016476) a complemented
// value in one register of the restored set froze the MCU so hard that USB
// stopped answering and only a power cycle brought it back, bounded waits
// or not. So this only reads. For a few states (seed block, first word,
// tail) it compares the 38 registers of the captured context with what
// INIT alone leaves in them:
//   differs  the captured value is not what INIT leaves (in some state):
//            a restore has to write the register, unless the engine
//            ignores it there (CSR22..37, which the driver leaves out)
//   varies   the captured value depends on the state
// then runs the digests again writing only the registers of CSR0..21 that
// differ (joint). The ones left out hold, after INIT, exactly the value
// they would be written with, so the engine sees the same registers as
// after the driver's restore.
typedef struct {
  uint32_t silicon_id;
  uint32_t states;
  uint32_t differs[2];  // bit r of the 64-bit mask, low word first
  uint32_t varies[2];
  uint32_t init_nonzero[2];  // CSRr is not zero after INIT
  uint32_t joint_cases;
  uint32_t joint_failures;
  uint32_t baseline_failures;  // all 38 restored: must be 0
  uint32_t phase;
} liveness_result;

enum { LIVE_FIRST_WORDS = 3, LIVE_TAILS = 3 };

static void live_state(unsigned index, uint32_t *state, uint32_t message[],
                       uint32_t *tail) {
  static const uint16_t tails[LIVE_TAILS] = {38, 54, 100};
  for (unsigned i = 0; i < SEED_WORDS; i++) {
    message[i] = i < 4 ? next_word(state) : 0;
  }
  const unsigned kind = index % LIVE_FIRST_WORDS;
  message[SEED_WORDS] = kind == 0   ? 0x03020100u
                        : kind == 1 ? UINT32_MAX
                                    : next_word(state);
  *tail = tails[index / LIVE_FIRST_WORDS % LIVE_TAILS];
  for (unsigned i = SEED_WORDS + 1; i < SEED_WORDS + (100 + 3) / 4; i++) {
    message[i] = next_word(state);
  }
}

bool slh_hw_liveness_test(uint8_t *work, size_t work_len) {
  if (work == NULL || work_len < sizeof(liveness_result)) return false;

  enum { STATES = 2 * LIVE_FIRST_WORDS * LIVE_TAILS };
  const uint64_t restored = (UINT64_C(1) << SHORT_WORDS) - 1;
  uint32_t message[SEED_WORDS + (100 + 3) / 4];
  uint32_t expected[8], first[FULL_WORDS] = {0};
  uint32_t state = DEFAULT_SEED;
  liveness_result result = {.silicon_id = DBGMCU->IDCODE};
  uint64_t differs = 0, varies = 0, nonzero = 0;
  bool ok = false;

  __HAL_RCC_HASH_CLK_ENABLE();
  for (unsigned pass = 0; pass < 2; pass++) {
    // Pass 0 reads the registers, pass 1 restores only the ones that
    // differ. Both see the same states.
    state = DEFAULT_SEED;
    for (unsigned s = 0; s < STATES; s++) {
      uint32_t tail;
      hash_snapshot native;
      test_result digest = {0};
      live_state(s, &state, message, &tail);
      digest.tail_bytes = tail;
      sha256_Raw((const uint8_t *)message, 4 * SEED_WORDS + tail,
                 (uint8_t *)expected);
      result.phase = CAPTURE_PREFIX;
      if (!capture_snapshot(message, message[SEED_WORDS], &native)) goto done;

      if (pass == 1) {
        if (!leave_partial_digest(message)) goto done;
        restore_masked(&native, differs & restored);
        result.joint_cases++;
        if (!finish_digest(message, expected, &digest)) {
          result.joint_failures++;
        }
        continue;
      }

      HASH->CR = native.cr;
      HASH->CR = native.cr | HASH_CR_INIT;
      for (unsigned r = 0; r < FULL_WORDS; r++) {
        const uint64_t bit = UINT64_C(1) << r;
        const uint32_t after_init = HASH->CSR[r];
        if (after_init != 0) nonzero |= bit;
        if (native.csr[r] != after_init) differs |= bit;
        if (s == 0) {
          first[r] = native.csr[r];
        } else if (native.csr[r] != first[r]) {
          varies |= bit;
        }
      }
      restore_masked(&native, UINT64_MAX);
      if (!finish_digest(message, expected, &digest)) {
        result.baseline_failures++;
      }
      result.states++;
    }
  }
  ok = result.baseline_failures == 0;

done:
  leave_engine();
  result.differs[0] = (uint32_t)differs;
  result.differs[1] = (uint32_t)(differs >> 32);
  result.varies[0] = (uint32_t)varies;
  result.varies[1] = (uint32_t)(varies >> 32);
  result.init_nonzero[0] = (uint32_t)nonzero;
  result.init_nonzero[1] = (uint32_t)(nonzero >> 32);
  memcpy(work, &result, sizeof(result));
  return ok;
}

// Cycles of the assembly digests as the signer calls them: a chain of
// BENCH_STEPS F steps and BENCH_NODES tree nodes, from the seed block, from
// the driver's context and from a context captured with the first word.
// Every result is compared with software SHA-256, so a build variant that
// computes something else reports a failure, not a time. One batch per
// call; interrupts are whatever the caller left them.
typedef struct {
  uint32_t silicon_id;
  uint32_t steps;
  uint32_t nodes;
  uint32_t chain[3];  // seed block, context, context with its first word
  uint32_t node[3];
  uint32_t phase;
} bench_result;

enum { BENCH_STEPS = 512, BENCH_NODES = 256 };

bool slh_hw_start_bench(uint8_t *work, size_t work_len) {
  if (work == NULL || work_len < sizeof(bench_result)) return false;

  const uintptr_t hash = (uintptr_t)HASH;
  static const uint32_t seed[SEED_WORDS] = {0x64656573, 0x6f6c6220, 0x31206b63,
                                            0x21203631};
  static const uint32_t aw[6] = {0x03020100, 0x07060504, 0x0b0a0908,
                                 0x0f0e0d0c, 0x13121110, 0x00001514};
  bench_result result = {
      .silicon_id = DBGMCU->IDCODE, .steps = BENCH_STEPS, .nodes = BENCH_NODES};
  uint32_t want_chain[4] = {1, 2, 3, 4}, want_node[4] = {1, 2, 3, 4};
  hash_snapshot dummy, native;
  bool ok = false;

  __HAL_RCC_HASH_CLK_ENABLE();
  result.phase = CAPTURE_PREFIX;
  if (!capture_snapshot(seed, 0, &dummy) ||
      !capture_snapshot(seed, aw[0], &native)) {
    leave_engine();
    memcpy(work, &result, sizeof(result));
    return false;
  }

  for (uint32_t i = 0; i < BENCH_STEPS; i++) {
    uint32_t in[4];
    memcpy(in, want_chain, sizeof(in));
    oracle16(seed, aw, i, in, 4, want_chain);
  }
  for (uint32_t i = 0; i < BENCH_NODES; i++) {
    uint32_t pair[8];
    memcpy(pair, want_node, 16);
    memcpy(pair + 4, want_node, 16);
    oracle16(seed, aw, i, pair, 8, want_node);
  }

  const uint32_t demcr = CoreDebug->DEMCR;
  CoreDebug->DEMCR = demcr | CoreDebug_DEMCR_TRCENA_Msk;
  const uint32_t ctrl = DWT->CTRL;
  DWT->CTRL = ctrl | DWT_CTRL_CYCCNTENA_Msk;

  result.phase = COMPARE_DIGEST;
  ok = true;
  for (unsigned kind = 0; kind < 3; kind++) {
    const uint32_t *ctx = kind == 1 ? dummy.csr : native.csr;
    uint32_t d[4] = {1, 2, 3, 4};
    uint32_t start = DWT->CYCCNT;
    if (kind == 0) {
      slh_hw_chain16(d, aw, seed, 0, BENCH_STEPS, hash);
    } else {
      slh_hw_chain16_ctx(d, aw, ctx, 0, BENCH_STEPS, hash);
    }
    result.chain[kind] = DWT->CYCCNT - start;
    ok &= memcmp(d, want_chain, sizeof(d)) == 0;

    uint32_t node[4] = {1, 2, 3, 4};
    start = DWT->CYCCNT;
    for (uint32_t i = 0; i < BENCH_NODES; i++) {
      uint32_t pair[8];
      memcpy(pair, node, 16);
      memcpy(pair + 4, node, 16);
      if (kind == 0) {
        slh_hw_h16(node, aw, pair, seed, i, hash);
      } else {
        slh_hw_h16_ctx(node, aw, pair, ctx, i, hash);
      }
    }
    result.node[kind] = DWT->CYCCNT - start;
    ok &= memcmp(node, want_node, sizeof(node)) == 0;
  }

  DWT->CTRL = ctrl;
  CoreDebug->DEMCR = demcr;
  leave_engine();
  memcpy(work, &result, sizeof(result));
  return ok;
}

#if defined(SLH_HW_TIM6_PROBE) && SLH_HW_TIM6_PROBE && defined(SECMON) && \
    defined(TREZOR_MODEL_T3W1) && (!defined(SLH_HW_C) || !SLH_HW_C)
extern const uint8_t slh_hw_ctx_store_begin[], slh_hw_ctx_store_end[];
void TIM6_IRQHandler(void);

static volatile bool timer_fired;
static volatile uintptr_t timer_pc;

void slh_hw_timer_irq(const uint32_t *frame, uint32_t exc_return) {
  TIM6->SR = 0;
  // Bit 6 identifies the security state of the saved stack. This sweep
  // samples only the secure caller of the restore routine.
  timer_pc = (exc_return & (1u << 6)) != 0 ? frame[6] : 0;
  timer_fired = true;
}

typedef struct {
  uint32_t silicon_id;
  uint32_t checked[2];
  uint32_t inside[2];
  uint32_t store_pcs[2];
  uint32_t last_delay;
  uint32_t phase;
} preemption_result;

static void arm_timer(unsigned delay) {
  TIM6->DIER = 0;
  TIM6->ARR = delay;
  TIM6->EGR = TIM_EGR_UG;
  TIM6->SR = 0;
  NVIC_ClearPendingIRQ(TIM6_IRQn);
  TIM6->DIER = TIM_DIER_UIE;
  TIM6->CR1 = TIM_CR1_OPM | TIM_CR1_CEN;
}

bool slh_hw_preemption_test(uint8_t *work, size_t work_len) {
  if (work == NULL || work_len < sizeof(preemption_result)) return false;

  enum { DELAYS = 384, STORE_PAIRS = 11 };
  static const uint16_t tails[] = {38, 54};
  const uintptr_t start = (uintptr_t)slh_hw_ctx_store_begin;
  const uintptr_t end = (uintptr_t)slh_hw_ctx_store_end;
  const uint32_t *vectors = (const uint32_t *)SCB->VTOR;
  preemption_result result = {.silicon_id = DBGMCU->IDCODE};
  memcpy(work, &result, sizeof(result));
  if (end - start != STORE_PAIRS * 8 - 4 ||
      vectors[16 + TIM6_IRQn] != (uintptr_t)TIM6_IRQHandler ||
      __HAL_RCC_TIM6_IS_CLK_ENABLED() || NVIC_GetEnableIRQ(TIM6_IRQn) ||
      NVIC_GetPendingIRQ(TIM6_IRQn) || NVIC_GetTargetState(TIM6_IRQn) ||
      __get_PRIMASK() != 0) {
    return false;
  }

  uint32_t priority = NVIC_GetPriority(TIM6_IRQn);
  __HAL_RCC_HASH_CLK_ENABLE();
  __HAL_RCC_TIM6_CLK_ENABLE();
  TIM6->CR1 = 0;
  TIM6->PSC = 0;
  NVIC_SetPriority(TIM6_IRQn, 0);
  NVIC_EnableIRQ(TIM6_IRQn);

  bool ok = false;
  uint32_t message[SEED_WORDS + (54 + 3) / 4] = {0xfeedface};
  message[SEED_WORDS] = 0x03020100u;
  for (size_t i = SEED_WORDS + 1; i < ARRAY_LENGTH(message); i++) {
    message[i] = 0x89abcdefu + i;
  }

  hash_snapshot dummy;
  result.phase = CAPTURE_PREFIX;
  if (!capture_snapshot(message, 0, &dummy)) goto done;

  for (size_t t = 0; t < ARRAY_LENGTH(tails); t++) {
    uint32_t expected[8];
    sha256_Raw((const uint8_t *)message, 4 * SEED_WORDS + tails[t],
               (uint8_t *)expected);
    for (unsigned mode = 0; mode < 2; mode++) {
      for (unsigned delay = 1; delay <= DELAYS; delay++) {
        result.last_delay = delay;
        result.phase = SET_HISTORY;
        timer_fired = false;
        timer_pc = 0;
        if (mode != 0) __disable_irq();
        arm_timer(delay);
        slh_hw_restore_ctx(dummy.csr, message[SEED_WORDS], (uintptr_t)HASH);
        if (mode != 0) __enable_irq();

        for (unsigned wait = 0; wait < POLL_LIMIT && !timer_fired; wait++) {
        }
        if (!timer_fired) goto done;

        const uintptr_t pc = timer_pc;
        if (pc >= start && pc < end) {
          result.inside[mode]++;
          size_t offset = pc - start;
          if (offset % 8 == 0) result.store_pcs[mode] |= 1u << (offset / 8);
        }

        test_result digest_result = {.tail_bytes = tails[t]};
        if (!finish_digest(message, expected, &digest_result)) {
          result.phase = digest_result.phase;
          goto done;
        }
        result.checked[mode]++;
      }
    }
  }
  ok = result.inside[0] != 0 && result.inside[1] == 0;

done:
  TIM6->DIER = 0;
  TIM6->CR1 = 0;
  TIM6->SR = 0;
  NVIC_DisableIRQ(TIM6_IRQn);
  NVIC_ClearPendingIRQ(TIM6_IRQn);
  NVIC_SetPriority(TIM6_IRQn, priority);
  __HAL_RCC_TIM6_FORCE_RESET();
  __HAL_RCC_TIM6_RELEASE_RESET();
  __HAL_RCC_TIM6_CLK_DISABLE();
  HASH->IMR = 0;
  HASH->STR = 0;
  HASH->CR = HASH_SHA256_BYTES | HASH_CR_INIT;
  memcpy(work, &result, sizeof(result));
  return ok;
}
#endif

#endif  // SLH_HW_PROBES
