# F3 Confidential entries

**Schedule:** 10 working days, 2027-01-21 to 2027-02-03. Back to the [task index](index.md).

Entries are encrypted, so the host stores them without learning their values. The wallet root key
never leaves the device.

## F3.1 Derive offline cache encryption keys

Derive separate wallet-scoped application keys for cache encryption, keeping the wallet root key on
the device.

## F3.2 Encrypt and decrypt offline cache entries

Use authenticated encryption with fresh nonces for stored entries, and reject modified ciphertext
before returning plaintext.

## F3.3 Release application keys on demand

Release only the requested application's encryption key after device authorization, without
exposing keys for other applications or the wallet root key.

## F3.4 Test encrypted cache persistence and restore

Verify encrypted cache persistence and restore, authorized key release, and rejection of
unauthorized or cross-application key requests.

## Related

- Docs: [entry privacy](../ward_leaf_encryption.md), [threat model](../threat_model.md)
- Code on `ward-draft`: `core/src/apps/ward/leaf.py` (AES-256-GCM sealing), `keys.py`. There is no
  application key release (F3.3) yet.
