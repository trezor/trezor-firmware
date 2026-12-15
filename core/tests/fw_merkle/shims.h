/*
 * Host configuration shared by the fw_merkle harnesses.
 *
 * The harnesses compile the real device sources (sec/image: merkle.c,
 * firmware_manifest.c, fw_variant.c, boot_header.c, update_consent.c;
 * io/nrf: nrf_image.c) against the real device headers, with a host SHA-256 as
 * the hash backend (-DIMAGE_HASH_SHA256, see run*.sh) and stub/trezor_model.h
 * for the model facts. This header only gathers what the test programs call.
 */

#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include <sec/boot_header.h>
#include <sec/firmware_manifest.h>
#include <sec/fw_variant.h>
#include <sec/merkle.h>
#include <sec/update_consent.h>

#include "firmware_manifest_internal.h"
