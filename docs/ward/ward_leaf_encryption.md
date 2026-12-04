# Entry Privacy and Leaf Encryption (`F2` / `F3`)

## Architectural Overview

All Trezor devices initialized with the same BIP-39 seed and passphrase deterministically derive
identical SLIP-21 paths and encryption keys, enabling seamless multi-device lookup, verification,
and decryption while keeping `wardd` and Evolu relays blind to plaintext identifiers and values.

| Component | Cryptographic Role |
| --- | --- |
| **Path (`entry_key`)** | 32-byte keyed HMAC of `leaf_identity`; `wardd` serves trie proofs without learning the plaintext identifier. |
| **Sealed Content** | `AES-256-GCM` ciphertext of `entry_type`, `C_leaf: u32be`, and `value` committed inside the Merkle leaf. |
| **Sealed Identity** | `AES-256-GCM` ciphertext of `(device_id, app_id, identifier)` stored alongside the trie solely for listing and restore. |

## Key Hierarchy (SLIP-21)

`K_path` and `K_ident` are global; the content key is **per application** from MVP1, and MVP2
releases one application's key to its host (`WARDExportKeys`, after on-device user approval for
that `app_id`, [F3.3](implementation/f3-confidential-entries.md#f33-release-application-keys-on-demand-mvp2)).
No value is ever sealed under a global content key, so nothing has to be re-sealed when keys
start to be released:

```text
global:          K_x         = SLIP21(seed, ["ward", "K_x"])   for K_x in {K_path, K_ident}
per application: K_data(app) = SLIP21(seed, ["ward", "app", app_id, "K_data"])
retired:         ["ward", "K_data"] (the former global content key) and ["ward", "K_mac"]
```

- `K_path` and `K_ident` remain global even under per-application `K_data(app)` because a reader
  must open `sealed_identity` to learn which `app_id` owns a leaf during enumeration, and `app_id`
  inside `leaf_identity` already isolates `entry_key` namespaces across applications.
- **TODO (Normative Key-Derivation Table & Test Vectors):** Document the exact SLIP-21 path labels
  and shared cross-language test vectors (`rust/trezor-ward` and `wardd`) for:
  1. `K_auth` (`HMAC-SHA256` wallet transition authentication key in `F5.1`),
  2. `ward_id` (`SLIP-21` -> `Ed25519` wallet signing keypair in `F5.1` / `F6.3` / `H4.4`),
  3. `wallet_id_prefix` (8-byte local storage scoping prefix in `F1.1` / `F10.1`), and
  4. Queue backup AEAD key (`F10.5`).

## Canonical Binary Encodings & Tombstones

All multi-byte integers use **unsigned big-endian** byte order (`u16be`, `u32be`):

```text
leaf_identity = len8(device_id) || device_id || len8(app_id) || app_id || len16be(identifier) || identifier
leaf_content  = len8(entry_type) || entry_type || C_leaf:u32be || value

entry_key     = HMAC-SHA256(K_path, "WARD PATH v1" || leaf_identity)
value_digest  = SHA-256(0x03 || sealed_content)
leaf_hash     = SHA-256(0x00 || entry_key || value_digest)
```

- **`device_id`:** Empty (`len8 = 0`) for wallet-wide shared entries; firmware-assigned device ID
  for device-specific metadata.
- **`entry_type` values:**
  - Plain application types (e.g., `"address"`, `"policy"`): `value` holds type-specific payload.
  - `"pointer"`: `value` encodes target `leaf_identity` (resolved at most 1 hop within the same
    `app_id` against the identical root).
  - **`"tombstone"` (`F4.5` Stage 1 logical delete):** `value` MUST be empty (`0` bytes), while
    `C_leaf: u32be` records the deleting transition's counter so `F7.2` conflict checks detect
    intervening deletions. Physically removed only via `F4.5` Stage 2 full purge.

## AEAD Sealing & Domain Separation

```text
seal(K, domain, pt) = 0x01 || nonce:12B || tag:16B || ciphertext
                      where nonce = 12 CSPRNG bytes (fresh per seal)
                            aad   = domain:u8 || entry_key:32B

sealed_content  = seal(K_data(app), 0x05, leaf_content)
sealed_identity = seal(K_ident,     0x04, leaf_identity)
```

- **Fresh random nonces:** Never derive nonces deterministically from `(entry_key, C_leaf)` because
  reverts (`F7.4`) and competing devices can reuse `(entry_key, C_leaf)` with different plaintexts.
- **Path-bound AAD (`domain || entry_key`):** Prevents cut-and-paste substitution of ciphertexts
  across entries even outside trie proofs (listing, backup restore, post-MVP dead-branch re-add).
  Domain bytes (`0x00` leaf, `0x01` branch, `0x02` empty, `0x03` value digest, `0x04` identity,
  `0x05` content) are disjoint.

## Lookup, Filtered Listing, and Post-Revert Provenance

- **Lookup (`F4.2`):** Verify proof against trusted root -> open `sealed_content` (`"tombstone"`
  returns deleted/not-found; `"pointer"` resolves target once within matching `app_id`, rejecting
  chains/cycles). Never fetches `sealed_identity`.
- **Listing & Cross-App Isolation (`F4.8`):** Walk leaves in ascending `entry_key` order (`F4.8`),
  including `"tombstone"` leaves in root reconstruction while hiding them from active output.
  - **Application-filtered listing (MVP2, `F3.3`):** `sealed_content` opens only under its own
    application's `K_data(app)`, so a host holding a released key reads that application's values
    and no other's. As defence in depth, firmware MUST decrypt `sealed_identity` (`K_ident`), verify
    `HMAC-SHA256(K_path, "WARD PATH v1" || leaf_identity) == entry_key`, and **strictly skip** any
    leaf with missing, corrupted, HMAC-mismatched, or non-matching `app_id` identity—never exposing
    `"unnamed"` values across application boundaries.
- **Post-revert dead-branch re-add (Post-MVP):** Relies on `K_auth` transition tags chaining `M..N`
  to prove wallet origin, latest entry position, and completeness (N - M changes) alongside AEAD
  tags.