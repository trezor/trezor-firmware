/*
 * This file is part of the Trezor project, https://trezor.io/
 *
 * Copyright (C) 2018 Pavol Rusnak <stick@satoshilabs.com>
 *
 * This library is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Lesser General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public License
 * along with this library.  If not, see <http://www.gnu.org/licenses/>.
 */

#include <stdio.h>

void fsm_msgCipherKeyValue(const CipherKeyValue *msg) {
  CHECK_INITIALIZED

  CHECK_PARAM(msg->value.size % 16 == 0,
              _("Value length must be a multiple of 16"));

  CHECK_PIN

  const HDNode *node = fsm_getDerivedNode(SECP256K1_NAME, msg->address_n,
                                          msg->address_n_count, NULL);
  if (!node) return;

  bool encrypt = msg->has_encrypt && msg->encrypt;
  bool ask_on_encrypt = msg->has_ask_on_encrypt && msg->ask_on_encrypt;
  bool ask_on_decrypt = msg->has_ask_on_decrypt && msg->ask_on_decrypt;
  if ((encrypt && ask_on_encrypt) || (!encrypt && ask_on_decrypt)) {
    layoutCipherKeyValue(encrypt, msg->key);
    if (!protectButton(ButtonRequestType_ButtonRequest_Other, false)) {
      fsm_sendFailure(FailureType_Failure_ActionCancelled, NULL);
      layoutHome();
      return;
    }
  }

  uint8_t data[256 + 4];
  strlcpy((char *)data, msg->key, sizeof(data));
  strlcat((char *)data, ask_on_encrypt ? "E1" : "E0", sizeof(data));
  strlcat((char *)data, ask_on_decrypt ? "D1" : "D0", sizeof(data));

  hmac_sha512(node->private_key, 32, data, strlen((char *)data), data);

  if (msg->iv.size == 16) {
    // override iv if provided
    memcpy(data + 32, msg->iv.bytes, 16);
  }

  RESP_INIT(CipheredKeyValue);
  bool ok = false;
  if (encrypt) {
    aes_encrypt_ctx ctx;
    ok = aes_encrypt_key256(data, &ctx) == EXIT_SUCCESS &&
         aes_cbc_encrypt(msg->value.bytes, resp->value.bytes, msg->value.size,
                         data + 32, &ctx) == EXIT_SUCCESS;
  } else {
    aes_decrypt_ctx ctx;
    ok = aes_decrypt_key256(data, &ctx) == EXIT_SUCCESS &&
         aes_cbc_decrypt(msg->value.bytes, resp->value.bytes, msg->value.size,
                         data + 32, &ctx) == EXIT_SUCCESS;
  }
  if (!ok) {
    fsm_sendFailure(FailureType_Failure_ProcessError,
                    _("Failed to cipher key value"));
    layoutHome();
    return;
  }
  resp->value.size = msg->value.size;
  msg_write(MessageType_MessageType_CipheredKeyValue, resp);
  layoutHome();
}

#include "ssh_login.h"
#include "ssh_sig.h"
#include "ssh_cert.h"

// Scope this profile to unambiguous ASCII identities that fit the display.
// The host is a local key label. The device does not authenticate a server.
static bool ssh_label_valid(const char *s) {
  return *s && strspn(s, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                         "0123456789._-") == strlen(s);
}

// Dispatch between export, SSH login, SSHSIG, and CA certificate
// signing. A payload starting with "SSHSIG" goes only to the SSHSIG
// parser. A certificate payload goes only to the cert parser. Anything
// else goes only to the login parser. *claimed is set for login, *sig
// for SSHSIG, *cert and *is_cert for CA signing.
static bool ssh_request_prompt(const SignIdentity *msg, SshView *claimed,
                               SshSig *sig, SshCert *cert, bool *is_cert) {
  const IdentityType *id = &msg->identity;
  *claimed = (SshView){NULL, 0};
  *sig = (SshSig){SSH_SIG_GIT, {NULL, 0}};
  *is_cert = false;
  bool export_only = msg->challenge_hidden.size == 0;
  bool is_sig = !export_only && msg->challenge_hidden.size >= 6 &&
                memcmp(msg->challenge_hidden.bytes, "SSHSIG", 6) == 0;
  if (!id->has_proto || strcmp(id->proto, "ssh") != 0 ||
      !id->has_host || !ssh_label_valid(id->host) ||
      !id->has_user || !ssh_label_valid(id->user) ||
      (id->has_path && id->path[0])) return false;
  const char *port = id->has_port ? id->port : "";
  if (strlen(port) > 5 || strspn(port, "0123456789") != strlen(port))
    return false;
  char account[sizeof(id->user) + sizeof(id->host) + 8], index[20],
      label[24], keyid[257];
  const char *heading, *detail_line = NULL;
  if (is_sig) {
    if (!ssh_sig_parse(msg->challenge_hidden.bytes,
                       msg->challenge_hidden.size, sig) ||
        !ssh_sig_label(sig, label, sizeof(label))) return false;
    // The host label is a cross-check only. The device derives the label
    // from the parsed digest. A non-empty mismatch rejects the request.
    if (msg->has_challenge_visual && msg->challenge_visual[0] &&
        strcmp(msg->challenge_visual, label) != 0) return false;
    heading = sig->kind == SSH_SIG_GIT ? _("Sign Git data?")
                                       : _("Sign message?");
    detail_line = label;
  } else if (!export_only && ssh_cert_parse(msg->challenge_hidden.bytes,
                                            msg->challenge_hidden.size,
                                            cert)) {
    *is_cert = true;
    if (cert->key_id.n >= sizeof(keyid))
      return false;
    memcpy(keyid, cert->key_id.p, cert->key_id.n);
    keyid[cert->key_id.n] = 0;
    if (oledStringWidth(keyid, FONT_STANDARD) > OLED_WIDTH)
      return false;
    heading = _("Sign certificate?");
    detail_line = keyid;
  } else if (!export_only) {
    if (!ssh_login_parse(msg->challenge_hidden.bytes,
                         msg->challenge_hidden.size, id->user,
                         msg->ecdsa_curve_name, claimed)) return false;
    heading = _("Sign SSH login?");
    if (id->index) {
      snprintf(index, sizeof(index), "Index %lu", (unsigned long)id->index);
      detail_line = index;
    }
  } else {
    heading = _("Export SSH key?");
  }
  snprintf(account, sizeof(account), "%s@%s%s%s", id->user, id->host,
           *port ? ":" : "", port);
  if (oledStringWidth(account, FONT_STANDARD) > OLED_WIDTH) return false;
  layoutDialogSwipe(NULL, _("Cancel"), export_only ? _("Export") : _("Sign"),
                    NULL, heading, msg->ecdsa_curve_name, NULL, account,
                    detail_line, NULL);
  return true;
}

// Reuse the response for an export-only call. Never sign a request naming
// another key, even if the SSH algorithm and account both match.
static bool ssh_login_key_matches(const uint8_t *seed, const uint8_t *hash,
                                  const char *curve, hybrid_workspace *ws,
                                  SignedIdentity *resp, SshView claimed) {
  size_t used = 0;
  uint8_t *pk = resp->public_key.bytes;
  uint8_t *sig = resp->signature.bytes;
  int rc;
  if (ws) {
    rc = mldsa87_p384_ssh_sign(ws, seed, 64, hash, NULL, 0, pk, sig, &used);
  } else if (strcmp(curve, "nistp384") == 0) {
    rc = p384_ssh_sign(seed, 64, hash, NULL, 0, pk, sig, &used);
  } else {
    return false;
  }
  return rc == 0 && used == 0 && claimed.n <= sizeof(resp->public_key.bytes) &&
         memcmp(claimed.p, pk, claimed.n) == 0;
}

void fsm_msgSignIdentity(const SignIdentity *msg) {
  RESP_INIT(SignedIdentity);

  CHECK_INITIALIZED

  CHECK_PIN

  SshView claimed = {NULL, 0};
  SshSig sshsig = {SSH_SIG_GIT, {NULL, 0}};
  SshCert sshcert = {0};
  bool is_cert = false;
  if (msg->has_ecdsa_curve_name && ssh_login_algorithm(msg->ecdsa_curve_name)) {
    if (!ssh_request_prompt(msg, &claimed, &sshsig, &sshcert, &is_cert)) {
      fsm_sendFailure(FailureType_Failure_DataError, _("Invalid SSH request"));
      layoutHome();
      return;
    }
  } else {
    layoutSignIdentity(&(msg->identity),
                       msg->has_challenge_visual ? msg->challenge_visual : 0);
  }
  if (!protectButton(ButtonRequestType_ButtonRequest_ProtectCall, false)) {
    fsm_sendFailure(FailureType_Failure_ActionCancelled, NULL);
    layoutHome();
    return;
  }

  uint8_t hash[32];
  if (cryptoIdentityFingerprint(&(msg->identity), hash) == 0) {
    fsm_sendFailure(FailureType_Failure_DataError, _("Invalid identity"));
    layoutHome();
    return;
  }

  // ML-DSA-87 + P-384 composite (ssh-mldsa87-p384). Derive directly
  // from the seed and identity hash, SSH only. Empty challenge exports
  // the public key only. The workspace is static: it does not fit on
  // the stack.
  if (msg->has_ecdsa_curve_name &&
      strcmp(msg->ecdsa_curve_name, "mldsa87-p384") == 0) {
    if (!(msg->identity.has_proto && strcmp(msg->identity.proto, "ssh") == 0)) {
      fsm_sendFailure(FailureType_Failure_DataError,
                      _("ML-DSA-87/P-384 is only supported for SSH"));
      layoutHome();
      return;
    }
    const uint8_t *seed = config_getSeed();
    if (!seed) {
      layoutHome();
      return;
    }
    static hybrid_workspace ws;
    size_t siglen = 0;
    if (claimed.n && !ssh_login_key_matches(seed, hash, msg->ecdsa_curve_name,
                                            &ws, resp, claimed)) {
      fsm_sendFailure(FailureType_Failure_DataError, _("SSH key mismatch"));
      layoutHome();
      return;
    }
    if (is_cert) {
      // Derive this device's public key, then require the certificate
      // to name it as its signing CA.
      SshView none = {NULL, 0};
      if (!ssh_login_key_matches(seed, hash, msg->ecdsa_curve_name, &ws, resp,
                                 none) ||
          sizeof(resp->public_key.bytes) != sshcert.signature_key.n ||
          memcmp(resp->public_key.bytes, sshcert.signature_key.p,
                 sshcert.signature_key.n) != 0) {
        fsm_sendFailure(FailureType_Failure_DataError, _("CA key mismatch"));
        layoutHome();
        return;
      }
    }
    layoutProgressSwipe(claimed.n || sshsig.digest.n || is_cert
                            ? _("Signing")
                            : _("Exporting"),
                        0);
    // Sign directly into the response: separate public key / signature
    // buffers would overflow the device RAM.
    if (mldsa87_p384_ssh_sign(&ws, seed, 64, hash, msg->challenge_hidden.bytes,
                              msg->challenge_hidden.size,
                              resp->public_key.bytes, resp->signature.bytes,
                              &siglen) != 0) {
      fsm_sendFailure(FailureType_Failure_ProcessError,
                      _("Error signing identity"));
      layoutHome();
      return;
    }
    resp->has_address = false;
    resp->public_key.size = sizeof(resp->public_key.bytes);
    resp->signature.size = siglen;
    msg_write(MessageType_MessageType_SignedIdentity, resp);
    layoutHome();
    return;
  }

  // P-384 has no HDNode/BIP32 path (48-byte keys). Derive directly
  // from the seed and identity hash, SSH only.
  if (msg->has_ecdsa_curve_name &&
      strcmp(msg->ecdsa_curve_name, "nistp384") == 0) {
    if (!(msg->identity.has_proto && strcmp(msg->identity.proto, "ssh") == 0)) {
      fsm_sendFailure(FailureType_Failure_DataError,
                      _("P-384 is only supported for SSH"));
      layoutHome();
      return;
    }
    const uint8_t *seed = config_getSeed();
    if (!seed) {
      layoutHome();
      return;
    }
    if (claimed.n && !ssh_login_key_matches(seed, hash, msg->ecdsa_curve_name,
                                            NULL, resp, claimed)) {
      fsm_sendFailure(FailureType_Failure_DataError, _("SSH key mismatch"));
      layoutHome();
      return;
    }
    layoutProgressSwipe(claimed.n || sshsig.digest.n ? _("Signing")
                                                  : _("Exporting"),
                        0);
    uint8_t pub[97];
    uint8_t sig[96];
    size_t siglen = 0;
    if (p384_ssh_sign(seed, 64, hash, msg->challenge_hidden.bytes,
                      msg->challenge_hidden.size, pub, sig, &siglen) != 0) {
      fsm_sendFailure(FailureType_Failure_ProcessError,
                      _("Error signing identity"));
      layoutHome();
      return;
    }
    resp->has_address = false;
    memcpy(resp->public_key.bytes, pub, sizeof(pub));
    resp->public_key.size = sizeof(pub);
    memcpy(resp->signature.bytes, sig, siglen);
    resp->signature.size = siglen;
    msg_write(MessageType_MessageType_SignedIdentity, resp);
    layoutHome();
    return;
  }

  uint32_t address_n[5];
  address_n[0] = PATH_HARDENED | 13;
  address_n[1] = PATH_HARDENED | hash[0] | (hash[1] << 8) | (hash[2] << 16) |
                 ((uint32_t)hash[3] << 24);
  address_n[2] = PATH_HARDENED | hash[4] | (hash[5] << 8) | (hash[6] << 16) |
                 ((uint32_t)hash[7] << 24);
  address_n[3] = PATH_HARDENED | hash[8] | (hash[9] << 8) | (hash[10] << 16) |
                 ((uint32_t)hash[11] << 24);
  address_n[4] = PATH_HARDENED | hash[12] | (hash[13] << 8) | (hash[14] << 16) |
                 ((uint32_t)hash[15] << 24);

  const char *curve = SECP256K1_NAME;
  if (msg->has_ecdsa_curve_name) {
    curve = msg->ecdsa_curve_name;
  }
  HDNode *node = fsm_getDerivedNode(curve, address_n, 5, NULL);
  if (!node) return;

  bool sign_ssh =
      msg->identity.has_proto && (strcmp(msg->identity.proto, "ssh") == 0);
  bool sign_gpg =
      msg->identity.has_proto && (strcmp(msg->identity.proto, "gpg") == 0);
  bool sign_signify =
      msg->identity.has_proto && (strcmp(msg->identity.proto, "signify") == 0);

  int result = 0;
  layoutProgressSwipe(_("Signing"), 0);
  if (sign_ssh) {  // SSH does not sign visual challenge
    result = sshMessageSign(node, msg->challenge_hidden.bytes,
                            msg->challenge_hidden.size, resp->signature.bytes);
  } else if (sign_gpg) {  // GPG should sign a message digest
    result = gpgMessageSign(node, msg->challenge_hidden.bytes,
                            msg->challenge_hidden.size, resp->signature.bytes);
  } else if (sign_signify) {  // Signify should sign a message digest
    result =
        signifyMessageSign(node, msg->challenge_hidden.bytes,
                           msg->challenge_hidden.size, resp->signature.bytes);
  } else {
    uint8_t digest[64];
    sha256_Raw(msg->challenge_hidden.bytes, msg->challenge_hidden.size, digest);
    sha256_Raw((const uint8_t *)msg->challenge_visual,
               strlen(msg->challenge_visual), digest + 32);
    result = cryptoMessageSign(&(coins[0]), node, InputScriptType_SPENDADDRESS,
                               false, digest, 64, resp->signature.bytes);
  }

  if (result == 0) {
    if (hdnode_fill_public_key(node) != 0) {
      fsm_sendFailure(FailureType_Failure_ProcessError,
                      _("Failed to derive public key"));
      layoutHome();
      return;
    }

    if (strcmp(curve, SECP256K1_NAME) != 0) {
      resp->has_address = false;
    } else {
      resp->has_address = true;
      // hardcoded Bitcoin address type
      if (hdnode_get_address(node, 0x00, resp->address,
                             sizeof(resp->address)) != 0) {
        fsm_sendFailure(FailureType_Failure_ProcessError,
                        _("Failed to get address"));
        layoutHome();
        return;
      }
    }
    resp->public_key.size = 33;
    // For ed25519, the public key has the prefix 0x00, as specified by SLIP-10.
    // However, since this prefix is non-standard, it may be removed in the
    // future.
    memcpy(resp->public_key.bytes, node->public_key, 33);
    resp->signature.size = 65;
    msg_write(MessageType_MessageType_SignedIdentity, resp);
  } else {
    fsm_sendFailure(FailureType_Failure_ProcessError,
                    _("Error signing identity"));
  }
  layoutHome();
}

void fsm_msgGetECDHSessionKey(const GetECDHSessionKey *msg) {
  RESP_INIT(ECDHSessionKey);

  CHECK_INITIALIZED

  CHECK_PIN

  layoutDecryptIdentity(&msg->identity);
  if (!protectButton(ButtonRequestType_ButtonRequest_ProtectCall, false)) {
    fsm_sendFailure(FailureType_Failure_ActionCancelled, NULL);
    layoutHome();
    return;
  }

  uint8_t hash[32];
  if (cryptoIdentityFingerprint(&(msg->identity), hash) == 0) {
    fsm_sendFailure(FailureType_Failure_DataError, _("Invalid identity"));
    layoutHome();
    return;
  }

  uint32_t address_n[5];
  address_n[0] = PATH_HARDENED | 17;
  address_n[1] = PATH_HARDENED | hash[0] | (hash[1] << 8) | (hash[2] << 16) |
                 ((uint32_t)hash[3] << 24);
  address_n[2] = PATH_HARDENED | hash[4] | (hash[5] << 8) | (hash[6] << 16) |
                 ((uint32_t)hash[7] << 24);
  address_n[3] = PATH_HARDENED | hash[8] | (hash[9] << 8) | (hash[10] << 16) |
                 ((uint32_t)hash[11] << 24);
  address_n[4] = PATH_HARDENED | hash[12] | (hash[13] << 8) | (hash[14] << 16) |
                 ((uint32_t)hash[15] << 24);

  const char *curve = SECP256K1_NAME;
  if (msg->has_ecdsa_curve_name) {
    curve = msg->ecdsa_curve_name;
  }

  HDNode *node = fsm_getDerivedNode(curve, address_n, 5, NULL);
  if (!node) return;

  size_t result_size = 0;
  if (hdnode_get_shared_key(node, msg->peer_public_key.bytes,
                            resp->session_key.bytes, &result_size) == 0) {
    resp->session_key.size = result_size;
    if (hdnode_fill_public_key(node) != 0) {
      fsm_sendFailure(FailureType_Failure_ProcessError,
                      _("Failed to derive public key"));
      layoutHome();
      return;
    }
    // For curve25519, the public key has the prefix 0x00, as specified by
    // SLIP-10. However, since this prefix is non-standard, it may be removed in
    // the future.
    memcpy(resp->public_key.bytes, node->public_key, 33);
    resp->public_key.size = 33;
    resp->has_public_key = true;
    msg_write(MessageType_MessageType_ECDHSessionKey, resp);
  } else {
    fsm_sendFailure(FailureType_Failure_ProcessError,
                    _("Error getting ECDH session key"));
  }
  layoutHome();
}
