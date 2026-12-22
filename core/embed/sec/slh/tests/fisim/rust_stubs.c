// Stubs patched over T3W1 secmon functions for the fault simulation of the
// Rust signer's release path (rust/trezor-slh through sec/src/slh_rust.rs,
// built with SLH_HASH_SHA2_HW=0 SLH_RUST_EXTERN=1). Copied over the start of
// each function by address, as stubs.c for the C signer. Position
// independent: no calls, no globals; harness state lives at fixed addresses
// (CTL), the Rust layouts there too (prephase_rust.py reads them from the
// ELF's DWARF), so nothing here depends on how rustc laid out a struct.
//
// unit_stub    replaces trezor_slh::steps::unit (inline(never), Rust ABI:
//              r0 the Result's slot, r1 &Common, r2 &mut Pass, r3 the
//              platform, the out slice's pointer and length on the stack).
//              The unit's bytes come from a pattern of (id, i), as in
//              stubs.c; in the second pass the target unit is XORed with
//              fault_xor (the attacker's data fault, given).
// sha256_stub  replaces slh_prim_sha256_compress (SHA-256 for the Rust
//              signer, unit_digest's included): an FNV-1a fold of the state
//              and the block, equal outputs exactly when inputs are equal
//              (for our patterns).
// hmac_stub    replaces slh_prim_hmac_sha256 (the infective computation's
//              K): a fold of the key and the three parts.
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
  uint32_t sess;         // SignSession address
  uint32_t off_step;     // SignSession.step (u16)
  uint32_t off_pass;     // SignSession.pass_steps (u16)
  uint32_t off_unit;     // Pass.unit (u16)
  uint32_t off_done;     // Pass.fors_done (u32)
  uint32_t off_perm;     // Common.fors_perm (u8[])
  uint32_t k;            // FORS trees
  uint32_t units;        // k + d
  uint32_t err_fault;    // Error::Fault
  uint32_t len[32];      // unit bytes, per unit
} harness_ctl;

#define CTL ((volatile harness_ctl *)0x60020000u)

__attribute__((section(".text.unit_stub"),
               used)) void unit_stub(uint8_t *ret, const uint8_t *c,
                                     uint8_t *ps, void *plat, uint8_t *out,
                                     size_t room) {
  (void)plat;
  volatile uint16_t *unit = (volatile uint16_t *)(ps + CTL->off_unit);
  unsigned u = *unit;
  size_t l = u < CTL->units ? CTL->len[u] : 0;
  if (u >= CTL->units || l > room) {
    ret[0] = 1;  // Err
    ret[1] = (uint8_t)CTL->err_fault;
    return;
  }
  *unit = (uint16_t)(u + 1);
  unsigned id = u;
  if (u < CTL->k) {
    id = c[CTL->off_perm + u];
    *(volatile uint32_t *)(ps + CTL->off_done) |= 1u << id;
  }
  const uint8_t *s = (const uint8_t *)CTL->sess;
  unsigned second = *(const uint16_t *)(s + CTL->off_step) >=
                    *(const uint16_t *)(s + CTL->off_pass);
  uint8_t x = 0;
  if ((second || CTL->both_passes) && u == CTL->fault_u)
    x = (uint8_t)CTL->fault_xor;
  for (size_t i = 0; i < l; i++) out[i] = (uint8_t)(i * 7u + id * 31u + 1u) ^ x;
  CTL->last_id = id;
  CTL->calls++;
  ret[0] = 0;  // Ok(l)
  *(uint32_t *)(ret + 4) = (uint32_t)l;
}

__attribute__((section(".text.sha256_stub"), used)) void sha256_stub(
    uint32_t state[8], const uint8_t block[64]) {
  uint32_t h = 0x811C9DC5u;
  for (int i = 0; i < 8; i++)
    for (int b = 0; b < 32; b += 8)
      h = (h ^ ((state[i] >> b) & 0xFF)) * 0x01000193u;
  for (int i = 0; i < 64; i++) h = (h ^ block[i]) * 0x01000193u;
  for (uint32_t j = 0; j < 8; j++) {
    h = (h ^ j) * 0x01000193u;
    state[j] = h;
  }
}

__attribute__((section(".text.hmac_stub"), used)) void hmac_stub(
    const uint8_t *key, size_t key_len, const uint8_t *a, size_t a_len,
    const uint8_t *b, size_t b_len, const uint8_t *c, size_t c_len,
    uint8_t out[32]) {
  uint32_t h = 0x811C9DC5u;
  for (size_t i = 0; i < key_len; i++) h = (h ^ key[i]) * 0x01000193u;
  for (size_t i = 0; i < a_len; i++) h = (h ^ a[i]) * 0x01000193u;
  for (size_t i = 0; i < b_len; i++) h = (h ^ b[i]) * 0x01000193u;
  for (size_t i = 0; i < c_len; i++) h = (h ^ c[i]) * 0x01000193u;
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
