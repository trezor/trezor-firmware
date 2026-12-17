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

#include <trezor_model.h>
#include <trezor_rtl.h>

// Must stay at top level: it #undefs the model's flash address constants.
#ifdef TREZOR_EMULATOR
#include "../emulator.h"
#endif

#ifdef PQ_SECURE_BOOT

// Phase 1 of a Merkle-tree install (FirmwareBegin): authenticate and confirm
// the release, stage the new boot header, the bootloader code and the nRF
// image, arm the install and reboot into phase 2 (wf_firmware_update_pq.c).

// Unofficial firmware is gated on an unlocked bootloader, so PQ needs one.
#ifndef LOCKABLE_BOOTLOADER
#error "PQ_SECURE_BOOT requires LOCKABLE_BOOTLOADER"
#endif

#include <rtl/sizedefs.h>
#include <sec/boot_header.h>
#include <sec/firmware_manifest.h>
#include <sec/image_hash_conf.h>
#include <sec/model_tree.h>
#include <sec/update_consent.h>
#include <sys/bootargs.h>
#include <sys/bootutils.h>
#include <sys/flash.h>
#include <sys/flash_utils.h>
#include <sys/systick.h>

#include <sec/secret.h>
#ifdef USE_BACKUP_RAM
#include <sec/backup_ram.h>
#endif

#include "bootui.h"
#include "fw_check.h"
#include "protob/protob.h"
#include "version_check.h"
#include "wf_bootloader_update.h"
#include "wf_image_upload.h"
#include "wf_ucb_stage.h"
#include "workflow.h"

#ifdef USE_SMP
#include "sha2.h"
#include "wf_nrf_ota.h"
#endif

// The boot header is received into the upload engine's chunk_buffer.
#if BOOT_HEADER_MAXSIZE > IMAGE_CHUNK_SIZE
#error "IMAGE_CHUNK_SIZE too small to receive a boot header"
#endif

// Send the wire Failure and draw the fail screen; main.c's WF_ERROR path only
// delays and reboots, so every workflow reject must render its own UI.
static workflow_result_t fw_begin_fail(protob_io_t *iface,
                                       const char *message) {
  send_msg_failure(iface, FailureType_Failure_ProcessError, message);
  ui_screen_fail();
  return WF_ERROR;
}

// Phase-1 results returned by value: the preamble receives the header into
// chunk_buffer, which the streams below reuse, so no pointer may outlive it.
typedef struct {
  uint32_t header_size;     // staged header size (stream offset)
  secbool full_bootloader;  // the bootloader code must be streamed
  secbool keep_seed;        // secfalse: storage domain changes, caller erases
} fw_begin_staged_t;

// The received manifest and its proof, each at most what fits the image's
// FW_MANIFEST_REGION reserve. The boot header is received into the upload
// engine's chunk_buffer instead, valid only until the streams reuse it.
static uint8_t g_manifest[FW_MANIFEST_REGION];
static uint8_t
    g_manifest_proof[sizeof(firmware_manifest_proof_t) +
                     FW_MANIFEST_PROOF_MAX_NODES * sizeof(merkle_proof_node_t)];

// What phase 1 learns about the offered release, filled in step by step by
// the fw_begin_* functions below. The boot header lives in chunk_buffer, so
// nothing here may outlive the preamble.
typedef struct {
  size_t bh_len;              // received boot header length
  size_t manifest_len;        // received manifest length
  size_t manifest_proof_len;  // received manifest proof length
  // Host-claimed digest of the incoming bootloader code.
  uint8_t code_hash[IMAGE_HASH_DIGEST_LENGTH];
  size_t code_hash_len;
  const boot_header_auth_t *hdr;        // offered boot header (chunk_buffer)
  const firmware_manifest_t *manifest;  // authenticated manifest
  // Installed boot header; NULL if it does not parse.
  const boot_header_auth_t *installed;
  merkle_proof_node_t root;  // modelRoot the header signature verified
  secbool full_bootloader;   // the bootloader code must be streamed
  secbool ilu;               // interaction-less upgrade consent matched
  secbool keep_seed;         // the storage domain stays the same
  secbool empty_device;      // the device is positively empty
} fw_begin_ctx_t;

// Bound code_size before hashing that many bytes off BOOTLOADER_START.
_Static_assert(BOOTLOADER_MAXSIZE >= SIZE_64K,
               "bootloader area smaller than the maximum header size");

// Receives FirmwareBegin into chunk_buffer and the static manifest buffers,
// and refuses a release that carries no nRF image.
static workflow_result_t fw_begin_receive(protob_io_t *iface,
                                          FirmwareBegin *msg,
                                          firmware_begin_nrf_t *nrf_arg,
                                          fw_begin_ctx_t *ctx) {
  // The manifest buffers persist across retries within one boot.
  memset(g_manifest, 0, sizeof(g_manifest));
  memset(g_manifest_proof, 0, sizeof(g_manifest_proof));

  if (sectrue != recv_msg_firmware_begin(
                     iface, msg, (uint8_t *)chunk_buffer, BOOT_HEADER_MAXSIZE,
                     &ctx->bh_len, g_manifest, sizeof(g_manifest),
                     &ctx->manifest_len, g_manifest_proof,
                     sizeof(g_manifest_proof), &ctx->manifest_proof_len,
                     ctx->code_hash, sizeof(ctx->code_hash),
                     &ctx->code_hash_len, nrf_arg)) {
    ui_screen_fail();  // recv already failed, no wire Failure to send
    return WF_ERROR;
  }

#ifdef USE_SMP
  // Every install must offer the nRF image, or the new bootloader could end
  // up with an old nRF. It is only streamed if the running one differs.
  if (!msg->has_nrf_length || msg->nrf_length == 0) {
    return fw_begin_fail(iface, "Release carries no co-processor image");
  }
#endif
  return WF_OK;
}

// Parses the offered boot header and applies its size bound and version
// floors, all before any signature work. Also reads the installed header,
// which the later steps compare against.
static workflow_result_t fw_begin_check_header(protob_io_t *iface,
                                               fw_begin_ctx_t *ctx) {
  ctx->installed = boot_header_auth_get(BOOTLOADER_START);

  // boot_header_auth_get also enforces hw_model / hw_revision.
  const boot_header_auth_t *hdr = boot_header_auth_get((uintptr_t)chunk_buffer);
  if (hdr == NULL || hdr->header_size > ctx->bh_len) {
    return fw_begin_fail(iface, "Invalid boot header");
  }
  // Subtraction so the sum cannot wrap.
  if (hdr->code_size > BOOTLOADER_MAXSIZE - hdr->header_size) {
    return fw_begin_fail(iface, "Invalid boot header");
  }

  // Anti-rollback on the header's monotonic_version, before confirming. Same
  // floor as check_bootloader_min_version at boot, ucb_stage_commit and the
  // boardloader.
  if (sectrue != check_bootloader_min_version(hdr->monotonic_version)) {
    return fw_begin_fail(iface, "Firmware downgrade protection");
  }

  // Upgrade floor: the installed release must be >= min_prev_version when
  // set. Enforced only in the bootloader (here and at staging), so a release
  // relying on it must bump monotonic_version as well. An unparseable
  // installed header fails the floor.
  if (boot_header_version_is_set(hdr->min_prev_version) &&
      (ctx->installed == NULL ||
       boot_header_version_compare(ctx->installed->version,
                                   hdr->min_prev_version) < 0)) {
    return fw_begin_fail(iface, "Unsupported upgrade path");
  }

  ctx->hdr = hdr;
  return WF_OK;
}

// Verifies the boot header signature and decides whether the bootloader code
// must be streamed.
static workflow_result_t fw_begin_verify_header(protob_io_t *iface,
                                                const FirmwareBegin *msg,
                                                fw_begin_ctx_t *ctx) {
  const boot_header_auth_t *hdr = ctx->hdr;

  // The leaf commits to H(code): if the current on-flash code verifies, the
  // install is header-only; otherwise the host's claimed boot_code_hash
  // must verify, and ucb_stage_verify later binds the delivered code to it.
  // FIH: header-only needs a positive pass; everything else takes the full
  // path, which needs its own positive pass.
  boot_header_calc_merkle_root(hdr, BOOTLOADER_START + hdr->header_size,
                               &ctx->root);
  ctx->full_bootloader =
      (sectrue == boot_header_check_signature(hdr, &ctx->root)) ? secfalse
                                                                : sectrue;
  if (sectrue != ctx->full_bootloader) {
    return WF_OK;
  }

  if (!msg->has_boot_code_length || msg->boot_code_length == 0) {
    return fw_begin_fail(
        iface, "Bootloader code changed; full bootloader not supplied");
  }
  if (ctx->code_hash_len != sizeof(ctx->code_hash)) {
    return fw_begin_fail(iface, "Bootloader code hash missing");
  }
  boot_header_calc_merkle_root_from_hash(hdr, ctx->code_hash, &ctx->root);
  if (sectrue != boot_header_check_signature(hdr, &ctx->root)) {
    return fw_begin_fail(iface, "Invalid boot header signature");
  }
  return WF_OK;
}

// Authenticates the manifest: the variant leaf folded through its proof must
// equal the boot header's firmware_root. Each part must be exactly its own
// structure's size.
static workflow_result_t fw_begin_verify_manifest(protob_io_t *iface,
                                                  fw_begin_ctx_t *ctx) {
  if (sectrue != firmware_manifest_check_size(g_manifest, ctx->manifest_len)) {
    return fw_begin_fail(iface, "Invalid firmware manifest");
  }
  const firmware_manifest_t *manifest = (const firmware_manifest_t *)g_manifest;
  const merkle_proof_node_t *proof = NULL;
  size_t proof_count = 0;
  if (sectrue != firmware_manifest_proof_parse(g_manifest_proof,
                                               ctx->manifest_proof_len, &proof,
                                               &proof_count)) {
    return fw_begin_fail(iface, "Invalid firmware manifest proof");
  }
  if (sectrue != firmware_manifest_authentic(manifest, ctx->manifest_len, proof,
                                             proof_count,
                                             &ctx->hdr->firmware_root)) {
    return fw_begin_fail(iface, "Firmware manifest not authentic");
  }

  ctx->manifest = manifest;
  return WF_OK;
}

// Interaction-less upgrade: the consent digest
// H(boot header auth || boot header proof || manifest) must match the hash the
// firmware left in bootargs under INSTALL_UPGRADE. Consent is one-shot:
// consumed here, and phase 1 carries no digest into phase 2. FIH: `ilu` flips
// only on a positive match.
static workflow_result_t fw_begin_check_consent(protob_io_t *iface,
                                                fw_begin_ctx_t *ctx) {
  static bool consent_consumed = false;

  // The header and the manifest are verified by now (fw_begin_check_header,
  // fw_begin_verify_header, fw_begin_verify_manifest).
  update_consent_digest_t consent = {0};
  const boot_header_merkle_proof_t *proof =
      boot_header_get_merkle_proof(ctx->hdr);
  if (proof == NULL ||
      sectrue != update_consent_compute_digest(ctx->hdr, proof, ctx->manifest,
                                               &consent)) {
    return fw_begin_fail(iface, "Invalid boot header");
  }
  if (consent_consumed ||
      bootargs_get_command() != BOOT_COMMAND_INSTALL_UPGRADE) {
    return WF_OK;
  }

  boot_args_t args = {0};
  bootargs_get_args(&args);
  if (memcmp(args.hash, consent.bytes, sizeof(consent.bytes)) != 0) {
    return fw_begin_fail(iface, "Firmware mismatch");
  }
  // The unattended path installs an upgrade only (as `is_upgrade` in
  // wf_firmware_update.c); a user-confirmed downgrade is still allowed.
  // Compares release versions, both from signed headers; the running firmware
  // implies an installed header, so a missing one is refused.
  if (ctx->installed == NULL ||
      boot_header_version_compare(ctx->hdr->version, ctx->installed->version) <=
          0) {
    return fw_begin_fail(iface, "Not a firmware upgrade");
  }
  consent_consumed = true;
  ctx->ilu = sectrue;
  return WF_OK;
}

// Checks the manifest's module layout, the release version of an official
// variant, and the unlock gate for unofficial ones.
static workflow_result_t fw_begin_check_manifest(protob_io_t *iface,
                                                 const fw_begin_ctx_t *ctx) {
  const firmware_manifest_t *manifest = ctx->manifest;

  // Validate the module layout before confirming; the same checks run in
  // phase 2 (fwt_on_headers) and at boot (firmware_verify_tree).
  if (sectrue != firmware_manifest_layout_valid(manifest, FIRMWARE_MAXSIZE) ||
      sectrue != firmware_manifest_block_aligned(manifest, FLASH_BLOCK_SIZE)) {
    return fw_begin_fail(iface, "Invalid firmware manifest");
  }

  if (sectrue != firmware_manifest_release_version_ok(
                     manifest, (const uint8_t *)&ctx->hdr->version)) {
    return fw_begin_fail(iface, "Release version mismatch");
  }

  // CUSTOM is a founder-signed slot with the app code_hash zeroed in the
  // leaf: authenticated variant, integrity-only app, storage-isolated via
  // firmware_type, allowed only on an unlocked bootloader.
  // FIH: two independent reads of the manifest field, both must be positively
  // official. Volatile so neither the reads nor the checks can be merged.
  const volatile firmware_manifest_t *vm = manifest;
  volatile secbool official_1 = fw_variant_is_official(vm->firmware_variant);
  volatile secbool official_2 = fw_variant_is_official(vm->firmware_variant);
  if ((official_1 != sectrue || official_2 != sectrue) &&
      secret_bootloader_locked() != secfalse) {
    return fw_begin_fail(
        iface, "Unlock the bootloader to install unofficial firmware");
  }
  return WF_OK;
}

// Installed boot header's unauth part; NULL if the header does not parse.
static const boot_header_unauth_t *installed_unauth(const fw_begin_ctx_t *ctx) {
  return (ctx->installed != NULL) ? boot_header_unauth_get(ctx->installed)
                                  : NULL;
}

// Decides whether the seed survives the install and whether the device is
// empty. Never fails: sends nothing, shows nothing. FIH: both start at their
// safe values (wipe, not empty) and flip only on a positive condition.
static workflow_result_t fw_begin_seed_policy(fw_begin_ctx_t *ctx) {
  const fw_variant_sec_t firmware_type = ctx->manifest->firmware_variant;
  const boot_header_unauth_t *cur_unauth = installed_unauth(ctx);

  if (cur_unauth != NULL && cur_unauth->firmware_type == FW_VARIANT_SEC_NONE) {
    // Positively empty only; an INVALID field is not consent.
    ctx->empty_device = sectrue;
  } else if (cur_unauth != NULL && cur_unauth->firmware_type == firmware_type) {
    // Same storage domain (the salt keys off the full firmware_type).
    ctx->keep_seed = sectrue;
  }

  // Independent gate: crossing the official<->custom boundary always wipes.
  if (cur_unauth != NULL && fw_variant_is_custom(cur_unauth->firmware_type) !=
                                fw_variant_is_custom(firmware_type)) {
    ctx->keep_seed = secfalse;
  }

  // Storage-format floor: a release below the installed fix_version may not
  // keep the seed. Must match wf_firmware_update.c.
  if (ctx->installed != NULL &&
      boot_header_version_compare(ctx->hdr->version,
                                  ctx->installed->fix_version) < 0) {
    ctx->keep_seed = secfalse;
  }
  return WF_OK;
}

// Asks the user to confirm the install, unless an official release goes onto
// an empty device or the firmware already obtained consent.
static workflow_result_t fw_begin_confirm(protob_io_t *iface,
                                          const fw_begin_ctx_t *ctx) {
  const boot_header_auth_t *hdr = ctx->hdr;
  const fw_variant_sec_t variant = ctx->manifest->firmware_variant;
  const boot_header_auth_t *cur = ctx->installed;
  const boot_header_unauth_t *cur_unauth = installed_unauth(ctx);

  const secbool install_official = fw_variant_is_official(variant);
  // Interaction-less skip requires an unchanged storage domain (the erase
  // warning lives on this screen) and an official variant (the running
  // firmware's own confirm is trusted only when it is official). FIH: all
  // three positive.
  const secbool skip_confirm =
      (ctx->ilu == sectrue && ctx->keep_seed == sectrue &&
       install_official == sectrue)
          ? sectrue
          : secfalse;
  // An empty device auto-confirms only an official variant; "empty" can be
  // created by anyone with physical access. FIH: both positive.
  const secbool skip_empty =
      (ctx->empty_device == sectrue && install_official == sectrue) ? sectrue
                                                                    : secfalse;

  if (sectrue != skip_empty && sectrue != skip_confirm) {
    size_t vendor_len = 0;
    const char *vendor =
        tree_vendor_str(variant, install_official, &vendor_len);
    // Title only, as detect_installation in wf_firmware_update.c: a new
    // install on an empty device or one with no firmware, a vendor change
    // across two installed variants (the storage domain changes), otherwise
    // the release version comparison. The installed manifest's magic is read
    // unauthenticated; nothing here decides keep_seed.
    const firmware_manifest_t *installed_fw =
        (const firmware_manifest_t *)(uintptr_t)FIRMWARE_START;
    const secbool is_newinstall = (ctx->empty_device == sectrue ||
                                   installed_fw->magic != FW_MANIFEST_MAGIC)
                                      ? sectrue
                                      : secfalse;
    const secbool is_newvendor =
        (cur_unauth != NULL &&
         fw_variant_is_set(cur_unauth->firmware_type) == sectrue &&
         cur_unauth->firmware_type != variant)
            ? sectrue
            : secfalse;
    int version_cmp = 0;
    if (cur != NULL) {
      version_cmp = boot_header_version_compare(hdr->version, cur->version);
      if (version_cmp == 0) {
        // "Reinstall" only for the identical header and bootloader code; a
        // re-signed release under an unchanged version shows as an update.
        merkle_proof_node_t cur_root;
        boot_header_calc_merkle_root(cur, BOOTLOADER_START + cur->header_size,
                                     &cur_root);
        if (memcmp(cur_root.bytes, ctx->root.bytes, sizeof(cur_root.bytes)) !=
            0) {
          version_cmp = 1;
        }
      }
    }
    // Shown: the variant's own version, as Features reports it afterwards
    // (unsigned for CUSTOM, cosmetic only); the title compares release
    // versions. !keep_seed shows the seed-erase warning.
    if (CONFIRM != ui_screen_install_confirm_bootloader(
                       firmware_manifest_version(ctx->manifest),
                       hdr->firmware_root.bytes, ctx->keep_seed, is_newvendor,
                       is_newinstall, version_cmp, vendor, vendor_len)) {
      send_user_abort(iface, "Firmware install cancelled");
      return WF_CANCELLED;
    }
  }
  ui_screen_install_start(iface->wire->wireless);
  return WF_OK;
}

// Stamps the variant into the header's firmware_type and stages the header.
// firmware_type lives in the unauth part (outside auth_size, covered by the
// UCB hash).
static workflow_result_t fw_begin_stage_header(protob_io_t *iface,
                                               const fw_begin_ctx_t *ctx) {
  boot_header_unauth_t *unauth =
      (boot_header_unauth_t *)(uintptr_t)boot_header_unauth_get(ctx->hdr);
  if (unauth == NULL) {
    return fw_begin_fail(iface, "Invalid boot header");
  }
  unauth->firmware_type = ctx->manifest->firmware_variant;

  if (sectrue != ucb_stage_write_header((const uint8_t *)ctx->hdr,
                                        ctx->hdr->header_size)) {
    return fw_begin_fail(iface, "Staging failed");
  }
  return WF_OK;
}

// Phase-1 preamble: receive FirmwareBegin, authenticate the boot header and
// the manifest, confirm with the user, stage the boot header. Nothing here is
// destructive. Any result other than WF_OK has already rendered its UI.
// `msg` and `nrf_arg` outlive this call and must not point into chunk_buffer.
static workflow_result_t fw_begin_preamble(protob_io_t *iface,
                                           FirmwareBegin *msg,
                                           firmware_begin_nrf_t *nrf_arg,
                                           fw_begin_staged_t *out) {
  // FIH: every decision starts at its safe value; the steps flip them only on
  // a positive result.
  fw_begin_ctx_t ctx = {
      .full_bootloader = sectrue,
      .ilu = secfalse,
      .keep_seed = secfalse,
      .empty_device = secfalse,
  };
  workflow_result_t res = WF_OK;

  if ((res = fw_begin_receive(iface, msg, nrf_arg, &ctx)) != WF_OK ||
      (res = fw_begin_check_header(iface, &ctx)) != WF_OK ||
      (res = fw_begin_verify_header(iface, msg, &ctx)) != WF_OK ||
      (res = fw_begin_verify_manifest(iface, &ctx)) != WF_OK ||
      (res = fw_begin_check_consent(iface, &ctx)) != WF_OK ||
      (res = fw_begin_check_manifest(iface, &ctx)) != WF_OK ||
      (res = fw_begin_seed_policy(&ctx)) != WF_OK ||
      (res = fw_begin_confirm(iface, &ctx)) != WF_OK ||
      (res = fw_begin_stage_header(iface, &ctx)) != WF_OK) {
    return res;
  }

  out->header_size = ctx.hdr->header_size;
  out->full_bootloader = ctx.full_bootloader;
  out->keep_seed = ctx.keep_seed;
  return WF_OK;
}

workflow_result_t workflow_firmware_begin(protob_io_t *iface) {
  // nRF OTA fields need stable storage (not chunk_buffer) until the push.
#ifdef USE_SMP
  static uint8_t
      nrf_co_path[MODEL_TREE_MAX_PROOF_NODES * sizeof(merkle_proof_node_t)];
  static uint8_t nrf_image_hash[SHA256_DIGEST_LENGTH];
  memset(nrf_co_path, 0, sizeof(nrf_co_path));
  memset(nrf_image_hash, 0, sizeof(nrf_image_hash));
  firmware_begin_nrf_t nrf_out = {.co_path_buf = nrf_co_path,
                                  .co_path_size = sizeof(nrf_co_path),
                                  .image_hash_buf = nrf_image_hash,
                                  .image_hash_size = sizeof(nrf_image_hash)};
  firmware_begin_nrf_t *nrf_arg = &nrf_out;
#else
  firmware_begin_nrf_t *nrf_arg = NULL;
#endif
  FirmwareBegin msg = {0};

  fw_begin_staged_t staged = {0};
  const workflow_result_t preamble =
      fw_begin_preamble(iface, &msg, nrf_arg, &staged);
  if (preamble != WF_OK) {
    return preamble;
  }
  // chunk_buffer is free for the streams below.
  const uint32_t header_size = staged.header_size;
  const secbool full_bootloader = staged.full_bootloader;
  const secbool keep_seed = staged.keep_seed;

  // Stage the new bootloader and capture the signature-verified model_root
  // (valid for both the header-only and the full path).
  merkle_proof_node_t model_root;
  uint32_t ucb_code_address = 0;
  const workflow_result_t bl_res = workflow_bootloader_update(
      iface, header_size, full_bootloader, msg.boot_code_length, &model_root,
      &ucb_code_address);
  if (bl_res != WF_OK) {
    // workflow_bootloader_update already drew the fail screen.
    return bl_res;
  }

#ifdef USE_SMP
  // nRF OTA: delivered and staged now, over the still-compatible link; the
  // SMP push is deferred to the next boot (nrf_ota_resume_boot). The nRF leaf
  // is fold-verified against model_root before arming, so an abort here
  // leaves the UCB unarmed and the old bootloader intact -- but not the
  // firmware, whose region the staging scratch already erased. See
  // docs/core/embed-arch/firmware-merkle-tree.md. Always runs: a missing image
  // was refused in fw_begin_preamble, and an empty one is refused here.
  workflow_result_t nrf_res = workflow_nrf_ota_update(
      iface, &model_root, nrf_co_path, nrf_out.co_path_len, nrf_image_hash,
      nrf_out.image_hash_len, msg.nrf_length);
  if (nrf_res != WF_OK) {
    // workflow_nrf_ota_update already drew the fail screen + sent Failure.
    return nrf_res;
  }
#endif

  // Erase the seed on a storage-domain change only after ucb_stage_verify
  // has bound the delivered code, and before the reboot into phase 2.
  if (sectrue != keep_seed) {
#ifdef USE_STORAGE_HWKEY
    secret_bhk_regenerate();
#endif
    ensure(erase_storage(NULL), NULL);
#ifdef USE_BACKUP_RAM
    ensure(backup_ram_erase_protected() * sectrue, NULL);
#endif
  }

  // Arm last: before this point an interruption leaves the old bootloader
  // with nothing committed (the firmware body is already erased and phase 2
  // reinstalls it); after it the resume drives forward to new bootloader +
  // new nRF across reboots.
  if (sectrue != ucb_stage_arm(&STAGING_AREA, ucb_code_address)) {
    return fw_begin_fail(iface, "Failed to arm bootloader install");
  }

  // Single terminal Success for phase 1 (sub-streams suppressed theirs).
  ui_screen_install_progress_upload(1000, iface->wire->wireless);
  send_msg_success(iface, NULL);
  systick_delay_ms(500);

  // Reboot into phase 2. CONTINUE_UPGRADE is set atomically with the reset;
  // it is distinct from the firmware-originated INSTALL_UPGRADE because only
  // it may boot past an invalid firmware body, so nothing unprivileged may
  // select it. It carries no arguments and no consent digest (consent is
  // one-shot); phase 2 is constrained by the staged boot header alone. For
  // CUSTOM that pins the variant and placement but not the app hash. Noreturn.
  reboot_and_continue_upgrade();
}

#endif  // PQ_SECURE_BOOT
