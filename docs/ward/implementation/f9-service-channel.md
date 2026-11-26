# F9 Service channel

Back to the [task index](index.md).

On the [wallet channel](../ward-channels.md#wallet-channel), the wallet application relays every
exchange between the Trezor and wardd. The device can only answer, so every flow is a sequence of
host requests that the application must drive in the right order. The
[dedicated service channel](../ward-channels.md#dedicated-service-channel) inverts this for replica
traffic. The application still sends user-facing requests on the wallet channel. Inside such a
request, the device itself asks wardd, on a separate interface, for a leaf, a sync or a
publication, and continues once it has verified the answer. The application never holds the
replica.

The channel changes the transport and the initiator, not the trust model. Everything wardd returns
is verified exactly as on the wallet channel: leaves against the trusted root, heads against a
manager attestation and wallet history ([F6](f6-freshness.md)). A prototype exists in the firmware.
It is off by default and lacks the recovery routes. F9 makes it a supported configuration. The
sections below follow the order a breakdown of the task could take.

## Configuration and scope

**Responsibility.** Decide per build whether WARD replica traffic uses the service channel, and
keep the two configurations from mixing.

**Design.** A build option enables the channel. It adds a second USB interface that only wardd
claims. On a build without the option, the interface does not exist and every service request is
refused. On a build with it, the user-facing operations keep their wallet-channel messages, but
their replica exchanges go to wardd. A write response then carries no leaf. An application that
kept one would hold a second copy that goes stale, and a replica owner reading an absent body would
take it as a deletion.

**Scope of F9.** Bind wardd. Carry device-initiated exchanges with bounded resources. Port reads,
sync, publication and queue flush. Add the recovery routes the prototype lacks. Define how the
binding is reset from the wallet channel.

> **Conflict:** The plan schedules this task, but the existing service channel is marked deprecated
> and off by default. This page treats F9 as making the prototype a supported configuration.

## Binding the local service

**Responsibility.** Let one wardd announce itself on the service interface, and record where the
device should send its requests.

**Design.** wardd sends an opening message that names the service protocol version. The device
refuses the opening on a build without the channel, on any other interface, or for another protocol
version. An older wardd is therefore refused by name, not by a later parse failure. Binding records
which interface to use, and nothing else. It does not make the device ready: readiness comes from a
sync, which the device runs when an operation first needs one. The binding lives in a cache that
survives a session restart but not a power cycle. wardd can renew it while idle without a reply,
and binding again is idempotent.

**Trust boundary.** The default transport frames messages with the codec and has no peer identity.
The interface itself is the authorization boundary: it is a separate operating-system claim that
the wallet application does not hold. Nothing wardd says is trusted anyway, because WARD's own
cryptography makes a state trustworthy. Leaf sealing, the trie proof and the manager-attested head
do not depend on who carried them.

**Authenticated transport.** A variant over the Trezor Host Protocol exists but is not built. It
pins wardd's static key on first use. Pinning is a flash write, so the device must be unlocked. Any
other key is refused, and a live binding is never displaced. Authenticating the daemon adds no
property the protocol lacks. It would cost a private dispatcher, channel reattachment, replacement
semantics, a persistent pin and a channel table shared with the wallet interface. F9 keeps the
codec transport and decides whether the variant is removed.

## Device-initiated exchanges

**Responsibility.** Carry a request from the device to wardd and its single answer, in the middle
of a wallet workflow, without letting wardd steer the device.

**Design.** After binding, the device is the only initiator. The stream carries no request
identifiers, so it can carry only one conversation, and only one request may be in flight. One
reader owns the interface. Before binding it accepts only the opening message and refuses
everything else. While a request is in flight, a repeated opening is dropped and any other message
is taken as the answer, which must have one of the expected types. Traffic from wardd never
reaches the workflow dispatcher, so wardd cannot start a workflow, interrupt a signing flow, or
create or activate a wallet session. The service endpoint has no session of its own. All
seed-derived work stays in the wallet workflow that started the operation.

**Resources.** Unsolicited traffic reads into a small private buffer. The large shared buffer is
borrowed only while an answer is expected. At that point the wallet request has been decoded and its
response is not yet encoded, so borrowing the buffer is safe. Hard size limits keep an
unauthenticated peer from triggering large allocations. A frame that stalls mid-message hits a
per-frame deadline, and a frame from an abandoned conversation is given up at the next fragment.

**Failure handling.** One deadline covers the whole exchange, the write included. A silent wardd
is the one failure that would otherwise not fail closed. An unexpected message type, an answer on
another session, a timeout or a broken link fails the operation and drops the binding. It never
drops a pin: a pulled cable is not a change of ownership. wardd recovers by announcing itself
again.

## Reads over the channel

**Responsibility.** Fetch a leaf and its proof for an entry the user asked about.

**Design.** The device derives the keyed path itself and sends it together with its own counter
and root. wardd answers with the encrypted entry and a proof, or with a request to sync first. That
request is unauthenticated, and safely so: a lie only forces an authenticated sync. The device
syncs once and retries once. The answer is verified against the trusted root before anything is
opened, as on the wallet channel. If the read needs a fresh head and the session has none, the
device drives one sync. When that sync fails, it falls back to the stored head with the freshness
warning, or reports the sync failure when no head is stored.

**Privacy.** wardd sees which paths the device asks for, and an observer of the wallet request can
link a path to a known identifier. See [access and display](../gaps.md#access-and-display) and
[what each party learns](../threat_model.md#what-each-party-learns).

## Sync over the channel

**Responsibility.** Bring the session to a fresh, adopted head without the application relaying
the round.

**Design.** The exchange is the same as on the wallet channel
([F6.2](f6-freshness.md#f62-implement-nonce-bound-wm-attestation-verification),
[F6.4](f6-freshness.md#f64-implement-synchronized-head-reconciliation)), but the device drives it.

1. The device clears freshness and mints its nonce.
2. The device asks wardd for the manager's challenge.
3. The device signs the session proof and sends the nonce, its own head and, at genesis only, the
   enrollment signature.
4. The device verifies the returned attestation.
5. The device walks wallet-authorized links back in bounded pages until it reaches its stored head.
6. The device adopts the head, settling the claims whose links it crossed.

**Failure handling.** A manager head below the device's head fails the sync, as does a chain that
does not reach the stored root. Nothing is persisted before adoption.

## Publication over the channel

**Responsibility.** Hand one approved change to wardd and adopt it once the manager has accepted it.

**Design.** The device derives the new root, signs the step
([F6.3](f6-freshness.md#f63-sign-wallet-authorized-transitions-for-the-wm)) and clears freshness
before it sends anything. Each publication gets a fresh nonce, so an attestation collected earlier
cannot answer it. wardd stores the sealed leaf and submits the step. The manager must perform the
predecessor check and the attestation as one operation. Otherwise another writer could win between
the two, and the attestation would describe a head this device did not publish. The returned
attestation must name exactly the device's own step under the publication nonce. The device then
adopts the head and settles the step it signed. A publication attestation is read-only and leaves
the write session in place. Queued changes are flushed one per publication, because batching is
available only on the wallet channel.

**Failure handling.** A conflict answer means the change did not land: the operation fails with a
retry hint and the channel stays up. Any other failure means the change may have landed. The next
sync settles it by link identity ([competing writers](../ward_transitions.md#competing-writers)).

## Pinning and reset from the wallet channel

**Responsibility.** Keep user-facing authority on the wallet channel and give the user a way to
replace wardd.

**Design.** Operations on entries, sync recovery and queue management run on the wallet channel,
under the WARD application role
([participants and channels](../ward-channels.md#wallet-channel)). The service interface
carries only the replica exchanges. The application asks to reset the service binding over the
wallet channel, under the same role, and the user approves on a held confirmation. While this
wallet has unresolved claims, the reset is refused, because only the service that received those
changes can settle them. A forced reset gets its own screen that names the count. The reset closes
any open service link, drops the binding, retires the pin and clears freshness, so the next wardd
proves freshness anew. Nothing stored is discarded.

**Edge case.** The codec transport never records a pin, so a reset there reports that no service
is bound. F9 has to define what reset means without a pin.

> **Conflict:** On the default transport no pin is recorded, so a reset always answers that no
> service is bound. On a service build the reset fails before any check.

## Gaps to close

- **Recovery.** The service channel has no revert, roll-forward or rejoin. Its sync follows the
  chain only. A wardd with incomplete history, or a regressed manager, leaves the device out of
  sync with no recourse on that channel. See [recovering manager history](../ward_roll_forward.md)
  and [recovery and availability](../gaps.md#recovery-and-availability).
- **Catch-up without a manager.** Catch-up from a cached attestation and the persistence option
  exist only on the wallet channel.
- **Batching.** A flush publishes one change at a time.
- **One daemon.** One interface serves one wardd. Moving to another one goes through a reset.

## Verification

Run the emulator with a scripted wardd on the service interface. Check that outcomes match the
wallet channel for reads, writes, sync and flush. An adversarial wardd sends unsolicited messages,
wrong types, oversized frames, slow fragments and silence. Each case must fail the operation closed
without interrupting a wallet workflow or disturbing the wallet channel. Cut power mid-publication
and confirm that the next sync settles the change. Reset with and without unresolved claims, and
bind a different wardd afterwards.

## Related

- [Participants and channels](../ward-channels.md) and the
  [dedicated service channel](../ward-channels.md#dedicated-service-channel)
- [Transitions and sessions](../ward_transitions.md)
- [Recovering manager history](../ward_roll_forward.md)
- [WARD threat model](../threat_model.md) and [security gaps](../gaps.md)
