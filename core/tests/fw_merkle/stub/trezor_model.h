/*
 * Host stand-in for the embedded <trezor_model.h>: only the model facts the
 * device sources compiled by the fw_merkle harnesses read. The harnesses build
 * against the real sec/ and io/nrf headers otherwise.
 */

#pragma once

#ifndef MODEL_IDENTIFIER
#define MODEL_IDENTIFIER 0x31573354 /* "T3W1" */
#endif
#define MODEL_INTERNAL_NAME "T3W1"
/* update_consent_prepare() pins the header to this build's hardware. */
#define HW_MODEL MODEL_IDENTIFIER
#define HW_REVISION 0
