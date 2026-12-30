# Recomputation

[Overview](index.md) · [Attacks](attacks.md) · **Recomputation** · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · [Gaps](gaps.md) · [Testing](testing.md)

## In short

The signer computes every signature twice. A signature is made of
**units**: each FORS tree, and each layer (its WOTS signature and
authentication path). Pass 1 computes every unit and keeps only an 8-byte
digest of each. Pass 2 computes every unit again, in a new random order,
compares it with pass 1's digest and releases it only if they agree. At the
end, the finished signature is verified against the public key.

A single fault therefore cannot get a faulty unit out: it changes one
pass, and the two passes disagree.

```mermaid
flowchart TD
    subgraph A["Fault in pass 2"]
        A1["Glitch corrupts<br/>a unit in pass 2"]:::fault --> A2["Its digest differs<br/>from pass 1's"] --> A3["Refused, wiped,<br/>counted"]:::guard
    end
    subgraph B["Fault in pass 1"]
        B1["Glitch corrupts<br/>a unit in pass 1"]:::fault --> B2["Pass 1 releases nothing;<br/>its digest differs"] --> B3["Refused, wiped,<br/>counted"]:::guard
    end
    subgraph C["Digest calls skipped"]
        C1["Unit corrupted and its<br/>three digest calls skipped"]:::fault --> C2["Each digest starts from<br/>its own pattern and counts<br/>the bytes it absorbed"] --> C3["Refused, counted"]:::guard
    end
    subgraph D["The block route"]
        D1["One block corrupted, its<br/>compression skipped in<br/>all three digests"]:::fault --> D2["Digests agree"] --> D3["Caller-change check fails:<br/>refused, uncounted"]:::guard
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

What recomputation does not stop on its own: **the same fault in both
passes**. Both passes then compute the same wrong unit and agree, and the
result may even verify. That is what the [shuffles](shuffles.md) are for.

### Cost

| | C | Rust |
|---|--:|--:|
| flash: the second pass and the comparison | 1,600 B | 2,036 B |
| flash: the per-unit digests | 548 B | 732 B |
| flash: digests that cannot be skipped | 60 B | 78 B |
| flash: final verification | 140 B | 214 B |
| RAM: the digest table | 8 B per unit, 168 B for SLH-DSA-128s and SHRINCS | the same |
| time | ×2 (SLH-DSA-SHA2-128s, top tree cached: 3,174 → 6,469 ms on the Safe 7) | ×2 |
| time: final verification | 7 ms (128s), 16 ms (128f) | 10 ms, 23 ms |

T3W1 secmon, small build, SLH-DSA-SHA2-128s and SHRINCS.

### What the attacker needs now

| to release a faulty unit | without | with |
|---|---|---|
| one glitch in the computation | enough | refused and counted |
| the same glitch in both passes | - | needs the same work hit twice: see [shuffles](shuffles.md) (about 0.03% of fault pairs) |
| a glitch plus skipping the comparison | - | see [hardening the comparison](comparison.md): no single glitch and no pair of single skips does it |
| a corrupted unit plus all three digests skipped | - | refused: the digests start from different patterns and count their bytes |
| a corrupted block plus its compression skipped in all three digests | - | refused by the final verification; getting past it takes a fault in the verification too (five coordinated faults in all) |
| a matching 8-byte digest by chance | - | 2^-64 a try, each try a fault on the device |

### New avenues

- **Two computations, twice as long.** The attacker has two chances to
  glitch and twice the time to trigger. This matters only together with
  the same fault in both passes, which the shuffles address.
- **The digest table in RAM.** Corrupting an entry makes pass 2 disagree:
  a refusal (denial of service), never a release.
- **The final verification reads the signature back from the caller's
  buffer.** The callers (kernel, coreapp) are trusted with it; a caller
  that changes the buffer during signing only causes a refusal.

## In depth

### Units and passes

| unit | contents | where it goes |
|---|---|---|
| FORS tree i (i < k) | the tree's secret and its authentication path | its place in the signature (the trees may run in any order) |
| layer j (j < d) | the WOTS signature of the node below and the layer's authentication path | after the units before it |

Each pass counts its units; the final check wants every unit exactly once
and the signature's full length (see [counts](comparison.md#unit-counts)).
Pass 2 derives the message digest and the positions again from R, so a
fault on what pass 1 used shows as a disagreement. The top layer's path is
released only if it leads to PK.root (see [the cached top
tree](surroundings.md#the-cached-top-tree)).

### Modes

| mode | how | RAM | when |
|---|---|---|---|
| **per-root recomputation** (`SLH_REDUNDANCY_PER_ROOT`, default) | pass 1 keeps 8 bytes of a SHA-256 per unit; pass 2 compares each unit before release | 8 B per unit | ships |
| signature recomputation (`SLH_REDUNDANCY_SIGNATURE`; pass 1 only hashed: `SLH_REDUNDANCY_SIGNATURE_HASHED`) | the whole signature twice in the signer's buffer, compared and verified at the end (Genêt; RFC 9814 §5) | a signature buffer (7.9 KB for 128s) | comparison builds |
| interleaved subtree recomputation (`SLH_REDUNDANCY_INTERLEAVED`) | each part twice, back to back (Castelnovi, Martinelli, Prest; BIP 363) | a part buffer | comparison builds |

The default keeps the two computations a whole pass apart in time, checks
every unit before it leaves and needs no signature buffer. Back-to-back
computations (per step) are easier to hit twice with one fixed delay: the
[shuffles](shuffles.md) cannot separate them.

### The per-unit digest: 8 bytes

Pass 1 keeps the first 8 bytes of each unit's SHA-256
(`SLH_UNIT_SHA_LEN`), not all 32. The table has k + d entries, 55 with
SLH-DSA-128f's limits; with every byte kept, SLH-DSA-SHA2-128f beside the
20-byte sets did not fit the T3T1 kernel's RAM (116 B over).

| session, C signer (`sizeof`, Cortex-M33) | 32 B kept | 8 B kept |
|---|--:|--:|
| 128s and SHRINCS | 2,080 B | 1,576 B |
| with leanSPHINCS-160 and Bonsai (CI's default) | 3,120 B | 2,520 B |
| with those and 128f | 4,472 B | 3,152 B |
| 128s, SHRINCS and 128f | 3,552 B | 2,232 B |

What the length decides, and what it does not:

- A unit that a fault changed in pass 2 only is released if its digest
  agrees with pass 1's in the bytes kept: 2^-64 a try.
- A try is a fault injected into a signature on the device, never an
  offline computation. The unit worth releasing (a one-time key's second
  signature, another FORS secret) holds values the attacker does not have,
  so its digest cannot be worked out ahead, and no fault or message can be
  chosen for it. A miss is a refusal, which the lockout counts.
- It is no collision search: the stored digest is one given value, not one
  of a pair to be found.
- A fault in pass 1 only releases nothing faulty: what leaves is pass 2's
  unit.
- The same fault in both passes agrees at any length; the shuffles are
  there for that, not the digest.
- The infection takes the same bytes as the comparison, so its mask is
  nothing exactly where the comparison agrees. The comparison's length is a
  constant in the code (one mode and one length a build), not a count in a
  register that a fault could shorten.

| bytes kept | a try | a year of nothing but faulted signatures on one device (128f, one a second) | with the persistent count (10 tries a wipe) |
|--:|--:|--:|--:|
| 32 | 2^-256 | none | none |
| **8** | 2^-64 | 2^-39 | 5 × 10^-19 |
| 4 | 2^-32 | 0.7% | 2 × 10^-9 |

4 bytes is possible (`SLH_UNIT_SHA_LEN=4`) but not recommended: about 1%
a year against one device from single faults, which the per-boot lockout
does not close (a reset starts it again), for 4 bytes an entry (220 B of
1,760). A production build does not compile with fewer than 8.
`SLH_UNIT_SHA_LEN=32` keeps every byte.

An independent review (2026-12-23) found no route on which 8 bytes give
more than 2^-64 a try, and set the conditions the code follows: one length
a build, a constant in the code; the comparison, the copy check and the
infection on the same bytes; and a digest left uncomputed never equal to
an entry left unwritten (next section).

The digests that are not per unit (the message's, the signature
recomputation's) stay 32 bytes: the message is the caller's choice, and 8
bytes of a digest can be made to collide (2^32 work).

### Digests that cannot be skipped

A unit's digest is taken in three places: for the table (pass 1), for the
verdict (pass 2) and for the copy check. Two defenses keep a skipped digest
from agreeing:

- **Patterns.** Each digest starts from its own value (`0xA5`, `0x5A`,
  `0xC3`), and a table entry never written is zero. Before, all four were
  zero: with the three calls skipped (four faults with the corruption)
  everything agreed, the infection's mask was nothing and the faulty unit
  left, uncounted. Now a skipped call, a skipped last step of the hash or a
  skipped store leaves values that agree with none of the others.
- **The bytes absorbed.** Every digest also reports how many bytes its hash
  absorbed (`unit_digest`'s `miss`: the hash's own byte count against 4 +
  the unit's length, 0 when they match; it starts at a nonzero value that a
  skipped call leaves in place, and is read before the hash's last step).
  Pass 1 refuses to keep a digest over fewer bytes and counts it; pass 2
  adds the count to its verdict word, the copy check to its own, and per
  step both computations' counts go into the verdict. Without it, skipping
  the update of the unit's bytes in all three digests left each the digest
  of the unit's index alone, and they agreed.

| skipped-calls campaign (`call_skips.py`, up to 3 calls skipped) | before | after |
|---|--:|--:|
| C, patterns (T3W1 secmon) | 1 of 17,344 subsets | 0 of 24,858 |
| C, the image's `unit_digest`, bytes absorbed | 1 of 193,026 | 0 of 182,415 |
| Rust (smallft), bytes absorbed | 1 of 71,288 | 0 of 66,090 |

What the count does not say is *which* bytes went in: that is the block
route, closed by the final verification.

### The finished signature verified

`SLH_FINAL_VERIFY` (Rust: `final-verify`; on by default with the verifier
and the per-unit mode): the last step verifies the finished signature
against PK.root before the session may release it, reading it from the
caller's buffer. A failure is counted as a fault, once (the verifier may
have counted a decoding difference itself). The block route's unit is
refused just before that, by the check of the caller's changes
([hardening](hardening.md#h6-caller-changes-told-first)): its bytes in the
caller's buffer differ from pass 1's digest, which the signer cannot tell
from a caller's edit, so that refusal is uncounted; nothing is released
either way.

The final check's word is `OK_WORD` plus one error word, the OR of every
term: the second pass's count and length, the memory errors, R's
difference, the lockout and the folds' difference. Summed instead, two
terms cancelled: a corrected memory error (1) plus R's difference (all
ones) is 0, and a signature under a faulted R was released (review of
2026-12-28). What only a fault changes (the counts, the memory errors, R's
difference) is counted before the caller's changes are told; the memory
errors are read again at the end of the check and counted too. The release
token's parts are ORed, so that no two cancel; the release key takes the
error word the check stored.

The verdict has no constant that means "verified". `verify_word` (not
inlined) folds the root the signature leads to (FNV-1a, byte 0 before the
loop) and returns the fold's complement; the caller folds PK.root on its
own and the two must agree three times: in the final check's word, from
memory, and in the release token. The root starts as PK.root's complement,
so a skipped call or an early return leaves a fold that is not PK.root's.
Before, the verdict was `VERIFY_OK_W` or 0, and the final step's fault
simulation (`prephase.py --final`) found two single skipped instructions
that released a signature that does not verify: the call to the verifier
(r0 kept a pointer, read as true) and the load of `VERIFY_OK_W` in the
caller. Then, step by step, two consecutive skips (a register left from
the other fold), and pairs (both folds cut short, the volatile copy's check
skipped with the XOR) closed by the complement, by byte 0 before the loop
and by the folds in the token. Now no glitch of 1-8 instructions and no
pair of one-instruction skips sets the token (C, T3W1 secmon, simulated).

The scenario it stops (the comment at `verify_word` in both signers): the
attacker corrupts one 64-byte block of a unit as it is written and skips
that block's compression, or its copy into the hash input, in each of the
three digests. Three instruction skips and the corruption;
`call_skips.py --partial 60` found it in both signers (C: 2 of 182,415
fault combinations, Rust: 2 of 135,650). All comparisons agree and the
faulty signature would leave. What that is worth to the attacker:

- a random bit flip: nothing (a garbled copy of values a correct signature
  shows);
- a WOTS chain cut short while it is computed: chain values below the
  signed ones; a FORS leaf of a wrong index: a FORS secret no signature
  shows. The upper layers' WOTS keys sign the same root in every
  signature, so such values collect over repeated faulty signatures until
  the attacker can graft a tree of their own and forge any message.

Any changed value makes the recomputed root differ from PK.root, so the
verification refuses. It does not catch a signature that still verifies
(the same fault in both passes); the comparisons and shuffles are for
that.

Cost: one verification a signature (T3W1, HASH peripheral: about 7 ms for
128s, 16 ms for 128f in C; Rust about 10 and 23 ms; software SHA-2 on
T2B1: about 90 ms for 128s); 136-140 B of flash in C, 150-214 B in Rust.

### Tests

- Host tests (`core/embed/sec/slh/tests`, `rust/trezor-slh/tests/faults.rs`):
  a fault in each pass, the second computation skipped, the verdict skipped
  (`two_fault_test`), every digest of a unit uncomputed (hook 4), the update
  of its bytes skipped in every digest (hook 16), a released unit changed
  after every check (hook 32): refused, uncounted (a caller's change,
  G8), nothing released; the verification skipped (hook 1024): refused,
  counted once; with the guard disabled each test fails. `release_gate_test`
  (Rust: `release_gate`) holds what gates the masked release: R faulted
  with the refusal skipped, R's store skipped, R faulted with a corrected
  memory error, the verification skipped, R changed by the caller for the
  switch step only (released), a memory error with a caller's change
  (counted), a memory error raised during the final verification
  (counted).
- The skipped-calls campaign (`call_skips.py`) on the compiled signer:
  gated in CI. See [Testing](testing.md).
