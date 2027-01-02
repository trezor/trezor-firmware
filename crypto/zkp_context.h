#ifndef __ZKP_CONTEXT_H__
#define __ZKP_CONTEXT_H__

#include <stddef.h>
#include <stdint.h>

#include "vendor/secp256k1-zkp/include/secp256k1_preallocated.h"

// Storage for a read-only context created by the caller, e.g. on its stack
typedef struct {
  uint8_t buffer[SECP256K1_CONTEXT_SIZE]
      __attribute__((aligned(_Alignof(max_align_t))));
} zkp_local_context_t;

int secp256k1_context_writable_randomize(secp256k1_context *context);
bool zkp_context_is_initialized(void);
int zkp_context_init(void);
void zkp_context_destroy(void);
const secp256k1_context *zkp_context_get_read_only(void);
secp256k1_context *zkp_context_acquire_writable(void);
void zkp_context_release_writable(void);
const secp256k1_context *zkp_context_create_unrandomized(
    zkp_local_context_t *local);
void zkp_context_destroy_local(zkp_local_context_t *local);

#endif
