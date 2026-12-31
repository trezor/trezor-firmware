# The set and the hash bound to the key

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
**Set and hash** · [Around the signer](surroundings.md) ·
[Limits](limits.md) · [Testing](testing.md)

## In short

Every computation of a signature reads the parameter set through one
reference and calls the hash through another. A fault that changes either
gives both passes the same wrong table, and they agree.

The top-root check does not catch all of it. PK.root depends on the tree
hash, n, the WOTS chains and the top layer's shape. It does not depend on
`k`, `a`, `wotsc_sum`, `wotsc_zero` or the lower layers, nor on the
message functions (PRF_msg, H_msg) that a backend also selects. A set that
differs only there signs to the same root; a lower `wotsc_sum` makes a
one-time signature forgeable, and other message functions make R
predictable or steer the digests.

So only the build's own sets are accepted, on a backend that names its
function family, and each key records the set and the family it was made
for, and its SK.prf. There is no switch.

SK.prf is in the record because nothing else checks it. SK.seed is checked
through PK.root: the signing leaf is computed from it. R's three
derivations ([shared values](shared-values.md#r-derived-three-times)) all
read the one SK.prf the session was given, so an SK.prf that a skipped
copy left zero as the key was loaded gave a valid signature under an R
anyone can compute.

| where | what is checked | a difference |
|---|---|---|
| key generation (one call or in steps), `Key::bind`, `Key::from_bytes` | the set is one of the build's, by its digest; the backend names its family; the record commits to SK.prf as the seed or the caller's source holds it | no key |
| begin, before the hash context is set up | the same, on the session's own references; the commitment to both and to the key's SK.prf equals the key's record | begin refuses (`Error::Fault`) |
| the end of begin, every step, finish | the session's reference to the set against its complement | begin refuses; a step or finish zeroes the session and the whole of the caller's buffer |
| the switch and the last step | the commitment computed again through the session's references and from the session's SK.prf (`r_sk_prf`, the one R's replays read), against the key's record | refused |

## In depth

The code is in `rust/trezor-slh/src`: `params.rs` (`Params::digest`,
`ADMISSIBLE`, `key_commit`), `hash/mod.rs` (`Backend::suite`, `suite`),
`lib.rs` (`Key`) and `steps.rs` (`params_intact`, `set_intact`).

### Admissible sets

`Params::digest` is SHA-256 of a canonical encoding of every field of a
set but its name. A set is admissible when its digest is one of the
entries of the `ADMISSIBLE` table in `params.rs`. The table has the five
sets this suite builds (SLH-DSA-128s, SHRINCS, Bonsai, Bonsai custody,
leanSPHINCS-160). The contents decide, not the address: an exact copy of a
set is the same set, and a copy with one field changed is not admissible.
A set changed in the source no longer matches its digest and is refused
until the table is changed too, so a change to a set is a reviewed change.
The encoding and the five digests are the C signer's (branch
`slh-suite-c`) as well, so a key's record is the same bytes in both.

### Backends and their families

Every backend names the **function family** it computes
(`Backend::suite`, a required method of the trait): F, H, T, PRF, PRF_msg,
H_msg, the address encoding. Implementations that give the same bytes
share a family:

| family | backends |
|---|---|
| SHA-256 | `Sha2` (in software, fast or small, on its own compression or the image's), `Stm32Hash` (the HASH peripheral) |
| SHAKE256 | `Shake` |
| Keccak-256 over ADRSc | `KeccakC` |
| ZIP 274's BLAKE2s and BLAKE2b | `Blake2` |

A backend that names no family (0) makes no key and signs with none.

A backend is a trait object, not a table at an address, so there is no
list of the build's backends to compare an address with, and the session's
reference to it has no complement. In the firmware the caller cannot hand
one in: it names a variant and a set by number, and the glue
(`core/embed/sec/src/slh_rust.rs`, `Set::backend`) maps them to one of its
own backends, for an entry of its own table only.

### What the key records

`Key::set_digest` is SHA-256("SLH key v2" ‖ the set's digest ‖ the
family, 4 bytes big-endian ‖ SK.prf) (`key_commit`), the C signer's bytes
too. Key generation writes it from the seed, the stepped one when it
begins; a key put together from its parts is bound with `Key::bind` (or
made with `Key::from_bytes`), which is given the set, the backend and the
bytes SK.prf was copied from, not the key's copy: a copy that went wrong
is then refused at signing. SK.prf has 128 bits or more, so its hash in
the record gives nothing away. The key is bound to the functions it is signed with, not
to one implementation of them: a key made on `Sha2` signs on the HASH
peripheral.

### Begin

1. The session's reference to the set is read once. Its complement
   (`p_inv`) is made from that value, before the checks.
2. The set must be valid and admissible, the session's backend must name
   a family, and the commitment to both and to the key's SK.prf must equal
   the key's record (`Params::key_record`). SK.prf is copied into the
   session (`r_sk_prf`). The family is asked through the session's
   backend, the one every computation calls. The record is copied into
   the session.
3. The hash context is set up from the key after that.
4. Begin ends by comparing the stored reference with its complement. A
   reference changed after its checks disagrees with a complement made
   before them.

### Every step, the switch, the last step

Every step and finish compare the reference to the set with its complement
(`params_intact`). The session's set is read on every use, so a reference
changed in memory would otherwise serve both passes.

At the [switch](recomputation.md#the-switch) and in the last step
(`set_intact`) the set is hashed again through the session's reference,
the commitment computed again with the family the session's backend
names and the session's SK.prf, and compared with the key's record as
begin copied it: the set and
the backend are checked where they were used, not only where they were
chosen. The switch covers what the first pass computed under, before the
second pass writes anything; the last step covers the second pass. A
single-pass session has the last step's check.

### What one fault does

| the fault | what happens |
|---|---|
| the session made with another set or backend than the key's (a fault where its caller picks them) | begin checks the session's own references: not a set of the build, or not the key's set or family: refused |
| the session's set reference changed during begin, after its checks | begin's last comparison with the complement: refused, nothing in the caller's buffer |
| the set reference changed between steps | the next step ends the session and zeroes the buffer |
| a signing request under another set or another family than the key's | begin refuses |
| a key made on one SHA-256 implementation, signed on another | signs: the same family |
| the key's SK.prf not the one its record was made from (a skipped copy as it was loaded) | begin refuses, before R is derived |
| the session's copy of SK.prf changed | refused at the switch (R's replays too); a single pass, in the last step |

A reference changed together with its complement is two faults; the
recomputed commitment at the switch and in the last step is what meets
it, and it is kept as built.

### Left open

- The signer calls the hash through a trait object. The checks bound
  which family the session's backend names when it is asked, not each
  call through it: a fault on the register that holds the object's
  address or a method's, between a check and the branch, can call
  elsewhere. The reference to the backend has no complement, so a change
  to it between steps is met only by the recomputed commitment, and only
  where the other object names another family.
- A key put together from its parts is bound to the set and backend its
  caller names, and to SK.prf as its source holds it: a copy into the key
  that went wrong is refused, a source that is wrong is not. The
  benchmark interface loads keys that way (`slh_rust_key_bind`, given the
  work buffer's SK.prf); the binding protects a key fully only where the
  signer's world made it and keeps its record.

### Tests

`rust/trezor-slh/tests/faults.rs`: `parameter_set`, `backend_family`,
`set_reference_and_record`, `sk_prf_bound`; the unit test `digests` in
`params.rs`
([testing](testing.md#the-fault-tests)).
