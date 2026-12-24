// Strict RFC 9987 SSHSIG profile for the two new SSH identity keys.
// Input is the agent's exact signed_data, without an outer SSH string.
// Only the git and trezor-pq-message namespaces, SHA-512, and an empty
// reserved field. No other namespace or hash fallback.
#pragma once
#include <stdio.h>
#include <string.h>

#include "ssh_login.h"

typedef enum { SSH_SIG_GIT, SSH_SIG_MESSAGE } SshSigKind;

typedef struct {
  SshSigKind kind;
  SshView digest;
} SshSig;

static bool ssh_sig_parse(const uint8_t *data, size_t len, SshSig *sig) {
  if (len < 6 || memcmp(data, "SSHSIG", 6) != 0) return false;
  SshView in = {data + 6, len - 6}, ns;
  if (!ssh_take_string(&in, &ns)) return false;
  if (ns.n == 3 && memcmp(ns.p, "git", 3) == 0) {
    sig->kind = SSH_SIG_GIT;
  } else if (ns.n == 17 && memcmp(ns.p, "trezor-pq-message", 17) == 0) {
    sig->kind = SSH_SIG_MESSAGE;
  } else {
    return false;
  }
  SshView reserved;
  if (!ssh_take_string(&in, &reserved) || reserved.n ||
      !ssh_text(&in, "sha512") || !ssh_take_string(&in, &sig->digest) ||
      sig->digest.n != 64 || in.n)
    return false;
  return true;
}

// Label derived from the parsed digest, not from host input.
// Format: "GIT <first 8 bytes as hex>" or "MSG <first 8 bytes as hex>".
static bool ssh_sig_label(const SshSig *sig, char *buf, size_t bufsize) {
  if (sig->digest.n < 8) return false;
  const char *prefix = sig->kind == SSH_SIG_GIT ? "GIT " : "MSG ";
  int n = snprintf(buf, bufsize, "%s%02x%02x%02x%02x%02x%02x%02x%02x", prefix,
                   sig->digest.p[0], sig->digest.p[1], sig->digest.p[2],
                   sig->digest.p[3], sig->digest.p[4], sig->digest.p[5],
                   sig->digest.p[6], sig->digest.p[7]);
  return n > 0 && (size_t)n < bufsize;
}
