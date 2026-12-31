# Values both passes share

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
**Shared values** · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
[Limits](limits.md) · [Testing](testing.md)

## In short

[Recomputation](recomputation.md) catches a fault only when the two passes
come out different. Some values would come out the same wrong way in both:

- values **computed once** and used by both passes: R, and SK.seed as the
  session's hash context holds it;
- values **read by the same few instructions** at a fixed point of every
  unit in each pass: the WOTS digits, the leaf positions, the FORS
  indices. A fault whose result depends only on its input (a skipped
  shift, a skipped store) gives the same wrong value each time it is
  repeated, and one signature made that way is enough for the leak.

Each of them is confirmed a second way before the second pass writes
anything.

| value | confirmed by | when | switch |
|---|---|---|---|
| WOTS digits, the WOTS+C zero bits and sum | a second decoding, bit by bit | in every layer unit, both passes | `decode-twice` |
| leaf positions (each layer's tree and leaf) | the index read again and walked layer by layer | in every unit, both passes | `decode-twice` |
| FORS index of each tree | read a second way | in every FORS unit, both passes | `decode-twice` |
| R | derived again twice, its search replayed; written to the caller only after | the switch; the second pass's first step | `r-twice`, `r-thrice` |
| SK.seed in the hash context | the leaf that signs in the top tree is computed from it, so the top root depends on it | the top unit of pass 1 (and of pass 2) | none |

The set and the hash backend are shared too; they have
[their own page](key-binding.md).

## In depth

### Decoded a second way

Three computations run at a fixed point of a unit in both passes, by pure
arithmetic on values that are the same in both:

- **The WOTS digits** (`wots_digits_plain` in `core.rs`): the base-w
  digits of the node to sign and of the checksum. One skipped shift or
  store in the checksum's loop gives a wrong checksum digit; where it is
  lower than the right one, a chain value below the signed one is
  released, the leak one signature suffices for. One early exit from a
  digit loop lowers a message digit.
- **The leaf positions** (`parse_positions`): each layer's tree and leaf
  from the message digest. One skipped store leaves a leaf 0, and the key
  at leaf 0 signs a root that is not below it.
- **The FORS indices** (`fors_sign_tree`): which leaf of each FORS tree is
  revealed. A wrong index reveals the secret of another leaf, with a valid
  path.

Under `decode-twice` each is read again, differently, and a difference
refuses:

- `digits_diff` reads the digits one bit at a time from the value and
  takes each checksum digit from the sum on its own, not from the running
  loop. For
  WOTS+C (Bonsai, leanSPHINCS-160) it reads the accepted encoding again:
  the digits, their sum against the target, and the leading bits that
  must be zero, so a counter accepted with a zero test skipped is refused.
- `positions_diff` (called from `pass_pos` in `steps.rs`) reads the whole
  index bit by bit and walks it layer by layer: the leaf from the low
  bits, the tree the rest.
- the FORS index is read by a second bit reader (`bits_slow`) and
  compared.

A fault on one pass's copy alone is already a difference between the
passes. With the second decoding, the fault that repeats needs a second
fault on the check in each pass.

Verification (`verifier.rs`) decodes once: it holds no secret.

### R derived three times

R = PRF_msg(SK.prf, opt_rand, M) is derived at begin; the pruned sets
(Bonsai, leanSPHINCS-160) search candidates in order until the digest's
leaves all lie in the kept subtrees (`r_search`). Both passes sign under
that R, and pass 2 derives the digest again from it, so nothing in the
recomputation notices a wrong R. One fault on it is enough for two things:

- **A constant or predictable R** (a skipped PRF, its copy, the
  absorption of SK.prf or of the message) gives a signature that verifies
  under an R the attacker knows. They can then compute the digest of any
  message before it is signed and choose messages that land on one FORS
  instance. That is practical for the small hypertrees: Bonsai keeps 2^23
  bottom leaves and leanSPHINCS-160 2^20, against 2^63 for SLH-DSA-128s
  and 2^45 for SHRINCS.
- **SK.prf in R.** With PRF_msg's Keccak permutation skipped, SHAKE's
  output is its input, whose first bytes are SK.prf: R of
  SLH-DSA-SHAKE-128s is then SK.prf itself. A key copy cut short keys the
  SHA-2 sets' HMAC with a few of its bytes, which a search over R gives
  away.

So, in a redundant signature:

1. **Begin** derives R (the search) straight into the session and keeps it
   there. It is not written to the caller, and begin has no other copy of
   it to wipe; a refused begin zeroes the session.
2. **The switch** derives it again from SK.prf, opt_rand and the message,
   through its own call (`r_replay`), replaying the search from candidate
   0. The search must end at the candidate begin took, with the same R and
   the digest pass 2 signs with. A difference refuses.
3. **The second pass's first step** derives it a third time, in another
   call than the second. A difference refuses. Only then is R written to
   the caller, before the first unit.

The replay of the search matters for the pruned sets: one fault that made
begin pass over its first acceptable candidate would give a valid
signature under the next one.

The second derivation is what one fault needs. The third answers the same
skip placed in the first two (they run the same instructions on the same
inputs at two known moments): that is two faults, beyond this branch's
level, and it is kept as built. All three must agree.

All three read one SK.prf, so a wrong SK.prf in the key (a skipped copy as
it was loaded leaves zeros) is the same in each and they agree on an R
anyone can compute. The key's record commits to SK.prf
([set and hash](key-binding.md#what-the-key-records)): begin checks the
key's, the switch and the last step the session's copy the replays read.

Both replays are on for every set in a build with the redundant
computation (`r-twice`, `r-thrice`).

A single-pass signature (benchmarks) writes R at begin and derives it
once.

### The signing leaf

Key generation caches the top tree's leaves, and signing with the cache
reads them back instead of rebuilding the tree. The cached leaves do not
depend on the key the session's hash context holds. With every leaf read
from the cache, the top root would equal PK.root whatever SK.seed is in
the context, and one fault while the context is set up would have both
passes sign alike under a wrong SK.seed. A seed some of whose bytes the
attacker knows gives the rest away by search over the released secrets.

So the leaf that signs is always computed from the session's key
(`Xmss::leaf` in `core.rs`, its field `own`), and only the other leaves
are read from the cache. A wrong SK.seed then gives a wrong leaf and a
wrong top root, which the top unit refuses in the first pass, before
anything is written. This ties the session's SK.seed to PK.root. Cost: one
WOTS key more a pass.

Without a cache the whole top tree is built from the key, and the same
check covers it.

What the top root does not cover is on
[limits](limits.md#the-raw-pkseed): the raw copy of PK.seed where a
backend also keeps a midstate.

### Tests

`rust/trezor-slh/tests/repeat.rs` (`repeated_faults`) and
`tests/faults.rs` (`r_twice`, `r_thrice`, `damaged_seed_with_cache`,
`wrong_top_cache`) ([testing](testing.md#the-fault-tests)).
