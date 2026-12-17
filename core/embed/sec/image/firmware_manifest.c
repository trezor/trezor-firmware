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

/*
 * Firmware manifest authentication, layout and module integrity, shared
 * verbatim by the device build and host tests. Pure layout and hash math over
 * caller-supplied buffers, so not secure-mode gated.
 */

#include <string.h>

#include <sec/firmware_manifest.h>
#include <sec/image_hash_conf.h>

// Layout helpers, declared in sec/firmware_manifest.h.

size_t firmware_manifest_size(const firmware_manifest_t* m) {
  if (m->module_count == 0 || m->module_count > FW_MANIFEST_MAX_MODULES) {
    return SIZE_MAX;
  }
  return sizeof(firmware_manifest_t) +
         (size_t)m->module_count * sizeof(firmware_manifest_entry_t);
}

// Reads a firmware Merkle proof (node_count, then the nodes) from the start of
// `data`. The proof must fit within `len` bytes; any bytes after it are
// ignored. On success, *out_size is the proof's size in bytes. On failure, all
// outputs are cleared.
static secbool manifest_proof_read(const uint8_t* data, size_t len,
                                   const merkle_proof_node_t** out_nodes,
                                   size_t* out_count, size_t* out_size) {
  *out_nodes = NULL;
  *out_count = 0;
  *out_size = 0;
  if (data == NULL || len < sizeof(uint32_t)) {
    return secfalse;
  }
  const firmware_manifest_proof_t* p = (const firmware_manifest_proof_t*)data;
  uint32_t count = p->node_count;
  // Bound the count before the size product.
  if (count > FW_MANIFEST_PROOF_MAX_NODES) {
    return secfalse;
  }
  size_t size = sizeof(uint32_t) + (size_t)count * sizeof(merkle_proof_node_t);
  if (size > len) {
    return secfalse;
  }
  *out_size = size;
  *out_count = count;
  *out_nodes = (count > 0) ? p->nodes : NULL;
  return sectrue;
}

secbool firmware_manifest_read_proof(const firmware_manifest_t* m, size_t avail,
                                     const merkle_proof_node_t** out_nodes,
                                     size_t* out_count) {
  *out_nodes = NULL;
  *out_count = 0;
  // Bound module_count before firmware_manifest_size can wrap.
  if (m->module_count == 0 || m->module_count > FW_MANIFEST_MAX_MODULES) {
    return secfalse;
  }
  size_t manifest_len = firmware_manifest_size(m);
  if (avail < manifest_len) {
    return secfalse;
  }
  // The proof follows the manifest; the rest of the region is padding.
  size_t size = 0;
  return manifest_proof_read((const uint8_t*)m + manifest_len,
                             avail - manifest_len, out_nodes, out_count, &size);
}

secbool firmware_manifest_check_size(const uint8_t* data, size_t len) {
  if (data == NULL || len < sizeof(firmware_manifest_t)) {
    return secfalse;
  }
  const firmware_manifest_t* m = (const firmware_manifest_t*)data;
  if (m->magic != FW_MANIFEST_MAGIC || firmware_manifest_size(m) != len) {
    return secfalse;
  }
  return sectrue;
}

secbool firmware_manifest_proof_parse(const uint8_t* data, size_t len,
                                      const merkle_proof_node_t** out_nodes,
                                      size_t* out_count) {
  // Received on its own: the proof must fill `len` exactly.
  size_t size = 0;
  if (sectrue != manifest_proof_read(data, len, out_nodes, out_count, &size) ||
      size != len) {
    *out_nodes = NULL;
    *out_count = 0;
    return secfalse;
  }
  return sectrue;
}

uint32_t firmware_manifest_version(const firmware_manifest_t* manifest) {
  return (uint32_t)manifest->firmware_version[0] |
         ((uint32_t)manifest->firmware_version[1] << 8) |
         ((uint32_t)manifest->firmware_version[2] << 16) |
         ((uint32_t)manifest->firmware_version[3] << 24);
}

// Variant leaf H(0x00 || manifest). For the CUSTOM variant the creator-owned
// fields -- firmware_version and the APP entry's size + code_hash tail -- are
// hashed as zero, so any creator app folds to the one founder-signed custom
// slot. The only place this substitution happens; must match the Python
// signer.
static void firmware_manifest_variant_leaf(const firmware_manifest_t* manifest,
                                           size_t len,
                                           merkle_proof_node_t* leaf) {
  const firmware_manifest_entry_t* app = NULL;
  for (size_t i = 0; i < manifest->module_count; i++) {
    if (manifest->entries[i].module_type == FW_MODULE_APP) {
      app = &manifest->entries[i];
      break;
    }
  }

  static const uint8_t prefix0[] = {0x00};
  IMAGE_HASH_CTX ctx;
  IMAGE_HASH_INIT(&ctx);
  IMAGE_HASH_UPDATE(&ctx, prefix0, sizeof(prefix0));

  // Hash the manifest verbatim unless it is CUSTOM with an APP entry. Only an
  // exact CUSTOM match gets the zeroed creator fields below;
  // !fw_variant_is_official() would widen that relaxation to NONE, INVALID and
  // unknown codewords. A CUSTOM manifest without an APP entry is malformed:
  // hashed verbatim, it won't match any signed leaf.
  if (fw_variant_is_custom(manifest->firmware_variant) != sectrue ||
      app == NULL) {
    IMAGE_HASH_UPDATE(&ctx, (const uint8_t*)manifest, len);
    IMAGE_HASH_FINAL(&ctx, leaf->bytes);
    return;
  }

  // Zero the creator-owned fields in copies: firmware_version, and the first
  // APP entry's size + code_hash. The caller has checked that `len` covers
  // exactly the fixed part and module_count entries.
  firmware_manifest_t hdr =
      *manifest;  // fixed part only; entries[] is flexible
  memset(hdr.firmware_version, 0, sizeof(hdr.firmware_version));
  IMAGE_HASH_UPDATE(&ctx, (const uint8_t*)&hdr, sizeof(hdr));
  for (size_t i = 0; i < manifest->module_count; i++) {
    firmware_manifest_entry_t entry = manifest->entries[i];
    if (&manifest->entries[i] == app) {
      entry.size = 0;
      memset(&entry.code_hash, 0, sizeof(entry.code_hash));
    }
    IMAGE_HASH_UPDATE(&ctx, (const uint8_t*)&entry, sizeof(entry));
  }
  IMAGE_HASH_FINAL(&ctx, leaf->bytes);
}

secbool firmware_manifest_authentic(const firmware_manifest_t* manifest,
                                    size_t manifest_len,
                                    const merkle_proof_node_t* proof,
                                    size_t proof_count,
                                    const merkle_proof_node_t* trusted_root) {
  if (manifest->magic != FW_MANIFEST_MAGIC) {
    return secfalse;
  }
  if (manifest->module_count == 0 ||
      manifest->module_count > FW_MANIFEST_MAX_MODULES) {
    return secfalse;
  }
  // The passed length must match the manifest's declared size.
  if (manifest_len != firmware_manifest_size(manifest)) {
    return secfalse;
  }

  // Fold the variant leaf through the proof to the signed firmware_root.
  merkle_proof_node_t leaf;
  firmware_manifest_variant_leaf(manifest, manifest_len, &leaf);
  return merkle_tree_verify_leaf(&leaf, proof, proof_count, trusted_root);
}

// Smart-hashing chain (must match firmware_module.module_code_hash() in the
// Python signer byte-for-byte):
//   seed = H(0x01 || size_le32);  H = seed
//   for k = n-1 .. 0:  H = H(0x02 || H || chunk_k)   (n = ceil(size/cs))
//   code_hash = H
// Folded last -> first so chunk 0 is outermost and an OTA can verify forward.
void firmware_module_chain_seed(uint32_t size, uint8_t* out) {
  static const uint8_t tag[1] = {0x01};
  const uint8_t size_le[4] = {(uint8_t)size, (uint8_t)(size >> 8),
                              (uint8_t)(size >> 16), (uint8_t)(size >> 24)};
  IMAGE_HASH_CTX ctx;
  IMAGE_HASH_INIT(&ctx);
  IMAGE_HASH_UPDATE(&ctx, tag, sizeof(tag));
  IMAGE_HASH_UPDATE(&ctx, size_le, sizeof(size_le));
  IMAGE_HASH_FINAL(&ctx, out);
}

// One chain fold: out = H(0x02 || h_prev || data). In-place safe (out ==
// h_prev).
void firmware_module_chain_step(const uint8_t* h_prev, const uint8_t* data,
                                size_t len, uint8_t* out) {
  static const uint8_t tag[1] = {0x02};
  IMAGE_HASH_CTX ctx;
  IMAGE_HASH_INIT(&ctx);
  IMAGE_HASH_UPDATE(&ctx, tag, sizeof(tag));
  IMAGE_HASH_UPDATE(&ctx, h_prev, IMAGE_HASH_DIGEST_LENGTH);
  IMAGE_HASH_UPDATE(&ctx, data, len);
  IMAGE_HASH_FINAL(&ctx, out);
}

static void firmware_module_code_hash(uintptr_t base, uint32_t addr,
                                      uint32_t size, uint32_t chunk_size,
                                      uint8_t* out) {
  firmware_module_chain_seed(size, out);
  // ceil(size / chunk_size) without the (size + chunk_size - 1) form, which
  // overflows uint32_t for a large chunk_size. k * chunk_size < size, no wrap.
  uint32_t n = (chunk_size != 0)
                   ? size / chunk_size + ((size % chunk_size != 0) ? 1u : 0u)
                   : 0;
  for (uint32_t k = n; k-- > 0;) {
    uint32_t off = k * chunk_size;
    uint32_t clen = (size - off < chunk_size) ? (size - off) : chunk_size;
    firmware_module_chain_step(out, (const uint8_t*)(base + addr + off), clen,
                               out);
  }
}

secbool firmware_verify_manifest_entry(const firmware_manifest_entry_t* entry,
                                       uintptr_t firmware_base) {
  // For the CUSTOM app the code_hash is the creator's, so this is a corruption
  // check only; every other entry is founder-authenticated by the manifest.
  uint8_t digest[IMAGE_HASH_DIGEST_LENGTH];
  firmware_module_code_hash(firmware_base, entry->addr, entry->size,
                            entry->chunk_size, digest);
  return (memcmp(digest, entry->code_hash.bytes, IMAGE_HASH_DIGEST_LENGTH) == 0)
             ? sectrue
             : secfalse;
}

secbool firmware_manifest_layout_valid(const firmware_manifest_t* manifest,
                                       uint32_t capacity) {
  // The CUSTOM app size is zeroed for the fold, so a tampered on-flash size
  // still authenticates -- bound every region before anything hashes or
  // writes it. Bound module_count first: entries[] is read below.
  // Alignment is not checked here (FLASH_BLOCK_SIZE is MCU-specific).
  if (manifest->module_count == 0 ||
      manifest->module_count > FW_MANIFEST_MAX_MODULES) {
    return secfalse;
  }
  uint32_t prev_end =
      FW_MANIFEST_REGION;  // first module starts after the header
  for (size_t i = 0; i < manifest->module_count; i++) {
    const firmware_manifest_entry_t* e = &manifest->entries[i];
    const uint32_t cs = e->chunk_size;  // per-module chunk size (chain modulus)
    if (cs == 0 || e->size == 0 || e->addr < prev_end || e->addr > capacity ||
        e->size > capacity - e->addr) {
      return secfalse;
    }
    prev_end = e->addr + e->size;  // no overflow: e->size <= capacity - e->addr
  }
  return sectrue;
}

secbool firmware_manifest_block_aligned(const firmware_manifest_t* manifest,
                                        uint32_t block_size) {
  if (block_size == 0) {
    return secfalse;
  }
  for (size_t i = 0; i < manifest->module_count; i++) {
    const firmware_manifest_entry_t* e = &manifest->entries[i];
    if ((e->addr % block_size) != 0 || (e->size % block_size) != 0) {
      return secfalse;
    }
  }
  return sectrue;
}

secbool firmware_manifest_release_version_ok(
    const firmware_manifest_t* manifest, const uint8_t release_version[4]) {
  const fw_variant_sec_t variant = manifest->firmware_variant;
  if (variant != FW_VARIANT_SEC_UNIVERSAL &&
      variant != FW_VARIANT_SEC_BITCOIN_ONLY) {
    return sectrue;
  }
  return (memcmp(release_version, manifest->firmware_version,
                 sizeof(manifest->firmware_version)) == 0)
             ? sectrue
             : secfalse;
}

secbool firmware_verify_manifest(const firmware_manifest_t* manifest,
                                 size_t manifest_len, uintptr_t firmware_base,
                                 const merkle_proof_node_t* proof,
                                 size_t proof_count,
                                 const merkle_proof_node_t* trusted_root) {
  // 1. Authenticity: variant leaf (+ proof) == firmware_root.
  if (sectrue != firmware_manifest_authentic(manifest, manifest_len, proof,
                                             proof_count, trusted_root)) {
    return secfalse;
  }

  // 2. Integrity: every module hashes to its entry's code_hash (the custom app
  //    against the creator's hash -- no entry is skipped).
  for (size_t i = 0; i < manifest->module_count; i++) {
    const firmware_manifest_entry_t* e = &manifest->entries[i];
    if (sectrue != firmware_verify_manifest_entry(e, firmware_base)) {
      return secfalse;
    }
  }

  return sectrue;
}
