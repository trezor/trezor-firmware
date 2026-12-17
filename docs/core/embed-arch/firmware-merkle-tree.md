# Firmware Merkle-tree signing

Trezor firmware is authenticated against a **single signed Merkle root**. One
signature covers the bootloader, every firmware variant, and each variant's
modules. Verification is post-quantum ready (SLH-DSA alongside an EC signature)
and is split across the boot stages so each stage recomputes only the part of
the tree it is responsible for.

This document describes the on-flash and on-wire format and how it is verified.

## Overview

The founder signs one root, `modelRoot`, that spans the model's bootloader and
its firmware sub-tree. Verification is layered:

| Stage | recomputes | folds via | up to | trust anchor |
| --- | --- | --- | --- | --- |
| **boardloader** | boot-header leaf + `H(bootloader code)` | model path | `modelRoot` | verifies the **signature** |
| **bootloader** | firmware manifest (variant leaf) | firmware path | `firmwareRoot` | trusts `firmwareRoot` from the boardloader-verified boot header |

`firmwareRoot` is the root of the model's firmware sub-tree. It is carried as a
signed field inside the boot header (the model leaf), so the boardloader
authenticates it as part of the signature check, and the bootloader can then
fold the firmware sub-tree against a root it already trusts — no second signature
check. This root-embedding is the checkpoint that links the two stages.

Because the tree is content-addressed, a build produces a single root value that
can be compared against what a device displays, and a device can show what
changed between two roots (for example a new bootloader versus only a new app).

## Tree shape

```
modelRoot                                             [signed]
└── model leaf { hw_model, version, …, firmwareRoot } ← boot header (TRZQ)
        └── firmwareRoot                              (embedded, signed field)
              ├── variant manifest (universal)  { firmware_type,
              │        translations_root, module directory [secmon, app] }
              ├── variant manifest (bitcoin-only)
              ├── variant manifest (prodtest)
              └── variant manifest (custom)
```

Every edge is a Merkle fold (a child authenticates via a co-path up to the
root), except `firmwareRoot`, which is a field embedded in — and signed as part
of — the model leaf.

## Hashing primitives

Leaves and internal nodes are domain-separated:

- **Leaf:** `leaf(x) = SHA256(0x00 || x)`
- **Internal node:** `node(a, b) = SHA256(0x01 || min(a, b) || max(a, b))`
- **Proof fold:** starting from a leaf, `for sibling in proof: node = node(current, sibling)` — a sorted-pair authentication path.

The `0x00` / `0x01` prefixes prevent a proof for an internal node from being
replayed as a leaf and vice-versa. The device (`merkle.c`) and the
host tooling (`trezorlib.merkle_tree`) implement these identically.

## Model layer (boardloader)

### Model leaf — the boot header

The model leaf is the authenticated boot header (`boot_header_auth_t`, magic
`TRZQ`) hashed together with the bootloader code:

```
leaf = SHA256(0x00 || auth_bytes[auth_size] || SHA256(bootloader_code))
```

Authenticated fields include the model identity (`hw_model`, `hw_revision`),
versioning and downgrade counters (`version`, `fix_version`,
`min_prev_version`, `monotonic_version`), the self-describing layout sizes, and
the checkpoint field **`firmware_root`** (32 bytes) — the root of this model's
firmware sub-tree.

### Versions

A Merkle-tree device has three versions, plus the floors compared against the
first:

| Version | Stored in | Set by | Compared | Reported |
| --- | --- | --- | --- | --- |
| **release** | boot header `version` (signed) | signer, from `projects/firmware/version.h` | upgrade / downgrade decisions: bootloader confirm title, interaction-less upgrade, the firmware's consent check (`check_firmware_update().release_version`), trezorctl (`PqSecureBundle.release_version`) | bootloader `Features.major..build_version`, bootloader intro screen |
| **firmware** | manifest `firmware_version`, per variant (authenticated, except CUSTOM's) | build, the variant's own `VERSION` | only for equality: universal / bitcoin-only must carry the release version (phase 1, and the firmware's consent check) | bootloader `Features.fw_major..fw_build`, confirm screens; the firmware's own `Features.major..build_version` |
| **bootloader code** | compiled `VERSION_*` (`projects/bootloader/version.h`) | build | never | bootloader `Features.bootloader_code_major..build` |
| `fix_version`, `min_prev_version` | boot header (signed) | signer, from `projects/firmware/version.h` | against the release version (see below) | – |
| `monotonic_version` | boot header (signed) | bootloader build constant | against the rollback counter; guards the bootloader code, not the release | – |

One boot header ships with every release, so its `version` is the **release**
version, not the bootloader's: the universal / bitcoin-only `firmware_version`,
stamped by the signer (`firmware_pq_sign.py`). Every release must bump the
firmware version, including one that changes only the bootloader, which is why
the release and the firmware version coincide for the official variants. The
bootloader code is not rebuilt for every release, so its own version is
reported separately, and the bootloader reports the release version where a
CoSi bootloader reports its own (it falls back to the compiled version only
if its boot header does not parse). CUSTOM and PRODTEST firmware keep their
own numbering, which is why the firmware version stays a separate field.

`fix_version` and `min_prev_version` are compared against `version`, so they are
release numbers too, also stamped at sign time. Both are read from
`projects/firmware/version.h`, next to the version they are compared against:
`FIX_VERSION` (the storage-format floor the CoSi image header carries) and
`MIN_PREV_VERSION` (0.0.0.0 = no floor).

The bootloader relies on this in three places:

- Phase 1 refuses a universal or bitcoin-only manifest whose `firmware_version`
  differs from the header `version`. CUSTOM and PRODTEST use their own numbering
  and are exempt.
- The interaction-less upgrade requires the new header `version` to be above
  the installed one. Both values are signed.
- The confirm title compares the two header versions. "Reinstall" requires an
  identical model leaf as well; a re-signed release under an unchanged version
  is titled as an update. The version shown is the variant's own manifest
  version, the one `Features` reports afterwards (prodtest keeps its own
  numbering; CUSTOM's is unsigned, its leaf zeroes it, so it is cosmetic only).

A signing without a universal or bitcoin-only image (a prodtest-only build)
takes the release version from the firmware `VERSION` in source; otherwise the
images must match it.

### Model path

The boot header stores the co-path from the model leaf up to `modelRoot`
immediately after its authenticated part. The boardloader folds it to
`modelRoot` and verifies the founder signature over that root. A single-model
signed root uses an empty path (the model leaf is the root).

## Firmware layer (bootloader)

### Variant manifest — the firmware directory

Each firmware variant is described by a **manifest** placed at the very start of
the firmware image, before the module code. The manifest is the variant leaf of
the firmware sub-tree (`variant_leaf = SHA256(0x00 || manifest)`) and doubles as
a directory of the modules that make up the image. There is no separate
per-module header — each module in the manifest commits its code directly.

Manifest (little-endian):

| offset | field | type | notes |
| --- | --- | --- | --- |
| 0 | `magic` = `TRZD` | u32 | firmware directory |
| 4 | `firmware_variant` | u32 | `fw_variant_sec_t` codeword; authenticated |
| 8 | `firmware_version` | 4×u8 | major, minor, patch, build |
| 12 | `translations_root` | 32 | root of translations (zero until present) |
| 44 | `module_count` | u32 | |
| 48 | `modules[module_count]` | — | 52 bytes each |

Module (`firmware_module_t`):

| offset | field | type | notes |
| --- | --- | --- | --- |
| 0 | `module_type` | u32 | role: secmon / app (`fw_module_type_t`) |
| 4 | `flags` | u32 | `FW_MODULE_FLAG_*` (e.g. the boot module) |
| 8 | `addr` | u32 | module code offset from the firmware region start |
| 12 | `chunk_size` | u32 | smart-hashing chunk size for `code_hash` |
| 16 | `size` | u32 | module code size |
| 20 | `code_hash` | 32 | chain hash over the module code (see below) |

The module set, count and roles are authenticated data. The bootloader iterates
the directory rather than hardcoding a role table, so adding or splitting modules
of known types requires only a re-sign, not a firmware-code change.

### Firmware path

The co-path from the variant leaf up to `firmwareRoot` is stored **in the
firmware image itself**, in the manifest region immediately after the manifest
(`firmware_manifest_proof_t`: a node count plus up to `FW_MANIFEST_PROOF_MAX_NODES`
nodes). It sits outside the variant leaf (the leaf covers only the manifest), so
there is no circularity, and it is unauthenticated storage because it is verified
by recomputation against the signed `firmware_root`.

Because the image carries its own firmware proof, the boot header stores no
firmware proof — only the device-written `firmware_type` installed-variant marker. A
single-variant image uses an empty proof (the variant leaf is `firmwareRoot`).

### Module code commitment — smart-hashing chain

Each module's `code_hash` is a **chained hash** over the code, computed in
`chunk_size` chunks. This lets an over-the-air update authenticate each chunk of
a module against the signed `code_hash` as it streams, instead of only after the
whole module has landed.

```
seed      = SHA256(0x01 || size_le32)          # binds the total length
H         = seed
for k = n-1 .. 0:                              # n = ceil(size / chunk_size)
    H     = SHA256(0x02 || H || chunk_k)       # fold last chunk -> first
code_hash = H                                  # chunk 0 is outermost
```

Two distinct domain tags (`0x01` for the seed, `0x02` for each fold step) and the
length-bound seed keep the construction injective — the final chunk may be
partial, so modules need no padding. Folding last-to-first makes chunk 0
outermost, which matches forward-order streaming: a receiver holding the trusted
`code_hash` can verify chunk 0 first, then chunk 1, and so on. At boot the whole
chain is recomputed over the placed code and compared to `code_hash`.

### Firmware image layout

```
firmware.bin:
  [ manifest + firmware proof ]   offset 0 (reserved region FW_MANIFEST_REGION)
  [ secmon: code ]                (FLASH_BLOCK_SIZE aligned)
  [ app:    code ]                (kernel + coreapp)
```

The manifest region is a fixed reserved size at the image start; each module's
`addr` is the authenticated offset of its module code. Modules keep their natural
flash-write alignment and are not padded to the hash chunk size.

## Over-the-air update

Installing new firmware is a two-phase exchange driven by the host:

1. **`FirmwareBegin`** carries the new signed boot header and the authenticated
   manifest (variant leaf + firmware proof). The device folds the manifest to the
   boot header's `firmware_root`, confirms with the user, stages the new boot
   header, and reboots so the boardloader installs it.
2. **Module streaming** sends the module code in transport blocks. Each block is
   a whole number of hash chunks; the device verifies the block against the
   smart-hashing chain *before* writing it to flash, rejecting a bad block early.
   The chain intermediate needed to verify a block travels inline on the upload
   message (`FirmwareUpload.prev_hash`); the innermost chunk of each module
   derives the seed. A final whole-tree verification is the backstop.

The transport block size is chosen independently of the hash chunk size, so the
wire granularity (round-trips, early-reject latency) can be tuned without
changing the signed commitment.

## Custom (unofficial) firmware

Custom firmware is a first-class variant, `FW_VARIANT_CUSTOM`, not a flag. The
founder signs one custom slot into `firmwareRoot` whose variant leaf is computed
with everything the creator controls set to zero — the manifest
`firmware_version` and the app (`FW_MODULE_APP`) module's `size` and `code_hash`.
The app module's role/placement and the entire secmon module stay real, so the
founder still binds the secmon and the app's position. Because the creator-owned
fields fold as zero, the one signed slot accepts any creator app; the creator's
real values are kept on flash for integrity and display only.

The manifest therefore serves two roles, and the zero-for-fold substitution lives
in exactly one place (`boot_header_variant_leaf`, mirrored in the host signer):

- **Authenticity** (founder): recompute the variant leaf with the app fields
  zeroed and fold to `firmwareRoot`. This proves the secmon and structure are
  founder-authorized and that this is the sanctioned custom slot; the app itself
  is not founder-bound.
- **Integrity** (creator): the app code must hash to the on-flash `code_hash` —
  a corruption check, not app authenticity.

A custom image runs unprivileged (no secret or provisioning access, with a boot
warning), is storage-isolated because `firmware_type` equals the variant, and can
only be installed on an unlocked bootloader. `firmware_type_is_official()` is a
positive allow-list, so an unrecognized or glitched `firmware_type` is never
treated as official.

## Verification at boot

1. **Boardloader:** recompute the model leaf from the boot header and
   `H(bootloader code)`, fold the model path to `modelRoot`, verify the founder
   signature, and jump to the bootloader.
2. **Bootloader:** read the manifest at the firmware start, compute
   `variant_leaf = SHA256(0x00 || manifest)`, fold the firmware proof from the
   manifest region, and compare to `firmware_root` from the (boardloader-verified)
   boot header. The authenticated `firmware_variant` must equal the boot header's
   `firmware_type` — this pins the running variant to its storage domain, so a
   genuine but different variant cannot boot against another domain's secrets, and
   an empty device stays unbootable until an install stamps the variant.
   Finally, each module's code is verified against its `code_hash`, and
   the boot module (the secmon) is launched.

## Storage summary

| item | location | authenticated |
| --- | --- | --- |
| `modelRoot` signature | boot header (SLH-DSA + EC) | is the signature |
| `firmware_root` | boot header, authenticated part | yes (in the model leaf) |
| model path | boot header, after the auth part | folded into the signed root |
| `firmware_type` | boot header, unauthenticated part | no (device-written) |
| firmware proof | firmware image, manifest region | no (verified by recompute) |
| variant manifest | firmware image start | yes (variant leaf under `firmwareRoot`) |
| module code | firmware image, per module | yes (via the manifest `code_hash`) |

## Firmware on the nRF co-processor

On models with a separate BLE co-processor (nRF), that chip's firmware runs on its
own MCU under its own MCUboot, so it cannot be covered by a firmware module's
`code_hash`. Instead it gets **its own slot in the model tree** — one slot per
co-processor, a peer of the boot header rather than something hanging off the
firmware sub-tree. There is no separate nRF signature: the one boot-header
signature over `modelRoot` already covers that slot.

### The leaf

The slot value is a 44-byte **role-bound record** built around MCUboot's *own*
image hash — the SHA-256 it computes for itself and publishes in TLV `0x10`:

```
image_hash = SHA256(header ‖ payload ‖ protected TLVs)
slot_value = "TRZP" ‖ model ‖ kind ‖ index ‖ reserved(2) ‖ image_hash   (44 B)
leaf       = SHA256(0x00 ‖ slot_value)
```

The role fields are what stop a slot being replayed into another position: the
sorted-pair fold discards position, so `kind` and `index` have to live in the
value. Both come from the verifier's own build configuration, never from the
image — so an image belonging to another model, or to another co-processor slot
on this one, computes a value this device never forms and simply does not fold.

Uniform for every co-processor image, classic (Ed25519, T3W1) or PQ-native
(founder, T3T2) — no per-model branch. MCUboot's hash range is exactly
"everything except the unprotected TLV area", which is the boundary the founder
material needs: it signs `modelRoot`, so it cannot lie inside its own preimage.
Taking MCUboot's definition instead of deriving an equivalent rule means the STM,
the nRF and the host signer commit to the same bytes without agreeing on anything
private, and neither verifier hashes the image twice. Committing a
collision-resistant hash commits the bytes, so this is no weaker than hashing the
range directly.

The value is foldable from the hash alone: a device can establish *which*
co-processor image a release expects without holding the image — rebuild the
44-byte record around the offered hash, fold it through the co-path and compare
against `modelRoot`. Everything but the hash comes from the device itself.

The image's model-id TLV is still checked at install, but since role binding it
is **defence in depth** rather than the cross-model guard: an image for another
model no longer folds at all.

### Rollback floor (PQ-native only)

A PQ-native nRF enforces the release's `monotonic_version` itself, from the
PROTECTED `IMAGE_TLV_SEC_CNT` — the same counter the STM is on, not a second
axis. That is what closes serial recovery: an image arriving over UART bypasses
the STM's push gate entirely, so the floor has to be checked by the chip that
boots it.

The floor lives in NSIB's provision page (`bl_storage`, UICR+0x500), and **it
must be in factory flash**: MCUboot reads it before it will boot the app, and no
OTA path writes it — a push replaces the app image only. Sysbuild does not build
that page for this layout, so `build_sign_flash.sh` generates it with
`provision.py --mcuboot-only` and merges it into the flashed hex.

One consequence for the STM: its push gate does not check the counter, on the
grounds that an image which folds carries the counter this bootloader was signed
with, and the nRF's floor cannot be ahead of it without a bootloader downgrade
that `check_bootloader_min_version` already refuses. Serial recovery is the
exception — it can raise the floor past the running bootloader. The cost is a
refused push (physical access, and a DoS rather than an acceptance), but the STM
cannot predict that state.

### The unprotected area is not covered by the fold

The hash stops at the protected TLVs, so the fold proves nothing about the
unprotected TLV area — which is precisely where both schemes keep their signature
records. Anything that must be trusted there is checked explicitly, in two layers:

- **structure** — a per-scheme whitelist: exactly the expected records, no
  duplicates, right lengths, ending precisely at `tlv_end`. A rogue TLV added
  there leaves leaf, `modelRoot` and signature all intact, so only a shape check
  catches it. The two sets are:

  | scheme | unprotected records |
  | --- | --- |
  | classic | `0x0010` hash (32), `0x00A0` + `0x00A1` Ed25519 (64 each) |
  | founder | `0x0010` hash (32), `0x00A4`/`0x00A5` SLH-DSA, `0x00A6`/`0x00A7` Ed25519, `0x00A8` co-path (whole 32-byte nodes) |

  Both are **exact**, and deliberately stricter than the co-processor's own
  `allowed_unprot_tlvs`, which also tolerates KEYHASH, PUBKEY, other digests and
  the encryption TLVs. Being stricter can only refuse an image the co-processor
  would have taken, never accept one it would refuse — and refusing is the safe
  direction, since the alternative is erasing its only slot for an image it then
  rejects. The sets match what the signers actually emit: for classic, imgtool
  runs *without* a key (so it contributes only the hash TLV) and
  `insert_signatures.py` appends exactly the two signature records.
- **acceptance** — the co-processor's own verdict, predicted: for founder images
  the four records are byte-compared against the boot header's copies (possible
  because there is one signing per release); for classic images the two Ed25519
  records are verified against the nRF's own key pool, selected by the sigmask
  from the *protected* area.

The STM runs both before pushing, where they are a prediction that stops it
erasing a working co-processor for an image that would then be refused — on a
BLE-only device that is the host link, so it would be a remotely triggerable
brick. The co-processor runs them at boot, where they are the verdict.

That predicate is stronger than a wider leaf would be: "these bytes were signed"
becomes "the co-processor will accept these bytes". A model whose nRF is PQ-native
has no classic key pool and therefore *refuses* classic images rather than
accepting them unverified; symmetrically, a model whose nRF is classic (it has
a key pool) refuses founder images, which its MCUboot would not accept. The
STM decides from its own build configuration, never from the image.

The classic key pool is **per model** (`MODEL_NRF_LEGACY_KEYS_*` in the model
header), unlike the founder root keys in `sec/root_keys.h`, which are one ceremony
covering every model. `root_keys_check.py` compares every copy against MCUboot's,
including order — the sigmask selects by index, so a reordering leaves the sets
equal while making the STM predict the wrong keys.

### Bounds discipline

The unprotected TLV area's declared extent (`it_tlv_tot`) and every record length
inside it are covered by no signature and no hash. With the leaf no longer
reaching them, the parser's bounds checks stop being belt-and-braces and become
the *only* defence. Four invariants:

1. **A declared extent that overruns the image is REJECTED, not clamped.**
   Clamping is safe against an over-read but not against a brick: MCUboot's
   generic validate takes `tlv_end` straight from `it_tlv_tot`
   (`bootutil_tlv_iter_begin` does not clamp), reads past the image into the slot,
   and refuses the image. An STM that clamped would predict acceptance, erase the
   co-processor's only slot, and be wrong. A well-formed image has
   `prot_end + it_tlv_tot == image_len` exactly, so nothing legitimate is refused.
2. **A record's declared length is checked before the read, not after** —
   `p + 4 + len > tlv_end` rejects, and only then is the value read.
3. **All offset arithmetic is 64-bit.** 16-bit lengths added to 32-bit offsets are
   summed in `uint64_t`, so no sum can wrap into a small value that passes a naive
   bound.
4. **A trailing stub too small to be a record is a failure, not a stop.** Silently
   ignoring a partial record at the end would let one be appended.

> The nRF's own `pq_parse_layout` rejects an overrunning extent rather than
> clamping it, matching invariant 1. The remaining asymmetry is on the STM side:
> `nrf_image_find_unprot_tlv` still clamps. Not exploitable — the fold and the
> exact-shape check surround it — but it is the one parser here that does not
> follow the rule.

### Where it lives

| implementation | file |
| --- | --- |
| STM (verify + push gate) | `core/embed/io/nrf/nrf_image.c` |
| nRF (its own MCUboot) | `bootloader/mcuboot/boot/bootutil/src/image_pq.c` |
| host signer | `core/tools/trezor_core_tools/nrf_tree.py` |

All three must agree byte-for-byte; a mismatch is silent (images simply stop
verifying).
