// Stubs patched over T3W1 secmon functions for the SLH release-path fault
// simulation. Compiled with secmon's own flags (struct layouts match) and
// copied over the start of each function by address. Position independent:
// no calls, no globals; harness state lives at fixed addresses (CTL).
//
// unit_stub  replaces unit() (unit.constprop.0): the bytes of a unit come
//            from a pattern of (id, i) instead of thousands of hashes; in the
//            second pass the target unit is XORed with fault_xor (the
//            attacker's data fault, given).
// digest_stub replaces unit_digest() (unit_digest.constprop.0, its index
//            argument propagated: id, buf, len, out, and miss on the
//            stack, set to 0 as when the hash took every byte): FNV-1a fold,
//            equal outputs exactly when inputs are equal (for our patterns).
// hmac_stub  replaces hmac_sha256(): fold of key and message (keeps
//            K(x) ^ K(y) == 0 exactly when x == y, so infection still works).
// rng_fill_stub replaces rng_fill_buffer(): xorshift32 with state in CTL
//            (rng_get() is an inline wrapper around it).

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "sec/slh_sign.h"
#include "slh/slh_core.h"

typedef struct {
  uint32_t fault_u;    // pass-2 unit index to corrupt (0xFFFFFFFF: none)
  uint32_t fault_xor;  // byte XORed into every byte of that unit
  uint32_t
      both_passes;     // 1: corrupt the unit in both passes (positive baseline)
  uint32_t last_id;    // id of the last unit produced (FORS tree or k + j)
  uint32_t rng_state;  // xorshift32 state
  uint32_t calls;      // unit_stub calls
  uint32_t fault_len;  // 0: fault_xor on every byte; else on the first ones
} harness_ctl;

#define CTL ((volatile harness_ctl *)0x60020000u)

__attribute__((section(".text.unit_stub"),
               used)) bool unit_stub(slh_sign_session *s, slh_sign_pass *ps,
                                     uint8_t *out, size_t room, size_t *len) {
  const slh_params *p = s->p;
  unsigned u = ps->unit;
  if (u >= (unsigned)(p->k + p->d)) return false;
  size_t l = u < p->k ? (size_t)(p->a + 1) * p->n
                      : wots_sig_bytes(p) + (size_t)p->height[u - p->k] * p->n;
  if (l > room) return false;
  ps->unit = (uint16_t)(u + 1);
  *len = l;
  unsigned id = u;
  if (u < p->k) {
    id = s->fors_perm[u];
    ps->fors_done |= 1u << id;
  }
  bool second = s->step >= s->pass_steps;
  uint8_t x = 0;
  if ((second || CTL->both_passes) && u == CTL->fault_u)
    x = (uint8_t)CTL->fault_xor;
  uint32_t fl = CTL->fault_len;
  for (size_t i = 0; i < l; i++)
    out[i] = (uint8_t)(i * 7u + id * 31u + 1u) ^ (fl == 0 || i < fl ? x : 0);
  CTL->last_id = id;
  CTL->calls++;
  return true;
}

__attribute__((section(".text.digest_stub"), used)) void digest_stub(
    uint32_t id, const uint8_t *buf, uint32_t len, uint8_t *out,
    uint32_t *miss) {
  *miss = 0;  // every byte absorbed (unit_digest's count of them)
  uint32_t h = 0x811C9DC5u ^ id;
  for (uint32_t i = 0; i < len; i++) h = (h ^ buf[i]) * 0x01000193u;
  for (uint32_t j = 0; j < 8; j++) {
    h = (h ^ j) * 0x01000193u;
    out[4 * j] = (uint8_t)h;
    out[4 * j + 1] = (uint8_t)(h >> 8);
    out[4 * j + 2] = (uint8_t)(h >> 16);
    out[4 * j + 3] = (uint8_t)(h >> 24);
  }
}

__attribute__((section(".text.hmac_stub"), used)) void hmac_stub(
    const uint8_t *key, uint32_t keylen, const uint8_t *msg, uint32_t msglen,
    uint8_t *out) {
  uint32_t h = 0x811C9DC5u;
  for (uint32_t i = 0; i < keylen; i++) h = (h ^ key[i]) * 0x01000193u;
  for (uint32_t i = 0; i < msglen; i++) h = (h ^ msg[i]) * 0x01000193u;
  for (uint32_t j = 0; j < 32; j++) {
    h = (h ^ j) * 0x01000193u;
    out[j] = (uint8_t)(h >> 24);
  }
}

__attribute__((section(".text.rng_fill_stub"), used)) void rng_fill_stub(
    void *buffer, size_t size) {
  uint8_t *b = buffer;
  uint32_t x = CTL->rng_state;
  for (size_t i = 0; i < size; i++) {
    if ((i & 3) == 0) {
      x ^= x << 13;
      x ^= x >> 17;
      x ^= x << 5;
    }
    b[i] = (uint8_t)(x >> (8 * (i & 3)));
  }
  CTL->rng_state = x;
}

// The final step's campaign (prephase.py --final): reject_stub replaces the
// verifier's body (verify_root), a signature that does not verify, without
// its thousands of hashes (it leaves the root as the caller set it);
// accept_stub replaces it for the positive control, a signature that
// verifies (the root it leads to is PK.root).
__attribute__((section(".text.reject_stub"), used)) bool reject_stub(void) {
  return false;
}

// Its arguments are verify_root's (slh_core.h): the message is one pointer
// (slh_msgv), the root the eighth argument, on the stack.
__attribute__((section(".text.accept_stub"), used)) bool accept_stub(
    const slh_params *p, const void *vt, const uint8_t *pk_seed,
    const uint8_t *pk_root, const void *mv, const uint8_t *sig, size_t sig_len,
    uint8_t *root) {
  (void)vt, (void)pk_seed, (void)mv, (void)sig, (void)sig_len;
  for (size_t i = 0; i < p->n; i++) root[i] = pk_root[i];
  return true;
}
