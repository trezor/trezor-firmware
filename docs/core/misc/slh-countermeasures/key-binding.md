# The set and the hash bound to the key

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
**Set and hash** · [Around the signer](surroundings.md) ·
[Limits](limits.md) · [Testing](testing.md)

## In short

Every computation of a signature reads the parameter set through one
pointer and calls the hash through another. A fault that changes either
gives both passes the same wrong table, and they agree.

The top-root check does not catch all of it. PK.root depends on the tree
hash, n, the WOTS chains and the top layer's shape. It does not depend on
`k`, `a`, `wotsc_sum`, `wotsc_zero` or the lower layers, nor on the
message functions (PRF_msg, H_msg) that a backend table also selects. A set that
differs only there signs to the same root; a lower `wotsc_sum` makes a
one-time signature forgeable, and other message functions make R
predictable or steer the digests.

So only the build's own tables are accepted, and each key records the set
and the hash family it was made for, and its SK.prf. There is no switch.

SK.prf is in the record because nothing else checks it. SK.seed is checked
through PK.root: the signing leaf is computed from it. R's three
derivations ([shared values](shared-values.md#r-derived-three-times)) all
read the one SK.prf the session was given, so an SK.prf that a skipped
copy left zero as the key was loaded gave a valid signature under an R
anyone can compute.

| where | what is checked | a difference |
|---|---|---|
| key generation (one call or in steps), `slh_key_bind` | the set is one of the build's, by its digest; the backend is one of the build's tables and names its family; the record commits to SK.prf as the seed or the caller's source holds it | no key |
| begin, before the first call through the backend | the same, on the pointers as stored; the commitment to both and to the key's SK.prf equals the key's record | begin returns false |
| the end of begin, every step, finish | each pointer against its complement | the session is zeroed, -1 |
| the switch and the last step | the commitment computed again through the session's pointers and from the session's SK.prf (the one R's replays read), against the key's record | refused |

## In depth

### Admissible sets

`slh_params_digest` is SHA-256 of a canonical encoding of every field of a
set but its name. A set is admissible when it is one of the entries of the
table in `slh_params.c`: the pointer and the digest both. The table has
the five sets this suite builds (SLH-DSA-128s, SHRINCS, Bonsai, Bonsai
custody, leanSPHINCS-160). A copy of a set in RAM is not admissible, and a
set changed in the source no longer matches its digest and is refused
until the table is changed too, so a change to a set is a reviewed change.
The encoding and the five digests are the Rust signer's as well, so a
key's record is the same bytes in both.

### Admissible backends and their families

Every backend table names the **function family** it computes
(`slh_hash_vt.suite`): F, H, T, PRF, PRF_msg, H_msg, the address encoding.
Implementations that give the same bytes share a family:

| family | tables |
|---|---|
| SHA-256 | `sha2`, `sha2-opt`, `sha2-small`, `sha2-hw-reseed` (the HASH peripheral) |
| SHAKE256 | `shake` |
| Keccak-256 over ADRSc | `keccak-c` |
| ZIP 274's BLAKE2s and BLAKE2b | `blake2` |

A backend is admissible when its address is one of the build's tables
(weak references: a table the build leaves out is no entry) and it names
a family. A copy of a table, its bytes the same, has no authority: no call
goes through it.

### What the key records

`slh_key.set_digest` is SHA-256("SLH key v2" ‖ the set's digest ‖ the
family ‖ SK.prf) (`slh_key_commit`). Key generation writes it from the
seed, the stepped one in `slh_keygen_finish`; a key put together from its
parts is bound with `slh_key_bind`, which is given the set, the backend
and the bytes SK.prf was copied from, not the key's copy: a copy that went
wrong is then refused at signing. SK.prf has 128 bits or more, so its hash
in the record gives nothing away. The key is bound
to the functions it is signed with, not to one implementation of them: a
key made on `sha2` signs on the HASH peripheral.

### Begin

1. Both pointers are stored in the session and read back; only the stored
   ones are used from there, so what is checked is what every computation
   reads.
2. Their complements (`p_inv`, `vt_inv`) are made from the read-back
   values, before the checks.
3. The stored set must be valid and admissible, the stored backend
   admissible, and the commitment to both equal to the key's record. The
   record is copied into the session.
4. The first call through the backend (setting up the hash context) comes
   after that.
5. Begin ends by comparing the stored pointers with their complements. A
   pointer changed after its checks disagrees with a complement made
   before them.

### Every step, the switch, the last step

Every step and finish compare each pointer with its complement
(`session_intact`). The session's set and backend are read on every use,
so a pointer changed in memory would otherwise serve both passes.

At the [switch](recomputation.md#the-switch) and in the last step
(`set_word`) the set is hashed again through the session's pointer, the
commitment computed again with the family the session's backend names and
the session's copy of SK.prf, and compared with the key's record as begin
copied it: the set and the
backend are checked where they were used, not only where they were
chosen. The switch covers what the first pass computed under, before the
second pass writes anything; the last step covers the second pass.

### What one fault does

| the fault | what happens |
|---|---|
| the set or backend argument changed on its way into the session | the stored pointer is what is checked: not a table of the build, or not the key's set or family: begin returns false |
| a stored pointer changed during begin, after its checks | begin's last comparison with the complement: false, nothing in the caller's buffer |
| a stored pointer changed between steps | the next step ends the session |
| a signing request under another set or another family than the key's | begin returns false |
| a key made on one SHA-256 implementation, signed on another | signs: the same family |
| the key's SK.prf not the one its record was made from (a skipped copy as it was loaded) | begin returns false, before R is derived |
| the session's copy of SK.prf changed | refused at the switch (R's replays too) |

A pointer changed together with its complement is two faults; the
recomputed commitment at the switch and in the last step is what meets
it, and it is kept as built.

### Left open

- The signer still calls the hash through function pointers. The checks
  bound which table the session holds, not each call through it: a fault
  on the register that holds the table's address or a function's, between
  a check and the branch, can call elsewhere.
- A key put together from its parts is bound to the set and backend its
  caller names, and to SK.prf as its source holds it: a copy into the key
  that went wrong is refused, a source that is wrong is not. The benchmark
  interface loads keys that way; the binding protects a key fully only
  where the signer's world made it and keeps its record.

### Tests

`./test_slh_sign fault`: `params_test`, `begin_pointer_test` and
`sk_prf_test`
([testing](testing.md#the-fault-tests)).
