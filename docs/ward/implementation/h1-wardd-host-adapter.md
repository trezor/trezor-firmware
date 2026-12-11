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
  a derived store credential over its unix socket, after pairing-token and version checks.
- **Local only.** wardd listens on a unix domain socket in a directory only the user can enter (a
  named pipe on Windows), so no web page and no other user can reach it.
- **Degradation.** Without wardd or the adapter, WARD reports unavailable and the wallet still works.

H1 is split by repository. **H1.S** is the Suite side: wardd itself and the TypeScript client in
Connect. **H1.F** is the firmware-repository side: the Rust and Python clients for host
applications outside Suite, and their wallet integrations. Each client implements the same relay
contract (`packages/ward-core/relay.md` in trezor-suite, version 1) natively, with one allow-list
and its own test stub; each also runs against a real wardd when `WARDD_SUITE_DIR` names a Suite
checkout. 

```mermaid
flowchart LR
    subgraph Wallets["Wallet applications (own the device session)"]
        Connect["Connect<br/>in Suite"]
        HWI["HWI host library"]
        Liana["Liana"]
    end
    Adapter["WARD client<br/>one allow-list<br/>TypeScript (H1.S.2) / Rust, Python (H1.F)"]
    wardd["wardd<br/>routing, conversations,<br/>store, WM client"]
    Trezor["Trezor"]

    Connect -->|"lends session"| Adapter
    HWI -->|"lends session"| Adapter
    Liana -->|"lends session"| Adapter
    Adapter <-->|"unix socket: token,<br/>version, store credential"| wardd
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

wardd listens on a unix domain socket, by default `~/.trezor-ward/wardd.sock` in a directory only
the user can enter (on Windows a named pipe), one JSON frame per line. It refuses a socket
directory open to others and never takes over a running wardd's socket. No web page can reach
it, so the browser-origin check of earlier versions is gone. wardd and the client each prove the pairing token
with an HMAC over two fresh nonces, wardd first, and agree on the protocol version; the token never
crosses the socket. The client then opens one wallet's store with its store credential, naming the
wallet by its public identifier or leaving wardd to ask the device for it (`WardSync`, a device
request like any other); a store already open is handed only to the same credential. Each request
carries a client-chosen number and is either local (status, a single-entry proof for a host driving
its own device call, storing and publishing a write result) or a conversation (opening a store
without an identifier, sync, catch-up, flush), in which wardd sends device requests under that
number, device pulls are ordinary answers, and one result or error ends it.

Each request starts from a fresh rebuild of the local store; requests for one wallet are
serialized; answers are type-checked against the expected step; a write is stored before it is
published, so the manager never advances to a head no host holds. Per-reply and per-conversation
deadlines bound a stalled client: on expiry, or on a reused active number, wardd fails the request
and closes the connection. A disconnect cancels pending device requests and releases the wallet.
An unreachable manager is its own error, and the device keeps its head.


### H1.S.2 Add the TypeScript client and Connect integration

A TypeScript client in Connect (`connect-core/src/ward`): the handshake, the conversation loop
answering every device request exactly once, and Connect's normalization of absent fields, which
its decoder returns as nulls and empty objects. The `wardRelay*` methods lend the device for
one conversation; for ordinary entry calls, a provider answers pulls from wardd and rebuilds the
cumulative set of staged changes for a batch.

Connect forwards only allow-listed WARD requests; anything else is refused before it reaches the
device. The method needs the management permission, plus the public-key permission to fetch the
Evolu node, from which the store credential is derived locally. The caller chooses wardd's
socket, which must prove the pairing token before it receives the store credential; the allow-list
bounds what a malicious endpoint can make the device do. Only Connect in a native app (Node)
reaches wardd: in a browser or on mobile the WARD relay is unavailable. A failed connection fails
WARD calls only.

## H1.F Firmware-repository side (trezor-firmware)

### H1.F.1 Build the Rust client

The host implements a device pipe on its own session
(prompts handled as usual, WARD pulls returned unanswered); the client runs the conversation loop.

Every device request gets exactly one reply; pipe errors return as failures. A lost socket fails
the call, and the next sync replaces any open round on the device. A version mismatch or a wardd
that cannot prove the token is refused at the handshake. The allow-list is per relay method: each
method may put on the device only the messages its own conversation sends, the replies to the
device's pulls (`WardEntryAck`, `WardChainLinkAck`) included. Every method that syncs (sync, flush,
applying a write result) may send `WardSync`, `WardVerifyChain`, `WardRollForward` and
`WardCatchUp` (the MVP's sync); catch-up only `WardCatchUp`; flush also `WardFlushQueue`; opening a
store only `WardSync`; a revert `WardSync`, `WardRollback`, `WardVerifyChain` and
`WardRollForward`. A `WardVerifyChain` with `fork_counter` is a rejoin, which discards the device's
changes above the fork: only a sync the caller asked to rejoin may send one. Anything else is
answered as a failure without reaching the device. The Python, Rust and Connect relays hold the
same table, and each pins it in a test. The Rust client runs sync and flush; catch-up is not a
call of its own yet.

### H1.F.2 Add the Python client [Post-MVP]

`trezorlib.ward_relay`: a synchronous pure-Python client (a unix socket, no dependencies)
with open, sync, flush, catch-up, status, an entry provider for pulling calls, and applying a write
result. The pipe is a callable on the caller's session; pipe exceptions become failure replies; one
exception type carries the error code.

### H1.F.4 Connect the Rust client to Liana host sessions [Post-MVP?]

Contribute a Trezor backend to Liana's Rust hardware-wallet library, then run the H1.F.1 client
natively on Liana's async runtime with three pieces of glue: a pipe on the backend's session that
returns pulls unanswered; a hook routing pulls in ordinary entry calls to the client's entry
provider; and open on wallet open, sync and flush on Liana's session. Liana keeps the session and
every prompt, and the client never blocks its runtime. A locked or disconnected device fails the
request; an unreachable wardd disables WARD features only. 

## Related

- [Sessions](../ward_transitions.md#sessions) and
  [competing writers](../ward_transitions.md#competing-writers)
- [What each party learns](../threat_model.md#what-each-party-learns)
- [Access and display](../gaps.md#1-access-ipc-and-on-device-display)
