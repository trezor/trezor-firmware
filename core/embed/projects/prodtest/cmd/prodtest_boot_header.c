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

#ifdef USE_BOOT_UCB

#include <trezor_model.h>
#include <trezor_rtl.h>

#include <rtl/cli.h>
#include <sec/boot_header.h>
#include <sys/mpu.h>
#include <sys/systick.h>

#include "common.h"

// Times the boardloader's check of the installed bootloader: the Merkle
// root of its header and code, then boot_header_check_signature (two
// ed25519 and two SPHINCS+-SHA2-128s signatures, the boot header's
// SPHINCS+ on the HASH peripheral where sec/hash_processor provides it).
// The verdict is reported too; a header signed with keys other than this
// build's takes the same time.
static void prodtest_boot_header_bench(cli_t* cli) {
  uint32_t count = 1;
  if (cli_arg_count(cli) > 1) {
    cli_error_arg_count(cli);
    return;
  }
  if (cli_arg_count(cli) == 1 &&
      (!cli_arg_uint32(cli, "count", &count) || count == 0 || count > 100)) {
    cli_error_arg(cli, "Expecting count 1..100.");
    return;
  }

  mpu_mode_t mpu_mode = mpu_reconfig(MPU_MODE_BOOTLOADER);

  const boot_header_auth_t* hdr = boot_header_auth_get(BOOTLOADER_START);
  if (hdr == NULL) {
    mpu_restore(mpu_mode);
    cli_error(cli, PRODTEST_ERR_BOOTLOADER_NO_AUTH_HEADER,
              "No valid bootloader header found.");
    return;
  }

  merkle_proof_node_t root;
  uint64_t t0 = systick_us();
  for (uint32_t i = 0; i < count; i++) {
    boot_header_calc_merkle_root(hdr, BOOTLOADER_START + hdr->header_size,
                                 &root);
  }
  uint64_t t1 = systick_us();
  secbool valid = secfalse;
  for (uint32_t i = 0; i < count; i++) {
    valid = boot_header_check_signature(hdr, &root);
  }
  uint64_t t2 = systick_us();

  mpu_restore(mpu_mode);

  cli_ok(cli, "merkle_root_us=%u check_signature_us=%u signatures=%s",
         (unsigned)((t1 - t0) / count), (unsigned)((t2 - t1) / count),
         valid == sectrue ? "valid" : "invalid");
}

// clang-format off

PRODTEST_CLI_CMD(
  .name = "boot-header-bench",
  .func = prodtest_boot_header_bench,
  .info = "Time the boot header signature check of the installed bootloader",
  .args = "[<count>]"
);

#endif  // USE_BOOT_UCB
