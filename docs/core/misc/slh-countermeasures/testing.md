# Testing

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · [Gaps](gaps.md) · **Testing**

## In short

Each countermeasure is checked from several sides, for the C and the Rust
signer. The host tests inject faults into the real signing code and look at
what reaches the caller. The fault simulation runs the compiled firmware in
an emulator and faults its instructions. The removal check takes each
countermeasure out in turn and expects some test to notice.

```mermaid
flowchart LR
    subgraph H["Host tests"]
        H1["Faults injected at hash calls<br/>and through test hooks"]
    end
    subgraph F["Fault simulation (compiled firmware)"]
        F1["Single glitches, flips, floods,<br/>pairs of skips on a release step"]
        F2["Up to 3 calls skipped<br/>anywhere in both passes"]
        F3["The signer on its world's<br/>own stack"]
    end
    subgraph R["Removal check"]
        R1["Each countermeasure removed:<br/>does a test fail?"]
    end
    H --> Q{"A faulty unit in<br/>the caller's buffer?"}
    F --> Q
    Q -- "never" --> OK["Pass"]:::guard
    R --> Q2{"Every removal<br/>noticed or explained?"}
    Q2 -- "yes" --> OK
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

| test | what it finds | runs | gates CI |
|---|---|---|---|
| host tests (`core/embed/sec/slh/tests`, `rust/trezor-slh/tests`) | a fault the countermeasures let through, in the source | Rust: every push; C: on request (a manual run with `fault_tests`, or the benchmark request) | yes |
| fault simulation (`tests/fisim`, fault_simulator on Unicorn, plus a deterministic sweep) | one compiled instruction where one fault is enough | on request (a manual run with `fault_tests`): T3W1 secmon (C, Rust default and small builds), T3B1 kernel (C) | yes |
| skipped calls (`fisim/call_skips.py`) | a check passed by not running what it compares, across both passes | with the fault simulation | yes |
| signer in its world (`stack_scrub_unicorn.py`) | a signer that does not fit its stack, secrets left on it | T3W1 every push; every model by hand | no (reported) |
| removal check (`mutate.py`) | a countermeasure no test holds in place | by hand, before landing a countermeasure change (workflow input `mutants`) | yes, when run |
| shuffle model (`make shuffle_fault`) | how often the same fault in both passes gets through | by hand | no |

What none of them covers: faults inside the unit computation and the hash
backends in the compiled firmware (stubbed in the simulation), the same
deterministic fault in both passes and the verifier
([attacks](attacks.md#deterministic-faults-in-every-computation)), an attacker
who sees the shuffled order, and the device's real fault behavior (a glitch
on hardware does more than skip or flip).

## In depth

### Host tests

Against the real signing code with the HASH peripheral mocked:

- A wrapper hash backend flips one output bit at hash call N, at points
  from 0.1% to 99.9% of a signature; test hooks (`SLH_TEST_HOOKS`) skip the
  second computation, force the verdict, leave a digest uncomputed (4),
  skip the update of the unit's bytes in every digest (16), change the
  released copy after it was made (8), change a released unit past every
  check (32). What reaches the caller is classified per unit as the correct
  bytes, noise, or a leak; each hook records that it acted.
- With the countermeasures, no leak reaches the caller in any combination
  of corrupting one computation, skipping the second and skipping the
  verdict; three detections refuse further signing.
- `test_steps_fuzz` drives the steps API with random calls; the `profiles`
  and `switches` targets build every mode and switch.
- The Rust signer: `tests/faults.rs` mirrors the hooks; `switches.sh test`
  runs every countermeasure configuration with the official vectors.

### Fault simulation on the compiled signer

In T3W1 secmon (both signers) and the T3B1 kernel (C), the simulator (tigger1005/fault_simulator, on Unicorn) starts from a
snapshot just before a pass-2 release step whose unit is corrupted, and
tries every single glitch (1 to 8 instructions skipped), register bit flip,
register flood and instruction bit flip, and every pair of one-instruction
skips. The job fails if one glitch, register bit flip or flood leaves the
corrupted unit in the caller's buffer. A deterministic sweep
(`glitch_sweep.py`) runs every glitch of 1 to 8 instructions at every
address of the step (gated) and pairs of single skips (reported), on a copy
of the ELF with read-only code.

The campaigns take the parameter set (`prephase.py --set`, `SET=` in
`run.sh`): CI runs 128s in the first T3W1 entry and SHRINCS, Bonsai and
leanSPHINCS-160 in three more, on a secmon with every scheme (the skipped
calls, which sign 128s, only in the first). All four, the pass-2 step and
the final step: no glitch of 1-8 instructions and no pair of single skips
releases anything.

The same campaigns run on the final step (`prephase.py --final`,
`prephase_rust.py --final`; `final_step.py`): the passes agree, the verifier's body rejects
(`reject_stub`), and the attacker wins if the release token is set anyway;
the positive control lets the verifier accept (`accept_stub`). Gated the
same way, its summary below the first. It found the final verification
falling to one skipped instruction
([recomputation](recomputation.md#the-finished-signature-verified)); with
the fix, no glitch of 1-8 instructions, register bit flip or flood, double
glitch, or pair of single skips sets the token. In Rust, `verify_word` is patched instead of the
verifier's body: to return the word of a signature that verifies (the
positive control) or of one whose verification returned early (the root
left at PK.root's complement; a stub returning 0 made a skipped XOR look
like a release, an artefact).

### Without a countermeasure

By hand (workflow input `countermeasures`, report only): the T3W1 secmon
built with one countermeasure off at a time (`SLH_FINAL_VERIFY`,
`SLH_HARDEN_INFECT`, `SLH_HARDEN_COPY`, `SLH_HARDEN_COUNTS`) through the
same campaigns, the final step and the skipped calls included: what each
one stops. The others are not simulated: refusal counting has its own
`fault_sim` entry, the lockout needs more than one signature, and the
campaigns stub the digits and see no ECC flags (`SLH_DECODE_TWICE` is held
by the repeated-fault tests below).

Run locally on 2026-12-25 (T3W1 secmon, C, 128s, `SLH_COUNT_REFUSALS=1`;
faults that release the corrupted unit at the pass-2 step; the final step
released nothing in any build):

| off | single glitch (gated) | pairs of skips | double glitch | skipped calls |
|---|--:|--:|--:|--:|
| none (all on) | 0 | 0 | 0 | 0 |
| copy check (`SLH_HARDEN_COPY`) | **7** | 5 | 5 | 1, 3 with the real digest |
| infection (`SLH_HARDEN_INFECT`) | 0 | 2 | 1 | 0 |
| counts (`SLH_HARDEN_COUNTS`) | 0 | 0 | 0 | 0 |
| final verification (`SLH_FINAL_VERIFY`) | 0 | 0 | 0 | 0 |

- The copy check stops single faults: without it, a glitch of 2-8
  instructions that skips the second pass's digest of the unit (or its
  loop) releases the unit.
- The infection stops part of the two-fault routes.
- The counts show no route of their own here.
- The final verification acts when the session ends, after these
  campaigns: the block route (three skipped digest updates and a corrupted
  block, `call_skips.py --partial 60 --real-digest`) puts the unit in the
  caller's buffer at the step in both builds (2 of 182,415), and only the
  final verification refuses it then (the host tests' hook 32).

### Repeated deterministic faults

The fault simulation starts from one corrupted unit; a fault whose result
depends only on its inputs repeats in both passes and the verifier instead
([attacks](attacks.md#deterministic-faults-in-every-computation)). Host
tests inject that, in every computation of a signature: a checksum digit
lowered (C: the checksum's shift skipped) and layer 1's leaf left 0
(`repeat_fault_test` in `test_slh_sign.c`, `tests/repeat.rs`: its own test
binary, as its hook is a global). Both must be refused and counted. With
`digits_diff` and `positions_diff` removed, both are released and nothing
is counted, in both signers: the route the review found, reproduced. The
root hash route is not modelled (still open).

It found, and the code now fixes:

- the per-unit dispatch sending everything but a redundant session down
  the unchecked path (one skipped load of `mode_w` released a unit
  unchecked), in C and again in Rust's form;
- the second verdict check and the copy check compiled against the first
  check's register instead of `OK_WORD` (with the infection skipped, one
  more skip released the corrupted bytes), in C and again in Rust;
- in Rust, `black_box(value)` not forcing a re-read after a comparison on
  that value: `*black_box(&place)` is used where a real load is meant.

A detected fault can still go uncounted (one glitch in `msg_unchanged`'s
SHA-256): reported, and closed by [count-every-refusal](lockout.md#count-every-refusal).

The same hooks carry the routes of the review of 2026-12-29, each at a
fixed point of every computation (C `layer_routes_test`,
`fors_routes_test`, `r_thrice_test`; Rust `repeated_faults`, `r_thrice`):

- a layer tree's first H call of its outermost cut level: its store
  skipped, its output wrong (refused and counted every time with
  [H29](hardening.md#h29-every-level-of-a-shuffled-tree-hashed-twice); without it only where the passes' orders differ), and its
  output and second hash wrong alike (the two faults a pass that are left);
- the same above a FORS tree's subtrees, and the first subtree a pass
  builds given a wrong root ([H30](hardening.md#h30-a-fors-trees-subtrees-in-a-random-order));
- the message's absorption skipped in two derivations of R (refused and
  counted with [H28](hardening.md#h28-r-derived-a-third-time), released without it) and in all three (released:
  the limit), and pass 1's first acceptable candidate passed over
  (refused and counted: each later derivation replays the search);
- what the review of 2026-12-30 found ([H31](hardening.md#h31-review-of-2026-12-30)): a part of a layer tree
  never built, and one built from its neighbour's leaves (refused and
  counted 16 of 16); pass 2's draw of the FORS order skipped (C
  `fors_redraw_test`, Rust `fors_redraw`: refused at the first FORS unit);
  the keystream's key not derived (`mask_key_test`, `mask_key`: refused at
  begin);
- the value not copied into a WOTS+C encoding's input, in both passes and
  the verifier (C `wotsc_input_test`, Rust `repeated_faults`; Bonsai):
  refused and counted 8 of 8 with [H32](hardening.md#h32-the-wotsc-encoding-hashed-again), 2 of 8 released without it.

### Skipped calls across both passes

`call_skips.py`: the unit of a hypertree layer is corrupted in the second
pass; up to 3 calls (`bl`, `blx`) are not made, anywhere in the unit's step
in the first or the second pass, every subset; the property is that the
corrupted unit is not in the caller's buffer. With `--partial 60` only the
unit's first 64-byte block is corrupted. Its findings and their fixes are
on the [Recomputation](recomputation.md#digests-that-cannot-be-skipped)
page: the digest patterns, the bytes-absorbed count, and the block route
that the final verification closes.

### The signer in its world

`stack_scrub_unicorn.py` runs keygen, a signature, a redundant signature in
steps and its verification on the world's real stack: the deepest stack
use, what is left of the section, a write below it, and any secret byte
left after the scrub. It found the T2B1 crash (a scrub that ran off a
coreapp's 16 KB stack) and the 729 B a fixed-size scrub left behind (see
[the stack scrub](surroundings.md#the-stack-scrub)).

### The removal check

`mutate.py` removes each countermeasure line in turn (a check, a count, a
pattern, an infection call) from a scratch copy of the sources and runs the
host tests. Every removal must make a test fail. A removal no test notices
is a survivor; it fails the job unless `tests/mutants_allow.txt` explains it (a
line that only another countermeasure duplicates, a host-only hook). A
change the tests never execute is reported as not reached; one that leaves
the test binaries identical, as no effect.

### Redoing it

The commands, the order to run them in, and how to check a change without
the full campaigns: `core/embed/sec/slh/tests/fisim/README.md`.
