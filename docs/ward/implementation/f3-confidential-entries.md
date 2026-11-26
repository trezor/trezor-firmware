# F3 Confidential entries

Back to the [task index](index.md).

WARD entries leave the Trezor in two forms: as leaves in the replicated tree that wardd and Evolu
store, and as copies of the device's offline cache that a host backs up. In both forms the host
must hold data it cannot read or forge. The Trezor derives every key it needs from the wallet's
seed and passphrase, so devices of the same wallet agree on them without any exchange, and hidden
wallets never share a key. The wallet root key and the wallet-wide keys stay on the device.

F3.1 defines the derivation tree and the place of application keys in it. F3.2 defines the
authenticated encryption every outgoing entry uses and the order of checks when one comes back. F3.3
lets the user hand one application its own data key without exposing anything else. F3.4 verifies
persistence, restore and key release against these rules. The tree that commits to the ciphertext is
described in [the authenticated tree](../ward-trie.md), and [entry
privacy](../ward_leaf_encryption.md) gives the leaf layout this task builds on.

## F3.1 Derive offline cache encryption keys

**Responsibility.** Provide every wallet-scoped key WARD uses, from one derivation tree, with no
key reachable from another.

**Design.** All keys are SLIP-21 nodes under a single WARD label, below the master node of the
active seed. The seed already includes the passphrase, so each hidden wallet has its own tree. The
wallet-wide keys are:

| Key | Use | Leaves the device |
| --- | --- | --- |
| Path key | HMAC-SHA256 over the canonical identity, giving the 32-byte path an entry is stored at | Never |
| Identity key | Seals the identity: device scope, application namespace and identifier | Never |
| Content key | Seals the entry type, the write counter and the value | Never |
| Transition key | Authenticates transitions, queued intents and retry tokens, each under its own domain tag | Never |
| Signing key | Ed25519 secret whose public key is the wallet's public identifier for the manager | Only the public key |
| Wallet identifier | 16 bytes that name the wallet's records in device storage | Never |

WARD starts with this single global key set, shared by every application of the wallet
([entry privacy](../ward_leaf_encryption.md#keys)). The entry type lives inside the sealed
content, so the path and keys do not depend on it. A retired label is never reused for a new
purpose.

Per-application data keys are envisioned. Each is a SLIP-21 node under an application branch of
the WARD node, labeled with the application's domain. Because each SLIP-21 level hashes its own
label, an application label can never reproduce a global node, and a released application key
reveals nothing about its parent or siblings.

**Invariants.** Every key is derived on demand from the unlocked seed and never stored. Wallet-wide
keys never leave the device. A namespace label is length-checked and refused if it contains bytes
that break canonical encoding.

**Failure handling.** A locked device or a missing seed derives nothing. A request in another
passphrase session derives the other wallet's keys and therefore finds no match.

**Verification.** Known-answer vectors fix every derivation, and the host reference must reproduce
them byte for byte.

## F3.2 Encrypt and decrypt offline cache entries

**Responsibility.** Seal every entry that leaves the device, and never return plaintext from data
that fails authentication.

**Design.** A sealed part is a one-byte scheme identifier, a 12-byte nonce, a 16-byte GCM tag and
the AES-256-GCM ciphertext. The associated data is a one-byte domain followed by the entry's path,
so an identity cannot be opened as content, and neither part opens at another path. A tree leaf has
two independently sealed parts. The sealed content goes into the tree, which hashes it with the
path. The sealed identity is stored beside the leaf. The tree does not commit to it, because the
path already binds the identity. A deletion is an empty content part, while an empty value still
seals to a non-empty part.

Nonces are fresh random bytes for every seal. A nonce derived from the entry and counter would
repeat in a [lost race](../ward_transitions.md#competing-writers), where two devices seal the same
entry at the same counter with different values, and the host keeps both. Nonce reuse under GCM
leaks the XOR of the plaintexts and the authentication subkey. With random 12-byte nonces, the
number of seals per wallet stays far below the collision bound.

On the device, cache records are not sealed by WARD. The storage layer already encrypts each value
under a PIN-derived key with its slot as associated data. A record is named either by its identity
or by a truncated hash keyed by the secret wallet identifier, which cannot be enumerated. A cache
record leaves the device only through a confirmed export. That export is plaintext today. Under
this design it is sealed under the application's cache key with its own domain separator. A
pending change keeps its wallet authentication over the intent, under the device-only transition
key, because a released cache key could otherwise forge an intent.

**Invariants.** A tree leaf is opened only after its proof verifies against the trusted root, as
described in [lookup](../ward_leaf_encryption.md#lookup). A part is checked for
scheme and length before it is hashed or opened. A tag mismatch is an error, never an absent entry.

**Failure handling.** A malformed or modified part aborts the operation before any screen. An
unreadable cache record is reported as unreadable and is never deleted or overwritten without the
user's confirmation.

**Verification.** Known-answer tests use fixed nonces, which exist only for tests. Tamper tests
flip each region of a sealed part, swap domains and swap wallets.

> **Conflict:** The plan says the device encrypts offline cache entries. Today the device relies on
> its storage encryption for local records, and a confirmed export is plaintext, as the [user
> story](../user_story.md#backing-up-local-work) says.

## F3.3 Release application keys on demand

**Responsibility.** Give one application the data key for its own entries, after the user confirms
that application on the Trezor, so it can read its leaf contents without the device. Key layout and
release follow [entry privacy](../ward_leaf_encryption.md#keys).

**Design.** WARD starts with one global key set: separate path, identity and data keys shared by
all applications. Releasing a global key would expose every application, so the device refuses any
release while only the global set exists. With per-application keys, each application has its own
data key, derived from the seed under the application's domain. The domain is the one the WARD
service assigns to the caller, never a name the caller picks. On the paired Trezor Host Protocol,
only the host holding the [WARD application role](../ward-channels.md#wallet-channel) may ask.

The confirmation is a held screen that names the application. It states that the application will
be able to read its entries in the replica, now and in the future, and that the release cannot be
withdrawn. The key comes from the seed, so revoking it would mean re-keying that application.

**Invariants.** The device never releases a global key, another application's key, or any key
that authorizes changes. A released data key reads that application's contents and can also seal
content for it. Such content is still rejected, because only the device produces the roots it
trusts ([F2.2](f2-authenticated-entries.md#f22-implement-identity-and-content-authentication)).
The path key is global and never released. Listing names needs the application's identity key; the
path in the identity's tag lets the holder check each identity without the path key.

**Failure handling.** A locked device, a missing role or a declined screen returns nothing and
changes no state. Release is stateless, so an interruption loses only the reply.

**Verification.** Device tests cover approval, refusal under the global key set, refusal of a host
without the role and a declined screen. A cross-application test checks that a released key opens
its own application's leaves and fails on another's.

**Open questions.** Whether the application's identity key is released with its data key, so that
the holder can list names as well as read values.

> **Conflict:** [Entry privacy](../ward_leaf_encryption.md#keys) makes only the data key
> per-application, but its sealing uses a per-application identity key too. The path key is global.
> No key release exists today.

## F3.4 Test encrypted cache persistence and restore

**Responsibility.** Show that confidentiality holds across restart, export, restore and key
release, and that no failure path leaks plaintext or loses records.

**Design.** Tests run in three layers. Unit vectors shared with the host reference fix the key
derivations, the identity and content encodings, and sealed parts under fixed nonces. Emulator
tests drive the device through the wallet channel. Device tests confirm the screens.

**Coverage.** Persistence: cache records survive a restart and a passphrase switch, stay
invisible to other wallets, and an unreadable record is reported but never silently removed.
Export and restore: a confirmed export restores on another device of the same wallet. It fails in
another wallet, with a different namespace, or after any byte of the ciphertext, tag, nonce or
intent authentication changes. A restore is verified before the value reaches the screen. Leaf
sealing: two seals of the same plaintext differ, a sealed identity cannot be opened as content,
and a leaf that fails its proof is never decrypted. Key release: an approved release equals the
host reference's derivation for that application. A refused, declined or locked request returns
nothing, and a released key opens no other application's leaves.

**Invariants checked.** No test path returns plaintext from data that failed authentication, and
stored state is unchanged after every rejected restore or release.

**Verification.** The [verification coverage](../ward_testing.md) and
[adversarial checks](../ward_adversarial_testing.md) pages list the shared environments. The
results feed the confidentiality rows of the
[threat model](../threat_model.md#what-each-party-learns).

## Related

- [Entry privacy](../ward_leaf_encryption.md)
- [The authenticated tree](../ward-trie.md)
- [Participants and channels](../ward-channels.md)
- [Threat model](../threat_model.md)
- [Security gaps: access and display](../gaps.md#access-and-display)
- [Backing up local work](../user_story.md#backing-up-local-work)
