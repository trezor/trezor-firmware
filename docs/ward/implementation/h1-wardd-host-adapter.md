## High-level design

**`wardd`** centralizes all host-side WARD logic—the local Evolu store, WARD Manager client, and
Trezor exchange sequencing—while external wallet applications retain exclusive ownership of the
device session. Because the Trezor only answers on the wallet channel, the host application acts as
an untrusted message-forwarding pipe that lends its active session without interpreting WARD
semantics. **H1** defines `wardd`'s conversation router and replaces three drifting client
implementations (Connect, Python, standalone Rust) with a **single shared, I/O-free Rust forwarding
adapter** bound to Python, TypeScript/WASM, and native Rust wallet hosts.

### Core invariants & session boundary

- **Borrowed session ownership:** The adapter never opens, acquires, or releases a device session;
  it borrows the caller's session per request ([H1.2](#h12-build-the-shared-rust-forwarding-adapter)).
  A `sync` and its subsequent `flush` must share the same session because firmware tracks sync
  state per session. Standard UI prompts (button, PIN, passphrase) stay inside the host's pipe,
  while WARD pulls return unanswered to `wardd`.
- **Strict request-reply pairing & serialization:** `wardd` runs one operation per wallet at a time
  from a freshly rebuilt local store, allowing at most one outstanding device request per
  client-chosen request number ([H1.1](#h11-implement-wardd-request-routing-and-conversation-lifecycle)).
  Unexpected replies, wrong reply types, reused active request numbers, or expired per-reply/overall
  deadlines fail the call and close the socket so late replies never bleed into later conversations.
- **Unified allow-list & credential isolation:** Only message types on the shared adapter's
  allow-list (including `catch-up` and `roll-forward`) ever reach the device—closing Connect's
  current unrestricted forwarding gap and Rust's missing operations ([H1.2](#h12-build-the-shared-rust-forwarding-adapter), [H1.4](#h14-add-typescript-bindings-and-connect-integration)).
  The Evolu node secret never leaves the host process; `wardd` receives only the derived store
  credential over loopback (restricted to allowed origins, pairing token, and compatible protocol
  version).
- **Graceful non-WARD degradation:** If `wardd` is unreachable or a native/WASM binding is
  unavailable, WARD features report unavailable while non-WARD wallet operations continue
  unaffected ([H1.3](#h13-add-python-bindings-and-jade-host-integration), [H1.4](#h14-add-typescript-bindings-and-connect-integration), [H1.5](#h15-connect-the-adapter-to-liana-host-sessions)).

### Architecture & host integration summary

`wardd` serves **local requests** (status, single-entry proof pulls, store-and-publish write
results) and multi-step **conversations** (`sync`, `catch-up`, `flush`). Around it, the shared
I/O-free Rust state machine (`wardd frame -> send to device | send to wardd | finish`) drives thin
language and wallet bindings verified against a single recorded conversation corpus:

| Component / Target | Current State | Target Design & Host Glue |
| --- | --- | --- |
| **`wardd` Router** ([H1.1](#h11-implement-wardd-request-routing-and-conversation-lifecycle)) | **Built** (fault tests pending) | Loopback server; checks origin, pairing token, version, and derived store credential; enforces store-before-publish and conversation deadlines. |
| **Shared Rust Core** ([H1.2](#h12-build-the-shared-rust-forwarding-adapter)) | Standalone async client (omits `catch-up` / `roll-forward`) | **To build:** I/O-free state machine + unified allow-list + optional raw-frame codec; takes host device pipe and socket. |
| **Python & Jade** ([H1.3](#h13-add-python-bindings-and-jade-host-integration)) | Pure-Python client (no native deps) | **To build:** Native Rust extension (releases GIL while awaiting `wardd`) + single RPC-mapping pipe function in Jade (`open -> sync -> flush`). |
| **TypeScript & Connect** ([H1.4](#h14-add-typescript-bindings-and-connect-integration)) | Custom TS client (no allow-list; null/empty normalizer) | **To build:** WASM build + platform socket driver for browser/ext/Node/mobile; retains Connect codec normalizer and enforces allow-list + permissions. |
| **Rust & Liana** ([H1.5](#h15-connect-the-adapter-to-liana-host-sessions)) | Not built (no Trezor backend in Liana's HW lib) | **To build:** Contribute Trezor backend first, then attach native async adapter driver, pull-provider hook, and `open/sync/flush` calls. |

### Implementation deltas & open questions

- **Built vs. remaining:** `wardd` routing ([H1.1](#h11-implement-wardd-request-routing-and-conversation-lifecycle))
  and bespoke clients in Python, Connect, and Rust exist today, but have drifted in allow-lists and
  error handling. Remaining work extracts the I/O-free Rust core, builds the shared replay corpus
  and fault-injection tests (out-of-order/duplicate/late replies, step-by-step disconnects), wraps
  Python/WASM bindings, and adds Liana's Trezor backend.
- **Open decisions:**
  1. **Store access control ([H1.1](#h11-implement-wardd-request-routing-and-conversation-lifecycle)):**
     Whether holding the pairing token alone should let a second client use an already-opened
     wallet store without presenting its WARD store credential.
  2. **Packaging & fallbacks ([H1.3](#h13-add-python-bindings-and-jade-host-integration), [H1.4](#h14-add-typescript-bindings-and-connect-integration)):**
     Whether to keep the pure-Python client as a zero-dependency fallback and whether WASM fits
     Connect's CSP and bundle size budget (vs. corpus-verified TypeScript).
  3. **Hardware & channel prerequisites ([H1.3](#h13-add-python-bindings-and-jade-host-integration), [H1.5](#h15-connect-the-adapter-to-liana-host-sessions)):**
     Whether Jade firmware WARD support is in scope, and whether the contributed Liana Trezor
     backend supports the THP paired channel required by newer devices.


     

# H1 wardd and host adapter

**Depends on:** nothing.

wardd, the local service, holds all host-side WARD logic: the local store, the manager client and the
order of every exchange with the Trezor. On the [wallet channel](../ward-channels.md#wallet-channel)
the device can only answer, and only the wallet application holds its session. Every exchange
between the device and wardd therefore crosses the application. The application lends its session
and forwards messages, and it decides nothing about WARD. The device trusts neither the
application nor wardd. Both still have to forward and order messages correctly, or the wallet's
entries become unavailable.

H1.1 makes wardd the single router and fixes the lifecycle of a conversation. Today, three
forwarding clients restate the same contract: one in Connect, one in the Python host library and a
standalone Rust client. They have already drifted apart. H1.2 replaces them with one shared Rust
adapter. H1.3 and H1.4 expose it to Python and TypeScript hosts. H1.3 and H1.5 attach it to two
external wallets with minimal glue. The [dedicated service channel](f9-service-channel.md) is out
of scope, but the lifecycle rules of H1.1 apply to it as well.

## H1.1 Implement wardd request routing and conversation lifecycle

**Responsibility.** Admit clients, select a wallet's local store, run each request locally or as a
conversation with the device, and pair every device request with exactly one reply.

**Design.** This part is built. wardd listens on loopback and admits only allowed browser
origins. A client first presents the pairing token and a compatible protocol version, then opens
one wallet's store with the wallet's public identifier and a credential derived from its Evolu
node. Each request carries a number the client chooses, and comes in one of two kinds:

- **Local requests** need no device: status, one entry answer for a host that drives its own device
  call, and storing and publishing a write result.
- **Conversations** are sync, catch-up and flush. wardd sends device requests under the request's
  number, and the client returns each answer under the same number. A pull from the device is an
  ordinary answer, and wardd replies with the next device request. One result or error ends it.

Each connection maps request numbers to the single device request awaiting a reply. Requests for
one wallet run one at a time, and each starts from a fresh rebuild of the local store.

**Invariants.** At most one device request is outstanding per request. wardd refuses a reply that
no request awaits and closes the connection when a client reuses an active number. It checks the
kind of each answer against the step it expects. It stores a write before publishing it, so the
manager never advances to a head that no host holds.

**Failure handling.** A per-reply deadline and a conversation deadline bound a stalled client. On
expiry, wardd fails the request and closes the connection, so a late reply cannot answer a later
conversation. A disconnect cancels pending device requests and releases the wallet. A device
refusal ends the conversation. An unreachable manager has its own error, and the device keeps its
last head.

**Verification.** A scripted fake device covers sync, flush and refusals. Not built yet: replies
out of order, duplicate numbers, late replies after expiry and a disconnect at every step. Each
case must release the wallet and change the local store only by completed appends.

**Open questions.** A client with the pairing token can use a store another client opened without
presenting the WARD store credential. Should the token alone grant that access?

## H1.2 Build the shared Rust forwarding adapter

**Responsibility.** Provide one client implementation of the forwarding contract, so the
allow-list, failure mapping and credential derivation cannot drift between hosts.

**Design.** A Rust client exists. It runs its own asynchronous socket, derives the credential and
enforces an allow-list. It is not yet shared. Its allow-list omits catch-up and roll-forward, so a
Rust host cannot catch up, and a sync that needs roll-forward fails. The Python allow-list includes
both. Connect has none.

Not built yet: the adapter becomes an I/O-free core with thin drivers. Given frames from wardd, the
core emits one action at a time: send a message to the device, send a frame to wardd, or finish
with a result. It holds only the next request number, the active request and the allow-list.
Messages are named, with a JSON body, so the core needs no WARD definitions. The host supplies two
things:

- **A device pipe** on its existing session. The pipe handles button, PIN and passphrase requests
  as the host always does, and it returns WARD pulls unanswered.
- **A socket**, or the core's own socket where the host has none.

An optional codec encodes messages by name, for transports that move raw frames only.

**Invariants.** The adapter never opens, acquires or releases a device session. It borrows the
caller's session for one request. A sync and the flush that follows it must share that session,
because the device keeps its sync state per session. Every device request gets exactly one reply,
and a pipe error goes back as a failure. A request outside the allow-list never reaches the device.
The Evolu node never leaves the host process.

**Failure handling.** If the socket is lost mid-conversation, the caller gets an error. Any open
sync round on the device is replaced by the next sync. A version mismatch is refused at the
handshake.

**Verification.** A corpus of recorded conversations drives the core. Every binding replays the
same corpus. A second suite runs the core against a real wardd and an emulator.

> **Conflict:** The Rust client cannot forward catch-up or roll-forward, while the Python client
> can. Connect forwards any message wardd asks for, with no allow-list.

## H1.3 Add Python bindings and Jade host integration

**Responsibility.** Expose the shared adapter to Python and use it in Jade's host library with
minimal integration code.

**Design.** Not built yet. Today the Python host library has its own client, written so that the
library takes no new dependency. A native extension module would wrap the core behind the same
synchronous operations that client offers: open a store, sync, flush, catch up, status, an entry
provider for calls that pull, and applying a write result. The device pipe is a Python callable on
the caller's session. Errors surface as one exception type that carries the contract's error code.

The Jade host library already holds a device session object. The glue is one pipe function. It
sends a named message through that session's request call and returns the answer. On top of the
pipe come three calls: open the store after unlock, then sync, then flush. Jade's transport is an
RPC with its own encoding, so the pipe maps message names and bodies onto it. Nothing else in the
library changes.

**Invariants.** The binding releases the interpreter lock while it waits on wardd. It takes the
lock back only to run the pipe. A Python exception raised inside the pipe becomes a failure reply.

**Failure handling.** If no native build exists for the platform, WARD is reported as unavailable.
Wallet functions that do not need WARD continue to work.

**Verification.** Python runs the shared corpus. The development stack's scripted session switches
from the pure-Python client to the binding and must pass unchanged.

**Open questions.** Should the pure-Python client stay as a fallback, given the native dependency?
The adapter forwards WARD messages, so a Jade device must implement WARD. Is Jade firmware support
in scope?

> **Conflict:** The plan binds Python to the Rust adapter. Today's Python client is pure Python with
> no native dependency. Whether Jade firmware must implement WARD is not stated.

## H1.4 Add TypeScript bindings and Connect integration

**Responsibility.** Expose the adapter to TypeScript and forward WARD exchanges through Connect's
existing session.

**Design.** Connect's side is built, with its own client. A forwarding method lends the device for
one conversation. It uses a session call that handles user interaction as usual and returns WARD
pulls unanswered. For ordinary entry calls, a provider answers pulls from wardd. It rebuilds the
cumulative set of staged changes for a batch: a pull without a staged change starts a new set. A
helper normalizes absent fields in both directions, because Connect's decoder returns absent
fields as nulls and empty nested objects.

Not built yet: the core compiles to WebAssembly. A small driver uses the platform's socket, which
lets one build serve the browser, extension, Node and mobile environments. The normalization
stays in Connect's driver because it compensates for Connect's own codec.

**Invariants.** Connect forwards only requests on the allow-list. Today it forwards whatever wardd
names, a weakness that the relay notes record. The forwarding method needs the management
permission, plus the public-key permission when it fetches the Evolu node.

**Failure handling.** If the module fails to load, the WARD call fails with a clear error, and
calls outside WARD are unaffected. Connect lets the caller choose the wardd endpoint, so that
endpoint receives the WARD store credential and device requests. The allow-list limits what it can
make the device do.

**Verification.** The existing tests for Connect's forwarding method and client run against the
binding. The shared corpus and an end-to-end run with an emulator and wardd complete the checks.

**Open questions.** Does WebAssembly fit Connect's content security policy and bundle budget, or
should Connect keep a TypeScript client that is checked against the corpus?

**Status.** Related work on `jjanku/ward/trie`: the trie crate builds and passes its tests in
WebAssembly, so the TypeScript host could use the same prover instead of its own trie. The adapter
itself is not addressed.

## H1.5 Connect the adapter to Liana host sessions

**Responsibility.** Attach the shared adapter to Liana's existing device session with minimal
integration code.

**Design.** Not built yet. Liana reaches hardware wallets through a Rust device-interface library.
The adapter's notes record that this library has no Trezor backend, so a backend has to be
contributed first. The adapter then runs natively with its asynchronous driver. The glue has
three parts:

- a pipe on the backend's session that sends a named message, or a raw type and bytes through
  the codec, and returns the answer with pulls unanswered,
- a hook that routes pulls during ordinary entry calls to the adapter's entry provider,
- calls to open the store when the wallet is opened, and to sync and flush on the session Liana
  already holds.

**Invariants.** Liana keeps ownership of the session and of every user prompt. The adapter runs
inside Liana's existing asynchronous runtime and never blocks it.

**Failure handling.** A locked or disconnected device fails the request, and the next request
reopens it. An unreachable wardd disables WARD features, and the wallet keeps working.

**Verification.** The shared corpus runs through the backend's pipe. An emulator run checks a sync
and a flush end to end.

**Open questions.** Newer devices need the host's paired channel. Does the contributed backend
provide it?

> **Conflict:** The device library Liana uses has no Trezor backend today, so attaching the adapter
> first needs one.

## Related

- [Participants and channels](../ward-channels.md)
- [From approval to adoption](../ward_transitions.md#from-approval-to-adoption),
  [sessions](../ward_transitions.md#sessions) and
  [competing writers](../ward_transitions.md#competing-writers)
- [Recovering manager history](../ward_roll_forward.md)
- [What each party learns](../threat_model.md#what-each-party-learns)
- [Access and display](../gaps.md#access-and-display) and
  [recovery and availability](../gaps.md#recovery-and-availability)
