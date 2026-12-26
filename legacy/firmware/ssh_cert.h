// Strict PROTOCOL.certkeys profile for CA signing with the
// ssh-mldsa87-p384 key. Input is the agent's exact data to sign, without
// an outer SSH string. puressh ssh-keygen -s sends the unsigned
// certificate up to (and including) the signature_key field, with no
// trailing signature field. Only user (1) and host (2) certificates,
// one or more non-empty principals, and a non-empty validity window.
// The caller must still check signature_key against the derived key.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "ssh_login.h"

typedef struct {
  SshView key_id;
  SshView principal;
  SshView signature_key;
  uint32_t cert_type;
  uint64_t valid_after;
  uint64_t valid_before;
} SshCert;

// The cert pubkey field is the raw inner blob (2592-byte seed followed
// by a P-384 point string). The signature_key field is the full
// composite public key: algorithm string plus the same inner blob.
static bool ssh_cert_inner_ok(SshView inner) {
  SshView q;
  if (inner.n != 2693) return false;
  inner.p += 2592;
  inner.n -= 2592;
  return ssh_take_string(&inner, &q) && !inner.n && q.n == 97 && q.p[0] == 4;
}

static bool ssh_cert_pubkey_ok(SshView key) { return ssh_cert_inner_ok(key); }

static bool ssh_cert_sigkey_ok(SshView key) {
  SshView inner;
  return ssh_text(&key, "ssh-mldsa87-p384") &&
         ssh_take_string(&key, &inner) && !key.n && ssh_cert_inner_ok(inner);
}

static bool ssh_cert_string_list(SshView blob) {
  SshView in = blob, s;
  if (!blob.n) return false;
  while (in.n) {
    if (!ssh_take_string(&in, &s) || !s.n || s.n > 255 || memchr(s.p, 0, s.n))
      return false;
  }
  return true;
}

static bool ssh_cert_parse(const uint8_t *data, size_t len, SshCert *cert) {
  SshView in = {data, len}, nonce, pubkey, key_id, principals, crit, ext,
           reserved;
  uint64_t serial;
  if (!ssh_text(&in, "ssh-mldsa87-p384-cert") ||
      !ssh_take_string(&in, &nonce) || !nonce.n ||
      !ssh_take_string(&in, &pubkey) || !ssh_cert_pubkey_ok(pubkey) ||
      in.n < 8)
    return false;
  serial = ((uint64_t)in.p[0] << 56) | ((uint64_t)in.p[1] << 48) |
           ((uint64_t)in.p[2] << 40) | ((uint64_t)in.p[3] << 32) |
           ((uint64_t)in.p[4] << 24) | ((uint64_t)in.p[5] << 16) |
           ((uint64_t)in.p[6] << 8) | in.p[7];
  (void)serial;
  in.p += 8;
  in.n -= 8;
  if (in.n < 4) return false;
  cert->cert_type = ((uint32_t)in.p[0] << 24) | ((uint32_t)in.p[1] << 16) |
                    ((uint32_t)in.p[2] << 8) | in.p[3];
  in.p += 4;
  in.n -= 4;
  if ((cert->cert_type != 1 && cert->cert_type != 2) ||
      !ssh_take_string(&in, &key_id) || !key_id.n || key_id.n > 256 ||
      memchr(key_id.p, 0, key_id.n) || !ssh_take_string(&in, &principals) ||
      !ssh_cert_string_list(principals) || in.n < 16)
    return false;
  cert->key_id = key_id;
  {
    SshView first = principals;
    if (!ssh_take_string(&first, &cert->principal)) return false;
  }
  cert->valid_after = ((uint64_t)in.p[0] << 56) | ((uint64_t)in.p[1] << 48) |
                      ((uint64_t)in.p[2] << 40) | ((uint64_t)in.p[3] << 32) |
                      ((uint64_t)in.p[4] << 24) | ((uint64_t)in.p[5] << 16) |
                      ((uint64_t)in.p[6] << 8) | in.p[7];
  in.p += 8;
  in.n -= 8;
  cert->valid_before = ((uint64_t)in.p[0] << 56) | ((uint64_t)in.p[1] << 48) |
                       ((uint64_t)in.p[2] << 40) | ((uint64_t)in.p[3] << 32) |
                       ((uint64_t)in.p[4] << 24) | ((uint64_t)in.p[5] << 16) |
                       ((uint64_t)in.p[6] << 8) | in.p[7];
  in.p += 8;
  in.n -= 8;
  if (!(cert->valid_before > cert->valid_after) ||
      !ssh_take_string(&in, &crit) || !ssh_take_string(&in, &ext) ||
      !ssh_take_string(&in, &reserved) ||
      !ssh_take_string(&in, &cert->signature_key) || in.n ||
      !ssh_cert_sigkey_ok(cert->signature_key))
    return false;
  return true;
}
