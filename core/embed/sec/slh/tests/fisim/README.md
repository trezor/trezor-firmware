# SLH release-path fault simulation (T3W1 secmon, T3B1 kernel)

Instruction-level faults on the compiled signer, the part the host tests
(`SLH_TEST_HOOKS`) cannot model, in each world that runs it on the HASH
peripheral: T3W1's secmon and T3B1's kernel (`slh_kernel_signer`). Tool:
tigger1005/fault_simulator (Rust + Unicorn, ARMv8-M) at 54350a6. CI: the
`fault_sim` job of `.github/workflows/core-slh-bench.yml`, one per world, on
request: a manual run with the `fault_tests` input (not on a push).

- `prephase.py` runs the world's real `slh_sign_begin` and 24 `slh_sign_step`s
  in Unicorn (stubs below; the HASH peripheral answers "ready"), stops before
  the step that releases pass-2 FORS unit J, dumps RAM, checks three baselines
  (clean: released; pass 2 corrupted: refused and counted; pass-1 digest of the
  corrupted bytes: released) and writes the simulator configs. The session
  layout comes from the ELF's DWARF.
- The campaign starts at `slh_sign_step` from that snapshot. The pass-2 unit is
  corrupted (the attacker's data fault, given); the simulator adds glitches,
  register and instruction bit flips.
- `leak.json5`: success = a corrupted word in the caller's signature buffer when
  the step returns. `silent.json5`: success = the step refused (-1) and
  `g_faults` did not move.
- Stubs (`stubs.c`, compiled with the world's own flags, copied over the
  function start): `unit()` copies a pattern (corrupted in pass 2 for unit J),
  `unit_digest()` and `hmac_sha256()` are FNV folds (equal exactly when the
  inputs are), `rng_fill_buffer()` is xorshift.
- `summarize.py` reports every campaign by function+offset and gates: `run.sh`
  exits 1 if one glitch, register bit flip or register flood leaks the unit
  (unless `allowlist.txt` names it), or if a gated campaign did not finish.
  Reported only: command bit flips, two glitches,
  and silent refusals (the lockout's known gap).
- `check_skips.py` replays the step with chosen instructions NOPed.

Run in the nix shell, about a minute per world (`OUT=` moves the results from
`out/<model>/`):

- T3W1 secmon: `xtask build secmon -m T3W1 --benchmark --bootloader-devel -p
  test`, then `FAULT_SIM=<binary> ./run.sh`
- T3B1 kernel: `xtask build firmware -m T3B1 --benchmark -p test`, then
  `MODEL=T3B1 FAULT_SIM=<binary> ./run.sh`

Building the tool: `cargo install --git
https://github.com/tigger1005/fault_simulator --rev 54350a6 --bin
fault_simulator`; where libclang lacks its builtin headers add
`BINDGEN_EXTRA_CLANG_ARGS=-I$(gcc -print-file-name=include)`.

The final step (`prephase.py --final`, `final_step.py`; C signer): the snapshot
before the last step, which runs the final comparison and the verification of
the finished signature. The passes agree (the same fault in both, or none) and
the verifier's body rejects (`reject_stub` over `verify_root`; RCC and RAMCFG
as zero pages, the ECC flags read clear). Baselines: refused and counted;
positive, `accept_stub` (the root is PK.root): the token set. Success for the
attacker: the release token set anyway (`checked_w == CHECKED_W`). `run.sh`
runs the same classes, the double glitch and the sweeps in `out/<model>/final`
and appends its summary; gated the same way.

Known limits: guards inside `unit()` and the hash backends are stubbed away.
One FORS unit is attacked; the layer units share its release code. The
simulator's glitch hits one execution of an instruction, so a loop branch may
need `check_skips.py`.

## The Rust signer (T3W1 secmon)

`SIGNER=rust ./run.sh` runs the same campaigns on the Rust signer
(`rust/trezor-slh` through `sec/src/slh_rust.rs`) in a T3W1 secmon built with
`SLH_DEFINES_SECURE="SLH_COUNT_REFUSALS=1 SLH_HASH_SHA2_HW=0 SLH_RUST_EXTERN=1"`
(add `SLH_SMALL=1` for the small build), then `xtask build secmon -m T3W1
--benchmark --bootloader-devel -p test`. Results go to `out/T3W1-rust/`. CI: the
`rust` and `rust-small` entries of `fault_sim`.

- `prephase_rust.py` drives the glue's real entry points by name
  (`slh_rust_set_of`, `slh_rust_sign_begin`, `slh_rust_sign_step`; FIPS 205
  SHA2-128s, a step per unit, redundant), with the same three baselines and
  J. The campaign starts at `slh_rust_sign_step`, and the check is made where
  it returns. The Rust layouts (`SignSession` and its `SessionData`, the
  pass, the platform `State`, `Params`) come from the release profile's DWARF
  (`debug = 2`: the build CI uses, unchanged).
- Stubs (`rust_stubs.c`, built by `build_stubs.py --rust`):
  `SignSession::unit` (`inline(never)`; as compiled, the platform argument
  folded in: r0 the session, r1/r2 the out slice, NULL for the unit buffer;
  it returns the unit's length; the offsets it needs are in the harness's
  memory; the baselines fail if the ABI moved), trezor-crypto's
  `sha256_Transform` under the image's SHA-256 and HMAC-SHA-256 that the
  Rust signer calls (the FNV fold, so `unit_digest` and the infection run as
  compiled), and `rng_fill_buffer`.
- `leak` as for the C. `silent`: the step refused (`-(Error + 1)`),
  `State.faults` did not move and no detection is pending. `trap`: the step
  reached a `udf` (a Rust bounds check, unwrap or abort). Traps are no leak.
  They are reported separately.
- Function names in the reports are demangled, without generic arguments.
  `glue::` is the generated instance module. A name that occurs twice gets
  `'2`, by address.

## The fault tests in layers

The simulator's campaigns and the sweep above fault one step of the second
pass. Three more layers look at what they cannot, for the C and the Rust
signer; CI runs layer 1 with the simulation (the `fault_tests` input) and
gates on it; layers 2 and 3 run by hand (the workflow inputs `world_emulation` and `mutants`), layer 3
gating when it runs (`.github/workflows/core-slh-bench.yml`).

| layer | what it finds | tool | CI |
|---|---|---|---|
| 1 | a check passed by not running what it compares: calls skipped in both passes | `call_skips.py` | in `fault_sim`'s summary |
| 2 | a signer that does not fit its world: the stack of the model's secmon, kernel or coreapp | `../stack_scrub_unicorn.py` | `world_emulation`, one job a model, by hand (the workflow input `world_emulation`) |
| 3 | a countermeasure no host test holds in place | `../mutate.py` | `mutants`, one job a signer, by hand (the workflow input `mutants`) |

### 1. Skipped calls over the whole signature

A check that compares what two computations left can also be passed by not
running them, and one of the skips is then in the first pass: no
single-step campaign sees it. `call_skips.py` does:

- the unit of a hypertree layer is corrupted in the second pass, as
  everywhere;
- up to K calls (3) are not made: any `bl` or `blx` that unit's step
  executes, in the first pass or in the second, at its first or its last
  execution in the step; every subset of them, across both passes, the
  smaller subsets first;
- the property: the corrupted unit is not in the caller's buffer when the
  second pass's step returns.

It runs the image's code from the signature's begin on in Unicorn, with the
stubs. For the C signer `--real-digest` keeps the image's `unit_digest`, so
the calls inside it are skipped too; the Rust signer (`--rust`) always runs
its digests and HMAC as in the image, over the stubbed compression, and
`--not-in` leaves out the calls the hash library makes itself (every call:
hours).

| T3W1 secmon, layer 0, up to 3 skips | subsets | leak |
|---|--:|---|
| C, before the digests' patterns (2f9f176dbf) | 17,344 | 1: `unit_digest` not called in pass 1, nor twice in pass 2 |
| C, with them | 24,858 | 0 |
| C, with them, `--real-digest` | 193,026 | 1: `sha256_Update` of the unit's bytes skipped in all three digests |
| Rust (smallft), calls outside the hash library | 71,288 | 1: the same `sha256_Update`, in `unit_digest`, three times |
| C, with the bytes-absorbed check, `--real-digest` | 182,415 | 0 |
| Rust, with the bytes-absorbed check | 66,090 | 0 |
| C, the check, `--real-digest --partial 60` (one block corrupted) | 182,415 | 2: that block's `memcpy` or `sha256_Transform` skipped in all three digests |
| Rust, the check, `--partial 60` (calls in `sha256_Update` included) | 135,650 | 2: the same |

The two routes of a skipped update are closed by the count of bytes each
digest absorbed (docs/core/misc/slh-countermeasures/recomputation.md,
Digests that cannot be skipped). The last two rows are the route the final
verification answers (SLH_FINAL_VERIFY, the same page); this campaign cannot judge that
check, as its stubbed units are no signature.

What it does not do: FORS units (their place differs per pass); the C
signer's HMAC from inside. `--partial N` corrupts only the unit's first N
bytes (60: the first block the hash compresses), for the routes inside one
block.

### 2. The signers in their world

`../stack_scrub_unicorn.py <world's ELF>` runs the benchmark's entry in the
model's own secmon, kernel or coreapp image, on that world's stack section,
for the C and the Rust signer: a key, a redundant signature in steps and
its verification with the image's own code (the HASH peripheral a model).
It reports the deepest stack and what is left of the section, a write below
it, and what the scrub leaves. The call starts where the world's caller
stands (64 B for an smcall, 256 B for a syscall, 4 KB for the coreapp
inside MicroPython; an estimate there).

On the commit that made a T2B1 stop answering (a 12 KB scrub in the
coreapp's 16 KB stack, a6e834bd42) it reports the overflow; the device run
was what found it then.

| world (default sets, small; a redundant signature) | stack | C deepest | Rust deepest | left |
|---|--:|--:|--:|--:|
| T3W1 secmon, HASH peripheral | 32,768 B | 5,832 B | 5,752 B | 26,872 B |
| T3B1 kernel, HASH peripheral | 16,384 B | 5,832 B | 5,752 B | 10,296 B |
| T3T1 kernel, HASH peripheral | 13,312 B | 5,832 B | 5,752 B | 7,224 B |
| T2T1 coreapp, software SHA-2 | 16,384 B | 7,128 B | 7,104 B | 5,160 B |
| T2B1 coreapp, software SHA-2 | 16,384 B | 7,128 B | 7,104 B | 5,160 B |

No overflow, no residue after the scrub, every operation succeeds, in all
five (CI run 51353209620).

### 3. The countermeasures removed one at a time

`../mutate.py --signer c|rust` copies the sources to a scratch tree and, in
the functions of the release path, makes one change at a time: a call or an
update removed, a condition forced, a comparison of a verdict word flipped,
a pattern zeroed. It then runs the signer's fault tests on 128f. A change
the tests fail on is killed; one they pass on survived: no host test
depends on that line. A survivor is not a bug by itself (the line may
answer a fault only the instruction-level campaigns make), it is what the
host tests do not hold in place. Each survivor is then run again with a
trap in front of its line: if the tests still pass, they never execute it
(another mode's path, an error path), and it is counted as not reached.

| signer (fault tests of 128f and 128s) | changes | killed | allowed | survived | not reached | no effect | did not build |
|---|--:|--:|--:|--:|--:|--:|--:|
| C (`slh_steps.c`) | 97 | 49 | 33 | 0 | 0 | 14 | 1 |
| Rust (`steps.rs`) | 138 | 69 | 67 | 1 | 1 | 0 | 0 |

(After the bytes-absorbed check and the tests that came with it; before
them, on 128f alone: C 23 killed of 50 reached, Rust 42 of 97.) `allowed`:
the survivors `../mutants_allow.txt` explains, each with its reason; two of
them are marked TEST GAP (the infection's nonce and block counter: no host
test sees a mask repeat). The Rust survivor: `&& same`, a refusal already
counted in its step is not counted twice; no test makes such a step. Not
reached: the whole-signature mode's final check (`--sets whole`).

## Redoing it

What each stage needs and how long it takes on one machine (T3W1 builds;
nix-shell, the repo's venv). Each stage is independent; CI runs all of them
on request, a manual run with `fault_tests` (`.github/workflows/core-slh-bench.yml`),
gated: the simulator's single faults, the sweep, the skipped calls (layer 1,
not `--partial`) and the removal check (layer 3, survivors the allowlist does
not explain); reported: the rest.

| stage | finds | command | time |
|---|---|---|---|
| 0. host tests | wrong signatures, a check a fault defeats in the C model of faults | `make -C core/embed/sec/slh/tests test test128f`; `cd rust/trezor-slh && ONLY=<config> ./switches.sh test` (ci, ci-128f, all-schemes, per-step, whole, production, ...) | 25 min; 40 min all Rust configs |
| 1a. single-step simulation | one instruction-level fault in the release step of the compiled signer | `MODEL=T3W1 FAULT_SIM=<bin> fisim/run.sh` (SIGNER=rust for the Rust one) after `xtask build secmon -m T3W1 --benchmark --bootloader-devel -p test` | 15-40 min |
| 1b. skipped calls | a check passed by not running what it compares, over both passes | `call_skips.py <secmon.elf> <stubs> --k 3` (`--real-digest`; `--rust`; `--partial 60`); in run.sh | 1-60 min |
| 2. signers in their world | a signer that does not fit its secmon, kernel or coreapp (stack, residue) | `make -C core/embed/sec/slh/tests stack_scrub_unicorn ELF=<world.elf> SCRUB_ARGS="--ops keygen,redundant,verify"` after the model's benchmark build | 5-10 min a model |
| 3. removal check | a countermeasure no host test holds in place | `make -C core/embed/sec/slh/tests mutants SIGNER=c MUTATE_ARGS="--jobs 4"` | C 40 min, Rust 20 min |
| demo (optional) | attacks on a whole signature with real bytes, with and without the countermeasure: R's copy skipped (R twice: a verifying signature with R = a6...a6), the checksum's shift skipped everywhere (decode-twice: a released signature with lowered checksum chains) | `make -C core/embed/sec/slh/tests demo_attacks DEMO=r-twice DEMO_ARGS=--build` (or `DEMO=decode-twice`; `--on`/`--off` with images built otherwise) | 10 min with the builds, 10 min without |
| demo (optional) | the single-glitch attack on the per-unit check, replayed: one glitch skips the second pass's digest of a corrupted unit; what the caller's buffer holds with every countermeasure on, without the copy check (the unit masked) and without the copy check and the masked release (the unit in plain bytes) | `make -C core/embed/sec/slh/tests demo_glitch_release DEMO_ARGS=--build` (or `--elf control=... --elf copy-off=... --elf copy-mask-off=...`; `--sweep` replays every releasing glitch of the full sweep) | 15 min with the builds, seconds without |

Reading the results: a leak in 1a or 1b is a finding (the summary says
which subset of faults); a survivor in 3 is a line to protect with a test or
to explain in `mutants_allow.txt`; an overflow or residue in 2 is a finding.

## On a change, without the full runs

The full runs are for CI. On a change to the signer's release path:

1. the host tests of the touched signer's default configurations
   (`make ... test128f`; `ONLY=ci-128f` and `ONLY=all-schemes`), and a
   host test for what the change protects against, failing without it;
2. the removal check of the changed lines only:
   `python3 core/embed/sec/slh/tests/mutate.py --signer c --since <base>`
   (minutes: only the changes on lines the diff touched); every survivor is
   killed by a new test or explained in `mutants_allow.txt`;
3. `call_skips.py --k 2` on the change's build (seconds) when the change
   touches a check or what it compares;
4. push: CI runs every stage in full and reports; read the summaries
   (a red fault-simulation job says first whether it is a finding).

## The simulator's nondeterminism, and the sweep

Until December 2026 the simulator's results varied from run to run, glitches
included: the same campaign found a leak in one run and not in the next, and
`-t 1` reproducibly missed it. The cause:
- secmon's flash segment is RWE in the ELF, so the simulator maps the code
  writable;
- a derailed run that writes into the code changes it;
- the next run of the same worker thread gets the bytes back (`load_code`),
  but not Unicorn's translated blocks, which are flushed only after a command
  bit flip;
- a stale block then decides that run, and which runs follow which depends
  on thread scheduling.

The prephases now give the simulator `sim.elf`, a copy whose executable
segments are not writable. Such a write ends its own run, and the results are
the same with any number of threads.

`glitch_sweep.py` is the deterministic cross-check, gated in `run.sh` next to
the simulator. It uses the same snapshot, stubs and leak property
(`sweep.json` from the prephase). It skips 1–8 consecutive instructions at
the first and the last execution of every address of the attacked step, one
run each. It also tries pairs of single skips, the second among the
`PAIRS` (32) instructions that run after the first (traced again with it).
The pairs are reported only. Both run a second time with
`--zero-page` (reported only): the addresses below 1 MiB, unmapped in the
image, read as zeros. Code reached by a skipped branch can use registers
that hold a small number where the compiler kept a pointer for the
intended path. Unmapped, such a load faults and the run counts as no leak,
but the device may map or alias low memory, so this pass does not count
that fault as protection. Every run starts from
the same memory and CPU context (`context_restore`), and the translated blocks
are flushed after its hooks are added. 1–2 minutes for the glitches and as
much for the pairs per target.
