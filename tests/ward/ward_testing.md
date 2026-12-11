# WARD testing

How to set up, run and read every WARD test: the automated suites, the end-to-end stack, and
interactive testing from a shell. Tests that put the device against a hostile host, replica or
WARD Manager are collected in [WARD adversarial testing](ward_adversarial_testing.md).

## Setup

### Checkouts

| Repository | Branch | Worktree (`$FW`, `$SUITE` below) |
| --- | --- | --- |
| [trezor/trezor-firmware](https://github.com/trezor/trezor-firmware/tree/petrsusil/ward-draft) | `petrsusil/ward-draft` | `trezor-firmware/.worktrees/ward-draft` |
| [trezor/trezor-suite](https://github.com/trezor/trezor-suite/tree/petrsusil/ward-draft) | `petrsusil/ward-draft` | `trezor-suite/.worktrees/ward-draft` |

```sh
export FW=~/GitHub_authdb/trezor-firmware/.worktrees/ward-draft
export SUITE=~/GitHub_authdb/trezor-suite/.worktrees/ward-draft
```

Once per checkout:

```sh
# firmware: the worktree has no virtualenv of its own; it uses the main checkout's
(cd ~/GitHub_authdb/trezor-firmware && uv sync)
cd "$FW" && git -c protocol.file.allow=always submodule update --init --recursive

# Suite
cd "$SUITE" && yarn install
```

### Every firmware shell

```sh
cd "$FW"
nix-shell
source ~/GitHub_authdb/trezor-firmware/.venv/bin/activate
export PYTHONPATH=$PWD/python/src   # this branch's trezorlib, not the main checkout's

# The venv's `xtask` builds the MAIN checkout. This one builds the worktree:
xtask_draft() { python -c 'import sys; sys.path.insert(0, "core/tools"); from trezor_core_tools.xtask import main; sys.exit(main())' "$@"; }

# Runs pytest node ids against a throwaway emulator (temporary profile, its own port block).
EMU=${EMU:-core/build/artifacts/T3T1/firmware-emu}
ward_device_test() { ./core/emu.py --executable "$EMU" -h -t -P 38000 -q -c pytest -p no:cacheprovider "$@"; }

# Runs firmware unit-test FILES inside the emulator binary.
ward_unit_test() { (cd core/tests && MICROPYTHON="$FW/$EMU -X heapsize=2M" TREZOR_PROFILE_DIR="$(mktemp -d)" ./run_tests.sh "$@"); }
```

### Emulator builds

Every build writes `core/build/artifacts/<MODEL>/firmware-emu`, so building another variant
replaces the previous one of the same model.

| Build | Command | Used by |
| --- | --- | --- |
| Connect build | `xtask_draft build firmware --emulator -m T3T1 -p test --frozen false --ward` | unit tests, most device tests |
| Stack build | `xtask_draft build firmware --emulator -m T3W1 -p test-live --ward`, or for `--model T3T1` the same with `-m T3T1` (`--ward` compiles in the WARD module, `trezorward`, and the AES-GCM WARD seals leaves with) | the stack |
| MVP build (no WM) | the connect build, plus `--ward-without-wm` | tests marked `ward_wm("without")`; every other WARD test skips |
| Without WARD | any build without `--ward`, as the rest of CI builds the firmware | none: the firmware answers every WARD message as unknown, and every WARD test skips |

The builds are not frozen: firmware Python edits are picked up when the emulator restarts. A new
or changed protobuf message needs a rebuild, because message definitions are compiled in. Switching
`--ward-without-wm` on or off also needs the upymod build cache removed first
(`rm -rf core/build/{debug,release}/build/upymod-* core/build/{debug,release}/deps/*upymod*`),
or the emulator keeps the previous `utils.USE_WARD_WM`.

Every WARD message is experimental: the device answers it only with experimental features
enabled. The device tests enable them themselves (`pytest.mark.experimental`) and the stack starts
its emulators with them. For an emulator driven by hand, start it with
`core/emu.py -s --experimental` (`--experimental` needs `-s` or `--mnemonic`), or run
`trezorctl set experimental-features on`.

### Suite shell

```sh
cd "$SUITE"
```

## Running everything

| What | Command | Shell |
| --- | --- | --- |
| Device tests, connect build (about 18 minutes) | `ward_device_test tests/device_tests/misc/test_ward.py tests/device_tests/ward` | firmware |
| Device tests, MVP build | `ward_device_test tests/device_tests/misc/test_ward_entries.py tests/device_tests/misc/test_ward_catch_up.py` | firmware |
| Device tests, THP | `EMU=core/build/artifacts/T3W1/firmware-emu ward_device_test tests/device_tests/thp -k ward` | firmware |
| trezorlib, launcher and mock WM | `WARDD_SUITE_DIR=$SUITE pytest python/tests/test_ward_trie.py python/tests/test_ward_relay.py tests/test_ward_stack.py tests/test_ward_wm.py` | firmware |
| Rust relay client | `(cd rust/ward-relay && WARDD_SUITE_DIR=$SUITE cargo test --features codec)` | firmware |
| ward-core, wardd | `yarn workspace @trezor/ward-core test:unit --coverage=0` and `yarn workspace @trezor/wardd test:unit --coverage=0` | Suite |
| End-to-end stack, no windows | `python tools/ward_stack.py --headless --once` | firmware |
| End-to-end stack, one test per step (as CI) | `make -C core test_ward_stack` | firmware |

`python/tests/test_ward_relay.py` runs part of its tests against the real wardd only when
`WARDD_SUITE_DIR` points at the Suite worktree; without it those are skipped.

## The end-to-end stack

`tools/ward_stack.py` starts every component in its own terminal, each with its own log in the run
directory it prints:

| Terminal | Log | What it is |
| --- | --- | --- |
| Evolu relay (database) | `relay.log` | the relay the replicas sync through, with its development Quota Manager (`--qm-port`); logs each message stored and retrieved, and each write it refuses |
| WARD Manager | `wm.log` | `packages/wardd/src/wmCli.ts`; logs every enrolment, attestation and advance |
| wardd | `wardd.log` | device 1's daemon; logs every call and each replica rebuild |
| Trezor emulator | `emulator.log` | device 1; WARD lines only, unless `--emulator-full-log` |
| wardd (second device) | `wardd2.log` | device 2's daemon, idle until the adapter starts it; runs with `--adversarial-tests` |
| Trezor emulator (second device) | `emulator2.log` | device 2, the same wallet (SLIP-14 seed) |
| WARD adapter | `adapter.log` | `tools/ward_stack_adapter.py`: the scripted session below |

```sh
python tools/ward_stack.py                       # terminals, emulator displays shown
python tools/ward_stack.py --confirm-delay 1     # leave each screen up for a second
python tools/ward_stack.py --headless --once     # no windows; stop after one session
python tools/ward_stack.py --full-log            # also merge every log into full.log
python tools/ward_stack.py --model T3T1          # codec v1 instead of THP (T3W1, the default)
python tools/ward_stack.py --headless --target 5 # test step 5 alone, after a short setup
python tools/ward_stack.py --mvp                 # the MVP session: no WM, an emulator built --ward-without-wm
python tools/ward_stack_steps.py RUN_DIR         # rewrite RUN_DIR/steps/ from RUN_DIR/full.log
tools/ward_stack.py --stop RUN_DIR               # stop it from anywhere
```

**Step logs.** After every session, and when the stack stops, `RUN_DIR/steps/` gets one Markdown
file per adapter step, listed in `steps/index.md` (`--no-step-logs` turns them off). Each says what
the section and the step test; lays out every message the components logged while the step ran,
one row per message in time order and one column per component; and ends with the verdict --
what the stack CAUGHT (a component refused something the step attempts: an older head, a stale
session, a sync without the WM) and what PASSED (the adapter's check and what it saw) -- and a
link to `<step>.diagram.md`, the same messages as a Mermaid sequence diagram. A step's window
runs from the previous step's `ok`/`FAIL` line to its own, cut from `full.log`, which the stack
collects for them.

On T3W1 the adapter talks THP: it pairs by code entry, reading the code over debuglink, and asks
for a credential, which the Evolu identity key it opens the store with requires. Each device
therefore first shows the pairing and Suite Sync prompts.

In the adapter's terminal, Enter reruns the session and `q` stops the stack. In the WARD Manager's
terminal, Enter stops the WM and Enter again starts it; creating or removing `RUN_DIR/wm.down` does
the same.

Each step builds on the state the previous ones left. A run prints `ok` or `FAIL` for each.
`--target N` tests step N alone on a fresh stack, after a setup that rebuilds what its section
stands on; `tools/ward_stack_test.py` (`make -C core test_ward_stack`) runs every step that way,
as CI does. The stack starts its emulators with experimental features enabled (`emu.py
--experimental`), which every WARD message needs.

The WM session has 98 numbered steps in the thirteen sections below, the MVP session 10. Counters
are relative to the head a run starts at, so the steps below name no absolute counter.
Preparations (`prep ok|FAIL`) change the stack or rebuild state; they are unnumbered and are not
checks of their own.

**one session through wardd**

1. store opened
1. the relay admits the wallet: storage at its Quota Manager
1. synced with the WM
1. entry written and adopted
1. entry read back on screen
1. the WM attested this session's head: no freshness warning
1. pointer written and adopted
1. pointer read follows one hop to the target's value
1. entry updated and adopted
1. pointer sees the update
1. three queued changes flushed as one batch
1. entry deleted and adopted
1. pointer to a deleted entry reads as not found
1. replica and WM agree

**the same device with the WM down**

*Preparation (unnumbered): the stack takes the WM down.*

1. wardd reports the WM unavailable
1. sync without the WM fails: wardd answers `wm_unavailable`
1. read proves against the last adopted head, under the warning dated by the WM's last attestation

**a second device, and conflicting changes queued offline**

*Preparations (unnumbered): the stack brings the WM back up after the changes are queued; at
the end, the replicas of both hosts and the WM hold the same head, which the stack backs up for
the WM restore below.*

1. second device started: its own wardd and emulator
1. device 2's wardd filled its replica from the relay, without the WM
1. device 2 caught up without the WM, for this session only
1. device 2 reads what it caught up to, under the warning
1. both devices queued contact1 and contact2 offline, with different values
1. device 1 flushed its queue: one transition with both contacts
1. the WM accepted it
1. the relay stored it (Evolu)
1. device 2's wardd received device 1's transition from the relay
1. device 2 synced to the WM head
1. device 2 was shown both conflicts
1. contact1 resolved KEEP ORIGINAL, contact2 KEEP NEW: one transition
1. device 2 reads contact1 = alice_from_A (original kept)
1. device 2 reads contact2 = bob_from_B (new kept)
1. device 2's queued contact1 became an offline copy of the original
1. device 1 reads contact1 = alice_from_A
1. device 1 reads contact2 = bob_from_B with no warning: the WM attested the head

**device 1 moves on; device 2 without the WM**

*Preparation (unnumbered): the stack takes the WM down after device 1's write.*

1. device 1 progressed: contact3 written with the WM up
1. device 2's wardd received it from the relay
1. device 2 caught up one change without the WM, for this session only
1. device 2 reads contact3, under the warning dated by the WM's last attestation

**adversarial tests (wardd serves an older state)**

*Preparation (unnumbered): the stack brings the WM back up after the two steps.*

1. ADVERSARIAL: an older head than device 2 stored, offered as a catch-up, is refused
1. ADVERSARIAL: a read answered from that older tree is refused

**add an entry, then delete it**

1. a write from the session before the WM restart is refused
1. entry added: the root moved
1. entry deleted: device 1 adopted the root from before the add
1. device 2's replica rebuilt the same root from the relay

**the WM restored from a backup, rolled forward**

1. WM restored from the backup (taken when both replicas and the WM agreed)
1. device 1 found the restored WM behind its head during sync, and the user approved the
   roll-forward
1. device 1 signed the changes since the backup again; the WM accepted them in order
1. device 1 showed when the WM accepted the last restored change
1. the WM is back at device 1's head, and the replica agrees
1. device 1's next sync adopts the restored head: nothing is left to roll forward

**the relay is missing a transition**

The relay runs with its development Quota Manager, as Suite Sync does. The wallet's storage there
is used up, so the relay refuses device 1's next transition while the WM accepts it.

*Preparation (unnumbered): the stack uses up the wallet's storage at the relay (the QM's
`/dev/owner-limit`, 1 byte).*

1. device 1 wrote a change and the WM accepted it
1. the relay refused device 1's records: wardd 1 holds them, waiting (`quota_full`)
1. device 2's wardd cannot build the WM's head from the relay: behind
1. device 2 cannot sync to a head its wardd cannot build: wardd refuses before it asks the device
   to adopt (`internal: this replica does not hold the link into the WM head`); the device sees
   only `WardSync`
1. storage added: wardd 1 sent the waiting records again
1. device 2's wardd received the missing transition: no longer behind
1. device 2 synced to the WM's head
1. device 2 reads the entry written while the relay was full

**a rollback before the local replica catches up**

The relay misses device 1's next transition again, and device 2 rolls back (`WardSync`, then
`WardRollback` in the same round) to the newest WM-attested head its wardd can build instead of
waiting for the records: they arrive only after the rollback, already reverted.

*Preparation (unnumbered): the stack uses up the wallet's storage at the relay.*

1. device 1 wrote a change and the WM accepted it
1. the relay refused device 1's records: wardd 1 holds them, waiting
1. device 2's wardd cannot build the WM's head: behind
1. device 2's wardd offers the newest head it can build as a recovery target
1. device 2 rolled back to it: the WM accepted the revert, one counter above its head, with the
   target's root
1. device 1's wardd cannot build the rollback yet: behind (the relay refused it too)
1. storage added: both wardds sent their waiting records
1. both replicas build the rollback with the target's root: device 1's late change arrived reverted
1. device 1 adopted the rollback, which undoes its own late change
1. device 1 reads late2 as not found: rolled back
1. device 2 still reads late1, written before the rollback target

**GAP: a device stranded on a rolled-back branch**

A known gap, reproduced ([stranded devices](../../docs/ward/gaps.md#3-recovery-availability-and-stranded-devices);
the firmware side is `test_ward_gap_a_rolled_back_device_cannot_adopt_without_its_links`). Device
1 writes a change while the relay refuses records; device 2 writes on top of it through device 1's
wardd, then rolls back to the head before device 1's change through its own. Device 1 is left on
its change, and no host holds the whole path. The STRANDED steps expect the refusals of today;
when the gap is closed they fail and say so.

*Preparation (unnumbered): the stack uses up the wallet's storage at the relay.*

1. device 1 wrote a change and the WM accepted it
1. the relay refused device 1's records: wardd 1 holds them, waiting
1. device 2's wardd cannot build the WM's head: behind
1. device 2, through device 1's wardd, wrote on top of device 1's change
1. device 2 rolled back through its own wardd: the WM accepted the revert
1. STRANDED: device 1 cannot sync through device 2's wardd: the host cannot continue the chain (it
   lacks the links from device 1's change up to the rollback)
1. STRANDED: device 1 cannot rejoin through device 2's wardd (it cannot name a fork point)
1. STRANDED: device 1 cannot roll back to the target through device 2's wardd
1. STRANDED: device 1 cannot sync through its own wardd (it lacks the rollback)
1. storage added: both replicas build the rollback
1. with the whole path on its host, device 1 adopts the rollback

**sticky policies: backed up automatically, restored on confirmation**

1. device 1 registered a policy on its screen: kept offline, queued for backup
1. device 1's next flush backed it up to WARD without asking: one transition, accepted by the WM
1. device 1 still keeps the policy offline: its queued record became a kept copy
1. host 2's wardd received the backup from the relay
1. device 2 restored the policy from WARD after its user confirmed, and keeps it
1. device 2 reads the policy from its own offline store, with no host proof and no WM
1. keeping the identical policy again is a no-op that asks nothing

**key export: a host reads one application's values with its released key**

1. device 1 wrote an entry in two applications of the wallet
1. device 1 exported one application's content key after its user held to confirm
1. with that key alone, host 1 decrypted the application's entry from its replica
1. the key does not open the other application's entry
1. host 2 decrypted the entry with the key, from its replica filled from the relay

**GAP: a revert hides a queued conflict**

A known gap, reproduced ([a revert hides a queued conflict](../../docs/ward/use-cases/issues/revert_hides_a_queued_conflict.md)).
Device 1 queues changes with the current values in view; device 2 reverts the wallet to a head
where one entry held an older value and the other did not exist; device 1's flush publishes both
over the revert without the conflict question. Every step is tagged REVISIT: it records the gap
as it behaves today, and when the gap is fixed its expectation flips.

*Preparations (unnumbered): device 1 writes revisit_x = v1 (the revert target), revisit_x = v2,
and revisit_y = y1.*

1. device 1 queued revisit_x = v3 and revisit_y = y2 with v2 and y1 in view
1. device 2 reverted the wallet to the head where revisit_x = v1 and revisit_y is absent
1. device 1 synced across the revert, was told changes were discarded, and still holds its queued
   changes
1. GAP: device 1 flushed both changes over the revert, and no conflict question was asked
1. device 2 reads revisit_x = v3: for this entry the revert no longer holds
1. device 2 reads revisit_y = y2: the entry the revert removed is back

**the MVP session** (`--mvp`, 10 steps)

A session of its own, with no WARD Manager in the stack: the firmware is built
`--ward-without-wm`, both wardds run `--without-wm`, and a sync is a catch-up the device persists.
The sticky-policy steps above, without the WM: device 1 catches up along the wallet's own chain,
registers a policy and backs it up with its next flush; device 2 catches up to the backup,
restores the policy on confirmation, reads it offline, and keeping it again asks nothing.

The launcher itself is tested without opening windows by `tests/test_ward_stack.py`, listed below.

## Interactive testing in a shell

Start the stack, then open a Python shell on it with the run directory it printed. Every screen is
confirmed over debuglink and printed; with `--manual`, confirm on the emulator display yourself.

```sh
python tools/ward_stack.py --confirm-delay 1          # note the run directory
python -i tools/ward_shell.py /tmp/ward-stack-XXXXXXXX
```

| Command | What it does |
| --- | --- |
| `d1.sync()` | sync device 1 with the WM and adopt its head |
| `d1.put("contact", "alice")` | write an entry, have wardd store and publish it, sync |
| `d1.point("alias", "contact")` | write a pointer |
| `d1.get("contact")` | read an entry; the screen shows the value, and the warning when not fresh |
| `d1.delete("contact")` | delete an entry |
| `d1.queue("contact", "bob")` | queue a change on the device, offline |
| `d1.local("contact")` | read the device's own copy, with no host |
| `d1.flush()` | publish the queue; conflicts are asked on the device |
| `d1.status()` | wardd's replica head, the WM's head, and whether the WM is reachable |
| `d1.new_session()` | a fresh session: no attested head until it syncs |
| `wm_down()`, `wm_up()` | stop and start the WARD Manager |
| `start_second()` | start device 2 and its wardd, if the adapter has not |
| `d2.catch_up()` | follow the wallet's chain without the WM, to the newest head a WM attestation wardd kept names |
| `d2.answer("ward_conflict_keep_new", False)` | decline the next "Keep your value?" question |

A refused operation prints `REFUSED` with the device's reason instead of raising.

### Recipes

**Freshness.** A read is fresh only in a session that adopted a WM-attested head.

```python
d1.sync(); d1.get("contact3")          # "Entry", no warning
wm_down(); d1.new_session()
d1.sync()                              # REFUSED: wm_unavailable
d1.get("contact3")                     # "Unverified entry", "Manager-signed date: <date> UTC. Later changes and reverts may be missing."
wm_up(); d1.sync(); d1.get("contact3") # fresh again
```

**Catch up without the WM.** The new head is used for this session only.

```python
wm_down(); d1.put("x", "1")            # REFUSED: a write needs the WM
wm_up(); d1.put("x", "1"); wm_down()
d2.new_session(); d2.catch_up()        # device 2 follows the chain to device 1's head, which the WM attested
d2.get("x")                            # the value, under the warning dated by that attestation
d2.new_session(); d2.get("x")          # REFUSED: this session proves against the stored head again,
                                       # and wardd serves the newer tree
```

**Conflicting offline changes.** Both devices change the same entry while offline.

```python
wm_down()
d1.new_session(); d2.new_session()
d1.queue("contact9", "from_1"); d2.queue("contact9", "from_2")
wm_up(); d1.sync(); d1.flush()                 # device 1 publishes first
d2.status()                                    # wait until its counter is d1.status()["counter"]:
                                               # wardd2 receives the transition through the relay
d2.sync()
d2.answer("ward_conflict_keep_new", False)     # keep the original: decline "Keep your value?"
d2.flush()                                     # then confirm "Keep published value?"
d2.get("contact9")                             # from_1
```

Answer `True` (or nothing) to keep device 2's value instead. The emulator logs say what each device
queued, the conflict and how it was resolved:

```sh
grep apps.ward RUN_DIR/emulator2.log
```

**Add, then delete.** The root after the delete equals the root before the add.

```python
before = d1.status()["root"]
d1.put("temp", "short_lived"); d1.delete("temp")
d1.status()["root"] == before          # True
```

## End-to-end scripts in Suite

Two scripts in `packages/connect-cli/e2e` drive real firmware through connect-cli. They start their
own emulator, so stop the stack first: they use the default ports.

| Script | What it covers | Run (from `$FW`, after building the stated emulator) |
| --- | --- | --- |
| `ward-wardd.sh` | wardd as the local WARD service on a connect build: sync, queue, flush (single and batched), a second emulator of the same wallet catching up through the Python and Rust bindings | `python3 core/emu.py -q -a -t -s --experimental -c bash $SUITE/packages/connect-cli/e2e/ward-wardd.sh` |

Each script's header states which build it needs.

## Test catalogue

Every automated test, what it checks, and the command that runs exactly that test. Run the
commands from the shell their section names (Setup).

### Firmware unit tests

MicroPython tests run inside the emulator binary. The runner takes whole files, so each command below runs the file that holds the test; the test is reported by name in its output.


#### `core/tests/test_apps.ward.canonicity.py` (3)

Run the file: `ward_unit_test test_apps.ward.canonicity.py`

- **`TestWardTrieCanonicity.test_derived_root_matches_a_rebuild_and_reaches_the_hard_shapes`** — Every op in every geometry lands on the canonical root -- and the sweep is required to have reached the shapes that have actually broken.
  `ward_unit_test test_apps.ward.canonicity.py`
- **`TestWardTrieCanonicity.test_a_delete_needs_nothing_but_its_proof`** — What the sibling-kind witness used to be needed for, and no longer is.
  `ward_unit_test test_apps.ward.canonicity.py`
- **`TestWardTrieCanonicity.test_the_model_agrees_with_the_firmware_on_an_empty_tree`** — Both sides must spell "empty" the same way, or D2 reopens on one of them.
  `ward_unit_test test_apps.ward.canonicity.py`

#### `core/tests/test_apps.ward.handlers.py` (3)

Run the file: `ward_unit_test test_apps.ward.handlers.py`

- **`TestWardHandlerWiring.test_every_ward_request_resolves_to_a_callable`**
  `ward_unit_test test_apps.ward.handlers.py`
- **`TestWardHandlerWiring.test_the_set_of_dispatched_ward_messages_is_exactly_this_list`** — Guards both directions, which one list alone cannot.
  `ward_unit_test test_apps.ward.handlers.py`
- **`TestWardHandlerWiring.test_the_modules_a_handler_hands_over_to_resolve`** — Two requests change handler on a field by importing another module mid-request (WardGetEntry with `pin`, WardVerifyChain with `fork_counter`); neither module is registered, so this checks they import.
  `ward_unit_test test_apps.ward.handlers.py`

#### `core/tests/test_apps.ward.py` (84)

Run the file: `ward_unit_test test_apps.ward.py`

- **`TestWardKeys.test_frozen_vectors`** — Pins the keyed path byte-for-byte against the reference implementation.
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_content_key_is_per_application`** — `keys.derive_k_data` derives K_data(app) under its own label, never the retired global [b"ward", b"K_data"]: a released application key opens that application only.
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_scope_layout`** — The offline store's record name (not the trie path): scope = app_id \|\| 0x00 \|\| key_type \|\| 0x00 \|\| device_id(1B).
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_scope_rejects_nul`** — The delimiters are only unambiguous while the fields cannot contain them.
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_scope_rejects_out_of_range_device_id`** — device_id occupies exactly one byte, so a wider value has no encoding.
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_nul_in_app_id_is_unambiguous`** — leaf_identity length-prefixes app_id, so NUL is ordinary data in it: the re-split that the offline store's NUL-delimited scope must refuse cannot happen here.
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_identifier_may_contain_nul`** — identifier is the terminal field, so NUL in it is unambiguous and allowed.
  `ward_unit_test test_apps.ward.py`
- **`TestWardKeys.test_domain_separation`** — Changing any leaf_identity field must change the path.
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_known_answer`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_pack_layouts`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_non_canonical_identity_is_refused`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_the_identifier_is_length_prefixed`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_pack_identity_rejects_oversized_fields`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_parts_are_bound_to_key_domain_path_and_bytes`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_empty_value_is_not_a_delete`** — b"" is a present value: its sealing is non-empty.
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_fresh_nonce_per_write`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardLeaf.test_only_the_sealed_content_is_committed`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_bit_order_is_msb_first`** — bit 0 is the TOP bit of byte 0.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_frozen_membership_proof`** — The sealed content, the proof and the root, byte-for-byte across implementations.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_frozen_nonmembership_proof`** — Absence is proved by the leaf that occupies the absent key's path.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_membership_against_a_wrong_root_fails`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_membership_of_a_mutated_leaf_fails`** — Any edit to the sealed content changes the commitment, hence the leaf and root; so does moving it to another path.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_witness_equal_to_target_proves_nothing`** — Otherwise a membership proof would double as a proof of absence.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_false_absence_by_boundary_shift_is_rejected`** — A PRESENT key proved absent, using its own membership proof.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_preimage_operands_are_fixed_width`** — The same ambiguity, in every other preimage that concatenates opaque bytes.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_relabelled_split_bit_is_rejected`** — THE malleability attack, and the reason split_bit is inside the node hash.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_proof_shape_is_enforced`** — A proof must describe a real root-to-leaf path before anything is hashed.
  `ward_unit_test test_apps.ward.py`
- **`TestWardTrie.test_proof_length_is_bounded_by_the_key_space`** — No cap is needed: split_bit is one byte and strictly increases, so a valid proof cannot exceed 256 elements however many the host sends.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_first_insert_needs_an_empty_device`** — With no proof and no witness the device's own record is the only authority.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_update_must_prove_the_current_leaf`** — A host cannot swap a value without first proving what is there now.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_delete_promotes_the_sibling_unchanged`** — The collapsing sibling takes the branch's place with its hash untouched.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_emptying_the_tree_yields_a_root_that_says_so`** — Deleting the last entry gives EMPTY_ROOT, never None.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_an_emptied_tree_accepts_a_first_insert_again`** — ...and EMPTY_ROOT still counts as empty where that matters.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_an_empty_tree_holds_nothing_to_replace`** — An update or a delete against an empty tree is refused, not silently derived.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_delete_promotes_a_branch_sibling_unchanged`** — THE case this module used to get wrong, twice.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_insert_above_an_existing_branch`** — The second bug: the new key parts from its witness inside a COMPRESSED run.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_insert_below_the_witness_path`** — The simpler case: the keys part deeper than every existing branch.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_membership_requires_a_full_width_key`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_insert_refuses_a_wrong_width_witness`** — A DataError, not an IndexError: the read path that would have caught it first is skipped on a fresh device and an emptied tree, so insert checks for itself.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_insert_witness_must_prove_absence_against_the_device_root`** — Each failed claim raises, through the same check the read path uses.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_an_unsettled_root_is_refused_not_read_as_empty`** — None is "cannot verify", and `root_for_write` refuses it before the trie is reached.
  `ward_unit_test test_apps.ward.py`
- **`TestWardComputeNewRoot.test_root_for_write_never_reads_none_as_empty`** — Not even at counter 0: that is this device's floor, and a second device of a wallet with history starts there too.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_an_archived_attestation_cannot_be_re_dated`** — WHY THE COUNTER SITS BESIDE THE ROOT, stated as the attack it prevents.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_debug_key_matches_its_seed`** — The compiled debug pubkey really is this seed's, or every test below is vacuous.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_production_key_is_unprovisioned`** — Shipping with a placeholder is correct: a device that accepted a WM key from whoever offered one would be checking freshness against an adversary's clock.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_the_empty_tree_is_attestable_too`** — An absent root encodes as EMPTY_ROOT rather than being skipped, so "empty" is still a state the WM can attest at a given counter -- otherwise it could not name one at all, and a wallet with nothing in it could never be synced.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_attestation_preimage_layout`** — Both ends, in order, at fixed width -- and the version byte that says so.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_the_predecessor_is_bound_too`** — The whole point of naming a step rather than a head: an attestation for the same destination but a different origin is a different statement, so a host cannot pair one with a link that merely ends in the right place.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_genesis_attests_itself`** — Counter 0 has no predecessor, so the step is `(0, empty) -> (0, empty)`.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_a_genuine_attestation_verifies`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_every_signed_field_is_bound`** — Changing anything the signature covers must break it -- notably the nonce, which is what stops a host stockpiling anchors and replaying one later.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_another_signer_is_refused`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_a_zero_signature_never_verifies`** — Not paranoia.
  `ward_unit_test test_apps.ward.py`
- **`TestWardAttestation.test_a_malformed_signature_is_refused`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_a_claim_distinguishes_two_candidates_at_one_counter`** — What the counter-path settlement in `offline_store.reconcile_pending` now rests on.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_empty_root_sentinel`** — A root inside a preimage is fixed-width, so the empty tree needs an encoding no real root can take.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_preimage_names_both_endpoints`** — Binding only the destination would let a link be lifted out of its place in the history and replayed after a different predecessor -- which is what a chain exists to prevent.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_every_field_is_bound`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_a_revert_is_not_a_commit`** — Same endpoints, different meaning.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_a_genuine_chain_folds_to_its_head`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_a_genuine_chain_folds_BACKWARDS_to_its_tail`** — The direction `verify_chain` actually walks.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_the_backward_chain_refuses_an_ORPHANED_candidate`** — THE PROPERTY THE BACKWARD WALK EXISTS FOR, and the forward fold does not have.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_a_batch_link_folds_in_both_directions`** — One transition carrying MAX_BATCH changes is a single genuine step, either way.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_the_backward_chain_refuses_every_way_of_lying_with_real_links`** — The mirror of the forward case: authentic links, wrong placement.
  `ward_unit_test test_apps.ward.py`
- **`TestWardCas.test_the_chain_refuses_every_way_of_lying_with_real_links`** — Each link here is individually authentic; only its placement is wrong.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_a_signature_verifies_against_ward_id_alone`** — `ward_id` IS the verifying key, so a WM needs nothing but the identifier it keys by.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_it_binds_both_endpoints`** — Binding only the destination would let an authorisation be lifted out of its place and replayed after a different predecessor -- exactly what a predecessor check must prevent.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_another_wallet_cannot_use_it`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_it_is_bound_to_the_session_nonce`** — An authorisation is good only for the sync it was minted in:
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_head_init_cannot_be_replayed_as_an_advance`** — Its own tag, so the authorisation that opens a wallet's history cannot be re-presented as a step within it.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_the_tag_is_the_only_thing_separating_the_two_authenticators`** — WHAT CHANGED, AND WHY THIS TEST STILL MATTERS.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_operands_must_be_fixed_width`** — Same reason as everywhere else in WARD: a short operand lets the preimage be re-split.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_known_answer`** — Fixed vectors, so this agrees with `tests/ward_keys.py` -- which implements the same two preimages independently, over `trezorlib._ed25519` rather than the crypto module.
  `ward_unit_test test_apps.ward.py`
- **`TestWardWmAuthorisation.test_a_malformed_signature_is_refused_not_raised`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardRecordCommit.test_the_flags_are_normalised_out`** — A record is marked OFFERED after its claim is filed and loses PENDING when the claim settles, so a commitment covering the flags would stop matching the record it was filed for -- and the claim would silently decline to settle anything.
  `ward_unit_test test_apps.ward.py`
- **`TestWardRecordCommit.test_the_value_and_the_identity_are_covered`** — The point of the commitment.
  `ward_unit_test test_apps.ward.py`
- **`TestWardRecordCommit.test_a_change_of_form_is_a_different_record`** — Compact and full records name the same entry differently, and a claim filed against one must not settle the other: the form is part of what was offered.
  `ward_unit_test test_apps.ward.py`
- **`TestWardRecordCommit.test_it_is_stable`** — Re-encoding the same record must produce the same commitment, or a claim would never match the record it was filed for.
  `ward_unit_test test_apps.ward.py`
- **`TestWardSealedPartIsStrict.test_short_or_unknown_scheme_is_refused`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardSealedPartIsStrict.test_an_empty_part_is_a_delete`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardDemotionConsent.test_it_matches_only_the_transition_that_was_approved`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardDemotionConsent.test_it_stops_matching_once_the_device_has_moved`** — THE BUG THIS CLOSES, stated as the sequence that reaches it.
  `ward_unit_test test_apps.ward.py`
- **`TestWardDemotionConsent.test_one_hold_buys_one_descent`**
  `ward_unit_test test_apps.ward.py`
- **`TestWardDemotionConsent.test_an_absent_authorisation_matches_nothing`** — Absent is the safe answer, and it is what an unset cache slot reads back as.
  `ward_unit_test test_apps.ward.py`

#### `core/tests/test_apps.ward.settle.py` (12)

Run the file: `ward_unit_test test_apps.ward.settle.py`

- **`TestWardClaimSettlement.test_a_lost_race_leaves_the_change_queued`** — THE BUG 3a9ca2ebbf FIXED, stated as the scenario that produces it.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_a_won_race_settles_the_change`** — The converse, and the reason "never settle without a chain" was not the answer.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_a_multi_step_jump_is_not_decidable_and_stays_queued`** — The head moved several counters and one root cannot say where this claim sits.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_a_verified_chain_settles_by_its_own_authorisation`** — The precise path: the caller crossed the transitions and says which.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_another_wallets_claim_is_untouched`** — Settlement is scoped by wallet_id, which is what stops one wallet's reconciliation from rewriting another's queued records.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_an_unreadable_record_is_warned_about_then_skipped`** — One corrupt record must not block every sync, but it is skipped only after a warning.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_declining_the_warning_changes_nothing`**
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_named_tells_a_corrupt_entry_from_another_unreadable_record`** — `get` says CORRUPT for both; only `named` says which one an erase would remove.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_queue_delete_leaves_an_unreadable_record_without_local_copy`** — Without `local_copy`, an unreadable record is not a queued change the request may remove: `missing`, no screen, and the record stays, whether it is this entry's or another's.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_queue_delete_removes_this_entrys_unreadable_copy_with_local_copy`** — With `local_copy`, this entry's unreadable copy goes under "Remove unreadable copy?", and the ack says `removed` = UNREADABLE_COPY.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_queue_delete_removes_another_unreadable_record_by_slot_with_local_copy`** — Asked about a path whose record cannot be named (one from newer firmware): left alone without the flag; with `local_copy` the screen says it is not this entry, and that record goes by slot.
  `ward_unit_test test_apps.ward.settle.py`
- **`TestWardClaimSettlement.test_queue_delete_of_an_unreadable_record_declined_keeps_it`** — Declining the screen keeps the unreadable record.
  `ward_unit_test test_apps.ward.settle.py`

#### `core/tests/test_apps.ward.store.py` (29)

Run the file: `ward_unit_test test_apps.ward.store.py`

- **`TestWardStore.test_a_record_survives_a_reboot_byte_for_byte`** — The whole point of flash over the session cache.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_wallets_cannot_see_each_others_records`** — A passphrase switch must not surface another wallet's entry at the same path.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_both_wallets_survive_switching_across_reboots`** — Write A, cycle, write B, cycle, and both are still there.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_full_store_refuses_and_keeps_everything`** — Full means full: the write fails and not one existing record moves.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_full_store_still_accepts_a_replacement`** — Being full blocks NEW records, not updates to ones already held.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_an_unknown_version_is_not_findable_by_identity`** — The frozen-prefix contract, and the boundary between its two lookups.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_deleting_frees_the_slot_and_leaves_neighbours_alone`**
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_deleting_something_that_is_not_there_is_a_no_op`**
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_listing_is_scoped_to_one_wallet`** — Enumeration is where a missing filter leaks another hidden wallet's existence.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_replacement_keeps_the_slot_it_had`** — A record is addressed by its slot, and a rewrite must not move it.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_both_forms_live_in_one_pool_and_are_found_by_their_own_name`** — A compact record is a different VERSION with a different key, in the same slot pool.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_record_may_change_form_in_place`** — Rewriting an entry compactly must TAKE OVER its slot, not leave the old form behind.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_records_never_collide_with_root_slots`** — The two key ranges are disjoint, and a root write must not disturb a record.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_root_slot_keeps_the_wm_timestamp_beside_the_head`** — The WM's timestamp for the adopted head dates the warning a read without the WM shows.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_wallet_setting_is_its_own_and_gives_its_slot_back`** — Off by default, per wallet, and a wallet with nothing turned on holds no slot.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_record_header_must_name_its_own_wallet_and_key`** — A mismatched header is a programming error, not a recoverable state.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_compact_record_is_scoped_by_its_name_alone`** — No wallet tag, so the NAME has to do the scoping -- and it does, being a hash over wallet_id.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_the_stored_wallet_tag_is_truncated_and_that_is_deliberate`** — Records key on the FIRST 7 BYTES of wallet_id; root slots keep all 16.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_the_byte_budget_binds_before_the_slots_do`** — Big records run out of BYTES long before they run out of slots, and that is the point.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_replacement_pays_only_the_difference`** — Otherwise a store near its budget could not shrink a record -- the write would be refused for space the record it replaces was already using.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_longer_replacement_is_refused_when_it_no_longer_fits`** — The same identity again with a BIGGER record, at a budget that cannot take the difference.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_record_past_the_cap_is_refused`** — The capacity guarantee is per RECORD, not per value.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_operands_are_checked`** — The wallet_id is fixed-width; the identity is variable but never empty.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_an_unreadable_record_is_findable_by_slot_and_removable`** — The other half of the frozen header: a record whose IDENTITY cannot be parsed.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_root_write_reports_whether_it_landed`** — A full root store REFUSES, and says so, rather than silently doing nothing.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_claim_round_trips_and_is_scoped_to_its_wallet`** — The journal's slot layer: persistence, wallet scoping, and refusal to overflow.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_freeing_a_record_slot_drops_its_claim`** — A claim that survives always names the entry it was filed for.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_claims_survive_a_reboot_and_cover_every_record_slot`** — Claims are in flash BECAUSE the session is where they used to be lost.
  `ward_unit_test test_apps.ward.store.py`
- **`TestWardStore.test_a_claim_rejects_operands_of_the_wrong_width`** — A short claim would parse into plausible-looking garbage, so it never gets written.
  `ward_unit_test test_apps.ward.store.py`

#### `core/tests/test_apps.ward.upstream.py` (11)

Run the file: `ward_unit_test test_apps.ward.upstream.py`

- **`TestWard.test_derive_store_wallet_id`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_set`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_delete`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_entries`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_entries_exhausted`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_entries_modified`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_isolation`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_subscope`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_errors`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_with_ward`**
  `ward_unit_test test_apps.ward.upstream.py`
- **`TestWard.test_with_ward_error`**
  `ward_unit_test test_apps.ward.upstream.py`

#### `core/tests/test_apps.display_address.py` (2)

Run the file: `ward_unit_test test_apps.display_address.py`

- **`TestDisplayAddressWiring.test_display_address_resolves_to_a_callable`**
  `ward_unit_test test_apps.display_address.py`
- **`TestLabelCapability.test_an_unlisted_principal_is_refused`**
  `ward_unit_test test_apps.display_address.py`

### Device tests

pytest against a throwaway emulator (`ward_device_test`, see Setup). A test written for another build is reported as skipped, not failed.


#### `tests/device_tests/misc/test_display_address.py` (7) — connect build (T3T1)

Run the file: `ward_device_test tests/device_tests/misc/test_display_address.py`

- **`test_display_address_shows_the_label_wards_holds`** — The motivating case: an address the wallet has a name for is shown by that name.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_shows_the_label_wards_holds"`
- **`test_display_address_says_so_when_there_is_no_label`** — An address with no entry is the ordinary case, and it is STATED.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_says_so_when_there_is_no_label"`
- **`test_display_address_label_is_domain_separated`** — A label written by one app does not surface under another's domain.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_label_is_domain_separated"`
- **`test_display_address_offline_serves_the_kept_label`** — A host that never syncs is still served -- from the device's own store, and said so.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_offline_serves_the_kept_label"`
- **`test_display_address_offline_without_a_kept_label_still_shows_the_address`** — The failure that must not become an address failure.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_offline_without_a_kept_label_still_shows_the_address"`
- **`test_display_address_rejects_an_empty_address`** — The one refusal.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_rejects_an_empty_address"`
- **`test_display_address_has_no_field_for_a_label`** — The host cannot name the recipient on the screen the recipient is checked against.
  `ward_device_test "tests/device_tests/misc/test_display_address.py::test_display_address_has_no_field_for_a_label"`

#### `tests/device_tests/misc/test_ward.py` (210) — connect build (T3T1)

Run the file: `ward_device_test tests/device_tests/misc/test_ward.py`

- **`test_ward_pull_names_only_the_opaque_key`** — The request must carry a 32-byte key and NOTHING that reveals the entry.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pull_names_only_the_opaque_key"`
- **`test_ward_pull_key_is_the_expected_hmac`** — The key is not merely opaque, it is the RIGHT 32 bytes.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pull_key_is_the_expected_hmac"`
- **`test_ward_pull_key_is_deterministic_and_domain_separated`** — Same (app_id, identifier) -> same key; different app_id -> different key.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pull_key_is_deterministic_and_domain_separated"`
- **`test_ward_leaf_round_trips_through_the_host`** — A leaf the device built, stored verbatim by the host, decodes back to the same value when the device reads it again.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_leaf_round_trips_through_the_host"`
- **`test_ward_leaf_is_sealed_and_hides_what_it_holds`** — What the host ends up holding must reveal neither the identifier nor the value.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_leaf_is_sealed_and_hides_what_it_holds"`
- **`test_ward_sealed_leaf_really_contains_the_preimage`** — ...and it is genuinely the right plaintext under there, not just opaque bytes.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_sealed_leaf_really_contains_the_preimage"`
- **`test_ward_exported_key_opens_its_applications_values_and_no_others`** — F5.3: the released key is exactly K_data(app), and a host holding it opens the leaves that application wrote, with no device; another application's leaf does not open under it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_exported_key_opens_its_applications_values_and_no_others"`
- **`test_ward_key_export_declined_releases_nothing`** — The release is the user's: declining the held screen releases no key.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_key_export_declined_releases_nothing"`
- **`test_ward_key_export_refuses_a_malformed_app_id`** — An empty or NUL-split name is refused before any screen: no entry is sealed under it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_key_export_refuses_a_malformed_app_id"`
- **`test_ward_content_is_sealed_under_its_application_key_only`** — The content is sealed under K_data(app) of the application that wrote it: neither another application's key nor the retired global key opens it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_content_is_sealed_under_its_application_key_only"`
- **`test_ward_sealed_part_is_bound_to_its_path`** — A leaf cannot be served for another entry's path.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_sealed_part_is_bound_to_its_path"`
- **`test_ward_delete_returns_a_leaf_with_both_parts_empty`** — A full delete, not a tombstone: the host removes the record entirely.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_returns_a_leaf_with_both_parts_empty"`
- **`test_ward_add_then_delete_from_genesis_is_the_empty_tree`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_add_then_delete_from_genesis_is_the_empty_tree"`
- **`test_ward_add_then_delete_restores_the_root_exactly`** — History independence: the tree depends on what it holds, not on what it once held.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_add_then_delete_restores_the_root_exactly"`
- **`test_ward_an_entry_added_first_and_deleted_last_leaves_no_trace`** — The same root as a tree the entry was NEVER added to, whatever came in between.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_an_entry_added_first_and_deleted_last_leaves_no_trace"`
- **`test_ward_pointer_is_a_sealed_leaf_naming_its_target`** — A pointer is an ordinary leaf at its own path whose content is entry_type "pointer" and whose value is the target's leaf_identity, in the same app_id.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pointer_is_a_sealed_leaf_naming_its_target"`
- **`test_ward_read_follows_a_pointer_one_hop`** — A read of the pointer pulls the pointer, then its target against the same root, and shows the target's value with what it points to.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_read_follows_a_pointer_one_hop"`
- **`test_ward_pointer_to_an_absent_target_reads_as_not_found`** — The target need not exist when the pointer is written; reading it is then a proven absence, not an error.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pointer_to_an_absent_target_reads_as_not_found"`
- **`test_ward_pointer_to_a_pointer_is_refused`** — Only one hop is followed: a chain fails the read rather than being walked.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pointer_to_a_pointer_is_refused"`
- **`test_ward_pointer_cannot_point_at_itself`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pointer_cannot_point_at_itself"`
- **`test_ward_overwriting_a_pointer_shows_what_it_pointed_to`** — A value written over a pointer names the replaced target, not raw identity bytes.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_overwriting_a_pointer_shows_what_it_pointed_to"`
- **`test_ward_rejects_a_tampered_leaf`** — A leaf the host edited is refused.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejects_a_tampered_leaf"`
- **`test_ward_rejects_a_leaf_served_from_another_path`** — The host answers a request for one entry with a different entry's real leaf.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejects_a_leaf_served_from_another_path"`
- **`test_ward_get_entry_pulls_and_shows`** — The device pulls the value from the host and renders it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_get_entry_pulls_and_shows"`
- **`test_ward_get_entry_without_the_wm_proves_against_the_stored_head_and_warns`** — No WM this session (a new session that never synced): the read is still PROVED, against the head this device last adopted, but its freshness is not -- so it says so.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_get_entry_without_the_wm_proves_against_the_stored_head_and_warns"`
- **`test_ward_get_entry_absent_is_distinct_from_empty`** — A missing entry (provider returns None) must not look like an entry whose value happens to be empty: the device says it was not found.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_get_entry_absent_is_distinct_from_empty"`
- **`test_ward_get_entry_empty_value_is_shown_as_an_entry`** — The converse of the above, end to end: a present-but-empty value IS an entry.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_get_entry_empty_value_is_shown_as_an_entry"`
- **`test_ward_get_entry_serves_the_right_one_of_several`** — The store holds several leaves under opaque keys and serves the one asked for.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_get_entry_serves_the_right_one_of_several"`
- **`test_ward_set_entry_add_shows_the_new_value`** — Writing a key the host does not hold is an ADD: nothing is being replaced, so the screen must not claim otherwise.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_set_entry_add_shows_the_new_value"`
- **`test_ward_set_entry_update_names_the_value_it_replaces`** — Writing a key the host already holds is an OVERWRITE.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_set_entry_update_names_the_value_it_replaces"`
- **`test_ward_set_entry_rejects_an_absent_value`** — An absent value is refused, rather than silently blanking the entry.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_set_entry_rejects_an_absent_value"`
- **`test_ward_delete_entry_names_the_value_being_removed`** — Confirming a deletion by key alone tells the user nothing about what they lose, so the device pulls the entry and puts its value on screen.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_entry_names_the_value_being_removed"`
- **`test_ward_delete_entry_is_idempotent_on_a_proved_absence`** — Deleting a path that already holds nothing succeeds, and changes nothing.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_entry_is_idempotent_on_a_proved_absence"`
- **`test_ward_delete_entry_retry_after_a_lost_response_succeeds`** — A lost response is now a no-op rather than a stuck state.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_entry_retry_after_a_lost_response_succeeds"`
- **`test_ward_delete_entry_still_refuses_an_unproved_absence`** — Idempotence rests on the proof, so an unwitnessed denial is still refused.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_entry_still_refuses_an_unproved_absence"`
- **`test_ward_apply_refuses_to_drop_a_no_change_result_on_a_live_entry`** — Host-side guard: "nothing changed" must not be applied over an entry that exists.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_apply_refuses_to_drop_a_no_change_result_on_a_live_entry"`
- **`test_ward_delete_entry_deletes_an_empty_valued_entry`** — An entry whose value is empty still exists, so deleting it must be allowed.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_entry_deletes_an_empty_valued_entry"`
- **`test_ward_rejects_an_incomplete_key`** — Every request validates (app_id, identifier) before deriving, pulling or showing.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejects_an_incomplete_key"`
- **`test_ward_rejects_a_rolled_back_leaf`** — The host serves an OLDER version of an entry it really did hold once.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejects_a_rolled_back_leaf"`
- **`test_ward_rejects_an_unproved_denial`** — The host hides an entry by claiming it holds none.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejects_an_unproved_denial"`
- **`test_ward_rejects_a_membership_answer_without_a_proof`** — A leaf offered with no proof at all is refused once a root is held.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejects_a_membership_answer_without_a_proof"`
- **`test_ward_accepts_a_proved_absence`** — The converse: a properly witnessed absence is accepted and shown as not found.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_accepts_a_proved_absence"`
- **`test_ward_verifies_a_present_entry_against_the_root`** — And a well-proved present entry still shows its value.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_verifies_a_present_entry_against_the_root"`
- **`test_ward_root_survives_a_new_session`** — A root written in one session is still there in the next.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_root_survives_a_new_session"`
- **`test_ward_is_isolated_per_hidden_wallet`** — Two hidden wallets share a device and share nothing else.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_is_isolated_per_hidden_wallet"`
- **`test_ward_adopts_an_attested_tree_it_never_built`** — The device adopts a tree built somewhere else, and then verifies against it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_adopts_an_attested_tree_it_never_built"`
- **`test_ward_refuses_an_attestation_from_the_wrong_signer`** — Only the provisioned WM key counts.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_an_attestation_from_the_wrong_signer"`
- **`test_ward_refuses_an_attestation_bound_to_another_nonce`** — A stockpiled anchor is useless: the signature is bound to a nonce the device minted for THIS round, which the WM could not have known in advance.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_an_attestation_bound_to_another_nonce"`
- **`test_ward_refuses_an_attested_counter_below_the_floor`** — Anti-rollback: an attested head below the device's is not adopted; `WardAdoptAck` says `wm_behind` and the head stays.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_an_attested_counter_below_the_floor"`
- **`test_ward_a_gap_is_walked_not_taken_on_the_wms_word`** — ONE LINK DOES NOT CARRY A DEVICE ACROSS A GAP: the walk must reach this device's head.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_gap_is_walked_not_taken_on_the_wms_word"`
- **`test_ward_refuses_a_lower_counter_outside_recovery`** — A DEMOTION NEEDS THE USER, and the round is where that consent is recorded; without it the floor holds (`wm_behind`, nothing adopted).
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_a_lower_counter_outside_recovery"`
- **`test_ward_a_write_authorises_its_advance_to_the_wm`** — CONNECT-MODE WRITES CARRY `wm_sig`, which is what lets a WM refuse an unauthorised advance.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_write_authorises_its_advance_to_the_wm"`
- **`test_ward_the_wm_refuses_an_unauthorised_advance`** — The other half of the same property, asserted where it bites: at the WM.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_the_wm_refuses_an_unauthorised_advance"`
- **`test_ward_refuses_a_different_state_at_the_same_counter`** — One counter names one state.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_a_different_state_at_the_same_counter"`
- **`test_ward_an_adoption_needs_the_wms_signature`** — A root on its own adopts nothing -- otherwise the host could simply announce one.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_an_adoption_needs_the_wms_signature"`
- **`test_ward_an_attestation_cannot_be_adopted_twice`** — The round closes on adoption, so a replayed adoption has nothing to act on.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_an_attestation_cannot_be_adopted_twice"`
- **`test_ward_a_write_does_not_move_the_head_until_confirmed`** — THE invariant of commit-on-WM-confirmation, asserted directly.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_write_does_not_move_the_head_until_confirmed"`
- **`test_ward_a_published_write_syncs_cleanly`** — Publish what the write produced and the next sync is a no-op, not a conflict.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_published_write_syncs_cleanly"`
- **`test_ward_an_unpublished_write_simply_does_not_happen`** — A write the host never publishes leaves no trace, instead of wedging the wallet.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_an_unpublished_write_simply_does_not_happen"`
- **`test_ward_catches_up_across_transitions_it_never_saw`** — The device adopts a head two steps ahead, by verifying each step.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catches_up_across_transitions_it_never_saw"`
- **`test_ward_catch_up_without_the_wm_reads_the_newer_head_with_the_warning`** — No WM: a cached attestation and the chain move the session's reads forward, and the screen says the value does not reflect anything since the WM's timestamp for that head.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_without_the_wm_reads_the_newer_head_with_the_warning"`
- **`test_ward_catch_up_persists_when_the_user_allows_it`** — THE USER'S SETTING: the cached-attested head becomes the STORED head, so a later session reads from it too -- still under the dated warning, since no WM attested it live.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_persists_when_the_user_allows_it"`
- **`test_ward_catch_up_stops_persisting_once_the_user_withdraws`** — Withdrawing needs no screen, and the next catch-up is for its session only again.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_stops_persisting_once_the_user_withdraws"`
- **`test_ward_persists_a_verified_head_with_an_earlier_date`** — Persistence follows the same history checks.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_persists_a_verified_head_with_an_earlier_date"`
- **`test_ward_without_a_wm_catches_up_and_writes_on_its_own_chain`** — THE MVP LOOP (MVP build): catch up to genesis, write, store the write, catch up to it. Every head is moved by the chain alone and persisted, the write is signed for the HOST (TAG_STEP) so it can refuse one this wallet did not make, and a read is proved but never current.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_without_a_wm_catches_up_and_writes_on_its_own_chain"`
- **`test_ward_without_a_wm_refuses_the_wm_routes_and_the_setting`** — MVP build: `WardSync` answers only the lookup and opens no round, so `WardVerifyChain` is refused (no sync round); `WardSetPersistWithoutWm` is refused.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_without_a_wm_refuses_the_wm_routes_and_the_setting"`
- **`test_ward_without_a_wm_still_refuses_an_older_head_or_a_foreign_chain`** — MVP build: the chain is the only authority here, so its two checks matter more, not less.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_without_a_wm_still_refuses_an_older_head_or_a_foreign_chain"`
- **`test_ward_catch_up_refuses_a_head_the_wm_never_attested`** — A LOST RACE, or a head built from authorisations that were never published: every link is genuine, but no WM signature names the head, so the device does not read from it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_refuses_a_head_the_wm_never_attested"`
- **`test_ward_catch_up_accepts_verified_history_with_an_earlier_date`** — A valid chain is accepted when the signed date moves back.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_accepts_verified_history_with_an_earlier_date"`
- **`test_ward_catch_up_persists_nothing`** — The next session reads the STORED head again: a proof against the caught-up tree fails.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_persists_nothing"`
- **`test_ward_catch_up_refuses_a_head_older_than_the_stored_one`** — Serving a device an older head without the WM is detected before any link is asked.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_refuses_a_head_older_than_the_stored_one"`
- **`test_ward_without_the_wm_a_read_from_an_older_tree_is_refused`** — The other way to serve an older root: answer a read with a proof from an earlier tree.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_without_the_wm_a_read_from_an_older_tree_is_refused"`
- **`test_ward_catch_up_refuses_a_chain_that_does_not_reach_the_stored_head`** — Every link genuine and the head genuinely attested, but the chain under it starts from another state at this device's counter, so it is not this device's history. A tampered link is refused a step earlier, on its MAC.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_refuses_a_chain_that_does_not_reach_the_stored_head"`
- **`test_ward_catch_up_is_refused_with_an_attested_head`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_is_refused_with_an_attested_head"`
- **`test_ward_catches_up_further_than_one_ack_can_carry`** — THE REASON THE WALK IS A PULL, and the case the old forward push could not express.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catches_up_further_than_one_ack_can_carry"`
- **`test_ward_catches_up_across_a_revert_to_a_state_below_its_own_head`** — The walk crosses a DEMOTION, and the state it restores is one from below this device.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catches_up_across_a_revert_to_a_state_below_its_own_head"`
- **`test_ward_catch_up_across_a_revert_reports_it_in_the_ack`** — `WardCatchUp` crosses a revert like the chain walk and reports it in `reverts_crossed` and the restored `new_root`, with no screen: nothing is adopted live, and a read of a caught-up head already warns that reverts may be missing.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catch_up_across_a_revert_reports_it_in_the_ack"`
- **`test_ward_gap_a_rolled_back_device_cannot_adopt_without_its_links`** — GAP: a device stands on a state a rollback removed, and its host lacks the links up to it: sync, rejoin and a rollback to the attested target are all refused; served the links, the sync adopts the head.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_gap_a_rolled_back_device_cannot_adopt_without_its_links"`
- **`test_ward_gap_a_device_at_the_rollback_target_cannot_adopt_it`** — GAP: a device exactly at the state the wallet rolled back to cannot adopt the rollback while the reverted transition is lost: walking back from the revert lands on the lost head, and the link into it is the lost record.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_gap_a_device_at_the_rollback_target_cannot_adopt_it"`
- **`test_ward_verify_chain_brings_a_fresh_session_online`** — Adopting through the chain latches the session online.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_verify_chain_brings_a_fresh_session_online"`
- **`test_ward_refuses_a_chain_with_a_gap`** — A jump longer than any batch may carry is refused, however authentic the link.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_a_chain_with_a_gap"`
- **`test_ward_refuses_a_chain_that_does_not_start_at_its_own_head`** — The baseline is the device's own head, never one the host names.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_a_chain_that_does_not_start_at_its_own_head"`
- **`test_ward_refuses_an_unauthorised_link`** — Without K_auth a link cannot be minted, so the host cannot invent a step.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_an_unauthorised_link"`
- **`test_ward_refuses_a_chain_that_ends_somewhere_else`** — Descent is not currency.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_a_chain_that_ends_somewhere_else"`
- **`test_ward_a_write_emits_its_own_authorisation`** — Each write hands back the link that authorises it, and the host records it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_write_emits_its_own_authorisation"`
- **`test_ward_a_device_on_a_lost_branch_cannot_catch_up`** — The gap the rejoin exists for: the walk reaches this device's counter at another root.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_device_on_a_lost_branch_cannot_catch_up"`
- **`test_ward_rejoin_adopts_the_wm_head_after_the_wm_lost_a_branch`** — Both branches proved, the loss shown, the WM's head adopted -- and verified against.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_adopts_the_wm_head_after_the_wm_lost_a_branch"`
- **`test_ward_rejoin_declined_leaves_the_device_where_it_was`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_declined_leaves_the_device_where_it_was"`
- **`test_ward_rejoin_needs_the_devices_own_branch`** — No proof of this device's branch, no rejoin: that proof is what makes the fork genuine.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_needs_the_devices_own_branch"`
- **`test_ward_rejoin_refuses_a_fork_point_that_is_not_the_latest`** — Naming a LOWER counter would inflate the count on screen; the branches must part above it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_refuses_a_fork_point_that_is_not_the_latest"`
- **`test_ward_rejoin_refuses_a_fork_point_at_or_above_a_head`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_refuses_a_fork_point_at_or_above_a_head"`
- **`test_ward_rejoin_refuses_a_device_that_is_not_on_a_fork`** — A device on the WM's own branch catches up with verify_chain; the branches never part.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_refuses_a_device_that_is_not_on_a_fork"`
- **`test_ward_rejoin_needs_an_attested_round`** — The WM's head comes from this round's attestation, never from the host.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_needs_an_attested_round"`
- **`test_ward_rejoin_refuses_a_forged_link`** — Neither branch can be invented: every link needs K_auth, which the host does not hold.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_refuses_a_forged_link"`
- **`test_ward_rejoin_across_a_revert_warns_and_counts_it`** — The WM's branch above the fork carries another device's REVERT: the rejoin shows its own hold, then the revert warning, and the ack counts both what was discarded here and the revert crossed.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_across_a_revert_warns_and_counts_it"`
- **`test_ward_rejoin_offers_a_lost_change_again`** — A queued change flushed and published to a WM whose register then went back is not on the WM's branch: the rejoin settles it as not landed, so it stays queued and the next flush offers it again, on the new head.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_offers_a_lost_change_again"`
- **`test_ward_scenario_fast_forward_one_step_needs_no_confirmation`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_scenario_fast_forward_one_step_needs_no_confirmation"`
- **`test_ward_scenario_fast_forward_across_a_gap`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_scenario_fast_forward_across_a_gap"`
- **`test_ward_scenario_wm_behind_adopts_nothing_and_recovers_by_rollback`** — DR restore on the WM: nothing is adopted (`wm_behind`) until the user approves a demotion.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_scenario_wm_behind_adopts_nothing_and_recovers_by_rollback"`
- **`test_ward_scenario_wm_behind_to_an_older_tree_discards_its_entries`** — The same recovery onto an OLDER tree: the entries it lacks are gone, as the screen warned.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_scenario_wm_behind_to_an_older_tree_discards_its_entries"`
- **`test_ward_a_batch_link_cannot_jump_over_the_devices_head`** — SKIP-OVER SPLICING, the attack a variable-length step makes possible, refused.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_batch_link_cannot_jump_over_the_devices_head"`
- **`test_ward_catches_up_across_another_devices_batch`** — A batch of n changes is ONE authorised transition: one link, the counter moved by n.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_catches_up_across_another_devices_batch"`
- **`test_ward_rejoin_across_a_batch_counts_changes_and_refuses_a_point_inside_it`** — The WM's branch is one batch link 2 -> 5; this device's branch is 2 -> 3 -> 4.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rejoin_across_a_batch_counts_changes_and_refuses_a_point_inside_it"`
- **`test_ward_attack_recovery_replay`** — RECOVERY REPLAY: the host re-presents a recovery that already happened.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_recovery_replay"`
- **`test_ward_attack_fork_and_switch`** — FORK & SWITCH: the host tries to move the device onto a branch the WM never accepted.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_fork_and_switch"`
- **`test_ward_attack_splicing_unrelated_genuine_transitions`** — SPLICING: stitch a genuine link from elsewhere into the walk, where its ends seem to fit.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_splicing_unrelated_genuine_transitions"`
- **`test_ward_attack_pending_revert_authorization`** — A REVERT the user approved but the host never published is a live authorisation -- until the wallet moves.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_pending_revert_authorization"`
- **`test_ward_attack_multiple_approved_demotions`** — TWO APPROVED DEMOTIONS: the host cannot land the one the user approved FIRST.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_multiple_approved_demotions"`
- **`test_ward_attack_a_write_from_an_ended_session_is_refused`** — THE HOST HOLDS A WRITE BACK AND SYNCS THE DEVICE AGAIN: the held write is dead.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_a_write_from_an_ended_session_is_refused"`
- **`test_ward_attack_another_devices_sync_ends_this_devices_session`** — THE SAME, WITH ANOTHER DEVICE OF THE WALLET SYNCING IN BETWEEN.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_another_devices_sync_ends_this_devices_session"`
- **`test_ward_a_write_is_bound_to_the_latest_sync`** — The device binds to the nonce of the LATEST attestation it verified, not an earlier one: after two syncs, the write's `wm_sig` verifies under the second nonce only.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_write_is_bound_to_the_latest_sync"`
- **`test_ward_lost_race_on_another_entry_is_signed_again_without_asking`** — The winner changed a different entry, so mine is untouched since I formed it:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_lost_race_on_another_entry_is_signed_again_without_asking"`
- **`test_ward_lost_race_on_the_same_entry_asks_and_keeps_mine`** — The winner wrote the same entry with another value:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_lost_race_on_the_same_entry_asks_and_keeps_mine"`
- **`test_ward_lost_race_on_the_same_entry_declined_keeps_theirs`** — Declining the conflict signs nothing:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_lost_race_on_the_same_entry_declined_keeps_theirs"`
- **`test_ward_lost_race_to_the_same_value_is_a_no_op`** — The winner wrote exactly my change:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_lost_race_to_the_same_value_is_a_no_op"`
- **`test_ward_attack_a_landed_write_replayed_after_a_delete_asks_again`** — A RETRY TOKEN IS NOT A STANDING AUTHORISATION.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_a_landed_write_replayed_after_a_delete_asks_again"`
- **`test_ward_retry_from_another_session_asks_again`** — A token is live only in the session that minted it: elsewhere the user confirms again.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_retry_from_another_session_asks_again"`
- **`test_ward_retry_is_spent_on_use`** — Redeeming a token spends it: presenting it a second time asks.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_retry_is_spent_on_use"`
- **`test_ward_attack_a_forged_retry_is_refused`** — A host cannot skip the confirmation by inventing a retry:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_a_forged_retry_is_refused"`
- **`test_ward_attack_a_revert_from_an_ended_session_is_refused`** — A DEMOTION THE USER APPROVED, HELD BACK PAST A NEW SYNC: refused like any other write.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_a_revert_from_an_ended_session_is_refused"`
- **`test_ward_roll_forward_brings_a_restored_wm_back`** — The device signs each accepted step again for the current session; submitted as ordinary advances they return the WM to the head the device holds, and the next sync adopts it with no link to pull.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_roll_forward_brings_a_restored_wm_back"`
- **`test_ward_roll_forward_runs_in_pages_with_one_approval`** — Pages of one round:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_roll_forward_runs_in_pages_with_one_approval"`
- **`test_ward_attack_roll_forward_needs_a_detected_restore`** — Not in a round whose attestation did not find the WM behind:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_roll_forward_needs_a_detected_restore"`
- **`test_ward_roll_forward_declined_signs_nothing`** — The user can decline:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_roll_forward_declined_signs_nothing"`
- **`test_ward_roll_forward_signatures_are_bound_to_the_round`** — The re-signed steps belong to the round they were minted in, like any other authorisation:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_roll_forward_signatures_are_bound_to_the_round"`
- **`test_ward_attack_roll_forward_needs_the_wms_record`** — A step the WM never recorded as accepted -- a lost race, a write held back -- is not signed again:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_roll_forward_needs_the_wms_record"`
- **`test_ward_attack_roll_forward_needs_the_devices_own_mac`** — The WM's record alone is not enough either:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_roll_forward_needs_the_devices_own_mac"`
- **`test_ward_attack_roll_forward_starts_at_the_attested_head`** — The first step must start at the head the WM attests in this round, and each next one where the previous ended:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_roll_forward_starts_at_the_attested_head"`
- **`test_ward_attack_roll_forward_refuses_a_branch_off_this_devices_history`** — Genuine steps on another branch -- made by this wallet and accepted by a WM -- that reach this device's counter with another root are not signed again:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_attack_roll_forward_refuses_a_branch_off_this_devices_history"`
- **`test_ward_batched_flush_publishes_one_transition_for_several_changes`** — Three queued changes, one flush: one link F -> F+3, one authorisation, three leaves.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_batched_flush_publishes_one_transition_for_several_changes"`
- **`test_ward_a_batch_that_loses_the_race_stays_queued_whole`** — All or nothing at the WM too: another device wins, the batch is refused as one, and every change in it is offered again -- rebuilt on the new head.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_batch_that_loses_the_race_stays_queued_whole"`
- **`test_ward_a_batch_is_capped_at_max_batch`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_batch_is_capped_at_max_batch"`
- **`test_ward_a_batch_with_one_bad_proof_files_nothing`** — The second change's proof is wrong: the whole batch aborts, and nothing is offered.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_batch_with_one_bad_proof_files_nothing"`
- **`test_ward_rollback_undoes_the_last_write`** — The wallet returns to the state before its most recent change.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_undoes_the_last_write"`
- **`test_ward_revert_to_attested_target_with_missing_history`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_revert_to_attested_target_with_missing_history"`
- **`test_ward_rollback_ends_the_session`** — A REVERT ENDS THE SESSION it was approved in.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_ends_the_session"`
- **`test_ward_rollback_requires_the_root_at_the_requested_counter`** — A historical root must match the counter being restored.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_requires_the_root_at_the_requested_counter"`
- **`test_ward_rollback_needs_wm_acceptance_for_older_links`** — Historical links need WM receipts tied to their accepted occurrences.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_needs_wm_acceptance_for_older_links"`
- **`test_ward_rollback_count_comes_from_the_attested_counter`** — The number on the screen is authenticated, which is what makes it worth showing.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_count_comes_from_the_attested_counter"`
- **`test_ward_rollback_from_a_regressed_wm_is_the_same_operation`** — The WM's register is lost; the demotion extends the WM's head, not this device's.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_from_a_regressed_wm_is_the_same_operation"`
- **`test_ward_adopting_its_own_approved_revert_shows_no_warning`** — The device that approved a revert in this session shows no "changes were discarded" warning when it adopts it; the ack still counts it, for the host.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_adopting_its_own_approved_revert_shows_no_warning"`
- **`test_ward_adopting_its_own_approved_demotion_below_the_floor_shows_no_warning`** — The same for the exempt case: a demotion below this device's head (the WM regressed), adopted by the one link into it on the consent this session recorded.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_adopting_its_own_approved_demotion_below_the_floor_shows_no_warning"`
- **`test_ward_a_revert_approved_in_an_earlier_session_still_warns`** — The approval lives in the session cache: adopted in a later session, the revert cannot be told from another device's, so the warning shows, in words that do not claim which device made it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_revert_approved_in_an_earlier_session_still_warns"`
- **`test_ward_rollback_still_requires_a_genuine_attestation`** — Consent does not replace verification.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rollback_still_requires_a_genuine_attestation"`
- **`test_ward_delete_keeps_the_root_canonical_when_a_branch_is_promoted`** — A branch sibling promotes unchanged, and the device stays on the CANONICAL root.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_keeps_the_root_canonical_when_a_branch_is_promoted"`
- **`test_ward_deleting_the_last_entry_keeps_verifying`** — Emptying the tree must not turn verification off.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_deleting_the_last_entry_keeps_verifying"`
- **`test_ward_an_emptied_tree_can_be_written_to_again`** — ...and the fix must not brick the wallet it protects.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_an_emptied_tree_can_be_written_to_again"`
- **`test_ward_sync_reports_the_device_counter`** — The round opener also answers "where are you".
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_sync_reports_the_device_counter"`
- **`test_ward_sync_counter_reports_the_confirmed_head`** — WardSyncAck.counter reports the confirmed head, which is now the only head there is.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_sync_counter_reports_the_confirmed_head"`
- **`test_ward_write_authorises_its_transition_over_mac_heads`** — Every write carries an authorisation over the transition it made.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_write_authorises_its_transition_over_mac_heads"`
- **`test_ward_offline_read_serves_the_pinned_value`** — The motivating case: a host that never syncs is still served.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_offline_read_serves_the_pinned_value"`
- **`test_ward_pinned_entry_survives_a_power_cycle`** — Flash, not the session cache.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pinned_entry_survives_a_power_cycle"`
- **`test_ward_offline_read_of_an_unpinned_entry_says_so`** — A miss is reported as a miss -- never as an empty value, and never by pulling.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_offline_read_of_an_unpinned_entry_says_so"`
- **`test_ward_pin_needs_a_synced_session`** — An unsynced device keeps NOTHING, even a leaf it could authenticate.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pin_needs_a_synced_session"`
- **`test_ward_pin_rejects_a_forged_leaf`** — A leaf the wallet never sealed fails its tag, and NOTHING is stored.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pin_rejects_a_forged_leaf"`
- **`test_ward_pin_rejects_a_leaf_that_is_not_in_the_trusted_root`** — Once the device holds a root, membership is required -- authenticity is not enough.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pin_rejects_a_leaf_that_is_not_in_the_trusted_root"`
- **`test_ward_pin_of_an_absent_entry_is_refused`** — Nothing proved present, nothing kept: the absence is proved, then refused before a screen.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pin_of_an_absent_entry_is_refused"`
- **`test_ward_pin_of_a_pointer_keeps_the_value_it_resolves_to`** — The offline copy is what a read returns: the target's value, pulled through the pointer against the same root, kept under the pointer's own name.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pin_of_a_pointer_keeps_the_value_it_resolves_to"`
- **`test_ward_pin_of_an_oversize_value_is_refused_before_the_screen`** — A value WARD holds but the offline store cannot (over 1024 bytes) is refused after the proved pull and before the confirmation.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_pin_of_an_oversize_value_is_refused_before_the_screen"`
- **`test_ward_a_pinned_entry_survives_the_head_moving`** — Advancing the head leaves a record alone -- it is not rewritten and not removed.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_pinned_entry_survives_the_head_moving"`
- **`test_ward_repinning_an_identical_value_neither_asks_nor_writes`** — Nothing was replaced, so there is nothing to authorise.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_repinning_an_identical_value_neither_asks_nor_writes"`
- **`test_ward_replacing_a_pinned_value_needs_its_own_confirmation`** — Replacement destroys the previous copy, so it is confirmed like a deletion.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_replacing_a_pinned_value_needs_its_own_confirmation"`
- **`test_ward_cancelling_a_replacement_leaves_the_old_copy`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_cancelling_a_replacement_leaves_the_old_copy"`
- **`test_ward_deleting_an_entry_leaves_the_offline_copy`** — Two different questions, and one confirmation cannot stand for both.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_deleting_an_entry_leaves_the_offline_copy"`
- **`test_ward_offline_write_is_queued_not_applied`** — With no host to pull from there is no current state, so no root and no counter can be derived.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_offline_write_is_queued_not_applied"`
- **`test_ward_a_queued_write_outlives_the_session_that_made_it`** — Flash, not the session cache -- and the session is the thing that would lose it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_queued_write_outlives_the_session_that_made_it"`
- **`test_ward_flush_publishes_the_queued_change_sealed`** — Sealing happens on the way OUT, which is the whole reason records sit in flash in the clear: `storage.c` covers them until they leave the device, and not after.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_flush_publishes_the_queued_change_sealed"`
- **`test_ward_conflict_keep_original_discards_the_queued_change`** — Queued offline at #0; another device publishes the same entry at #1.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_conflict_keep_original_discards_the_queued_change"`
- **`test_ward_conflict_keep_new_publishes_over_the_other_device`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_conflict_keep_new_publishes_over_the_other_device"`
- **`test_ward_conflict_declined_twice_stays_pending`** — Neither answer: the flush stops and the change is still queued, unresolved.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_conflict_declined_twice_stays_pending"`
- **`test_ward_conflict_with_the_same_value_settles_without_a_screen`**
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_conflict_with_the_same_value_settles_without_a_screen"`
- **`test_ward_a_change_queued_over_its_own_unconfirmed_change_is_no_conflict`** — Queued over this device's OWN change while that one was still unconfirmed:
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_change_queued_over_its_own_unconfirmed_change_is_no_conflict"`
- **`test_ward_no_conflict_when_the_entry_was_published_before_queueing`** — Queued at #1 over a value published at #1: formed in view of it, so no question.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_no_conflict_when_the_entry_was_published_before_queueing"`
- **`test_ward_flush_needs_a_synced_session`** — With no trusted root there is nothing to derive against and nothing to prove the pulled leaf with.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_flush_needs_a_synced_session"`
- **`test_ward_a_change_stays_queued_until_the_wm_confirms_it`** — Handing the leaf to the host is not the change taking effect.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_change_stays_queued_until_the_wm_confirms_it"`
- **`test_ward_an_offered_change_settles_in_a_later_session`** — The claim that settles a flush outlives the session that filed it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_an_offered_change_settles_in_a_later_session"`
- **`test_ward_one_wallet_does_not_settle_anothers_queued_change`** — Reconciling one hidden wallet must not touch another wallet's queued records.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_one_wallet_does_not_settle_anothers_queued_change"`
- **`test_ward_a_confirmed_change_becomes_an_offline_copy`** — Clearing the pending flag is a REWRITE, never a delete: the record stays on as the cached copy of the value that was just published.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_confirmed_change_becomes_an_offline_copy"`
- **`test_ward_delete_requires_a_connection`** — A queued delete cannot be made safe yet: `EMPTY_PART` is plaintext, so any host can construct a delete leaf for any entry_key, and uploading queued deletes would hand a host the power to delete anything.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_delete_requires_a_connection"`
- **`test_ward_a_signed_write_ends_freshness_until_the_next_sync`** — Once the device signs a write, the WM may accept it at any moment, and the device learns of it only from its next sync.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_signed_write_ends_freshness_until_the_next_sync"`
- **`test_ward_set_entry_refuses_offline_and_names_the_queue_request`** — The online write no longer falls back to queueing, and the refusal says what to use.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_set_entry_refuses_offline_and_names_the_queue_request"`
- **`test_ward_get_entry_refuses_offline_and_names_the_queue_request`** — Same for a read with NO stored head: nothing to prove against, so it refuses.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_get_entry_refuses_offline_and_names_the_queue_request"`
- **`test_ward_queue_delete_discards_a_queued_change`** — The queue delete removes a change that was never published -- and, without `local_copy`, nothing else. The screen says DISCARD, and the ack (`removed`) says what went.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queue_delete_discards_a_queued_change"`
- **`test_ward_declining_a_discard_keeps_the_queued_change`** — The hold guards the erase: declined, the change is still queued and still publishable.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_declining_a_discard_keeps_the_queued_change"`
- **`test_ward_queue_delete_of_nothing_is_reported_not_raised`** — "Nothing was queued" is an ANSWER: `missing`, with no screen.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queue_delete_of_nothing_is_reported_not_raised"`
- **`test_ward_queue_delete_leaves_a_pinned_copy_without_local_copy`** — Without `local_copy`, a path that holds a pinned copy answers `missing`, with no screen and no erase: a host tidying its own queue view must not raise a destructive question.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queue_delete_leaves_a_pinned_copy_without_local_copy"`
- **`test_ward_queue_delete_leaves_a_settled_copy_without_local_copy`** — The case that made the flag necessary: a change queued, flushed, published and adopted stays on as an offline copy. Without `local_copy` a discard of it answers `missing`, silently; with it the copy goes under its own screen, and the ack says it was a copy.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queue_delete_leaves_a_settled_copy_without_local_copy"`
- **`test_ward_queue_delete_asks_its_own_question_for_a_pinned_copy`** — With `local_copy`: a pinned read and a queued write live in the same store and are NOT the same question, so a pinned copy gets its own screen and goes only once the user holds it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queue_delete_asks_its_own_question_for_a_pinned_copy"`
- **`test_ward_queue_delete_with_local_copy_still_discards_a_queued_change`** — `local_copy` widens what may go; a queued change still gets the DISCARD question.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queue_delete_with_local_copy_still_discards_a_queued_change"`
- **`test_ward_a_queued_change_round_trips_through_a_backup`** — Export a queued change, lose it, put it back -- and the device can tell it is its own.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_queued_change_round_trips_through_a_backup"`
- **`test_ward_a_restored_change_still_publishes`** — The restore has to produce a record `flush_queue` can actually derive from, not just one that reads back.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_restored_change_still_publishes"`
- **`test_ward_a_tampered_backup_is_refused_before_any_screen`** — EVERY field the device would write back is inside the MAC.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_tampered_backup_is_refused_before_any_screen"`
- **`test_ward_a_pinned_copy_exports_no_intent_mac`** — A pinned read is not an intent: WARD already holds that value and there is nothing to re-queue.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_pinned_copy_exports_no_intent_mac"`
- **`test_ward_restoring_over_a_pending_change_names_both`** — A restore lands on a path that may already hold a later change, and the screen has to say so.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_restoring_over_a_pending_change_names_both"`
- **`test_ward_restoring_over_a_pinned_copy_says_which_it_is`** — A pinned copy is not a pending change, and the screen must not call it one.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_restoring_over_a_pinned_copy_says_which_it_is"`
- **`test_ward_queueing_a_longer_value_over_a_shorter_one`** — The same (app_id, identifier) again, with a value that no longer fits where the old one did.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_queueing_a_longer_value_over_a_shorter_one"`
- **`test_ward_a_value_past_the_cap_is_refused_and_the_old_one_survives`** — The other end of the same path: a value too long to store at all.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_value_past_the_cap_is_refused_and_the_old_one_survives"`
- **`test_ward_replacing_an_entry_keeps_its_place_in_the_queue`** — add(1), add(2a), add(3), get(2a), add(2b) with 2b LONGER, set(2a) from the backup.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_replacing_an_entry_keeps_its_place_in_the_queue"`
- **`test_ward_a_compact_record_reads_and_backs_up_like_any_other`** — `compact` keeps a HASH of the identity instead of the identity, and nothing above notices.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_compact_record_reads_and_backs_up_like_any_other"`
- **`test_ward_a_compact_record_is_published_when_it_is_named`** — A compact record cannot be published by "take the next one" -- and it says so.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_compact_record_is_published_when_it_is_named"`
- **`test_ward_naming_an_entry_publishes_that_one_not_the_first`** — The named flush is not only for compact records: it picks the entry, whatever form it is in.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_naming_an_entry_publishes_that_one_not_the_first"`
- **`test_ward_both_record_forms_share_one_store`** — A full and a compact record of different entries, side by side.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_both_record_forms_share_one_store"`
- **`test_ward_rewriting_an_entry_compactly_replaces_it`** — Changing form must take over the slot, not leave the old form behind.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_rewriting_an_entry_compactly_replaces_it"`
- **`test_ward_a_named_flush_may_hand_over_the_same_change_twice`** — A change handed over that never landed is handed over again after the next sync.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_named_flush_may_hand_over_the_same_change_twice"`
- **`test_ward_takes_a_wm_restored_onto_its_own_head`** — A WM restored onto the device's own head attests it like any other head, and the device takes it.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_takes_a_wm_restored_onto_its_own_head"`
- **`test_ward_refuses_a_wm_restored_below_its_head`** — A WM restored below the device's head is held off by the counter floor: nothing is adopted, and `WardAdoptAck` says `wm_behind`.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_refuses_a_wm_restored_below_its_head"`
- **`test_ward_takes_an_unmoved_head`** — Re-confirming the same head is an ordinary, frequent thing: a host that syncs twice without writing gets the same attestation content back.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_takes_an_unmoved_head"`
- **`test_ward_enrolment_then_a_write`** — The connect-mode enrolment flow end to end, on a WM that has never seen this wallet.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_enrolment_then_a_write"`
- **`test_ward_demotion_consent_does_not_survive_an_unrelated_adoption`** — CONSENT IS FOR A DESCENT FROM A PARTICULAR HEAD, not for a destination in the abstract.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_demotion_consent_does_not_survive_an_unrelated_adoption"`
- **`test_ward_a_demotion_from_a_regressed_wm_records_the_wm_predecessor`** — The recorded link must name the head the REVERT was minted over, not the store's.
  `ward_device_test "tests/device_tests/misc/test_ward.py::test_ward_a_demotion_from_a_regressed_wm_records_the_wm_predecessor"`

#### `tests/device_tests/misc/test_ward_entries.py` (17) — MVP build (T3T1); one test on the connect build

Run the file: `ward_device_test tests/device_tests/misc/test_ward_entries.py`

- **`test_ward_insert_then_look_up`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_insert_then_look_up"`
- **`test_ward_update_names_what_it_replaces`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_update_names_what_it_replaces"`
- **`test_ward_delete_then_look_up_proves_the_absence`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_delete_then_look_up_proves_the_absence"`
- **`test_ward_look_up_of_an_unknown_key_proves_the_absence`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_look_up_of_an_unknown_key_proves_the_absence"`
- **`test_ward_refuses_a_host_that_hides_an_entry`** — The device stored the head with addr1 in it: a host that serves a tree without it cannot prove the absence.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_refuses_a_host_that_hides_an_entry"`
- **`test_ward_refuses_a_tampered_leaf`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_refuses_a_tampered_leaf"`
- **`test_ward_delete_of_an_absent_entry_is_no_transition`** — A proved absence is already deleted: no screen, no counter change, no authorisation.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_delete_of_an_absent_entry_is_no_transition"`
- **`test_ward_writes_need_a_stored_head`** — Nothing to derive a write from until the host has caught the device up (genesis too).
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_writes_need_a_stored_head"`
- **`test_ward_a_write_is_signed_for_the_host`** — THE HOST'S ONE CHECK: every step is signed under K_sig, so a host verifies it with `ward_id` alone and refuses to store a write no device of this wallet made.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_a_write_is_signed_for_the_host"`
- **`test_ward_sync_names_the_wallet_and_its_counter`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_sync_names_the_wallet_and_its_counter"`
- **`test_ward_a_queued_change_is_published_by_the_flush`** — Queued while the host was away, published later: the flush re-derives the change against the stored head, the host stores it, and the catch-up settles it.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_a_queued_change_is_published_by_the_flush"`
- **`test_ward_requires_app_id_and_identifier`**
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_requires_app_id_and_identifier"`
- **`test_ward_pin_keeps_a_verified_copy_on_the_device`** — A pin keeps the entry as proved against the stored head, so it reads offline later.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_pin_keeps_a_verified_copy_on_the_device"`
- **`test_ward_display_address_shows_a_proven_label`** — Pulled and proved against the stored head -- and said to be NOT checked as current, since without a WARD Manager nothing proves the head is the latest.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_display_address_shows_a_proven_label"`
- **`test_ward_display_address_without_a_stored_head_uses_the_device_store`** — With no stored head there is nothing to prove against, so nothing is pulled: a queued label comes from the device's own store, and says it is not published yet.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_display_address_without_a_stored_head_uses_the_device_store"`
- **`test_ward_persisting_without_a_manager_is_not_a_setting`** — Without a WARD Manager catch-up always persists, so there is nothing to allow.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_persisting_without_a_manager_is_not_a_setting"`
- **`test_ward_persisting_without_the_manager_is_held_to_allow`** — Allowing names its cost on a held screen; withdrawing only makes the device stricter, so it asks nothing.
  `ward_device_test "tests/device_tests/misc/test_ward_entries.py::test_ward_persisting_without_the_manager_is_held_to_allow"`

#### `tests/device_tests/misc/test_ward_catch_up.py` (5) — MVP build (T3T1)

Run the file: `ward_device_test tests/device_tests/misc/test_ward_catch_up.py`

- **`test_ward_another_device_catches_up_and_reads`**
  `ward_device_test "tests/device_tests/misc/test_ward_catch_up.py::test_ward_another_device_catches_up_and_reads"`
- **`test_ward_catch_up_at_the_stored_head_is_a_no_op`**
  `ward_device_test "tests/device_tests/misc/test_ward_catch_up.py::test_ward_catch_up_at_the_stored_head_is_a_no_op"`
- **`test_ward_catch_up_refuses_an_older_head`**
  `ward_device_test "tests/device_tests/misc/test_ward_catch_up.py::test_ward_catch_up_refuses_an_older_head"`
- **`test_ward_catch_up_refuses_a_forged_link`**
  `ward_device_test "tests/device_tests/misc/test_ward_catch_up.py::test_ward_catch_up_refuses_a_forged_link"`
- **`test_ward_catch_up_refuses_a_head_the_host_cannot_reach`**
  `ward_device_test "tests/device_tests/misc/test_ward_catch_up.py::test_ward_catch_up_refuses_a_head_the_host_cannot_reach"`

#### `tests/device_tests/ward/test_ward_app_role_v1.py` (2) — connect build (T3T1, protocol v1)

Run the file: `ward_device_test tests/device_tests/ward/test_ward_app_role_v1.py`

- **`test_a_read_asks_only_its_own_screen`** — No screen ahead of the operation's own: nothing stands in for the THP role.
  `ward_device_test "tests/device_tests/ward/test_ward_app_role_v1.py::test_a_read_asks_only_its_own_screen"`
- **`test_a_second_connection_is_not_refused`** — No pin means no lock-out, which is a consequence to state rather than a feature to claim.
  `ward_device_test "tests/device_tests/ward/test_ward_app_role_v1.py::test_a_second_connection_is_not_refused"`

#### `tests/device_tests/thp/test_ward_app_role.py` (7) — THP wallet protocol (T3W1)

Run the file: `ward_device_test tests/device_tests/thp/test_ward_app_role.py`

- **`test_the_first_app_to_ask_is_pinned_after_a_held_confirmation`** — One screen, then silence.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_the_first_app_to_ask_is_pinned_after_a_held_confirmation"`
- **`test_another_app_is_refused`** — A second host, with a key of its own, gets a failure rather than a screen.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_another_app_is_refused"`
- **`test_every_ward_message_type_is_classified`** — A new WARD message fails here until it is put in one of the test's lists -- and, if it is a request, sent by the wrong host in the test below. No device needed.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_every_ward_message_type_is_classified"`
- **`test_every_host_facing_ward_message_is_covered`** — The check is installed once, for a LIST of messages, and this is that list's test: every guarded request, sent by the wrong host, must be refused for the role.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_every_host_facing_ward_message_is_covered"`
- **`test_reset_hands_the_role_to_whoever_asks_next`** — The way back, and it is available to a host that holds nothing.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_reset_hands_the_role_to_whoever_asks_next"`
- **`test_resetting_an_unclaimed_device_says_so`** — It succeeds and says there was no app rather than failing.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_resetting_an_unclaimed_device_says_so"`
- **`test_a_refused_confirmation_grants_nothing`** — Declining the screen must leave the role unclaimed, not pin the asker anyway.
  `ward_device_test "tests/device_tests/thp/test_ward_app_role.py::test_a_refused_confirmation_grants_nothing"`

#### `tests/device_tests/ward/test_ward_evolu_recovery.py` (1) — connect build (T3T1), with `WARDD_SUITE_DIR`

Run the file: `ward_device_test tests/device_tests/ward/test_ward_evolu_recovery.py`

- **`test_unsynchronized_host_reverts_and_writes`**
  `ward_device_test "tests/device_tests/ward/test_ward_evolu_recovery.py::test_unsynchronized_host_reverts_and_writes"`

### trezorlib, relay clients and launcher tests

Plain pytest (and, for the Rust relay client, `cargo test`), no emulator.


#### `python/tests/test_ward_trie.py` (20)

Run the file: `pytest python/tests/test_ward_trie.py`

- **`test_empty_root_is_sha256_of_0x02`**
  `pytest "python/tests/test_ward_trie.py::test_empty_root_is_sha256_of_0x02"`
- **`test_the_shared_vectors_rebuild_byte_for_byte`**
  `pytest "python/tests/test_ward_trie.py::test_the_shared_vectors_rebuild_byte_for_byte"`
- **`test_frozen_membership_and_absence`**
  `pytest "python/tests/test_ward_trie.py::test_frozen_membership_and_absence"`
- **`test_bit_order_is_msb_first`**
  `pytest "python/tests/test_ward_trie.py::test_bit_order_is_msb_first"`
- **`test_a_relabelled_split_bit_is_refused`**
  `pytest "python/tests/test_ward_trie.py::test_a_relabelled_split_bit_is_refused"`
- **`test_malformed_proofs_are_refused_before_hashing`**
  `pytest "python/tests/test_ward_trie.py::test_malformed_proofs_are_refused_before_hashing"`
- **`test_widths_are_enforced`**
  `pytest "python/tests/test_ward_trie.py::test_widths_are_enforced"`
- **`test_an_unsettled_root_is_refused`**
  `pytest "python/tests/test_ward_trie.py::test_an_unsettled_root_is_refused"`
- **`test_a_non_empty_tree_needs_a_witness`**
  `pytest "python/tests/test_ward_trie.py::test_a_non_empty_tree_needs_a_witness"`
- **`test_derived_roots_match_the_canonical_rebuild`** — Every insert/update/delete root the verifier derives equals the store's rebuilt root.
  `pytest "python/tests/test_ward_trie.py::test_derived_roots_match_the_canonical_rebuild"`
- **`test_membership_proof_refuses_an_absent_key`**
  `pytest "python/tests/test_ward_trie.py::test_membership_proof_refuses_an_absent_key"`
- **`test_a_one_leaf_tree_has_the_leaf_as_its_root`**
  `pytest "python/tests/test_ward_trie.py::test_a_one_leaf_tree_has_the_leaf_as_its_root"`
- **`test_children_are_positional`**
  `pytest "python/tests/test_ward_trie.py::test_children_are_positional"`
- **`test_links_are_named_and_still_tuples`**
  `pytest "python/tests/test_ward_trie.py::test_links_are_named_and_still_tuples"`
- **`test_the_newest_link_into_a_state_wins`** — A counter reached twice -- a write, then a REVERT -- serves the later edge.
  `pytest "python/tests/test_ward_trie.py::test_the_newest_link_into_a_state_wins"`
- **`test_fork_point`**
  `pytest "python/tests/test_ward_trie.py::test_fork_point"`
- **`test_scratch_serves_each_batched_change_against_the_running_root`** — Play the device: prove each change against the root built so far, from `scratch(staged)`.
  `pytest "python/tests/test_ward_trie.py::test_scratch_serves_each_batched_change_against_the_running_root"`
- **`test_apply_records_one_link_for_a_batch`**
  `pytest "python/tests/test_ward_trie.py::test_apply_records_one_link_for_a_batch"`
- **`test_only_the_sealed_content_is_committed`** — value_digest = sha256(0x03 \|\| sealed_content): the identity is stored beside the leaf and changes nothing in the tree; an empty content is a delete.
  `pytest "python/tests/test_ward_trie.py::test_only_the_sealed_content_is_committed"`
- **`test_persisted_replica_rebuilds_its_prover`**
  `pytest "python/tests/test_ward_trie.py::test_persisted_replica_rebuilds_its_prover"`

#### `python/tests/test_ward_relay.py` (20)

Run the file: `pytest python/tests/test_ward_relay.py`

- **`test_the_handshake_never_sends_the_token`**
  `pytest "python/tests/test_ward_relay.py::test_the_handshake_never_sends_the_token"`
- **`test_a_wrong_token_is_refused_with_its_code`**
  `pytest "python/tests/test_ward_relay.py::test_a_wrong_token_is_refused_with_its_code"`
- **`test_nothing_follows_hello_to_a_wardd_that_cannot_prove_the_token`**
  `pytest "python/tests/test_ward_relay.py::test_nothing_follows_hello_to_a_wardd_that_cannot_prove_the_token"`
- **`test_open_store_sends_only_the_ward_owner_secret`**
  `pytest "python/tests/test_ward_relay.py::test_open_store_sends_only_the_ward_owner_secret"`
- **`test_open_store_leaves_the_wallet_lookup_to_wardd`**
  `pytest "python/tests/test_ward_relay.py::test_open_store_leaves_the_wallet_lookup_to_wardd"`
- **`test_wardd_not_running_is_said_plainly`**
  `pytest "python/tests/test_ward_relay.py::test_wardd_not_running_is_said_plainly"`
- **`test_a_conversation_answers_each_device_call_in_order`**
  `pytest "python/tests/test_ward_relay.py::test_a_conversation_answers_each_device_call_in_order"`
- **`test_a_device_that_raises_is_answered_as_a_failure`**
  `pytest "python/tests/test_ward_relay.py::test_a_device_that_raises_is_answered_as_a_failure"`
- **`test_a_message_outside_the_sync_conversation_never_reaches_the_device`**
  `pytest "python/tests/test_ward_relay.py::test_a_message_outside_the_sync_conversation_never_reaches_the_device"`
- **`test_the_device_call_table_is_the_one_every_relay_holds`** — The per-method table of messages wardd may put on the device is the one the Rust and Connect relays pin too.
  `pytest "python/tests/test_ward_relay.py::test_the_device_call_table_is_the_one_every_relay_holds"`
- **`test_each_method_reaches_the_device_with_its_own_messages_only`** — For every relay method, only that method's messages reach the device; anything else is answered as a Failure naming the method.
  `pytest "python/tests/test_ward_relay.py::test_each_method_reaches_the_device_with_its_own_messages_only"`
- **`test_a_rejoin_reaches_the_device_only_from_a_sync_asked_to_rejoin`** — A `WardVerifyChain` with `fork_counter` (a rejoin) reaches the device only from a `sync` called with `rejoin: true`.
  `pytest "python/tests/test_ward_relay.py::test_a_rejoin_reaches_the_device_only_from_a_sync_asked_to_rejoin"`
- **`test_a_verify_chain_without_fork_counter_is_no_rejoin`** — Without `fork_counter` (or with it null) a `WardVerifyChain` is an ordinary sync; `WardCatchUp`, the MVP's sync, is allowed under every method that syncs but not under `revert`.
  `pytest "python/tests/test_ward_relay.py::test_a_verify_chain_without_fork_counter_is_no_rejoin"`
- **`test_an_endless_line_is_refused`**
  `pytest "python/tests/test_ward_relay.py::test_an_endless_line_is_refused"`
- **`test_a_line_that_is_not_json_is_refused`**
  `pytest "python/tests/test_ward_relay.py::test_a_line_that_is_not_json_is_refused"`
- **`test_large_frames_and_error_codes`**
  `pytest "python/tests/test_ward_relay.py::test_large_frames_and_error_codes"`
- **`test_session_device_maps_names_to_messages_and_back`**
  `pytest "python/tests/test_ward_relay.py::test_session_device_maps_names_to_messages_and_back"`
- **`test_the_provider_converts_wardds_answer_and_sends_the_staged_set`**
  `pytest "python/tests/test_ward_relay.py::test_the_provider_converts_wardds_answer_and_sends_the_staged_set"`
- **`test_against_wardd_sync_flush_status`**
  `pytest "python/tests/test_ward_relay.py::test_against_wardd_sync_flush_status"`
- **`test_against_wardd_without_wm_sync_is_a_catch_up`** — With `WARDD_SUITE_DIR`: a real wardd started without a WM; its sync goes through `WardCatchUp`, which the relay lets `sync` send.
  `pytest "python/tests/test_ward_relay.py::test_against_wardd_without_wm_sync_is_a_catch_up"`

#### `rust/ward-relay/tests/relay.rs` (14)

Run the file: `(cd rust/ward-relay && cargo test --features codec --test relay)`. The test
against the real wardd runs only with `WARDD_SUITE_DIR` set.

- **`the_handshake_never_sends_the_token_and_a_wrong_one_is_refused`**
  `(cd rust/ward-relay && cargo test --features codec --test relay the_handshake_never_sends_the_token_and_a_wrong_one_is_refused)`
- **`nothing_follows_hello_to_a_wardd_that_cannot_prove_the_token`**
  `(cd rust/ward-relay && cargo test --features codec --test relay nothing_follows_hello_to_a_wardd_that_cannot_prove_the_token)`
- **`wardd_not_running_is_said_plainly`**
  `(cd rust/ward-relay && cargo test --features codec --test relay wardd_not_running_is_said_plainly)`
- **`a_conversation_answers_each_device_call_in_order`**
  `(cd rust/ward-relay && cargo test --features codec --test relay a_conversation_answers_each_device_call_in_order)`
- **`a_device_failure_and_a_broken_pipe_both_go_back_as_failures`**
  `(cd rust/ward-relay && cargo test --features codec --test relay a_device_failure_and_a_broken_pipe_both_go_back_as_failures)`
- **`a_message_outside_the_sync_conversation_never_reaches_the_device`**
  `(cd rust/ward-relay && cargo test --features codec --test relay a_message_outside_the_sync_conversation_never_reaches_the_device)`
- **`the_device_call_table_is_the_one_every_relay_holds`**
  `(cd rust/ward-relay && cargo test --features codec --test relay the_device_call_table_is_the_one_every_relay_holds)`
- **`each_method_reaches_the_device_with_its_own_messages_only`**
  `(cd rust/ward-relay && cargo test --features codec --test relay each_method_reaches_the_device_with_its_own_messages_only)`
- **`a_rejoin_reaches_the_device_only_from_a_sync_asked_to_rejoin`**
  `(cd rust/ward-relay && cargo test --features codec --test relay a_rejoin_reaches_the_device_only_from_a_sync_asked_to_rejoin)`
- **`a_verify_chain_without_fork_counter_is_no_rejoin`**
  `(cd rust/ward-relay && cargo test --features codec --test relay a_verify_chain_without_fork_counter_is_no_rejoin)`
- **`wardds_codes_are_kept_and_a_hangup_is_an_error`**
  `(cd rust/ward-relay && cargo test --features codec --test relay wardds_codes_are_kept_and_a_hangup_is_an_error)`
- **`the_thin_calls_send_the_contracts_params`**
  `(cd rust/ward-relay && cargo test --features codec --test relay the_thin_calls_send_the_contracts_params)`
- **`open_store_leaves_the_wallet_lookup_to_wardd`**
  `(cd rust/ward-relay && cargo test --features codec --test relay open_store_leaves_the_wallet_lookup_to_wardd)`
- **`against_real_wardd`** — With `WARDD_SUITE_DIR` set: opens a store and reads the status from the real wardd, on its unix socket.
  `(cd rust/ward-relay && cargo test --features codec --test relay against_real_wardd)`

#### `rust/ward-relay/tests/codec.rs` (6)

Run the file: `(cd rust/ward-relay && cargo test --features codec --test codec)`

- **`names_map_to_the_firmwares_wire_ids`**
  `(cd rust/ward-relay && cargo test --features codec --test codec names_map_to_the_firmwares_wire_ids)`
- **`a_batched_ack_round_trips_with_bytes_as_hex`**
  `(cd rust/ward-relay && cargo test --features codec --test codec a_batched_ack_round_trips_with_bytes_as_hex)`
- **`enums_travel_by_name_and_bad_input_is_refused`**
  `(cd rust/ward-relay && cargo test --features codec --test codec enums_travel_by_name_and_bad_input_is_refused)`
- **`chunking_reassembles_a_message_spanning_several_packets`**
  `(cd rust/ward-relay && cargo test --features codec --test codec chunking_reassembles_a_message_spanning_several_packets)`
- **`buttons_and_pulls_are_returned_never_answered`**
  `(cd rust/ward-relay && cargo test --features codec --test codec buttons_and_pulls_are_returned_never_answered)`
- **`a_failure_is_the_devices_and_a_passphrase_is_never_guessed`**
  `(cd rust/ward-relay && cargo test --features codec --test codec a_failure_is_the_devices_and_a_passphrase_is_never_guessed)`

#### `tests/test_ward_stack.py` (27)

Run the file: `pytest tests/test_ward_stack.py`

- **`test_propagates_ports_to_every_nix_shell`**
  `pytest "tests/test_ward_stack.py::test_propagates_ports_to_every_nix_shell"`
- **`test_command_line_port_overrides_environment`**
  `pytest "tests/test_ward_stack.py::test_command_line_port_overrides_environment"`
- **`test_wardd_replicates_through_the_relay_and_logs_verbosely`**
  `pytest "tests/test_ward_stack.py::test_wardd_replicates_through_the_relay_and_logs_verbosely"`
- **`test_wardd_asks_the_separate_wm_which_keeps_its_own_state`**
  `pytest "tests/test_ward_stack.py::test_wardd_asks_the_separate_wm_which_keeps_its_own_state"`
- **`test_the_second_device_has_its_own_wardd_and_emulator_and_waits_for_the_adapter`**
  `pytest "tests/test_ward_stack.py::test_the_second_device_has_its_own_wardd_and_emulator_and_waits_for_the_adapter"`
- **`test_emulator_log_keeps_only_ward_lines`**
  `pytest "tests/test_ward_stack.py::test_emulator_log_keeps_only_ward_lines"`
- **`test_wm_down_is_requested_by_a_file_in_the_run_directory`**
  `pytest "tests/test_ward_stack.py::test_wm_down_is_requested_by_a_file_in_the_run_directory"`
- **`test_rejects_one_port_for_the_wm_and_the_quota_manager`**
  `pytest "tests/test_ward_stack.py::test_rejects_one_port_for_the_wm_and_the_quota_manager"`
- **`test_relay_debug_reaches_only_the_relay`**
  `pytest "tests/test_ward_stack.py::test_relay_debug_reaches_only_the_relay"`
- **`test_full_log_is_enabled_and_announced`**
  `pytest "tests/test_ward_stack.py::test_full_log_is_enabled_and_announced"`
- **`test_combined_log_preserves_concurrent_records`**
  `pytest "tests/test_ward_stack.py::test_combined_log_preserves_concurrent_records"`
- **`test_copy_log_merges_stdout_stderr_and_final_partial_line`**
  `pytest "tests/test_ward_stack.py::test_copy_log_merges_stdout_stderr_and_final_partial_line"`
- **`test_rejects_occupied_ports_before_launching`**
  `pytest "tests/test_ward_stack.py::test_rejects_occupied_ports_before_launching"`
- **`test_rejects_the_default_device_port`**
  `pytest "tests/test_ward_stack.py::test_rejects_the_default_device_port"`
- **`test_rejects_one_port_for_relay_and_the_wm`**
  `pytest "tests/test_ward_stack.py::test_rejects_one_port_for_relay_and_the_wm"`
- **`test_stop_releases_the_emulator_wait_command`**
  `pytest "tests/test_ward_stack.py::test_stop_releases_the_emulator_wait_command"`
- **`test_display_is_visible_by_default_and_hidden_only_explicitly`**
  `pytest "tests/test_ward_stack.py::test_display_is_visible_by_default_and_hidden_only_explicitly"`
- **`test_every_adapter_step_is_explained`** — Each step label the adapter can print has a 'what is tested' in the step logs.
  `pytest "tests/test_ward_stack.py::test_every_adapter_step_is_explained"`
- **`test_step_logs_cut_the_timeline_at_each_step`**
  `pytest "tests/test_ward_stack.py::test_step_logs_cut_the_timeline_at_each_step"`
- **`test_an_adoption_after_the_device_pulled_links_is_the_stored_head`** — A `WardVerifyChain` the device answers only after pulling links: its `WardAdoptAck` follows the host's `WardChainLinkAck`, and still reports the adopted head, which the next step's diagram starts from.
  `pytest "tests/test_ward_stack.py::test_an_adoption_after_the_device_pulled_links_is_the_stored_head"`
- **`test_a_test_jumps_to_its_section_after_unnumbered_preparations`** — `--target` in a later section: the session's first steps, the section's preparations (unnumbered), then the section's steps with the session's numbers.
  `pytest "tests/test_ward_stack.py::test_a_test_jumps_to_its_section_after_unnumbered_preparations"`
- **`test_codec_v1_device_messages_are_drawn_as_over_thp`** — T3T1's codec-v1 log lines (`write:`, `expect:`, `read:`) are drawn as T3W1's THP lines, each once.
  `pytest "tests/test_ward_stack.py::test_codec_v1_device_messages_are_drawn_as_over_thp"`
- **`test_a_persisted_catch_up_moves_the_stored_head`** — MVP: a catch-up the device persisted moves the stored head the next step's diagram starts from.
  `pytest "tests/test_ward_stack.py::test_a_persisted_catch_up_moves_the_stored_head"`
- **`test_a_wm_restored_from_a_backup_starts_at_the_backups_head`** — After a restore, the WM's head is the backup's, its root unsaid, and none of its sessions survives.
  `pytest "tests/test_ward_stack.py::test_a_wm_restored_from_a_backup_starts_at_the_backups_head"`
- **`test_the_mvp_tag_ignores_housekeeping_lines`** — A connection closing or the end of the previous step's call does not decide a step's MVP tag.
  `pytest "tests/test_ward_stack.py::test_the_mvp_tag_ignores_housekeeping_lines"`
- **`test_a_new_device_session_starts_its_session_afresh`** — The adapter's `device N: new session`: the stored head stays, the session's sync round and attested head do not.
  `pytest "tests/test_ward_stack.py::test_a_new_device_session_starts_its_session_afresh"`
- **`test_the_revert_gap_steps_are_tagged_revisit`** — Every step of "GAP: a revert hides a queued conflict" is explained and tagged REVISIT, and the legend says what the tag means.
  `pytest "tests/test_ward_stack.py::test_the_revert_gap_steps_are_tagged_revisit"`

#### `tests/test_ward_wm.py` (31)

Run the file: `pytest tests/test_ward_wm.py`

- **`test_an_unenrolled_wallet_cannot_be_advanced_at_all`** — ENROLMENT IS NOT AN ADVANCE, and cannot be folded into one.
  `pytest "tests/test_ward_wm.py::test_an_unenrolled_wallet_cannot_be_advanced_at_all"`
- **`test_head_init_must_be_authorised`**
  `pytest "tests/test_ward_wm.py::test_head_init_must_be_authorised"`
- **`test_head_init_names_the_head_it_opens`** — A signature over one opening head must not open a different one.
  `pytest "tests/test_ward_wm.py::test_head_init_names_the_head_it_opens"`
- **`test_a_first_head_starts_at_zero`** — SIGNED FOR COUNTER 7, so the rule under test is the one that actually fires.
  `pytest "tests/test_ward_wm.py::test_a_first_head_starts_at_zero"`
- **`test_an_advance_attests_the_head_it_created`** — Not "the head now", which a concurrent winner could have moved -- the whole reason the predecessor check and the attestation are one call.
  `pytest "tests/test_ward_wm.py::test_an_advance_attests_the_head_it_created"`
- **`test_a_stale_predecessor_is_a_conflict_not_an_overwrite`** — The device must be told it lost, so it can sync and retry, rather than have its transition silently replace the winner's.
  `pytest "tests/test_ward_wm.py::test_a_stale_predecessor_is_a_conflict_not_an_overwrite"`
- **`test_the_predecessor_root_is_compared_too`** — Two forks can share a counter, so the counter alone does not identify a head.
  `pytest "tests/test_ward_wm.py::test_the_predecessor_root_is_compared_too"`
- **`test_a_head_advances_by_one_to_max_batch`** — A batch is one transition carrying several changes; anything longer is refused.
  `pytest "tests/test_ward_wm.py::test_a_head_advances_by_one_to_max_batch"`
- **`test_an_unauthorised_transition_is_refused`** — The WM verifies with `ward_id` alone -- no enrolment, and no second per-wallet secret.
  `pytest "tests/test_ward_wm.py::test_an_unauthorised_transition_is_refused"`
- **`test_a_signature_for_another_transition_is_refused`**
  `pytest "tests/test_ward_wm.py::test_a_signature_for_another_transition_is_refused"`
- **`test_a_read_only_first_use_can_attest_without_publishing`** — A read may be a wallet's first WARD operation, so the WM has to be able to bootstrap from an attestation request rather than only from a write.
  `pytest "tests/test_ward_wm.py::test_a_read_only_first_use_can_attest_without_publishing"`
- **`test_enrolment_is_genesis_only`** — A WM MAY BE ENROLLED AT COUNTER 0 AND NOWHERE ELSE.
  `pytest "tests/test_ward_wm.py::test_enrolment_is_genesis_only"`
- **`test_a_read_only_bootstrap_is_authorised_too`**
  `pytest "tests/test_ward_wm.py::test_a_read_only_bootstrap_is_authorised_too"`
- **`test_a_revert_is_authorised_but_distinguishable`** — The WM accepts a demotion and can TELL it was one.
  `pytest "tests/test_ward_wm.py::test_a_revert_is_authorised_but_distinguishable"`
- **`test_a_revert_signature_is_not_accepted_as_an_ordinary_advance`** — The two tags are not interchangeable in either direction.
  `pytest "tests/test_ward_wm.py::test_a_revert_signature_is_not_accepted_as_an_ordinary_advance"`
- **`test_an_authorisation_moves_the_head_at_most_once`** — THE PREDECESSOR CHECK, stated as the attack it closes.
  `pytest "tests/test_ward_wm.py::test_an_authorisation_moves_the_head_at_most_once"`
- **`test_one_session_carries_several_transitions`** — The session is the device's sync, not the head:
  `pytest "tests/test_ward_wm.py::test_one_session_carries_several_transitions"`
- **`test_a_new_sync_ends_the_session`** — An authorisation minted in one sync is refused once any device of the wallet syncs again:
  `pytest "tests/test_ward_wm.py::test_a_new_sync_ends_the_session"`
- **`test_only_a_fresh_device_proof_can_replace_the_write_session`** — Reads and consumed opening proofs preserve the current write session.
  `pytest "tests/test_ward_wm.py::test_only_a_fresh_device_proof_can_replace_the_write_session"`
- **`test_restarting_the_python_service_discards_its_session_and_pending_challenge`** — A restart starts with no session and a fresh challenge, so a proof minted before it does not open a session after it.
  `pytest "tests/test_ward_wm.py::test_restarting_the_python_service_discards_its_session_and_pending_challenge"`
- **`test_the_wm_dates_each_attestation_when_it_signs`** — The WM keeps no time in its register.
  `pytest "tests/test_ward_wm.py::test_the_wm_dates_each_attestation_when_it_signs"`
- **`test_an_advance_returns_the_wm_signed_acceptance`** — The WM's own record of the transition, under the session nonce:
  `pytest "tests/test_ward_wm.py::test_an_advance_returns_the_wm_signed_acceptance"`
- **`test_a_restored_wm_is_rolled_forward_by_steps_signed_again`**
  `pytest "tests/test_ward_wm.py::test_a_restored_wm_is_rolled_forward_by_steps_signed_again"`
- **`test_a_restored_wm_refuses_the_devices_authorisations`** — The session nonce is volatile, so a restore ends every session:
  `pytest "tests/test_ward_wm.py::test_a_restored_wm_refuses_the_devices_authorisations"`
- **`test_a_lost_race_has_no_record_to_be_signed_again_from`** — Two devices mint from the same head; one lands.
  `pytest "tests/test_ward_wm.py::test_a_lost_race_has_no_record_to_be_signed_again_from"`
- **`test_a_stale_session_named_for_diagnostics_explains_the_refusal`** — The host may say which session it believes is current.
  `pytest "tests/test_ward_wm.py::test_a_stale_session_named_for_diagnostics_explains_the_refusal"`
- **`test_a_restored_wm_can_be_stopped_at_any_prefix`** — THE COST that remains:
  `pytest "tests/test_ward_wm.py::test_a_restored_wm_can_be_stopped_at_any_prefix"`
- **`test_a_re_enrolled_wm_refuses_a_kept_first_write`** — `head_init_sig` is not secret, so a WM that lost everything can be enrolled again at genesis.
  `pytest "tests/test_ward_wm.py::test_a_re_enrolled_wm_refuses_a_kept_first_write"`
- **`test_a_failover_takes_the_record_as_it_stands`**
  `pytest "tests/test_ward_wm.py::test_a_failover_takes_the_record_as_it_stands"`
- **`test_a_restore_onto_the_current_head_changes_nothing_visible`**
  `pytest "tests/test_ward_wm.py::test_a_restore_onto_the_current_head_changes_nothing_visible"`
- **`test_a_lost_wallet_can_only_come_back_at_genesis`**
  `pytest "tests/test_ward_wm.py::test_a_lost_wallet_can_only_come_back_at_genesis"`

### Suite: ward-core and wardd (jest)

From the Suite worktree. `-t` selects one test by its title.


#### `packages/ward-core/src/__tests__/conformance.test.ts` (8)

Run the file: `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts`

- **`agrees on the empty root`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'agrees on the empty root'`
- **`verifies the firmware frozen vectors`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'verifies the firmware frozen vectors'`
- **`computes every commit the reference does`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'computes every commit the reference does'`
- **`serves a batch from the staged scratch tree exactly as the reference does`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'serves a batch from the staged scratch tree exactly as the reference does'`
- **`agrees on the transition log: newest link wins, and the fork point`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'agrees on the transition log: newest link wins, and the fork point'`
- **`refuses malformed proofs before hashing`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'refuses malformed proofs before hashing'`
- **`refuses an unsettled root and a witness-less insert on a non-empty tree`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'refuses an unsettled root and a witness-less insert on a non-empty tree'`
- **`ignores the identity and reads an empty content as a delete`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/conformance.test.ts -t 'ignores the identity and reads an empty content as a delete'`

#### `packages/ward-core/src/__tests__/quota.test.ts` (13)

Run the file: `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts`

- **`is byte for byte the message the Quota Manager verifies`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'is byte for byte the message the Quota Manager verifies'`
- **`asks for a first increment when the owner has no storage`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'asks for a first increment when the owner has no storage'`
- **`asks for nothing while the reserve is left`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'asks for nothing while the reserve is left'`
- **`asks for enough whole increments to get back above the reserve`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'asks for enough whole increments to get back above the reserve'`
- **`asks for an increment after a refusal, even if the estimate fits`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'asks for an increment after a refusal, even if the estimate fits'`
- **`reads a limit, no quota, and the older 404 reply`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'reads a limit, no quota, and the older 404 reply'`
- **`reports an unreachable Quota Manager`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'reports an unreachable Quota Manager'`
- **`signs the challenge with the delegated key, as the Quota Manager verifies it`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'signs the challenge with the delegated key, as the Quota Manager verifies it'`
- **`tells a device without quota from a refused request`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'tells a device without quota from a refused request'`
- **`allocates what is needed`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'allocates what is needed'`
- **`leaves Suite its reserve of the device's quota`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'leaves Suite its reserve of the device'"'"'s quota'`
- **`names an unregistered device`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'names an unregistered device'`
- **`allocates nothing when nothing is needed`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/quota.test.ts -t 'allocates nothing when nothing is needed'`

#### `packages/ward-core/src/__tests__/serve.test.ts` (5)

Run the file: `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/serve.test.ts`

- **`proves each batched change against the running root, via the staged leaves`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/serve.test.ts -t 'proves each batched change against the running root, via the staged leaves'`
- **`answers a present key with its leaf and a membership proof`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/serve.test.ts -t 'answers a present key with its leaf and a membership proof'`
- **`records ONE link per write, and serves them back newest first`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/serve.test.ts -t 'records ONE link per write, and serves them back newest first'`
- **`refuses a batch that does not start at the store counter`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/serve.test.ts -t 'refuses a batch that does not start at the store counter'`
- **`treats a result with no authorisation as no transition`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/serve.test.ts -t 'treats a result with no authorisation as no transition'`

#### `packages/ward-core/src/__tests__/wm.test.ts` (12)

Run the file: `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts`

- **`uses the debug key the emulator trusts`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'uses the debug key the emulator trusts'`
- **`signs %s exactly as MockWM does`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'signs .* exactly as MockWM does'`
- **`verifies the wm_sig ward_keys mints, under the right tag only`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'verifies the wm_sig ward_keys mints, under the right tag only'`
- **`accepts the head_init_sig ward_keys mints`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'accepts the head_init_sig ward_keys mints'`
- **`consumes a session challenge once and keeps head reads independent of writes`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'consumes a session challenge once and keeps head reads independent of writes'`
- **`enrols at genesis, and attests against the round nonce`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'enrols at genesis, and attests against the round nonce'`
- **`dates each signature by its clock when signing, and keeps no time in the register`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'dates each signature by its clock when signing, and keeps no time in the register'`
- **`advances on a genuine wm_sig, and refuses a replay`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'advances on a genuine wm_sig, and refuses a replay'`
- **`carries several transitions in one session, and a new sync ends it`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'carries several transitions in one session, and a new sync ends it'`
- **`after a restore, refuses a stored wm_sig and takes the step signed again in a new session`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'after a restore, refuses a stored wm_sig and takes the step signed again in a new session'`
- **`says when a refused advance names a session that has ended (diagnostics only)`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'says when a refused advance names a session that has ended (diagnostics only)'`
- **`accepts a batch of up to MAX_BATCH and a revert, and refuses a forged step`**
  `yarn workspace @trezor/ward-core test:unit --coverage=0 src/__tests__/wm.test.ts -t 'accepts a batch of up to MAX_BATCH and a revert, and refuses a forged step'`

#### `packages/wardd/src/__tests__/connect.test.ts` (9)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts`

- **`syncs a fresh wallet, asking the device for its ward_id`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'syncs a fresh wallet, asking the device for its ward_id'`
- **`flushes a batch in one session, pulls carried back to wardd`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'flushes a batch in one session, pulls carried back to wardd'`
- **`brings a second device up along the chain, then reports both heads`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'brings a second device up along the chain, then reports both heads'`
- **`walks a second device up the chain with catchUp, persisting nothing`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'walks a second device up the chain with catchUp, persisting nothing'`
- **`keeps wardd's refusal code in Connect's error`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'keeps wardd'"'"'s refusal code in Connect'"'"'s error'`
- **`carries a device Failure back to wardd, which ends the call as device_failure`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'carries a device Failure back to wardd, which ends the call as device_failure'`
- **`flushes and syncs through WardCatchUp, which sync and flush may send`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'flushes and syncs through WardCatchUp, which sync and flush may send'`
- **`applies a write and, asked to, syncs the device in the same call`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'applies a write and, asked to, syncs the device in the same call'`
- **`answers a device's pulls from wardd's replica`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/connect.test.ts -t 'answers a device'"'"'s pulls from wardd'"'"'s replica'`

#### `packages/wardd/src/__tests__/durableWm.test.ts` (3)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/durableWm.test.ts`

- **`returns only after the change is saved, and never runs two saves at once`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/durableWm.test.ts -t 'returns only after the change is saved, and never runs two saves at once'`
- **`goes back to its last saved state when a save fails`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/durableWm.test.ts -t 'goes back to its last saved state when a save fails'`
- **`saves to one file from many wallets at once without losing a write`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/durableWm.test.ts -t 'saves to one file from many wallets at once without losing a write'`

#### `packages/wardd/src/__tests__/evoluBackend.test.ts` (13)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts`

- **`stores a link whole, once`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'stores a link whole, once'`
- **`keeps one WM attestation per step, the latest, apart from the links`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'keeps one WM attestation per step, the latest, apart from the links'`
- **`opens the same Evolu owner for the same WARD secret`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'opens the same Evolu owner for the same WARD secret'`
- **`resolves when the write completes, and stops listening`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'resolves when the write completes, and stops listening'`
- **`rejects when Evolu reports an error while the write is pending`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'rejects when Evolu reports an error while the write is pending'`
- **`does not fail a write over what the relay reports, typed or logged`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'does not fail a write over what the relay reports, typed or logged'`
- **`ignores an error that was already there before the write began`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'ignores an error that was already there before the write began'`
- **`rejects a write that never settles, after the timeout`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'rejects a write that never settles, after the timeout'`
- **`rejects when starting the write throws, and a late completion changes nothing`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'rejects when starting the write throws, and a late completion changes nothing'`
- **`rejects instead of hanging`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'rejects instead of hanging'`
- **`finds a typed protocol error`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'finds a typed protocol error'`
- **`finds one inside a logged error`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'finds one inside a logged error'`
- **`is null for a local failure`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/evoluBackend.test.ts -t 'is null for a local failure'`

#### `packages/wardd/src/__tests__/host.test.ts` (36)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts`

- **`characterizes replica work for queued catch-up after its caller disconnects`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'characterizes replica work for queued catch-up after its caller disconnects'`
- **`enrols the wallet at genesis and brings the device online`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'enrols the wallet at genesis and brings the device online'`
- **`flushes one change per transition, and the device ends where the replica does`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'flushes one change per transition, and the device ends where the replica does'`
- **`serves each link's kept WM attestation when the device asks (WardRollback)`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'serves each link'"'"'s kept WM attestation when the device asks (WardRollback)'`
- **`adopts for a device already at the head above genesis, whose root it is not told`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'adopts for a device already at the head above genesis, whose root it is not told'`
- **`updates and deletes through the same path`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'updates and deletes through the same path'`
- **`adding and then deleting an entry leaves the root from before the add`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'adding and then deleting an entry leaves the root from before the add'`
- **`folds a batch into ONE transition, stored as one link`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'folds a batch into ONE transition, stored as one link'`
- **`brings a second device several steps behind up along the chain`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'brings a second device several steps behind up along the chain'`
- **`refuses to rejoin a forked device unless asked, then discards its branch`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses to rejoin a forked device unless asked, then discards its branch'`
- **`decides a chain walk or a rejoin correctly across a batched transition`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'decides a chain walk or a rejoin correctly across a batched transition'`
- **`refuses a result minted on a head that has since moved, and stores nothing of it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses a result minted on a head that has since moved, and stores nothing of it'`
- **`refuses a result at the right counter but minted over a different root`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses a result at the right counter but minted over a different root'`
- **`refuses a sync from a device on another wallet`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses a sync from a device on another wallet'`
- **`turns a device refusal into device_failure`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'turns a device refusal into device_failure'`
- **`refuses a result minted before the same device synced again`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses a result minted before the same device synced again'`
- **`refuses a result once another device of the wallet has synced`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses a result once another device of the wallet has synced'`
- **`is refused by the WM itself when a host skips its own check`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'is refused by the WM itself when a host skips its own check'`
- **`is rolled forward through the device, which signs the accepted transitions again`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'is rolled forward through the device, which signs the accepted transitions again'`
- **`is not rolled forward by a device that is not ahead of the restored WM`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'is not rolled forward by a device that is not ahead of the restored WM'`
- **`fails a device ahead of the WM with wm_behind when roll-forward is off`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'fails a device ahead of the WM with wm_behind when roll-forward is off'`
- **`is not rolled forward onto a branch it is not on`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'is not rolled forward onto a branch it is not on'`
- **`stops at the first step without a kept WM record`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'stops at the first step without a kept WM record'`
- **`is not signed again by a device whose own head is off the replayed chain`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'is not signed again by a device whose own head is off the replayed chain'`
- **`the device refuses a forged or misplaced WM record, and signs nothing`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'the device refuses a forged or misplaced WM record, and signs nothing'`
- **`never replays a device signature: a restore ends the session`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'never replays a device signature: a restore ends the session'`
- **`publishes nothing and releases the wallet`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'publishes nothing and releases the wallet'`
- **`leaves out a stored link that does not reproduce its own root, and says so`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'leaves out a stored link that does not reproduce its own root, and says so'`
- **`falls back to the highest head that still builds, past a corrupt row`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'falls back to the highest head that still builds, past a corrupt row'`
- **`narrates a rebuild: the walk back to genesis, each step's entries, each root`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'narrates a rebuild: the walk back to genesis, each step'"'"'s entries, each root'`
- **`says when the head asked for cannot be built`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'says when the head asked for cannot be built'`
- **`keeps the dev WM across a restart`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'keeps the dev WM across a restart'`
- **`flushes by storing each change and catching the device up to it, persisted`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'flushes by storing each change and catching the device up to it, persisted'`
- **`syncs another device of the wallet by a catch-up it persists`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'syncs another device of the wallet by a catch-up it persists'`
- **`refuses to store a step this wallet's device did not sign`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'refuses to store a step this wallet'"'"'s device did not sign'`
- **`cannot be given a WM as well`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/host.test.ts -t 'cannot be given a WM as well'`

#### `packages/wardd/src/__tests__/openStore.test.ts` (1)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/openStore.test.ts`

- **`hands a cached store only to the credential that opened it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/openStore.test.ts -t 'hands a cached store only to the credential that opened it'`

#### `packages/wardd/src/__tests__/rebuild.test.ts` (7)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts`

- **`walks back from the highest head to genesis and replays forward, in any storage order`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'walks back from the highest head to genesis and replays forward, in any storage order'`
- **`builds the head it is asked for`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'builds the head it is asked for'`
- **`says it is behind when the head asked for cannot be built, and serves the highest one`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'says it is behind when the head asked for cannot be built, and serves the highest one'`
- **`builds nothing above a missing link: a head must reach genesis`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'builds nothing above a missing link: a head must reach genesis'`
- **`leaves out a link whose changes do not reproduce its root, and falls back below it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'leaves out a link whose changes do not reproduce its root, and falls back below it'`
- **`leaves out a row that is not a well-formed link instead of failing the rebuild`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'leaves out a row that is not a well-formed link instead of failing the rebuild'`
- **`serves one branch of a fork and keeps the other branch’s links for chain walks`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/rebuild.test.ts -t 'serves one branch of a fork and keeps the other branch’s links for chain walks'`

#### `packages/wardd/src/__tests__/replica.test.ts` (11)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts`

- **`characterizes predecessor lookup work during a linear replica rebuild`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'characterizes predecessor lookup work during a linear replica rebuild'`
- **`rebuilds the reverted tree with or without the discarded records`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'rebuilds the reverted tree with or without the discarded records'`
- **`keeps serving the valid head, and taking writes, after a corrupt row lands above it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'keeps serving the valid head, and taking writes, after a corrupt row lands above it'`
- **`never replays, or counts, a corrupt row that no head is built through`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'never replays, or counts, a corrupt row that no head is built through'`
- **`says it is behind when the WM's head builds only through a corrupt row, and recovers once the row is restored`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'says it is behind when the WM'"'"'s head builds only through a corrupt row, and recovers once the row is restored'`
- **`rewriting a stored row under its id costs that head, and never walks a device back`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'rewriting a stored row under its id costs that head, and never walks a device back'`
- **`a tower of corrupt rows stacked above the head does not hide it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'a tower of corrupt rows stacked above the head does not hide it'`
- **`a corrupt second path into the real head is passed over for the genuine one`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'a corrupt second path into the real head is passed over for the genuine one'`
- **`without a WM, an unsigned row that builds does not take the head`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'without a WM, an unsigned row that builds does not take the head'`
- **`a malformed row is left out instead of failing every rebuild`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'a malformed row is left out instead of failing every rebuild'`
- **`with a WM, corrupt rows above its head do not move the head the replica serves`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replica.test.ts -t 'with a WM, corrupt rows above its head do not move the head the replica serves'`

#### `packages/wardd/src/__tests__/replication.test.ts` (11)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts`

- **`reports a store without a relay as local`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'reports a store without a relay as local'`
- **`connects an unfunded owner only once the Quota Manager funds it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'connects an unfunded owner only once the Quota Manager funds it'`
- **`connects at once without a Quota Manager, or when it cannot be asked`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'connects at once without a Quota Manager, or when it cannot be asked'`
- **`replicates once connected and answered`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'replicates once connected and answered'`
- **`names a missing registration and asks for a first allocation`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'names a missing registration and asks for a first allocation'`
- **`counts the writes a refusal concerns, and those after it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'counts the writes a refusal concerns, and those after it'`
- **`resynchronizes once the owner has more storage, and then nothing waits`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'resynchronizes once the owner has more storage, and then nothing waits'`
- **`keeps records waiting when the resync is refused again`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'keeps records waiting when the resync is refused again'`
- **`does not resync on a limit the Quota Manager could not report`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'does not resync on a limit the Quota Manager could not report'`
- **`reports a lost connection, and the writes made while it was down`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'reports a lost connection, and the writes made while it was down'`
- **`asks for more storage before the relay refuses`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/replication.test.ts -t 'asks for more storage before the relay refuses'`

#### `packages/wardd/src/__tests__/server.test.ts` (16)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts`

- **`listens on a socket only its user can use`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'listens on a socket only its user can use'`
- **`refuses a socket in a directory others can enter`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'refuses a socket in a directory others can enter'`
- **`refuses to take over a live socket, and clears a stale one`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'refuses to take over a live socket, and clears a stale one'`
- **`refuses everything before the handshake, and closes on a wrong token`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'refuses everything before the handshake, and closes on a wrong token'`
- **`proves the token without ever receiving it, and refuses a 2.x token hello`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'proves the token without ever receiving it, and refuses a 2.x token hello'`
- **`refuses auth without a hello, and a second hello`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'refuses auth without a hello, and a second hello'`
- **`refuses another major version`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'refuses another major version'`
- **`wants a store before a wallet call`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'wants a store before a wallet call'`
- **`accepts a WARD owner credential and rejects the legacy parent field`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'accepts a WARD owner credential and rejects the legacy parent field'`
- **`asks the device for its own wallet when openStore names none`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'asks the device for its own wallet when openStore names none'`
- **`reports a device that refuses the wallet lookup as a device failure`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'reports a device that refuses the wallet lookup as a device failure'`
- **`relays a whole flush, pulls included, through the client`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'relays a whole flush, pulls included, through the client'`
- **`logs the head an adoption reports, also after the links the device pulled`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'logs the head an adoption reports, also after the links the device pulled'`
- **`refuses the ADVERSARIAL TEST methods unless started with --adversarial-tests`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'refuses the ADVERSARIAL TEST methods unless started with --adversarial-tests'`
- **`serves an older state on request, and the device refuses it`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'serves an older state on request, and the device refuses it'`
- **`releases the wallet after a device reply deadline and lets another client finish`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/server.test.ts -t 'releases the wallet after a device reply deadline and lets another client finish'`

#### `packages/wardd/src/__tests__/suiteSync.test.ts` (5)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/suiteSync.test.ts`

- **`stores, funds, fills, funds again, and every record arrives`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/suiteSync.test.ts -t 'stores, funds, fills, funds again, and every record arrives'`
- **`refuses an allocation the device cannot fund, and loses nothing`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/suiteSync.test.ts -t 'refuses an allocation the device cannot fund, and loses nothing'`
- **`refuses a proof from another key`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/suiteSync.test.ts -t 'refuses a proof from another key'`
- **`takes a challenge once`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/suiteSync.test.ts -t 'takes a challenge once'`
- **`admits an owner only within its limit`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/suiteSync.test.ts -t 'admits an owner only within its limit'`

#### `packages/wardd/src/__tests__/wmServer.test.ts` (13)

Run the file: `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts`

- **`enrols, attests and advances for wardd as the in-process WM does`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'enrols, attests and advances for wardd as the in-process WM does'`
- **`only opens a write session with the proof for the outstanding challenge`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'only opens a write session with the proof for the outstanding challenge'`
- **`refuses a stale advance as a conflict`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'refuses a stale advance as a conflict'`
- **`keeps its heads across a restart`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'keeps its heads across a restart'`
- **`attests and reports a head only once its save completes`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'attests and reports a head only once its save completes'`
- **`goes back to its last saved head when a save fails`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'goes back to its last saved head when a save fails'`
- **`rejects malformed requests without touching the state`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'rejects malformed requests without touching the state'`
- **`keeps one proof per WM head across sync rounds and can use it offline`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'keeps one proof per WM head across sync rounds and can use it offline'`
- **`reports it, fails a sync as wm_unavailable, and still serves its last head`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'reports it, fails a sync as wm_unavailable, and still serves its last head'`
- **`walks a device that never synced up to its head, without the WM`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'walks a device that never synced up to its head, without the WM'`
- **`stops at the newest head a kept WM attestation names, below the replica head`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'stops at the newest head a kept WM attestation names, below the replica head'`
- **`with no kept attestation, offers the head bare, which a WM device refuses`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'with no kept attestation, offers the head bare, which a WM device refuses'`
- **`with no kept attestation, moves a device built without a WM, which persists`**
  `yarn workspace @trezor/wardd test:unit --coverage=0 src/__tests__/wmServer.test.ts -t 'with no kept attestation, moves a device built without a WM, which persists'`
