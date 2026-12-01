# H1 wardd and host adapter

**Depends on:** nothing.

wardd, the local WARD service, holds all host-side WARD logic: the local Evolu store, the WARD
Manager client and the order of every exchange with the Trezor. On the
[wallet channel](../ward-channels.md#wallet-channel) only the wallet application holds the device
session, so wardd reaches the device only through a forwarding adapter on that session. The
application lends the session and forwards messages but decides nothing about WARD. The device
trusts neither party; their mistakes make entries unavailable but cannot corrupt device state.

- **Borrowed session.** The adapter never opens or releases a session. A sync and its flush share
  one session, because the device keeps sync state per session. User prompts stay with the host;
  WARD pulls go back to wardd.
- **Strict pairing.** One operation per wallet at a time, one outstanding device request per
  client request. An unexpected, mistyped, duplicate or late reply fails the request and closes the
  connection.
- **One allow-list.** Only allow-listed WARD messages reach the device.
- **Credential isolation.** The Evolu node secret stays in the wallet application; wardd gets only
  a derived store credential over loopback, after origin, pairing-token and version checks.
- **Degradation.** Without wardd or the adapter, WARD reports unavailable and the wallet still works.

H1 is split by repository. **H1.S** is the Suite side: wardd itself and the TypeScript client in
Connect. **H1.F** is the firmware-repository side: the Rust, Python and Java clients for host
applications outside Suite, and their wallet integrations. Each client implements the same relay
contract (`packages/ward-core/relay.md` in trezor-suite, version 1) natively, with one allow-list
and its own test stub; each also runs against a real wardd when `WARDD_SUITE_DIR` names a Suite
checkout. The [dedicated service channel](f11-service-channel.md) is out of scope, but H1.S.1's
lifecycle rules apply to it.

```mermaid
flowchart LR
    subgraph Wallets["Wallet applications (own the device session)"]
        Connect["Connect<br/>in Suite"]
        HWI["HWI / Jade host library"]
        Liana["Liana"]
    end
    Adapter["WARD client<br/>one allow-list<br/>TypeScript (H1.S.2) / Rust, Python, Java (H1.F)"]
    wardd["wardd<br/>routing, conversations,<br/>store, WM client"]
    Trezor["Trezor"]

    Connect -->|"lends session"| Adapter
    HWI -->|"lends session"| Adapter
    Liana -->|"lends session"| Adapter
    Adapter <-->|"loopback: token, origin,<br/>version, store credential"| wardd
    Adapter <-->|"allow-listed WARD messages<br/>on the borrowed session"| Trezor
```

One conversation, as the adapter carries it. wardd decides every step; the adapter only forwards
and the wallet keeps PIN, passphrase and button prompts.

```mermaid
sequenceDiagram
    participant W as Wallet session
    participant A as WARD adapter
    participant D as wardd
    participant T as Trezor
    W->>A: sync (borrowed session)
    A->>D: request #n: sync
    loop until wardd sends the result
        D->>A: device request under #n
        A->>T: forward (allow-listed only)
        T-->>A: reply or WARD pull
        A->>D: answer under #n
    end
    D-->>A: result or error for #n
    A-->>W: outcome
```

## H1.S Suite side (trezor-suite)

### H1.S.1 Implement wardd request routing and conversation lifecycle

wardd listens on loopback for allowed origins. wardd and the client each prove the pairing token
with an HMAC over two fresh nonces, wardd first, and agree on the protocol version; the token never
crosses the socket. The client then opens one wallet's store with its public identifier and store
credential; a store already open is handed only to the same credential. Each request carries a
client-chosen number and is either local (status, a single-entry proof for a host driving its own
device call, storing and publishing a write result) or a conversation (sync, catch-up, flush), in
which wardd sends device requests under that number, device pulls are ordinary answers, and one
result or error ends it.

Each request starts from a fresh rebuild of the local store; requests for one wallet are
serialized; answers are type-checked against the expected step; a write is stored before it is
published, so the manager never advances to a head no host holds. Per-reply and per-conversation
deadlines bound a stalled client: on expiry, or on a reused active number, wardd fails the request
and closes the connection. A disconnect cancels pending device requests and releases the wallet.
An unreachable manager is its own error, and the device keeps its head.

Code: `packages/wardd` (`server.ts`, `service.ts`) and the contract in `packages/ward-core`
(`relay.ts`, `relay.md`). Not built yet: a deadline for a client that never completes the
handshake, a frame-size limit, and the client-side check of the version wardd answers with.

### H1.S.2 Add the TypeScript client and Connect integration

A TypeScript client in Connect (`connect-core/src/ward`): the handshake, the conversation loop
answering every device request exactly once, and Connect's normalization of absent fields, which
its decoder returns as nulls and empty objects. The `wardRelay*` methods lend the device for
one conversation; for ordinary entry calls, a provider answers pulls from wardd and rebuilds the
cumulative set of staged changes for a batch.

Connect forwards only allow-listed WARD requests; anything else is refused before it reaches the
device. The method needs the management permission, plus the public-key permission to fetch the
Evolu node, from which the store credential is derived locally. The caller chooses the wardd
endpoint, which must be on loopback and must prove the pairing token before it receives the store
credential; the allow-list bounds what a malicious endpoint can make the device do. A failed
connection fails WARD calls only.

## H1.F Firmware-repository side (trezor-firmware)

### H1.F.1 Build the Rust client

`rust/ward-relay`: an async client on tokio. The host implements a device pipe on its own session
(prompts handled as usual, WARD pulls returned unanswered); the client runs the conversation loop.
Messages are a name plus a JSON body, so the crate needs no WARD definitions; the optional `codec`
feature encodes them for codec-v1 framing from the firmware's own `.proto` files.

Every device request gets exactly one reply; pipe errors return as failures. A lost socket fails
the call, and the next sync replaces any open round on the device. A version mismatch or a wardd
that cannot prove the token is refused at the handshake. The allow-list must cover every exchange
wardd drives; catch-up and roll-forward are not on it yet.

### H1.F.2 Add the Python client and Jade host integration

`trezorlib.ward_relay`: a synchronous pure-Python client (a minimal WebSocket, no dependencies)
with open, sync, flush, catch-up, status, an entry provider for pulling calls, and applying a write
result. The pipe is a callable on the caller's session; pipe exceptions become failure replies; one
exception type carries the error code.

For Jade's host library, the glue is one pipe function mapping a message name and body onto Jade's
RPC through its session, plus open after unlock, sync and flush. Not built yet.

### H1.F.3 Add the Java client (Lark)

`java/ward-relay`: a blocking client on the JDK's WebSocket, with its own JSON-to-protobuf mapping
for hosts that frame messages themselves. Same contract, handshake and pipe rules as H1.F.1; its
allow-list also lacks catch-up and roll-forward. The Lark integration itself is not built yet.

### H1.F.4 Connect the Rust client to Liana host sessions

Contribute a Trezor backend to Liana's Rust hardware-wallet library, then run the H1.F.1 client
natively on Liana's async runtime with three pieces of glue: a pipe on the backend's session that
returns pulls unanswered; a hook routing pulls in ordinary entry calls to the client's entry
provider; and open on wallet open, sync and flush on Liana's session. Liana keeps the session and
every prompt, and the client never blocks its runtime. A locked or disconnected device fails the
request; an unreachable wardd disables WARD features only. Not built yet.

## Open questions

- **Store access.** Decided: the pairing token alone does not let a second client use a store
  another client opened; it must present the same store credential (H1.S.1).
- **Jade.** Is WARD support in Jade firmware in scope?
- **Liana transport.** Must the Liana backend support the paired host channel newer Trezors need?

## Related

- [Sessions](../ward_transitions.md#sessions) and
  [competing writers](../ward_transitions.md#competing-writers)
- [What each party learns](../threat_model.md#what-each-party-learns)
- [Access and display](../gaps.md#access-and-display)
