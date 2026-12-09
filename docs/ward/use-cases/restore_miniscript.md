# Restoring miniscript policies

## Summary

A Trezor approves a miniscript policy once and stores the approval
on the device ([F1](../implementation/f1-offline-cache.md)). Later signing and address display
reuse it without asking again, with no host involved. The approval lives in that one Trezor's
flash, so a replacement or second Trezor starts without it. Here the approvals are published as
WARD entries and replicated through Evolu ([automated backup](automated_miniscript_backup.md)).
This page describes the planned flow: policy registration is not yet connected to WARD, and there is
no listing of entries yet.

## Restoring onto a replacement or second Trezor

The user restores the seed and passphrase on the new Trezor, opens Suite and asks it to list all
sticky policies. The Trezor shows them, and the user marks on the Trezor which ones to persist:

```mermaid
sequenceDiagram
    actor U as User
    participant S as Suite
    participant T as New Trezor
    U->>T: Restore seed and passphrase
    S->>T: Sync the wallet
    Note over T: Verify the history from genesis and store the head
    U->>S: List all sticky policies
    S->>T: Request the wallet's policy entries
    Note over T: Read and verify each policy against the head
    T->>U: Show the policies
    U->>T: Mark the policies to persist
    T->>T: Store the marked policies as compact
    Note over T: Marked policies work offline from now on
```

- **Sync first.** The new Trezor has no stored head, so it verifies the wallet's history from
  genesis and stores the latest head
  ([F4.2](../implementation/f4-chain-history.md#f42-verify-the-transition-chain)). This happens
  once, without a question.
- **List.** Suite requests the wallet's policy entries
  ([F2.8](../implementation/f2-merkle-trie.md#f28-listing-of-all-or-filtered-entries)). The Trezor
  reads and verifies each one itself and shows the list; Suite never sends a value.
- **Mark.** On the Trezor, the user marks which policies to persist, opening any of them to check
  its name and keys. The marked ones are stored on the device
  ([F2.6](../implementation/f2-merkle-trie.md#f26-restore-verified-leaves-into-the-offline-queue))
  and reused offline like its own approvals
  ([F1.6](../implementation/f1-offline-cache.md#f16-connect-policy-registration-and-offline-reuse)).
  Unmarked policies stay in WARD and can be persisted later.
- **Compact.** The Trezor stores a marked policy compactly: it keeps the entry key and the value,
  not the identifier, the policy digest from which the entry key is derived. A compact record
  cannot be listed; it matches when wallet software presents a policy whose digest derives the same
  entry key. A WARD entry may also hold the approval without the policy itself; the Trezor then
  shows only the policy's name.

The Trezor leaves out a policy that fails verification or was deleted, and refuses to persist more
than its storage holds.

## Using a backed-up policy through HWI and the WARD adapter (Post-MVP)

Wallets outside Suite, such as Liana or other HWI-based coordinators, hold the device session
themselves. With the WARD adapter ([H1](../implementation/h1-wardd-host-adapter.md)) in their host
library, a Trezor that has not approved a policy can pull its entry from wardd on demand, instead
of a full registration:

```mermaid
sequenceDiagram
    actor U as User
    participant W as HWI wallet
    participant A as WARD adapter
    participant D as wardd
    participant T as Trezor
    W->>T: Sign with policy P
    Note over T: P not approved on this Trezor
    T->>A: Pull the entry for P's digest
    A->>D: Forward the pull
    D-->>A: Entry and proof at the Trezor's head
    A-->>T: Forward the reply
    Note over T: Verify against its head and match P's digest
    T->>U: "Policy P is backed up in WARD. Use it?"
    U->>T: Confirm, optionally keep it on this Trezor
    T-->>W: Continue signing
```

- **On demand.** The Trezor derives the entry's path from the policy the wallet presented; the
  adapter only forwards, and wardd only answers. The pull goes to wardd, while PIN, passphrase and
  button prompts stay with the wallet.
- **Verified locally.** The entry must be proved against the Trezor's stored head and must name the
  digest of the presented policy. A compact entry fits naturally: the wallet supplies the policy,
  WARD supplies the approval.
- **Persisting is optional.** Kept, the policy becomes a sticky local approval and works offline
  afterwards; otherwise the next use pulls it again.
- **Without wardd or the adapter**, nothing is pulled and the Trezor falls back to the full
  registration review
  ([F1.6](../implementation/f1-offline-cache.md#f16-connect-policy-registration-and-offline-reuse)).

The Trezor needs a stored head for the wallet, so it must have synced once, through Suite or
through the adapter.

## What the restored state proves

**MVP (no manager).** The new Trezor proves the head is genuine wallet history, not that it is the
latest. A host that withholds the newest changes can make it adopt an older head, so a policy
removed later could be restored. The user should let Evolu finish syncing before restoring; Suite
shows the last sync status ([H5](../implementation/h5-wardd-online-sync.md)). See
[what a verified read means](../threat_model.md#what-a-verified-read-means).

**Post-MVP (with the WARD Manager).** The device adopts only a head the manager attests in a live
session, so a withheld tail is detected
([F7](../implementation/f7-freshness.md)).

## Related

- [Automated miniscript backup](automated_miniscript_backup.md) and
  [backing up local work](../user_story.md#backing-up-local-work)
- [F1 Mini WARD](../implementation/f1-offline-cache.md),
  [F10 Migration](../implementation/f10-migration.md) and
  [F6 Offline queue](../implementation/f6-offline-queue.md)
