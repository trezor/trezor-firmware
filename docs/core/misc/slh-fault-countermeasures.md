# SLH fault countermeasures

How the SLH signer (`core/embed/sec/slh`, see
[SLH signing framework](slh-signing-framework.md)) stops a fault from
turning a signature into a forgery, and where each countermeasure lives in
the code.

## The attack

A hash-based signature releases WOTS one-time signatures of tree nodes. A
fault in one hash computation (a glitch, a skipped instruction) makes a
WOTS key sign a wrong node. The attacker then holds two signatures of
different nodes under one WOTS key, and can forge a subtree under it
(Castelnovi, Martinelli, Prest, PQCrypto 2018; Genêt, TCHES 2023). The
faulty signature may even verify, so checking it is not enough. BIP 363
makes a countermeasure a MUST wherever faults are a concern.

## What the signer does

Every signature is computed twice and every piece is compared before it
leaves. On top of that, the comparison itself is hardened against a second
fault that skips it or forces its verdict.

```
 begin ── R, message digest, positions; nonce; shuffled orders; refuse if
   │      the fault count reached the limit
   ▼
 pass 1 ── unit by unit (each FORS tree, each layer), in a fresh order:
   │       SHA-256 of (unit, index, bytes) kept per unit, nothing released
   ▼
 pass 2 ── the digest and positions derived again from R; every unit again,
   │       in another fresh order, into the signer's own buffer:
   │         compare its SHA-256 with pass 1's      → verdict as a word
   │         infect the bytes with any difference    → noise if they differ
   │         verdict read again from memory
   │         copy to the caller's signature, copy checked
   │       a difference: wipe, count a fault, refuse
   ▼
 final check ── every unit done once, the signature's length reached,
   │            the signature verifies against PK.root; sets the token
   ▼
 finish ── releases only with the token, read twice
```

## Countermeasures

| countermeasure | stops | where | switch, default |
|---|---|---|---|
| **Recomputation with per-root comparison**: two passes, each unit compared before release (Genêt; Castelnovi, Martinelli, Prest; BIP 363) | one faulty computation | `slh_steps.c`: `unit`, `final_check` | `SLH_HAVE_REDUNDANT`, `SLH_WHOLE_UNIT_CHECK`: on |
| Digest and positions derived again in pass 2 | a fault on the digest or the positions pass 1 used | `slh_steps.c`: second pass re-derives from R in the signature | with the above |
| **Verdict as a word**: a difference changes the word arithmetically, not by a branch; read twice | a skipped compare or a flipped flag reading as "agree" | `agree_word`, `final_check` | `SLH_FAULT_HARDENING`: on |
| **Randomized infective release**: the bytes XORed with K(x) ^ K(y), keyed with SK.seed and a per-signature nonce (Gierlichs, Schmidt, Tunstall; randomized after Lomné, Roche, Thillard and Battistello, Giraud) | a skipped verdict releasing a faulty unit: it releases noise | `infect` | `SLH_FAULT_HARDENING`: on |
| **Poison**: buffers filled with a fixed byte before pass 2 writes | a skipped second computation leaving pass 1's bytes | `POISON` in `slh_steps.c` | always |
| **Unit counts**: each pass counts its units; the final check wants every unit exactly once | skipped or repeated units, a skipped step counter | `units_done`, `final_check` | always |
| Copy check: the unit compared again after copying to the caller | a fault during the copy | `unit` | `SLH_FAULT_HARDENING`: on |
| **Release token**: finish releases only with the token the final check sets, read twice | jumping straight to finish | `slh_sign_finish` | always |
| Mode and parameter pointer kept as words and checked each step | a flipped bit switching the session to single-pass mode | `slh_steps.c`: session words | always |
| **Verify before release**: the signature verifies against PK.root | a fault common to both passes, a wrong cached top tree | `final_check`, `verify_body` | `SLH_HAVE_VERIFY`: on |
| Top layer's path checked against PK.root | a wrong cached node from keygen's cache | `unit` (top layer) | always |
| **Shuffles**: the FORS trees and each WOTS signature's chains in a fresh order every pass (Prest, Thillard) | the same fault at the same moment hitting the same work in both passes | `shuffle`; `slh_steps.c`, `slh_sign.c` | `SLH_SHUFFLE_FORS`, `SLH_SHUFFLE_WOTS`: on |
| **Lockout**: after `SLH_FAULT_LIMIT` detected faults signing is refused until reset | an attacker calibrating the glitch over many tries | `fault_detected`, begin | `SLH_FAULT_LIMIT=3` |
| HASH guard: while signing, smcalls that use the HASH engine stop the device, and the signer refuses to re-enter | a second user of the HASH engine changing its state mid-signature | `smcall_dispatch.c`, `slh_secure_bench.c` busy word | always in secmon |
| Message changed between the passes: refused, not counted as a fault | a caller who edits the message turning a refusal into a lockout | `msg_unchanged` | always |

## Modes

| mode | how | RAM | when |
|---|---|---|---|
| **recomputation with per-root comparison** (default) | pass 1 keeps a SHA-256 per unit; pass 2 compares each unit before release | 32 B per unit: 672 B for 128s and SHRINCS | ships |
| signature recomputation (`SLH_WHOLE_UNIT_CHECK=0`) | the whole signature twice in the signer's buffer, compared at the end (Genêt; RFC 9814 §5) | a signature buffer (7.9 KB for 128s) | comparison |
| interleaved subtree recomputation (`SLH_REDUNDANT_PER_STEP=1`) | each part twice, back to back (Castelnovi, Martinelli, Prest; BIP 363) | a part buffer | comparison |

The default keeps the two computations a whole pass apart in time, checks
every unit before it leaves and needs no signature buffer.

## Cost

| on a Safe 7, fast build | flash | time |
|---|--:|--:|
| redundant computation with the comparison hardening | 1,560 B | about 2.0× a single pass (128s, top tree cached: 3,174 → 6,469 ms); the hardening alone about 1% |
| shuffles | about 120 B | not measurable |

## Tests

On the host, against the real signing code with the HASH peripheral mocked
(`core/embed/sec/slh/tests`):

- A wrapper hash backend flips one output bit at hash call N, at points from
  0.1% to 99.9% of a signature; test hooks (`SLH_TEST_HOOKS`) also skip the
  second computation or force the verdict. What reaches the caller is
  classified per unit as the correct bytes, noise, or a leak.
- With the countermeasures no leak reaches the caller in any combination of
  corrupting one computation, skipping the second and skipping the verdict;
  three detections refuse further signing.
- `test_steps_fuzz` drives the steps API with random calls; the
  `profiles` and `switches` targets build every mode and switch.

Not covered: instruction-level glitches on the device, and the same fault
repeated in both passes (the shuffles and the final verification are the
answer to that one).

## Configuration

In `inc/sec/slh_config.h`; set per build with `SLH_DEFINES_SECURE`.

- `SLH_HAVE_REDUNDANT`, `SLH_HAVE_VERIFY`: the redundant computation and
  the verification (on).
- `SLH_REQUIRE_REDUNDANT`: refuse single-pass signing. Off in the benchmark
  build, which times single passes too; **a shipped signer sets it** (BIP
  363).
- `SLH_WHOLE_UNIT_CHECK`, `SLH_REDUNDANT_PER_STEP`, `SLH_WHOLE_PASS1_HASH`:
  the mode.
- `SLH_FAULT_HARDENING`, `SLH_FAULT_LIMIT`: the comparison hardening and the
  lockout.
- `SLH_SHUFFLE_FORS`, `SLH_SHUFFLE_WOTS`: the shuffles.
- `SLH_RANDOM_DELAYS`: dummy hash calls before work (off: their busy loops
  can serve an attacker as a synchronization point).

## Not done

- **A persistent lockout.** The count lives in RAM, so a reset clears it;
  `slh_fault_detected` is the hook for keeping it, once the event that
  clears it is agreed.
- **Smaller per-unit state.** 16-byte unit digests would halve the unit
  digests' RAM (336 B saved for 128s and SHRINCS) at the same security.
