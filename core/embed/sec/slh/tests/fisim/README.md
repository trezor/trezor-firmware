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
  Reported only: command bit flips (results vary from run to run), two glitches,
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
