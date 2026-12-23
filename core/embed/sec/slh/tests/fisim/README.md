# SLH release-path fault simulation (T3W1 secmon, T3B1 kernel)

Instruction-level faults on the compiled signer, the part the host tests
(`SLH_TEST_HOOKS`) cannot model, in each world that runs it on the HASH
peripheral: T3W1's secmon and T3B1's kernel (`slh_kernel_signer`). Tool:
tigger1005/fault_simulator (Rust + Unicorn, ARMv8-M) at 54350a6. CI: the
`fault_sim` job of `.github/workflows/core-slh-bench.yml`, one per world, on
every push to an SLH branch.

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

## Skipped calls over the whole signature

The campaigns above fault one step of the second pass, the first pass
intact. A check that compares what two computations left can also be passed
by not running them, and one of the skips is then in the first pass: no
single-step campaign sees it. `call_skips.py` does (the C signer; `run.sh`
runs it and reports):

- the unit of a hypertree layer is corrupted in the second pass, as
  everywhere;
- up to K calls (3) are not made: any `bl` or `blx` that unit's step
  executes, in the first pass or in the second, at its first or its last
  execution in the step; every subset of them, across both passes;
- the property: the corrupted unit is not in the caller's buffer when the
  second pass's step returns.

It runs the image's code from `slh_sign_begin` on in Unicorn, with the
stubs. `--real-digest` keeps the image's `unit_digest`, so the calls
inside it are skipped too.

| T3W1 secmon, layer 0, up to 3 skips | subsets | leak |
|---|--:|---|
| before the digests' patterns (2f9f176dbf) | 17,344 | 1: `unit_digest` not called in pass 1, nor twice in pass 2 |
| with them | 24,858 | 0 |
| with them, `--real-digest` | 193,026 | 1: `sha256_Update` of the unit's bytes skipped in all three digests |

The last is the route the patterns do not cover (the digests are computed,
over nothing of the unit): open, see the countermeasures' Not done.

What it does not do: the Rust signer; FORS units (their place differs per
pass); a fault that corrupts part of a unit (it corrupts every byte, so a
hash block skipped in every digest hides nothing); skips inside the HMAC.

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
