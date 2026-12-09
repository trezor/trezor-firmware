# Automated miniscript backup

## Summary

A miniscript policy approval lives on the Trezor that made it
([F1](../implementation/f1-offline-cache.md)). Automated backup publishes every approval to the
wallet's WARD entries without a separate backup step.

Until it is published, an approval waits in the offline queue
([F10](../implementation/f10-offline-queue.md)). The options differ in when the backup runs, and
therefore in what the queue must hold and whether it holds it in plaintext or encrypted.

The preferred option is **encrypted, sealed at registration**
([plaintext or encrypted](#plaintext-or-encrypted-queue-entries)). The sealed entries can then be
synced into Evolu as backups as soon as the device connects, before the wallet is opened and
synchronized.

## Option 1: when the wallet is opened

The backup runs when the user opens the wallet in Suite: Suite syncs the wallet and publishes its
queued approvals. Registrations made elsewhere, for example through an HWI coordinator, wait until
then.

- **Queue content.** A full record: the identifier (the policy digest) and the value with the
  policy itself. Suite may never have seen a policy registered elsewhere, so the device must be able
  to publish it alone.
- **For the user.** The backup happens where its status is shown, in the wallet view. A wallet
  never opened in Suite is never backed up.

## Option 2: when the device is connected

The backup runs whenever the device connects to a WARD-capable host, Suite or a coordinator with
the [WARD adapter](../implementation/h1-wardd-host-adapter.md), even when the wallet is not
unlocked.

- **Queue content.** The entry key, and the value and the entry's identity already encrypted, all
  prepared at registration while the wallet was active. When the device connects, the wallet keys may not be available, so
  nothing can be derived or sealed then. The device hands the sealed entry to the host, which
  stores it; the transition that adds it to the wallet's entries is signed the next time the
  wallet is unlocked.
- **For the user.** The backup runs in the background, so the device should show that it
  happened.

## Plaintext or encrypted queue entries

The sealing keys are derived from the wallet
([F2.1](../implementation/f2-authenticated-entries.md#f21-implement-record-identities-and-derive-entry-keys)).
Option 1 can keep queued entries in plaintext and seal them at publication; option 2 must seal them
at registration:

- **Plaintext, sealed at publication.** The wallet must be active when the backup runs, to seal
  the entry and to sign the transition. The record is smaller, but anyone who can read the device's
  storage with the PIN sees the policy, even of a passphrase wallet.
- **Encrypted, sealed at registration.** The wallet is active at registration anyway, so the
  device seals the entry then and queues the sealed parts. Publication still needs the active
  wallet to sign the transition, but not to seal. Without the passphrase the queued policy stays
  hidden. A retry after a lost reply publishes the same sealed bytes and so the same root, which
  avoids the [single-device fork](issues/fork_single_device.md). A host could also keep the sealed
  parts before publication as an authenticated backup that is not yet in the trie.

Offline reuse needs the plaintext either way: an encrypted entry is opened when the wallet is
unlocked to sign, which signing requires anyway.

| | Sealed | Wallet needed for the backup | Readable from storage with the PIN |
| --- | --- | --- | --- |
| Plaintext | At publication | To seal and to sign | Yes |
| Encrypted | At registration | To sign | No |

## What the queue holds

| | Before publication | After publication |
| --- | --- | --- |
| Option 1: wallet opened | Full record: identifier and policy, plaintext or sealed | Compact pinned copy: entry key and value |
| Option 2: device connected | Entry key, value and identity already encrypted | Compact pinned copy: entry key and value |

After publication the policy is in WARD, so the device keeps only a compact copy for offline reuse
and can [restore](restore_miniscript.md) the full entry when needed.

## Related

- [Restoring miniscript policies](restore_miniscript.md)
- [F1 Mini WARD](../implementation/f1-offline-cache.md),
  [F8 Migration](../implementation/f8-migration.md) and
  [F10 Offline queue](../implementation/f10-offline-queue.md)
