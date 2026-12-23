// Stubs patched over T3W1 secmon functions for the fault simulation of the
// Rust signer's release path (rust/trezor-slh through sec/src/slh_rust.rs,
// built with SLH_HASH_SHA2_HW=0 SLH_RUST_EXTERN=1). Copied over the start of
// each function by address, as stubs.c for the C signer. Position
// independent: no calls, no globals; harness state lives at fixed addresses
// (CTL), the Rust layouts there too (prephase_rust.py reads them from the
// ELF's DWARF), so nothing here depends on how rustc laid out a struct.
//
// unit_stub    replaces SignSession::unit (inline(never); as compiled, its
//              platform argument folded in: r0 the session, r1/r2 the out
//              slice, r1 NULL for the session's unit buffer; returns the
//              unit's length, 0 if it failed). The unit's bytes come from a
//              pattern of (id, i), as in stubs.c; in the second pass the
//              target unit is XORed with fault_xor (the attacker's data
//              fault, given). prephase_rust.py's baselines check the ABI.
// sha256_stub  replaces trezor-crypto's sha256_Transform, under the image's
//              streaming SHA-256 and HMAC-SHA-256 that the Rust signer uses
//              (SLH_RUST_EXTERN=1: unit_digest, the infection's K): an
//              FNV-1a fold of the state and the block's words, equal outputs
//              exactly when inputs are equal (for our patterns).
// rng_fill_stub replaces rng_fill_buffer (the Rust platform's rand32):
//              xorshift32 with state in CTL.

#include <stddef.h>
#include <stdint.h>

typedef struct {
  uint32_t fault_u;      // pass-2 unit index to corrupt (0xFFFFFFFF: none)
  uint32_t fault_xor;    // byte XORed into every byte of that unit
  uint32_t both_passes;  // 1: corrupt the unit in both passes
  uint32_t last_id;      // id of the last unit produced (FORS tree or u)
  uint32_t rng_state;    // xorshift32 state
  uint32_t calls;        // unit_stub calls
  // Offsets in the session (SignSession, its SessionData d inside)
  uint32_t off_unit;   // d.a.unit (u16)
  uint32_t off_done;   // d.a.fors_done (u32)
  uint32_t off_perm;   // d.fors_perm (u8[])
  uint32_t off_step;   // d.step (u16)
  uint32_t off_pass;   // d.pass_steps (u16)
  uint32_t off_buf;    // d.unit_buf
  uint32_t buf_len;    // its size
  uint32_t k;          // FORS trees
  uint32_t units;      // k + d
  uint32_t len[32];    // unit bytes, per unit
  uint32_t fault_len;  // 0: fault_xor on every byte; else on the first ones
} harness_ctl;

#define CTL ((volatile harness_ctl *)0x60020000u)

__attribute__((section(".text.unit_stub"),
               used)) size_t unit_stub(uint8_t *s, uint8_t *out, size_t room) {
  volatile uint16_t *unit = (volatile uint16_t *)(s + CTL->off_unit);
  unsigned u = *unit;
  if (out == NULL) {
    out = s + CTL->off_buf;
    room = CTL->buf_len;
  }
  size_t l = u < CTL->units ? CTL->len[u] : 0;
  if (u >= CTL->units || l > room) return 0;
  *unit = (uint16_t)(u + 1);
  unsigned id = u;
  if (u < CTL->k) {
    id = s[CTL->off_perm + u];
    *(volatile uint32_t *)(s + CTL->off_done) |= 1u << id;
  }
  unsigned second = *(const uint16_t *)(s + CTL->off_step) >=
                    *(const uint16_t *)(s + CTL->off_pass);
  uint8_t x = 0;
  if ((second || CTL->both_passes) && u == CTL->fault_u)
    x = (uint8_t)CTL->fault_xor;
  uint32_t fl = CTL->fault_len;
  for (size_t i = 0; i < l; i++)
    out[i] = (uint8_t)(i * 7u + id * 31u + 1u) ^ (fl == 0 || i < fl ? x : 0);
  CTL->last_id = id;
  CTL->calls++;
  return l;
}

__attribute__((section(".text.sha256_stub"), used)) void sha256_stub(
    const uint32_t *state_in, const uint32_t *data, uint32_t *state_out) {
  uint32_t h = 0x811C9DC5u;
  for (int i = 0; i < 8; i++)
    for (int b = 0; b < 32; b += 8)
      h = (h ^ ((state_in[i] >> b) & 0xFF)) * 0x01000193u;
  for (int i = 0; i < 16; i++)
    for (int b = 0; b < 32; b += 8)
      h = (h ^ ((data[i] >> b) & 0xFF)) * 0x01000193u;
  for (uint32_t j = 0; j < 8; j++) {
    h = (h ^ j) * 0x01000193u;
    state_out[j] = h;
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
