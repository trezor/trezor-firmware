# Automated miniscript backup

## Summary

A miniscript policy approval lives on the Trezor that made it
([F1](../implementation/f1-offline-cache.md)). Automated backup publishes every approval to the
wallet's WARD entries without a separate backup step.

Until it is published, an approval waits in the offline queue
([F6](../implementation/f6-offline-queue.md)). The options differ in when the backup runs, and
therefore in what the queue must hold and whether it holds it in plaintext or encrypted.

The preferred option is **encrypted at registration**
([plaintext or encrypted](#plaintext-or-encrypted-queue-entries)): the device encrypts the queued
approval under a wallet key and gives the host a sealed backup of it. The host can sync that backup
into Evolu as soon as the device connects, before the wallet is opened and synchronized; the entry
joins the wallet's WARD entries at the next publication.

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

- **Queue content.** The entry key and the approval encrypted under a wallet key, prepared at
  registration while the wallet was active. When the device connects, the wallet keys may not be
  available, so it hands the host only that sealed backup, which the host stores and syncs. The
  entry is sealed as a WARD leaf, with the counter it is published at, and its transition signed
  the next time the wallet is unlocked.
- **For the user.** The backup runs in the background, so the device should show that it
  happened.

## Plaintext or encrypted queue entries

The sealing keys are derived from the wallet
([F3.1](../implementation/f3-authenticated-entries.md#f31-implement-record-identities-and-derive-entry-keys)).
Option 1 can keep queued entries in plaintext and seal them at publication; option 2 must seal them
at registration:

- **Plaintext, sealed at publication.** The wallet must be active when the backup runs, to seal
  the entry and to sign the transition. The record is smaller, but anyone who can read the device's
  storage with the PIN sees the policy, even of a passphrase wallet.
- **Encrypted at registration.** The wallet is active at registration anyway, so the device
  encrypts the queued record then, and can hand the host a sealed backup of it: identity and value
  under the wallet's keys, in a domain of its own, without a counter. Without the passphrase the
  queued policy stays hidden, and the backup reaches Evolu before the wallet is opened. Evolu is
  append-only, so pushing queued entries into it persists more data: each sealed backup stays
  beside the leaf it later becomes, and so does the backup of a change superseded before
  publication. Publication
  still needs the active wallet: it opens the record, seals the leaf with the publishing counter
  (`C_leaf`, which conflict detection relies on and which is not known at registration) and signs
  the transition. Each seal uses a fresh random nonce, so a retry after a lost reply publishes a
  different root; avoiding that [single-device fork](issues/fork_single_device.md) is the device
  rule proposed there, not a property of this option.

Offline reuse needs the plaintext either way: an encrypted entry is opened when the wallet is
unlocked to sign, which signing requires anyway.

| | Encrypted | Wallet needed for the backup | Readable from storage with the PIN |
| --- | --- | --- | --- |
| Plaintext | At publication | To seal and to sign | Yes |
| Encrypted | At registration | For the Evolu backup: no. For publication: to seal and to sign | No |

## What the queue holds

| | Before publication | After restore |
| --- | --- | --- |
| Option 1: wallet opened | Full record: identifier and policy, plaintext or sealed | Compact pinned copy: entry key and value |
| Option 2: device connected | Entry key and the record encrypted under a wallet key; the host holds its sealed backup | Compact pinned copy: entry key and value |

Once the policy is in WARD, a Trezor that [restores](restore_miniscript.md) it keeps only a compact
copy for offline reuse: the entry key and the value, not the identifier.

## Related

- [Restoring miniscript policies](restore_miniscript.md)
- [F1 Mini WARD](../implementation/f1-offline-cache.md),
  [F10 Migration](../implementation/f10-migration.md) and
  [F6 Offline queue](../implementation/f6-offline-queue.md)
