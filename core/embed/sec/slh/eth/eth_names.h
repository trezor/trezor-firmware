// Prefixes the C API of hardware-wallet-benchmark's Keccak (ORIGIN.md):
// keccak_absorb and others already name other functions in the firmware.
#pragma once

#define keccak_absorb eth_keccak_absorb
#define keccak_pad eth_keccak_pad
#define keccak_permute eth_keccak_permute
#define keccak_squeeze eth_keccak_squeeze
#define keccak256_oneblock16 eth_keccak256_oneblock16
#define keccak256_chain16 eth_keccak256_chain16
#define keccak_setup eth_keccak_setup
