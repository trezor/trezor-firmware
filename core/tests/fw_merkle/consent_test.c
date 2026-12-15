/*
 * Cross-validation of the interaction-less upgrade consent digest.
 *
 * Firmware computes it over the boot header parts received over the wire
 * (auth part and Merkle proof, as separate fields), the bootloader over the
 * full header in flash; both call update_consent.c and
 * must agree. The digest covers the authenticated part and the Merkle proof
 * but stops before the unauthenticated part, so it is invariant under the
 * firmware_type rewrite and signature substitution.
 * See docs/core/embed-arch/firmware-merkle-tree.md.
 */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "shims.h"

#define AUTH sizeof(boot_header_auth_t)
#define NODES 3
#define PROOF (sizeof(boot_header_merkle_proof_t) + NODES * 32)
#define HDRSZ (AUTH + PROOF + sizeof(boot_header_unauth_t))

/* Offset of the byte the bootloader rewrites while staging. */
#define FW_TYPE_OFF \
  (AUTH + PROOF + offsetof(boot_header_unauth_t, firmware_type))
/* A signature byte. */
#define SIG_OFF \
  (AUTH + PROOF + offsetof(boot_header_unauth_t, slh_signature) + 10)

static int fails = 0;

static void ck(const char *what, int ok) {
  printf("  %-56s %s\n", what, ok ? "ok" : "FAIL");
  if (!ok) fails++;
}

static uint8_t manifest[300];

/* Digest as the bootloader computes it: from the full header in flash. */
static secbool digest_bootloader(const uint8_t *hdr_full,
                                 merkle_proof_node_t *out) {
  return update_consent_digest_from_header((const boot_header_auth_t *)hdr_full,
                                           manifest, sizeof(manifest), out);
}

/* Digest as firmware computes it: from the auth part and the proof received
 * as separate fields, each of which must be exactly its own size (as
 * tree_update_check requires). */
static secbool digest_firmware(const uint8_t *auth, size_t auth_len,
                               const uint8_t *proof, size_t proof_len,
                               merkle_proof_node_t *out) {
  size_t size = 0;
  if (sectrue != boot_header_auth_check_size(auth, auth_len, &size) ||
      size != auth_len) {
    return secfalse;
  }
  if (sectrue != boot_header_proof_check_size(proof, proof_len, &size) ||
      size != proof_len) {
    return secfalse;
  }
  return update_consent_digest(auth, auth_len, proof, proof_len, manifest,
                               sizeof(manifest), out);
}

/* Writes `len` bytes to <dir>/<name>. */
static void dump(const char *dir, const char *name, const void *data,
                 size_t len) {
  char path[512];
  snprintf(path, sizeof(path), "%s/%s", dir, name);
  FILE *f = fopen(path, "wb");
  if (f == NULL) {
    printf("  could not write %s\n", path);
    fails++;
    return;
  }
  fwrite(data, 1, len, f);
  fclose(f);
}

int main(int argc, char **argv) {
  uint8_t *hdr = calloc(1, HDRSZ);
  if (hdr == NULL) return 1;

  boot_header_auth_t *a = (boot_header_auth_t *)hdr;
  a->magic = BOOT_HEADER_MAGIC_TRZQ;
  a->auth_size = AUTH;
  a->header_size = HDRSZ;
  a->code_size = 0x4000;
  a->monotonic_version = 7;
  for (int i = 0; i < 32; i++) a->firmware_root.bytes[i] = (uint8_t)(0xA0 + i);

  boot_header_merkle_proof_t *pr = (boot_header_merkle_proof_t *)(hdr + AUTH);
  pr->node_count = NODES;
  for (size_t i = 0; i < NODES * 32; i++)
    hdr[AUTH + sizeof(*pr) + i] = (uint8_t)(i * 7 + 1);
  for (size_t i = 0; i < sizeof(boot_header_unauth_t); i++)
    hdr[AUTH + PROOF + i] = (uint8_t)(i * 13 + 5);
  hdr[FW_TYPE_OFF] = 0; /* as transmitted: not yet resolved by the bootloader */

  for (size_t i = 0; i < sizeof(manifest); i++)
    manifest[i] = (uint8_t)(i ^ 0x5A);

  printf("== sizes ==\n");
  size_t s_full = 0, s_alone = 0;
  ck("auth size from a FULL header",
     sectrue == boot_header_auth_check_size(hdr, HDRSZ, &s_full));
  ck("auth size == auth_size", s_full == AUTH);
  ck("auth size from the AUTH PART ALONE (what firmware gets)",
     sectrue == boot_header_auth_check_size(hdr, AUTH, &s_alone));
  ck("same auth size from either view", s_full == s_alone);
  ck("proof size inside a FULL header",
     sectrue ==
         boot_header_proof_check_size(hdr + AUTH, HDRSZ - AUTH, &s_full));
  ck("proof size == node_count + nodes", s_full == PROOF);
  ck("proof size from the PROOF ALONE (what firmware gets)",
     sectrue == boot_header_proof_check_size(hdr + AUTH, PROOF, &s_alone));
  ck("same proof size from either view", s_full == s_alone);

  printf("== the two sides agree ==\n");
  uint8_t *auth = malloc(AUTH);
  uint8_t *proof = malloc(PROOF + 32);
  if (auth == NULL || proof == NULL) return 1;
  memcpy(auth, hdr, AUTH);
  memcpy(proof, hdr + AUTH, PROOF);

  merkle_proof_node_t bl = {0}, fw = {0};
  ck("bootloader digest computed", sectrue == digest_bootloader(hdr, &bl));
  ck("firmware digest computed",
     sectrue == digest_firmware(auth, AUTH, proof, PROOF, &fw));
  ck("DIGESTS IDENTICAL", memcmp(bl.bytes, fw.bytes, 32) == 0);

  printf("== invariant under what the bootloader rewrites ==\n");
  merkle_proof_node_t after = {0};
  hdr[FW_TYPE_OFF] = 0x42; /* the bootloader's firmware_type rewrite */
  digest_bootloader(hdr, &after);
  ck("unchanged by the firmware_type rewrite",
     memcmp(bl.bytes, after.bytes, 32) == 0);
  hdr[SIG_OFF] ^= 0xFF;
  digest_bootloader(hdr, &after);
  ck("unchanged by a signature byte", memcmp(bl.bytes, after.bytes, 32) == 0);
  hdr[SIG_OFF] ^= 0xFF;

  printf("== but pins everything consent must pin ==\n");
  a->monotonic_version = 8;
  digest_bootloader(hdr, &after);
  ck("changes with monotonic_version", memcmp(bl.bytes, after.bytes, 32) != 0);
  a->monotonic_version = 7;

  a->version.major = 9;
  digest_bootloader(hdr, &after);
  ck("changes with the bootloader version",
     memcmp(bl.bytes, after.bytes, 32) != 0);
  a->version.major = 0;

  a->code_size ^= 0x100;
  digest_bootloader(hdr, &after);
  ck("changes with code_size", memcmp(bl.bytes, after.bytes, 32) != 0);
  a->code_size ^= 0x100;

  a->firmware_root.bytes[0] ^= 0xFF;
  digest_bootloader(hdr, &after);
  ck("changes with firmware_root (the release)",
     memcmp(bl.bytes, after.bytes, 32) != 0);
  a->firmware_root.bytes[0] ^= 0xFF;

  hdr[AUTH + sizeof(*pr)] ^= 0xFF;
  digest_bootloader(hdr, &after);
  ck("changes with a proof node (modelRoot -> the nRF image)",
     memcmp(bl.bytes, after.bytes, 32) != 0);
  hdr[AUTH + sizeof(*pr)] ^= 0xFF;

  manifest[5] ^= 0xFF;
  digest_bootloader(hdr, &after);
  ck("changes with the manifest (variant / version / code_hash)",
     memcmp(bl.bytes, after.bytes, 32) != 0);
  manifest[5] ^= 0xFF;

  digest_bootloader(hdr, &after);
  ck("restored inputs reproduce the original digest",
     memcmp(bl.bytes, after.bytes, 32) == 0);

  printf("== bounds ==\n");
  size_t junk = 0;
  ck("reject: shorter than the auth struct",
     secfalse == boot_header_auth_check_size(hdr, AUTH - 1, &junk));
  /* Size check only: the magic is not its business (boot_header_auth_get
   * validates the header; a wrong magic just yields a digest nobody signed). */
  a->magic = 0xDEADBEEF;
  ck("size only: a bad magic still sizes",
     sectrue == boot_header_auth_check_size(hdr, HDRSZ, &junk) && junk == AUTH);
  a->magic = BOOT_HEADER_MAGIC_TRZQ;
  a->auth_size = AUTH - 1;
  ck("reject: auth_size below the known struct",
     secfalse == boot_header_auth_check_size(hdr, HDRSZ, &junk));
  a->auth_size = AUTH + 1;
  ck("reject: auth_size past the buffer",
     secfalse == boot_header_auth_check_size(hdr, AUTH, &junk));
  a->auth_size = AUTH;
  ck("reject: auth NULL out",
     secfalse == boot_header_auth_check_size(hdr, HDRSZ, NULL));
  ck("reject: no room for the proof header",
     secfalse == boot_header_proof_check_size(hdr + AUTH, 2, &junk));
  ck("reject: truncated mid-proof",
     secfalse ==
         boot_header_proof_check_size(hdr + AUTH, sizeof(*pr) + 32, &junk));
  pr->node_count = BOOT_HEADER_MERKLE_PROOF_MAXLEN + 1;
  ck("reject: node_count over the cap",
     secfalse == boot_header_proof_check_size(hdr + AUTH, HDRSZ - AUTH, &junk));
  pr->node_count = NODES;
  ck("reject: proof NULL out",
     secfalse == boot_header_proof_check_size(hdr + AUTH, PROOF, NULL));
  ck("reject: digest with zero-length manifest",
     secfalse == update_consent_digest(hdr, AUTH, hdr + AUTH, PROOF, manifest,
                                       0, &after));
  ck("reject: digest with zero-length auth",
     secfalse == update_consent_digest(hdr, 0, hdr + AUTH, PROOF, manifest,
                                       sizeof(manifest), &after));
  ck("reject: digest with zero-length proof",
     secfalse == update_consent_digest(hdr, AUTH, hdr + AUTH, 0, manifest,
                                       sizeof(manifest), &after));

  printf("== a part off by its own size is refused (shifted split) ==\n");
  /* The same bytes split elsewhere would hash identically; each part must be
   * exactly the size its own structure declares. */
  ck("reject: auth carrying the first proof bytes",
     secfalse == digest_firmware(hdr, AUTH + 4, proof, PROOF, &after));
  ck("reject: auth short of its auth_size",
     secfalse == digest_firmware(auth, AUTH - 4, proof, PROOF, &after));
  memset(proof + PROOF, 0x11, 32);
  ck("reject: proof with a trailing extra node",
     secfalse == digest_firmware(auth, AUTH, proof, PROOF + 32, &after));
  ck("reject: proof short a node",
     secfalse == digest_firmware(auth, AUTH, proof, PROOF - 32, &after));

  /* Dump the vector for consent_host_check.py; inputs are back to their
   * original values here (asserted above). */
  if (argc > 1) {
    merkle_proof_node_t final = {0};
    digest_bootloader(hdr, &final);
    dump(argv[1], "header.bin", hdr, HDRSZ);
    dump(argv[1], "manifest.bin", manifest, sizeof(manifest));
    dump(argv[1], "digest.bin", final.bytes, sizeof(final.bytes));
    printf("== dumped vector to %s ==\n", argv[1]);
  }

  printf("\n%s (%d failure%s)\n", fails ? "FAILED" : "ALL PASS", fails,
         fails == 1 ? "" : "s");
  free(auth);
  free(proof);
  free(hdr);
  return fails != 0;
}
