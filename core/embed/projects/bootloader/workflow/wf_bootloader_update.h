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

#pragma once

#include <trezor_types.h>

#ifdef PQ_SECURE_BOOT

#include <sec/merkle.h>

#include "protob/protob.h"
#include "workflow_common.h"

/**
 * Phase-1 bootloader update: streams the new bootloader code into the staging
 * area right after the already staged boot header (only if the running code
 * does not verify against it), then verifies the staged bootloader as a whole
 * and returns its signature-verified modelRoot. Does not arm the install.
 * Emits its own Failure + fail screen on error.
 *
 * @param header_size     staged boot header size (the code starts after it)
 * @param full_bootloader sectrue if the code must be streamed
 * @param code_length     offered code size in bytes (FirmwareBegin)
 * @param model_root      receives the signature-verified modelRoot
 * @param code_address    receives the code address for ucb_stage_arm
 * @return WF_OK, or WF_ERROR (UI already shown)
 */
workflow_result_t workflow_bootloader_update(protob_io_t *iface,
                                             uint32_t header_size,
                                             secbool full_bootloader,
                                             uint32_t code_length,
                                             merkle_proof_node_t *model_root,
                                             uint32_t *code_address);

#endif  // PQ_SECURE_BOOT
