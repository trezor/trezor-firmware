// Strict RFC 4252 section 7 profile for the two new SSH identity keys.
// Input is the agent's exact data to sign, without an outer SSH string.
// No certificate, hostbound, or arbitrary-data fallback. SSHSIG lives in
// ssh_sig.h.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct {
  const uint8_t *p;
  size_t n;
} SshView;

static bool ssh_take_string(SshView *src, SshView *s) {
  if (src->n < 4) return false;
  const uint8_t *p = src->p;
  uint32_t len = ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
                 ((uint32_t)p[2] << 8) | p[3];
  if (len > src->n - 4) return false;
  s->p = p + 4;
  s->n = len;
  src->p = s->p + len;
  src->n -= 4 + len;
  return true;
}

static bool ssh_text(SshView *src, const char *text) {
  SshView s;
  return ssh_take_string(src, &s) && s.n == strlen(text) &&
         memcmp(s.p, text, s.n) == 0;
}

static const char *ssh_login_algorithm(const char *curve) {
  if (strcmp(curve, "mldsa87-p384") == 0) return "ssh-mldsa87-p384";
  if (strcmp(curve, "nistp384") == 0) return "ecdsa-sha2-nistp384";
  return NULL;
}

// Returns the exact public bytes in the format returned by the device.
static bool ssh_login_parse(const uint8_t *data, size_t len, const char *user,
                            const char *curve, SshView *claimed) {
  const char *alg = ssh_login_algorithm(curve);
  SshView in = {data, len}, sid, key;
  if (!alg || !user[0] || !ssh_take_string(&in, &sid) ||
      (sid.n != 32 && sid.n != 48 && sid.n != 64) ||
      !in.n || *in.p != 50) return false;
  in.p++;
  in.n--;
  if (!ssh_text(&in, user) || !ssh_text(&in, "ssh-connection") ||
      !ssh_text(&in, "publickey") || !in.n || *in.p != 1) return false;
  in.p++;
  in.n--;
  if (!ssh_text(&in, alg) || !ssh_take_string(&in, &key) || in.n)
    return false;
  *claimed = key;
  if (!ssh_text(&key, alg)) return false;
  if (strcmp(curve, "mldsa87-p384") == 0) {
    SshView inner, q;
    if (!ssh_take_string(&key, &inner) || key.n || inner.n != 2693)
      return false;
    inner.p += 2592;
    inner.n -= 2592;
    return ssh_take_string(&inner, &q) && !inner.n && q.n == 97 && q.p[0] == 4;
  }
  // nistp384 only: ssh_login_algorithm gates the curve.
  return ssh_text(&key, curve) && ssh_take_string(&key, claimed) &&
         !key.n && claimed->n == 97 && claimed->p[0] == 4;
}
