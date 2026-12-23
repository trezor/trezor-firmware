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

// Part of slh_hash_blake2.c (SLH_HASH_BLAKE2S), not built on its own.
//
// Starknet L1's BLAKE2s instantiation of SLH-DSA's hash functions
// (starkware-libs/starknet-l1, crates/ledger_core/src/slh_blake2s.rs and
// hash.rs): SLH-BLAKE2s-128s and SLH-BLAKE2s-128f. Starknet's own
// construction, not a FIPS 205 instantiation. Every function is unkeyed
// BLAKE2s-256 of
//
//   08 00 00 00 || tag (8 bytes) || the inputs, concatenated
//
// truncated to n = 16: F "SLH-F/v0", H "SLH-H/v0", T_l "SLH-T/v0" and PRF
// "SLH-P/v0" over PK.seed || ADRS || M (PRF: SK.seed), the address in the
// packed layout (slh_hash.h, 20 bytes). The message hashes (tags R, D, M)
// are in slh_msg.c. F and PRF hash 12 + 16 + 20 + 16 = 64 bytes: one
// block, one compression, from no midstate (the block holds the address
// and the input).
//
// The core has one slot for F, H and PRF (thash): PRF is the call whose
// address type is WOTS_PRF or FORS_PRF, as in every address FIPS 205
// builds; of the others, n bytes are F and 2n bytes H.
//
// Speed, and where more can be had. A signature with the top tree cached,
// on a Safe 7 (T3W1 secmon, 160 MHz, measured 2026-12-23, one run each):
//
//   signer                  SLH-BLAKE2s-128f   SLH-BLAKE2s-128s
//   C fast                        3.5 s              62 s
//   C small                       5.9 s             105 s
//   Rust ext (opt 3)              3.6 s              65 s
//   Rust smallft (opt z)          4.0 s              71 s
//
// The same sets on the HASH peripheral's SHA-256 take 0.19 s and 3.2 s. The
// fast build spends about 5,300 cycles per BLAKE2s block (a 128f signature
// is about 104,000 of them); the compression alone is expected to need well
// under half of that. Nothing below is done or measured, and no profile was
// taken:
// - A chain and WOTS-key slot (slh_hash_vt's chain and wots_leaf, as
//   stm32u5/slh_hash_sha2_hw.c fills them). F's block is 64 bytes of
//   message words and nothing else, so a chain can keep the 16 words and
//   change only the hash-address word and the four value words per step.
//   Today every step builds the block from bytes, serializes the output,
//   wipes, and goes through thash's indirect call. Estimate: 15 to 25% of
//   the chain time for 200 to 300 B in the fast build.
// - The compression itself: eth/blake2s_thumb2.S, the assembly BLAKE2s the
//   software-hash comparisons use, in place of the C compression. Not tried
//   under this backend.
// The Rust backend (rust/trezor-slh/src/hash/slh_blake2s.rs) has the same
// shape and the same two openings.

#define B2S_FRAME 12

// The 12 bytes before a function's inputs.
static void b2s_frame(uint8_t frame[B2S_FRAME], char function) {
  static const uint8_t f[B2S_FRAME] = {8,   0,   0, 0,   'S', 'L',
                                       'H', '-', 0, '/', 'v', '0'};
  memcpy(frame, f, B2S_FRAME);
  frame[8] = (uint8_t)function;
}

// A BLAKE2s-256 over a function's frame, PK.seed and the address.
static void b2s_begin(blake2s_state *s, char function, const slh_hash_ctx *hc,
                      const slh_adrs *adrs) {
  uint8_t frame[B2S_FRAME];
  b2s_frame(frame, function);
  blake2s_Init(s, BLAKE2S_OUTBYTES);
  blake2s_Update(s, frame, B2S_FRAME);
  blake2s_Update(s, hc->pk_seed, hc->n);
  blake2s_Update(s, adrs->b, SLH_ADRS_PACKED);
}

static void b2s_seed(slh_hash_ctx *hc) { (void)hc; }

static void b2s_thash(const slh_hash_ctx *hc, uint8_t *out,
                      const slh_adrs *adrs, const uint8_t *in, size_t inlen) {
  size_t n = hc->n;
  // The type: the packed address's bytes 2 and 3.
  bool prf = adrs->b[3] == 0 && (adrs->b[2] == SLH_ADRS_WOTS_PRF ||
                                 adrs->b[2] == SLH_ADRS_FORS_PRF);
  char function = prf ? 'P' : inlen <= n ? 'F' : 'H';
#if !SLH_SMALL
  // F and PRF: one block, one compression.
  if (B2S_FRAME + n + SLH_ADRS_PACKED + inlen == 64) {
    uint8_t blk[64];
    b2s_frame(blk, function);
    memcpy(blk + B2S_FRAME, hc->pk_seed, n);
    memcpy(blk + B2S_FRAME + n, adrs->b, SLH_ADRS_PACKED);
    memcpy(blk + B2S_FRAME + n + SLH_ADRS_PACKED, in, inlen);
    uint32_t m[16], h[8];
    for (int i = 0; i < 16; i++) {
      m[i] = (uint32_t)blk[4 * i] | (uint32_t)blk[4 * i + 1] << 8 |
             (uint32_t)blk[4 * i + 2] << 16 | (uint32_t)blk[4 * i + 3] << 24;
    }
    // Unkeyed, 32 bytes out: the parameter block's first word.
    memcpy(h, IV, sizeof(h));
    h[0] ^= 0x01010020;
    compress_last(h, m, 64);
    for (size_t i = 0; i < n; i++)
      out[i] = (uint8_t)(h[i / 4] >> (8 * (i % 4)));
    memzero(blk, sizeof(blk));
    memzero(m, sizeof(m));
    return;
  }
#endif
  blake2s_state s;
  b2s_begin(&s, function, hc, adrs);
  blake2s_Update(&s, in, inlen);
  uint8_t digest[BLAKE2S_OUTBYTES];
  blake2s_Final(&s, digest, sizeof(digest));
  memcpy(out, digest, n);
  memzero(&s, sizeof(s));
  memzero(digest, sizeof(digest));
}

static void b2s_t_begin(slh_stream *st, const slh_hash_ctx *hc,
                        const slh_adrs *adrs) {
  st->hc = hc;
  b2s_begin(&st->u.blake2s, 'T', hc, adrs);
}

static void b2s_t_absorb(slh_stream *st, const uint8_t *in, size_t inlen) {
  blake2s_Update(&st->u.blake2s, in, inlen);
}

static void b2s_t_finish(slh_stream *st, uint8_t *out) {
  uint8_t digest[BLAKE2S_OUTBYTES];
  blake2s_Final(&st->u.blake2s, digest, sizeof(digest));
  memcpy(out, digest, st->hc->n);
}

const slh_hash_vt slh_hash_blake2s = {
    .name = "blake2s",
    .adrs_layout = SLH_ADRS_PACKED,
    .msg_family = SLH_MSG_FAMILY_BLAKE2S,
    .seed = b2s_seed,
    .thash = b2s_thash,
    .t_begin = b2s_t_begin,
    .t_absorb = b2s_t_absorb,
    .t_finish = b2s_t_finish,
    .max_n = 16,
};
