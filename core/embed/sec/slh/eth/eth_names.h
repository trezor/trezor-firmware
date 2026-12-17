// Prefixes the C API of the vendored hash code: blake2s_compress and
// keccak_absorb already name other functions in the firmware.
#pragma once

#define sha256_init_state eth_sha256_init_state
#define sha256_compress eth_sha256_compress
#define sha256_oneblock16 eth_sha256_oneblock16
#define sha256_setup eth_sha256_setup
#define blake2s_init_state eth_blake2s_init_state
#define blake2s_compress eth_blake2s_compress
#define blake2s_oneblock16 eth_blake2s_oneblock16
#define blake2s_setup eth_blake2s_setup
#define keccak_absorb eth_keccak_absorb
#define keccak_pad eth_keccak_pad
#define keccak_permute eth_keccak_permute
#define keccak_squeeze eth_keccak_squeeze
#define keccak256_oneblock16 eth_keccak256_oneblock16
#define keccak256_chain16 eth_keccak256_chain16
#define keccak_setup eth_keccak_setup
