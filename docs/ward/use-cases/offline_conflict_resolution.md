# Resolving offline conflicts

## Summary

A Trezor can change an entry while offline. The change waits in the device's offline queue
([F10](../implementation/f10-offline-queue.md)) together with the counter it was based on. When the
device reconnects, it catches up to the current head first and then checks each queued change
against the published entry:

| What the device finds | What happens |
| --- | --- |
| The published value already equals the queued one | Settles without a write |
| The entry has not changed since the change was queued | Published without asking again |
| The entry changed, or the base was never verified | The user chooses: publish the queued value, keep the published one, or decide later |

Nothing is overwritten without the user seeing both values on the Trezor. Changes without a
conflict are published together, up to eight in one batch; a conflict on the first change asks the
user, and a conflict later ends the batch before that change
([F7.2](../implementation/f7-rollback-batching.md#f72-prepare-and-validate-batch-transitions)).
**Defer** leaves both values as they are and asks again on the next sync
([F7.3](../implementation/f7-rollback-batching.md#f73-implement-batch-confirmation-settlement-and-cancellation),
[H6.4](../implementation/h6-suite-ward-ux.md#h64-review-pending-edits-and-batches)).

## Example: two Trezors edit the same entry offline

Trezor A and Trezor B of the same wallet both hold head 5, where the label of address X is "Shop".
While offline, A relabels X to "Alice" and B relabels it to "Bob"; both changes are queued on top
of head 5. A reconnects first and publishes its change. When B reconnects, the published label is
no longer the one its change was based on:

```mermaid
sequenceDiagram
    participant TA as Trezor A
    participant H as Host
    participant TB as Trezor B
    Note over TA,TB: Both at head 5, label of X is "Shop"
    Note over TA: Offline: queue X = "Alice" on 5
    Note over TB: Offline: queue X = "Bob" on 5
    TA->>H: Reconnect: X unchanged since 5, publish step 5 → 6
    H->>TA: Catch up: adopt 6, the change settles
    TB->>H: Reconnect
    H->>TB: Offer head 6 and its history
    Note over TB: Walk 6 → 5 lands on its head: adopt 6
    Note over TB: X is "Alice" at 6, not "Shop" as at 5: conflict
    Note over TB: Show "Alice" and "Bob": publish, keep or defer
```

B's change was only queued, never published, so B adopts 6 normally: this is a conflict, not a
[fork](fork_recovery.md). If the user publishes "Bob", it lands as step 6 → 7; if they keep
"Alice", B drops its change and keeps "Alice" as a pinned copy.

## Example: two Trezors edit different entries offline

The same start, but A relabels address X to "Alice" and B relabels address Y to "Bob". The device
checks each entry on its own, so a change elsewhere in the wallet does not collide:

```mermaid
sequenceDiagram
    participant TA as Trezor A
    participant H as Host
    participant TB as Trezor B
    Note over TA,TB: Both at head 5
    Note over TA: Offline: queue X = "Alice" on 5
    Note over TB: Offline: queue Y = "Bob" on 5
    TA->>H: Reconnect: X unchanged since 5, publish step 5 → 6
    H->>TA: Catch up: adopt 6, the change settles
    TB->>H: Reconnect
    H->>TB: Offer head 6 and its history
    Note over TB: Walk 6 → 5 lands on its head: adopt 6
    Note over TB: Y unchanged since 5: no question
    TB->>H: Publish step 6 → 7
    H->>TB: Catch up: adopt 7, the change settles
```

Y's write counter at 6 is still the one B saw at 5, so B publishes on top of 6 without asking. The
wallet ends at 7 with both labels.

## Where queued changes come from

- **An edit made offline** on top of a value the device had verified: its base is known.
- **A blind edit**, made without reading the published value first.
- **A restored backup** ([F10.5](../implementation/f10-offline-queue.md#f105-implement-authenticated-queue-backup-export-and-restore)).
- **A migrated Mini WARD policy** ([F8](../implementation/f8-migration.md)).
- **An entry restored from an older state** ([F4.6](../implementation/f4-merkle-trie.md#f46-restore-verified-leaves-into-the-offline-queue)).

Only the first has a verified base. All the others ask the user whenever the published value
differs. A deletion is queued like any other change; when its entry is already gone, it simply
settles.

## Sticky miniscript policy handling

A miniscript policy approval is what lets the Trezor sign for a multisig or miniscript wallet
offline ([F1.6](../implementation/f1-offline-cache.md#f16-connect-policy-registration-and-offline-reuse)).
Losing it silently would stop the user from signing, so policy approvals are **sticky**: a sync
never removes or replaces one on its own. Only the user, on that Trezor, does.

| What the device finds on sync | What happens to the local approval |
| --- | --- |
| The same policy, published with the same value | Settles without a write; the approval stays |
| The same policy, published with another value (another name, for example) | The device asks; **Keep published** renames the approval, never removes it |
| The policy deleted on another Trezor | The device asks: **Remove here** after a hold, or **Keep here**, which keeps the approval for offline use and can publish it again |
| A queued policy change still waiting, or deferred | The approval keeps working offline with the local value meanwhile |

A deletion is published as a tombstone that keeps the entry's write counter, so another Trezor can
tell a removed policy from one it never saw
([two-stage deletion](../two_stage_deletion_rationale.md)). Removing an approval always needs a
hold on the device that holds it.

## Related

- [Keeping a contact while offline](../user_story.md#keeping-a-contact-while-offline)
- [F7 Batching and reverts](../implementation/f7-rollback-batching.md) and
  [F10 Offline queue](../implementation/f10-offline-queue.md)
