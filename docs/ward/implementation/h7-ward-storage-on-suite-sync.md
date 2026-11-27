# H7 WARD storage on Suite Sync

**Depends on:** [H4](h4-ward-manager-service.md) (the same Suite Sync service) and
[H5](h5-wardd-online-sync.md).

wardd keeps WARD records in an Evolu owner of its own, derived from the wallet's Evolu node and
separate from Suite's own Suite Sync data. Evolu synchronizes that owner's encrypted records between
hosts through the Suite Sync relay. The production relay admits only owners for which the Quota
Manager has registered a storage limit, and accepts a write only while the owner stays within it.
Nothing registers the WARD owner today, so against production Suite Sync, WARD records would not
reach other hosts. Only wardd's development relay accepts any owner.

H7 gives the WARD owner storage on Suite Sync the way Suite already gets it for its own data, and
makes running out of storage visible instead of silent. None of it is built.

## H7.1 Register the WARD owner with the Quota Manager

**Responsibility.** Make the WARD owner an owner the relay admits.

**Design.** Suite already proves to the Quota Manager that a genuine Trezor stands behind a request:
the device signs a single-use challenge with a key it delegates for Suite Sync, registers, and holds
quota. WARD reuses that registration. It does not add a second device identity. Storage is then
allocated from the device's quota to the WARD owner, as Suite allocates it to its own owner. The
WARD owner identifier is derived on the device and handed to wardd. The Quota Manager learns that
this device has a WARD owner and how much it stores, never entries or keys
([what each party learns](../threat_model.md#what-each-party-learns)).

**Invariants.** One WARD owner per wallet, so devices of the same wallet allocate to the same
owner. Registration never moves the stored head and never needs the WARD Manager.

**Failure handling.** If the Quota Manager is unreachable, wardd keeps working against its local
store and reports that records are not replicating. Registration is retried; it is idempotent for
an owner that already has storage.

**Verification.** A fresh wallet registers and allocates once; a second device of the same wallet
finds the owner already allocated; a host without a genuine device cannot allocate.

## H7.2 Allocate and account quota for WARD records

**Responsibility.** Keep the WARD owner's storage sufficient for a record set that only grows.

**Design.** Each transition is one encrypted record that carries its sealed entries, and records are
never removed: late records, discarded branches and kept manager records all stay
([recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)). wardd
estimates each publication's size before it publishes. When the owner approaches its limit, wardd
asks for another increment through the same signed allocation Suite uses, which needs a device in
write mode. The allocation policy decides how much a WARD owner may take from the device's quota
beside Suite's own data.

**Invariants.** wardd stores a record locally before it submits the transition to the manager. A
record the relay refuses is still kept locally and is synchronized once storage allows.

**Failure handling.** An allocation refused for lack of device quota is reported to the user with
the storage used; it never discards a record.

**Verification.** Tests fill an owner to its limit, allocate an increment, and confirm that records
written in between replicate afterwards.

## H7.3 Configure wardd's relay endpoint and credentials

**Responsibility.** Point wardd at the production Suite Sync relay with the right owner.

**Design.** wardd takes the relay endpoint from the same configuration Suite uses for Suite Sync,
including its staging and production variants. The WARD owner's keys stay with wardd and are never
sent to the Quota Manager. Development keeps its own relay, which needs no registration.

**Invariants.** A wardd configured for production never falls back to a relay that admits any
owner.

**Failure handling.** An unreachable or misconfigured relay is reported as "not replicating", the
same outcome as a missing registration.

**Verification.** wardd starts against staging, registers, replicates between two hosts and reports
status correctly when the relay is stopped.

## H7.4 Handle quota exhaustion and refusal

**Responsibility.** Make a full quota or a refused owner visible, and never let it look like a lost
or failed write.

**Design.** A write is published once the manager accepts it, whatever the relay does. What a full
quota stops is other hosts receiving the record. wardd reports a distinct "not replicating" status
with its reason (no registration, quota full, relay unreachable) and how many local records wait to
be synchronized. Suite shows that status
([H6.5](h6-suite-ward-ux.md#h65-show-synchronization-and-recovery-actions)). While records wait,
other hosts are behind the manager, as after a [late writer](../gaps.md#recovery-and-availability).

**Invariants.** A quota refusal never deletes or rewrites a record, and never moves any device's
head.

**Failure handling.** When storage becomes available again, the waiting records synchronize in
order; nothing needs the user to repeat a write.

**Verification.** Tests refuse the owner, fill its quota and stop the relay, and check the reported
reason, the waiting count and that every record arrives once storage returns.

## H7.5 Test WARD replication against Suite Sync

**Responsibility.** Show that WARD records replicate through the production relay and Quota Manager,
not only through the development relay.

**Design.** The end-to-end stack runs against a local Suite Sync service with a real Quota Manager
and relay instead of wardd's development relay: registration, allocation, two hosts replicating, a
second device catching up, quota exhaustion and recovery.

**Verification.** The scenario runs in the same stack as the existing end-to-end session, with the
Quota Manager's limits set low enough to reach exhaustion quickly.

## Related

- [Participants and channels](../ward-channels.md)
- [Recovery after data loss in Evolu](../ward-trie.md#recovery-after-data-loss-in-evolu)
- [Recovery and availability gaps](../gaps.md#recovery-and-availability)
- [What each party learns](../threat_model.md#what-each-party-learns)
