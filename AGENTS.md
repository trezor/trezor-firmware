# AGENTS.md

Compact guide for AI coding assistants working in this repo. Verify commands against the
Makefiles if in doubt; this file only captures what is non-obvious.

## Environment setup

- This is a monorepo. Top-level dirs: `core` (Trezor Core firmware, MicroPython + Rust + C),
  `legacy` (Trezor One, C), `crypto` (C crypto lib), `storage` (NORCOW, C), `python` (trezorlib + `trezorctl`),
  `common` (coin defs + protobuf), `rust` (standalone Rust crates), `tests` (integration suite), `tools`, `vendor` (submodules).
- **All system deps come from `nix-shell`, all Python deps from `uv`.** Every command below assumes both are
  active. Check with `echo $IN_NIX_SHELL $VIRTUAL_ENV`; if either is empty (or `xtask`/`pyright`/`ruff` is not
  found), set up from the repo root:
  ```sh
  git submodule update --init --recursive --force
  nix-shell                    # system deps (Rust nightly, SDL2, clang, protoc, ...)
  uv sync                      # Python deps into .venv (re-run when uv.lock changes)
  source .venv/bin/activate
  ```
  For a one-off command without an interactive shell: `nix-shell --run "uv run <command>"` (this is what CI does).
- Extra deps: `nix-shell --arg fullDeps true` (upgrade/monero tests: bitcoind, old emulators),
  `--arg devTools true` (OpenOCD, gdb, arm-gcc), `--arg pythonTest true` (Python interpreters for `tox`).

## Builds (core)

- Builds go through `xtask` (a venv entry point wrapping `cargo xtask` in `core/embed/`; it compiles itself on
  first use). `xtask build <project> -m <model>` — **`-m` is required**. Models: `T2T1`, `T2B1`, `T3B1`,
  `T3T1`, `T3T2`, `T3W1`, discovery boards `D001`–`D003` (case-insensitive). The core Makefile defaults to
  `TREZOR_MODEL=T3W1`. Projects: `firmware`, `bootloader`, `boardloader`, `prodtest`, `secmon`, ...
  Artifacts land in `core/build/artifacts/<MODEL>/`, symlinked as `artifacts/latest`.
- Emulator: `xtask build firmware --emulator -m <model> [-p <preset>]` (~1 min). Embedded: drop `--emulator`.
- **Build presets** (`-p <name>`, defined in `core/embed/xtask/presets.toml`, docs in `docs/core/build/xtask.md`).
  CLI flags override presets (e.g. `-p test --frozen false`). Personal presets go in git-ignored
  `core/embed/xtask/user-presets.toml`.
  - No preset: non-frozen (Python read from `core/src`, edits need no rebuild), **no debuglink**.
  - `-p test`: frozen + debuglink + no animations — the build CI uses for device/UI/click tests.
  - `-p test-live`: like `test` but non-frozen. **Best default for agents**: works for unit tests *and*
    device/UI tests, and Python edits are picked up on emulator restart without rebuilding.
  - `-p dev`: non-frozen + ASAN.
  - **Debuglink comes only from `--debug-link`** (set by the `test*` presets); `--pyopt false` alone does not
    enable it. Without debuglink, pytest fails with `RuntimeError: No debuggable device found`.
- Other flags: `--btc-only`, `--production`, `--bootloader-devel` (exclusive with `--production`), `--asan`,
  `--disable-tropic`, `--k1n1`, `--debug`. See `xtask build --help`.
- Legacy (Trezor One) builds are separate: see `docs/legacy/index.md`.

## Running the emulator

- `./core/emu.py` runs the last built emulator (`artifacts/latest`). Agents have no display: **always pass
  `-h` (`--headless`)**, otherwise it dies with `SDL_Init error`. `-h` also disables animations.
- Simplest and safest — run a command against a throwaway emulator that is torn down afterwards
  (exit code is propagated):
  `./core/emu.py -h -t -P <port> -q -c pytest tests/device_tests -k test_msg_ping`
  (`-t` temporary profile, `-P` UDP base port, `-q` silences emulator logs, `-c` runs the rest as a command).
- Long-running emulator (to iterate with several pytest/`trezorctl` calls):
  ```sh
  setsid nohup ./core/emu.py -h -P <port> -p <name> >/tmp/emu-<name>.log 2>&1 </dev/null &
  # wait for "Emulator ready" in the log, then:
  export TREZOR_PATH=udp:127.0.0.1:<port>
  pytest tests/device_tests -k <name>; trezorctl get-features
  kill "$(cat ~/.trezoremu/<name>/trezor.pid)"   # stop it
  ```
  The profile (`~/.trezoremu/<name>/`) holds flash, `trezor.pid` and the Tropic model log; `-e` erases it on start.
  Plain `nohup ... &` gets killed with the spawning shell. Stop the emulator by killing the **`trezor.pid`
  process** — `emu.py` then shuts down cleanly. Killing the `emu.py` process itself orphans `firmware-emu`
  and `model_server`.
- T3W1 (Safe 7) needs the Tropic01 model server; `emu.py` starts and stops it automatically on a free
  TCP port. With `--no-tropic-emulator` the emulator expects a manually started `model_server` on TCP 28992.
  `Fatal: tropic_pin_unmask_kek failed` on startup = stale state between flash and model server; restart
  with `-e` (or `-t`).

## Tests

- **Core unit tests** (MicroPython, run inside `firmware-emu`, not pytest): `make -C core test`, single file:
  `make -C core test TESTOPTS=test_apps.bitcoin.address.py` (files live in `core/tests/`; ~2 min for all).
  - Needs a **non-frozen** build (no preset, `-p test-live`, or `make -C core build_unix`). A frozen build fails
    with a bare `OSError: 19` / `Task #1 terminated`.
  - On **T3W1**, start the Tropic model first (unit tests don't go through `emu.py`), otherwise
    `Fatal: Failed to initialize Tropic driver`:
    `model_server tcp -c tests/tropic_model/firmware_config/current.yml &` — stop it afterwards and never run it
    while an `emu.py` T3W1 emulator is up (same port).
- **Device tests** (pytest against an emulator built with debuglink): `make -C core test_emu` (starts its own
  temporary emulator via `emu.py -c`), or `pytest tests/device_tests ...` against a running one.
  - Select: `-k <name>`, `-m <marker>` (markers in `tests/REGISTERED_MARKERS`), or a file path. Via make:
    `TESTOPTS="-x -k test_msg_ping" make -C core test_emu`.
  - Tests adapt to the running emulator's model. To test another model, rebuild with `-m <model>`.
  - Tests are randomized (pytest-random-order); the seed is printed in the header. `PYTEST_TIMEOUT=<sec>`
    sets the per-test timeout.
- **UI tests** compare screenshot hashes in `tests/ui_tests/fixtures.json`.
  - Full suite: `make -C core test_emu_ui` (check), `make -C core test_emu_ui_record` (re-record).
  - Single test: `pytest tests/device_tests -k <name> --ui=test`. **Do not add `--ui-check-missing` to a subset
    run**: it reports every test that did not run as missing and fails. Worse, with `--ui=record` it *removes*
    them from `fixtures.json`. To re-record a subset, use `--ui=record` alone. Same reason: never
    `tests/update_fixtures.py local --remove-missing` after a subset run.
  - On failure, check `tests/ui_tests/screens/<test>/actual/` and `tests/ui_tests/reports/test/` (`index.html`,
    `diff/`); `./tests/show_results.py` opens the report.
- Click tests: `make -C core test_emu_click[_ui]`. Persistence tests (spawn their own emulators):
  `make -C core test_emu_persistence[_ui]`. Prodtest: `make -C core build_prodtest_emu test_emu_prodtest`.
- Upgrade tests: `nix-shell --arg fullDeps true`, `tests/download_emulators.sh <model>`, then
  `make -C core test_emu_upgrade` (limit with `TREZOR_UPGRADE_TEST=T2T1,T3W1`).
- Python client: `make -C python test` (quick, current interpreter); full matrix as CI:
  `nix-shell --arg pythonTest true --run "unset LD_LIBRARY_PATH && cd python && uv run tox"`.
- Rust: `make -C core test_rust` (embedded crates), `make -C core clippy`, `make -C rust check` (standalone crates).
  `rust/trezor-ward` has more checks, the steps of `.github/workflows/ward.yml`. Run them from the crate's
  directory in its own shells: `nix develop .#ward --command <step>` (pinned nightly, embedded and WebAssembly
  targets, `cargo-hack`, `cargo-llvm-cov`, `wasmtime`) or `nix develop .#ward-msrv --command <step>` (its
  `rust-version`).
- Crypto: `make -C crypto` then e.g. `crypto/tests/test_check`. Storage: `make -C storage/tests build tests_all`.
- Coverage: `make -C core coverage` (builds a frozen emulator if needed). CI threshold is 85%.
- **Writing tests** (and reviewing them): device tests run on 12 firmwares (6 models, each Bitcoin-only and
  universal) and already take very long, so keep them coarse.
  - Logic that can be tested without a host round trip (a classifier, parser or validator) gets its
    case-by-case coverage in a core unit test (`core/tests/`).
  - Device tests cover what a unit test cannot: the wiring in each handler and the confirmation flow. Do not
    re-run the unit-tested cases there. A few representative inputs suffice, and a test of the flow itself
    (e.g. confirmed or rejected) needs just one.
  - Use one representative per class of input (if negative numbers must fail, test -3, not also -1 and
    -712) and do not take a cartesian product over independent parameters.
  - Legacy has no unit tests. That does not justify a full matrix of device tests.

## Parallel agents / worktrees

Multiple emulators coexist only if each has its own port block and profile. Each emulator uses
**6 consecutive UDP ports** from its base (default 21324): wire, debuglink, FIDO2, VCP, BLE ×2.

- Always pass a unique `-P <port>` (above 30000, spaced ≥ 8 apart) and `-t` or `-p <name>`; never use the
  default port 21324 or the default profile `/var/tmp`.
- Always export `TREZOR_PATH=udp:127.0.0.1:<port>` for pytest/`trezorctl` against a running emulator —
  otherwise they probe 21324 and may attach to **another agent's emulator**. (`emu.py -c` sets it for you.)
- Isolate make targets with `TREZOR_UDP_PORT=<port> make -C core test_emu*`; set
  `TREZOR_PROFILE_DIR=<unique dir>` for `make -C core test` (it binds no ports but shares `/var/tmp`).
- Stop only your own emulator (`kill "$(cat <profile>/trezor.pid)"`). **Never** `pkill -f firmware-emu` or
  `pkill -f model_server` — that kills every agent's processes.
- Machine-wide singletons, one at a time:
  - The Tropic model on TCP 28992: T3W1 unit tests (the binary defaults to that port) and T3W1 upgrade
    tests (emulators before 2.9.4 are not configurable). `emu.py` and `prodtest_emu.py` start their own
    model on a free port, so interactive **T3W1** emulators no longer collide; for the tests above, use
    other models (T3T1, T2T1) in parallel worktrees, or take turns.
  - Runs that spawn their own emulators with `--control-emulators` (`*_multicore`, `test_emu_persistence*`,
    `test_emu_upgrade`) and `test_emu_prodtest` — their ports are fixed (base 20000), so concurrent runs collide.

## Style, types, lint

- `make style` applies all formatters (ruff fix + format, clang-format for C/proto, rustfmt, changelog,
  translation JSON sort) and then runs the type/lint checks.
- `make style_check` is the full CI gate (~1 min): pyright, flake8, ruff, pylint, rustfmt, clang-format,
  changelog, translations, yamllint, editorconfig, docs summary. Run it before committing.
- `make pystyle_quick_check` — fast pre-commit (ruff format check + import order).
- **Python formatter/linter is ruff** (plus flake8 and pylint). **Typechecker is pyright, not mypy**:
  `make typecheck` (repo) and `make -C core typecheck` (firmware sources).
- Python files subject to linting are selected by `tools/style.py.include` / `tools/style.py.exclude`.

## Generated files

- `make gen` regenerates all generated files; `make gen_check` (CI gate) verifies they are up to date.
- **Never hand-edit or resolve merge conflicts in generated files.** Run `make gen` and commit the result,
  e.g. right after a rebase/merge.
- A new generator of checked-in files needs a target in `gen` and a matching `*_check` target in `gen_check`
  (top-level `Makefile`), otherwise CI does not verify its output.
- Generated artifacts include: `core/mocks/generated/*` (from C module comments), every `*.py`/`*.rs` next to a
  `*.mako` template (coin/token lists, translated strings), protobuf classes in `core/src/trezor/messages` and
  `python/src/trezorlib/messages` (from `common/protob/*.proto`), plus FIDO icons, vendor headers, bootloader
  hashes, linker scripts, ...
- Translations: after editing `core/translations/en.json` run `make -C core templates` (sorts keys, regenerates
  translation data and the Rust string table `core/embed/rust/src/translations/generated/translated_string.rs`),
  verify with `make -C core translations_check`. Without it the new string is not compiled into the firmware.

## Design and review

These apply both when writing a change and when reviewing one. A review opens with the design verdict,
before any line-level findings.

- **Extend before adding.** Before adding a protobuf message, `MessageType`, handler or module that resembles
  an existing one, check whether the existing one can be parameterized, with the difference isolated in a
  table, argument or callback. Ask what the next instance will cost. Wire messages are permanent API and each
  one costs generated code in three languages. Duplication is sometimes right, but only as a stated decision:
  say in the commit message why the existing code does not fit.
- **Protobuf names**: check new message and field names against the existing ones for consistency and
  ambiguity.
- **Docs**: update anything under `docs/` that the change makes stale. Document a new workflow in
  `docs/common/message-workflows.md` only if its message sequence varies (as in `SignTx` or the entropy
  check), or in a separate file under `docs/common/` if the flow is large. A fixed sequence, such as one
  request and one response, needs no entry.

## Comments

These apply both when writing a change and when reviewing one. The default is no comment.
If new code needs a comment to be understood, or the comment is hard to write, the code is probably
unclear. Consider improving the code first (a better name, a smaller function, an assert).

- A comment must tell the reader something that the code does not. The valid kinds:
  - **Hazard**: an invariant, an ordering constraint or a security reason that a plausible edit would break.
  - **Context**: a fact from elsewhere (another module, a spec, the hardware) that the reader needs here.
    Cite the source (e.g. BIP-32, SLIP-39) instead of paraphrasing it.
  - **Summary**: one line for a block that takes much longer to read than the line does.
- Avoid a comment that goes stale when other code changes, e.g. one that names the callers of the
  function. Nobody who edits the other code will know to update it. State what the code requires ("the
  caller holds the lock"), not who meets the requirement today. An exception needs a strong reason.
- Describe the code as it is. Do not write what the code was before, why it changed, which alternatives
  were rejected or what was discussed. That belongs in the commit message. Test: the comment must make
  sense to a reader who has seen neither the diff nor the conversation.
- Do not restate the code. If the comment carries about the same information as the code it describes,
  delete it.
- Every word costs the reader time. Use the shortest text that carries the point. One line is normal;
  more than three lines needs a reason.
- Write in the style of Simplified Technical English: sentences of at most 20 words, active voice, present
  tense, one statement per sentence. Use one term for one thing, namely the identifier's name.
- Update or remove comments that the change makes stale. Leave unrelated comments alone.

## Security model

The firmware protects the properties below against an attacker who may control the host completely (computer,
USB or Bluetooth stack, connected software), take physical possession of the device and attack it invasively,
replace it or tamper with it unnoticed (evil maid), or tamper with it in the supply chain. Check every change
against them, both when writing it and when reviewing it. They are listed by how often they matter.

- **Confirmation integrity**: what the device shows is accurate, and security-critical actions require
  confirmation on the device that cannot be bypassed. This is the main thing to check in a new workflow and in
  any change to an existing workflow or to the UI. The design of a new workflow starts from the question of
  what the user needs to confirm. Security-critical actions include transaction details, the receiving address,
  the spending policy established at setup (passphrase, multisig cosigner set), message signing, settings that
  weaken protection (safety checks, PIN, auto-lock) and any release of secret material.
  - For each parameter ask: could a malicious host choose its value to harm the user without the screen
    revealing it? If so, the user has to confirm it, unless it is signed or otherwise bound to something
    trusted (e.g. a signed token definition or a SLIP-24 payment request).
  - Anything the device lets the user inspect has to be accurate and complete, even if confirming it is
    optional or the data is bound to something trusted. A details screen that shows only part of what
    it claims to show misleads the user. Either show the content in full or do not offer the inspection.
  - Show nothing else. Every unnecessary screen takes the user's attention away from what matters.
  - When in doubt, be consistent with comparable flows elsewhere in the firmware.
- **Declared privacy**: where the firmware requires user confirmation before disclosing data to the host, the
  confirmation cannot be bypassed. For newly released data, consider whether it needs such a confirmation. It
  rarely does, since even most XPUBs are exported without asking. The known exceptions:
  - XPUBs of subtrees that derive symmetric keys or other secrets which look quantum-safe (BIP-85, and
    SLIP-15 and SLIP-16, which both derive their keys by SLIP-11). An attacker who harvests the XPUB now and
    breaks it with a quantum computer later obtains the private keys of the subtree and with them those secrets.
  - XPUBs at depth 0 or 1 (e.g. `m` or `m/84'`). A shallow XPUB covers a large subtree, which may contain
    such secrets; the root covers all of them. Purposes whose depth-1 nodes are used by third-party wallets
    are exempt.
  - The XPUB rules are implemented by `is_xpub_export_restricted()` and `validate_xpub_export()` in
    `core/src/apps/common/paths.py`, which list the denied and exempt purposes.
  - SLIP-25 accounts, which the user may want to hide even from a host that is allowed to see the other
    accounts. The user has to unlock them first.
- **Seed confidentiality**: the seed and derived keys cannot be extracted from the device, except through the
  backup mechanism initiated by the user. Exporting a private key is acceptable only as an intended feature.
  BIP-32 and SLIP-10 private keys are not exported. SLIP-21 keys may be exported only from paths dedicated to
  export. The policy for these paths is still under development, so ask when a change touches it.
- The remaining properties need attention when a change touches their code:
  - **PIN protection**: the PIN cannot be bypassed, and the number of PIN attempts is limited.
  - **Firmware integrity**: only genuine firmware and bootloader run without the user being warned.
  - **Device authenticity**: the firmware helps establish that the device is genuine, e.g. by attestation.
  - **Plausible deniability**: after reboot, the device gives no external indication of how many passphrases
    it has been used with.
  - **Availability**: a remote attacker cannot make the device permanently unusable.
- CoinJoin is no longer supported by Trezor Suite and its code is legacy. Treat issues specific to it
  leniently.

Two rules apply when a change touches the code they concern:

- **Safety checks**: code whose behaviour depends on the safety check level (e.g. a path check that passes
  when the level is not `Strict`) must follow `docs/common/safety-checks.md`, in particular the warnings
  required when the checks are disabled.
- **Build gating**: the properties hold only for a production build, which must not include debuglink,
  development keys, the insecure RNG or the storage test mode. When a change touches a build
  option, feature flag or `#ifdef` that guards one of them, check that it still does. If a forbidden
  combination can be built, make `xtask` reject it.

## Conventions

- **Conventional Commits**: `type(scope): subject`, scope one of
  `common|core|crypto|legacy|python|storage|tools|vendor` (optional but preferred), e.g. `feat(core): ...`.
  Subject under 50 chars; details as `-` bullets in the body. See `COMMITS.md`; hooks in `docs/git/hooks/`.
- **Changelog entries** for user-facing changes (features, fixes, behavior changes): a one-line file
  `<component>/.changelog.d/<issue>.<type>` ending with a period, types
  `added|changed|deprecated|removed|fixed|security|incompatible`; model-specific entries start with `[T2T1]`
  etc.; if there is no issue number, name the file `+<name>.<type>` (an orphan fragment). Refactors, tests and
  internal changes instead put `[no changelog]` in the commit message (conventionally as the last line).
  See `docs/misc/changelog.md`.
- Fixup commits are blocked from merging (CI `block-fixup`).
- New pytest markers must be registered in `tests/REGISTERED_MARKERS`. Scope tests to models with
  `@pytest.mark.models(...)`; shortcuts (`MODEL_SHORTCUTS` in `tests/conftest.py`): `core`, `legacy`, `t1`,
  `t2`/`tt`, `safe`, `safe3`, `safe5`, `delizia` (T3T1), `eckhart` (T3W1). Layout names: `bolt` (T2T1),
  `caesar` (Safe 3), `delizia` (Safe 5), `eckhart` (Safe 7).

## Reference docs

- Build/emulator/embedded: `docs/core/build/`. Emulator features: `docs/core/emulator/`. Test types:
  `docs/tests/`. Misc: `docs/misc/` (`generated-files.md`, `changelog.md`, `contributing.md`, `git-hooks.md`).
