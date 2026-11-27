# F3 Confidential entries

WARD entries leave the Trezor in two forms: as leaves in the replicated tree that wardd and Evolu
store, and as copies of the device's offline cache that a host backs up. In both forms the host
must hold data it cannot read or forge. The Trezor derives every key from the wallet's seed and
passphrase, so devices of the same wallet agree on them without any exchange, and hidden wallets
never share a key. Keys, leaf layout and sealing follow [entry privacy](../ward_leaf_encryption.md).

F3.1 defines the keys and the place of per-application keys among them. F3.2 defines the sealing
every outgoing part uses and how the offline cache is protected. F3.3 lets the user hand one
application its own data key without exposing anything else. F3.4 verifies persistence, restore
and key release against these rules.

## F3.1 Derive offline cache encryption keys

**Responsibility.** Provide every wallet-scoped key WARD uses, with no key reachable from another.

**Design.** WARD starts with one global key set ([keys](../ward_leaf_encryption.md#keys)):

```
K_x = SLIP21(seed, ["ward", "K_x"])    for K_x in K_path, K_ident, K_data
```

| Key | Lets its holder | Leaves the device |
| --- | --- | --- |
| `K_path` | Compute the `entry_key` of an identifier it knows | Never |
| `K_ident` | Read `leaf_identity` | Never under the global key set |
| `K_data` | Read `leaf_content` | Never under the global key set |

The three keys stay distinct, so each remains a separate capability. The seed includes the
passphrase, so each hidden wallet has its own keys. `entry_type` lives inside `leaf_content`, so
the path and keys do not depend on it.

Per-application data keys are envisioned:

```
K_data(app) = SLIP21(seed, ["ward", "app", app_id, "K_data"])
```

`app_id` is the domain the WARD service assigns to the caller. Each SLIP-21 level hashes its own
label, so an application label can never reproduce a global node, and a released application key
reveals nothing about its parent or its siblings. `K_path` stays global: applications already get
separate paths because `app_id` is part of `leaf_identity`.

Outside the leaf design, the device also derives keys that authorize changes: the key that
authenticates transitions, queued intents and retry tokens, and the Ed25519 key whose public key
is the wallet's identifier towards the manager. Only that public key ever leaves the device. A
retired derivation label is never reused for a new purpose.

**Invariants.** Every key is derived on demand from the unlocked seed and never stored. An
`app_id` is length-checked and refused if it breaks the canonical encoding.

**Failure handling.** A locked device derives nothing. A request in another passphrase session
derives the other wallet's keys and therefore finds no match.

**Verification.** Known-answer vectors fix every derivation, and the host reference reproduces
them byte for byte.

## F3.2 Encrypt and decrypt offline cache entries

**Responsibility.** Seal every part that leaves the device, and never return plaintext from data
that fails authentication.

**Design.** A sealed part is `0x01 || nonce || tag || ct`: the AES-256-GCM scheme byte, a 12-byte
random nonce, the 16-byte tag and the ciphertext. The associated data is `domain || entry_key`, so
neither part opens at another path ([sealing](../ward_leaf_encryption.md#sealing)).
`sealed_content` is `leaf_content` under `K_data`, domain 0x02, and the tree commits to it.
`sealed_identity` is `leaf_identity` under `K_ident`, domain 0x04, stored beside the leaf. Every
domain and hash prefix byte is distinct; the domain byte is redundant while `K_data` and `K_ident`
are different keys. An empty
`sealed_content` is a deletion; an empty value still seals to a non-empty part.

The nonce is fresh for every seal and never derived from the leaf, because a rollback or a second
device can write the same `(entry_key, C_leaf)` again. A repeated nonce under GCM would leak the
XOR of the plaintexts and the authentication subkey. With random 12-byte nonces, the number of
seals per wallet stays far below the collision bound.

On the device, offline cache records are not sealed by WARD. The storage layer encrypts each value
under a PIN-derived key with its slot as associated data. A record leaves the device only through
a confirmed export, which is plaintext ([backing up local work](../user_story.md#backing-up-local-work)).
A pending change keeps its wallet authentication over the intent under a device-only key, so a
restore can be verified.

**Invariants.** A tree part is opened only after its proof verifies against the trusted root
([lookup](../ward_leaf_encryption.md#lookup)). A part is checked for its scheme byte and length
before it is hashed or opened. A tag failure is an error, never an absent entry.

**Failure handling.** A malformed or modified part aborts the operation before any screen. An
unreadable cache record is reported as unreadable and is never deleted or overwritten without the
user's confirmation.

**Verification.** Known-answer tests use fixed nonces, which exist only for tests. Tamper tests flip
each region of a sealed part, swap domains, open at another `entry_key` and swap wallets.

> **Conflict:** The plan says the device encrypts offline cache entries. The device relies on its
> storage encryption for local records, and a confirmed export stays plaintext, as the [user
> story](../user_story.md#backing-up-local-work) says.

## F3.3 Release application keys on demand

**Responsibility.** Give one application its `K_data(app)`, after the user confirms that application
on the Trezor, so it can read its `leaf_content` without the device
([keys](../ward_leaf_encryption.md#keys)).

**Design.** Under the global key set, releasing a key would expose every application, so the device
refuses any release. With per-application keys, it releases `K_data(app)` for the caller's `app_id`
only. On the paired Trezor Host Protocol, only the host holding the
[WARD application role](../ward-channels.md#wallet-channel) may ask.

The confirmation is a held screen that names the application. It states that the application will
be able to read its entries in the local store, now and in the future, and that the release cannot be
withdrawn. The key comes from the seed, so revoking it would mean re-keying that application.

**Invariants.** The device never releases `K_path`, a global key, another application's key or any
key that authorizes changes. The holder walks the verified trie as in
[listing and restore](../ward_leaf_encryption.md#listing-and-restore): a leaf whose
`sealed_content` fails to open under its key is another application's and is skipped. The holder
can also seal content for its application; such content is still rejected, because only the device
produces the roots it trusts
([F2.2](f2-authenticated-entries.md#f22-implement-identity-and-content-authentication)). Listing
names needs `K_ident(app)` as well; `entry_key` in the identity's associated data lets the holder
check each identity without `K_path`.

**Failure handling.** A locked device, a missing role or a declined screen returns nothing and
changes no state. Release is stateless, so an interruption loses only the reply.

**Verification.** Device tests cover approval, refusal under the global key set, refusal of a host
without the role and a declined screen. A cross-application test checks that a released key opens
its own application's leaves and fails on another's.

**Open questions.** Whether `K_ident(app)` is released with `K_data(app)`, so that the holder can
list names as well as read values.

> **Conflict:** [Entry privacy](../ward_leaf_encryption.md#keys) makes only the data key
> per-application, but its sealing uses a per-application identity key too. The path key is global.
> No key release exists today.

## F3.4 Test encrypted cache persistence and restore

**Responsibility.** Show that confidentiality holds across restart, export, restore and key
release, and that no failure path leaks plaintext or loses records.

**Design.** Tests run in three layers. Unit vectors shared with the host reference fix the key
derivations, the `leaf_identity` and `leaf_content` encodings, and sealed parts under fixed nonces.
Emulator tests drive the device through the wallet channel. Device tests confirm the screens.

**Coverage.**

- **Persistence.** Cache records survive a restart and a passphrase switch, stay invisible to other
  wallets, and an unreadable record is reported but never silently removed.
- **Export and restore.** A confirmed export restores on another device of the same wallet. It
  fails in another wallet, under another `app_id`, or after any byte of the value or the intent's
  authentication changes. A restore is verified before the value reaches the screen.
- **Leaf sealing.** Two seals of the same plaintext differ, `sealed_identity` cannot be opened as
  content, and a leaf that fails its proof is never decrypted.
- **Key release.** An approved release equals the host reference's derivation of `K_data(app)`. A
  refused, declined or locked request returns nothing, and a released key opens no other
  application's leaves.

**Invariants checked.** No test path returns plaintext from data that failed authentication, and
stored state is unchanged after every rejected restore or release.

**Verification.** The [verification coverage](../ward_testing.md) and
[adversarial checks](../ward_adversarial_testing.md) pages list the shared environments. The
results feed the confidentiality rows of the
[threat model](../threat_model.md#what-each-party-learns).

## Related

- [Entry privacy](../ward_leaf_encryption.md): [keys](../ward_leaf_encryption.md#keys),
  [leaf](../ward_leaf_encryption.md#leaf), [sealing](../ward_leaf_encryption.md#sealing) and
  [listing and restore](../ward_leaf_encryption.md#listing-and-restore)
- [The authenticated tree](../ward-trie.md)
- [Participants and channels](../ward-channels.md)
- [Threat model](../threat_model.md)
- [Backing up local work](../user_story.md#backing-up-local-work)
