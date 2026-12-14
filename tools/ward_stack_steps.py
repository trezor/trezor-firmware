#!/usr/bin/env python3
"""Per-step logs of a `tools/ward_stack.py` run: one Markdown file per adapter step.

    tools/ward_stack_steps.py RUN_DIR

Each file says what the step tests and its TEST SETUP -- where every component stands as the step
starts -- then lays out every message the components logged while it ran -- ONE ROW PER MESSAGE,
in time order, ONE COLUMN PER COMPONENT -- and ends with the verdict: what the stack CAUGHT (a
component refused something: an attack, a stale session, a missing WM) and what PASSED (the
adapter's check, with what it saw). Its last section links the step's TEST SCENARIO,
`<step>.diagram.md`: the same messages as a Mermaid sequence diagram.
`RUN_DIR/steps/index.md` lists them all, and `RUN_DIR/report/` holds the same steps as HTML pages
for a browser, the diagrams drawn (`tools/ward_stack_report.py`).

The source is the run's merged timeline, `RUN_DIR/full.log` (every component line, timestamped
and tagged as it arrived). A step's window runs from the end of the previous step to the
adapter's own `ok`/`FAIL` line for it, so it holds the exchange that step checked. The stack
writes these files after every session and when it stops; this command rewrites them.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

# The stack simulates TWO HOSTS, each Suite with Connect and wardd integrated in it. One adapter
# process plays Suite/Connect of both, and each wardd is named by its host. A Trezor is plugged
# into one host at a time, and the adapter can plug either Trezor into either host.
ADAPTER = "adapter (Suite/Connect of hosts 1 and 2)"
WARDD_1, WARDD_2 = "wardd (host 1)", "wardd (host 2)"

# the columns, in this order; a step's table keeps only the components that logged in it

COMPONENTS = {
    "relay": "Evolu relay",
    "wm": "WARD Manager",
    "wardd": WARDD_1,
    "emulator": "Trezor (device 1)",
    "wardd2": WARDD_2,
    "emulator2": "Trezor (device 2)",
    "adapter": ADAPTER,
}

_RECORD = re.compile(r"^(\S+) \[([^\]]+)\] ?(.*)$")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# a component's own timestamp, already in the Time column: wardd/WM ISO, the relay's clock time
_OWN_TIME = re.compile(
    r"^(\d{4}-\d\d-\d\dT[\d:.]+Z|\d\d:\d\d:\d\d\.\d{3}( \[relay\])?)\s+"
)
_STEP = re.compile(r"^\s*(ok|FAIL)\s+(.*)$")
# a step run as another step's setup (`ward_stack_adapter.py --target`)
_SETUP_STEP = re.compile(r"^\s*(?:setup|prep) (ok|FAIL)\s+(.*)$")
# a test that starts at its target's section (`ward_stack_adapter.Section.enter`): its
# preparations have no number, and the section's steps keep the session's numbers
_JUMP = re.compile(r"^the setup continues at step (\d+)$")
_HEADER = re.compile(r"^== WARD stack: (.*)$")
_RESULT = re.compile(r"^(all steps passed|\d+ FAILED)$")
# what a component logs when it REFUSES something; "(WM unavailable)" on a status is only a note
_REFUSAL = re.compile(
    r"\bFAILED\b|\bREFUSED\b|\brefused\b|<- Failure|\brejected\b|\b\w+Error\b|Traceback"
)

# What each section of the adapter's session puts to the test.
SECTIONS = {
    "one session through wardd": (
        "One device and its wardd, with the WARD Manager (WM) up. Every write is authorised on "
        "the device; wardd stores the sealed leaf, publishes the transition through its Evolu "
        "replica, the WM orders and attests it, and the device adopts the new head on its next "
        "sync. Every read is answered by wardd from its replica and verified by the device "
        "against its root; the value is checked on the screen it produced."
    ),
    "the same device with the WM down": (
        "The WM is stopped. wardd must report it, a new session must not sync, and a read must "
        "still prove against the last head the device adopted -- under the 'Manager-signed "
        "date' warning that later changes and reverts may be missing."
    ),
    "a second device, and conflicting changes queued offline": (
        "A second emulator of the same wallet, with its own wardd, joins while the WM is down: "
        "its replica fills from the relay and it catches up for this session only. Both devices "
        "queue different values for the same two entries offline; once the WM is back, device 1 "
        "publishes first and device 2 must resolve each conflict on its screen."
    ),
    "device 1 moves on; device 2 without the WM": (
        "Device 1 writes once more, then the WM goes down again: device 2 must catch up to the "
        "new head from the relay alone, and its reads must be dated by the WM's last attestation."
    ),
    "adversarial tests (wardd serves an older state)": (
        "Device 2's wardd runs with --adversarial-tests and turns hostile: it serves the device "
        "an older state than the device holds, once as a head and once as a read proof. The "
        "device must refuse both -- accepting either would roll the wallet back."
    ),
    "add an entry, then delete it": (
        "After the WM restart, a write authorised in a session from before the restart must be "
        "refused (the WM's sessions are volatile). Then an entry is added and deleted: the tree "
        "depends only on what it holds, so the root must return exactly to its value before the "
        "add, on the device and in both replicas."
    ),
    "the relay is missing a transition": (
        "The relay runs with its Quota Manager, as Suite Sync does. The wallet's storage there is "
        "used up, so the relay refuses device 1's next transition while the WM accepts it: the "
        "WM's head is one the relay does not hold. Device 2's wardd must notice that it cannot "
        "build that head (behind) and refuse to sync device 2 to it. Once storage is added, "
        "device 1's wardd sends the waiting records again and device 2 syncs to the WM's head."
    ),
    "a rollback before the local replica catches up": (
        "The relay misses device 1's next transition again, and this time device 2 does not wait "
        "for it. Device 2's wardd offers the newest WM-attested head it can build as a recovery "
        "target; the user rolls back to it on device 2, and the WM accepts a revert to that "
        "head's root. The missing records reach the replicas only after the rollback, so the "
        "late transition arrives already reverted: every replica must build the rollback's head "
        "with the target's root, and device 1, which wrote the late change, must adopt the "
        "rollback that undoes it."
    ),
    "key export: a host reads one application's values with its released key": (
        "KEY EXPORT (F5.3): every application's values are sealed under its own content key, "
        "K_data(app), derived on the device. Device 1 writes one value in each of two "
        "applications, then releases stack_app's key on its user's held confirmation. A host "
        "holding the key opens stack_app's values from the bytes wardd stores -- host 1's "
        "replica, and host 2's, which only the relay filled -- with no device at all, while "
        "other_app's value in the same tree stays closed."
    ),
    "sticky policies: backed up automatically, restored on confirmation": (
        "A wallet policy (BIP-388) is a STICKY record: kept on the device that registered it, "
        "backed up to WARD without the user being asked again, and restored onto another device "
        "of the wallet only when that device's user confirms. Device 1 registers one and its "
        "next flush backs it up; device 2 restores it from WARD, verified against the head it "
        "adopted, then reads it offline -- no host proof, no Manager -- and keeping it again "
        "changes nothing. The policy is a record of the shape F1.6 keeps; registering it (the "
        "policy parser and screen) is not in this firmware yet."
    ),
    "MVP session: sticky policies with no WARD Manager": (
        "THE MVP: the firmware is built --ward-without-wm and both wardds run --without-wm, so "
        "there is no WARD Manager anywhere and nothing is ever attested; a sync is a catch-up "
        "along the wallet's own chain, which the device persists. Device 1 registers a policy "
        "and its next flush backs it up; device 2 catches up to the backup, restores the policy "
        "on its user's confirmation, reads it offline, and keeping the identical policy again "
        "asks nothing: the MVP variants of the WM session's last steps."
    ),
    "GAP: a device stranded on a rolled-back branch": (
        "A KNOWN GAP, reproduced. Device 1 writes while the relay refuses records; device 2, "
        "through device 1's wardd, writes on top of it, then rolls the wallet back through its "
        "own wardd. Device 1 is left on a state the rollback removed, and the records are split: "
        "device 2's wardd holds the rollback but not the transitions up to device 1's head, "
        "device 1's wardd holds those but not the rollback. Every way forward for device 1 -- "
        "sync, rejoin, its own rollback -- walks links one host lacks, so each is refused: the "
        "device is stranded until the records meet. Here they meet once the relay takes them "
        "again; a wardd that lost its store would leave the device stranded for good. The "
        "STRANDED steps record the refusals that make up the gap, not protections to keep."
    ),
    "GAP: a revert hides a queued conflict": (
        "A KNOWN GAP, reproduced (docs/ward/use-cases/issues/revert_hides_a_queued_conflict.md). "
        "Device 1 queues changes to revisit_x and revisit_y with their current values in view; "
        "device 2 reverts the wallet to a head where revisit_x held an older value and "
        "revisit_y did not exist. The flush decides that the user saw a published value when it "
        "was written at or below the change's base, and a revert brings back leaves with the "
        "counter of the write that first made them; an absent entry is nothing to overwrite. So "
        "device 1 publishes both over the revert without the conflict question. The REVISIT "
        "steps record the gap, not protections to keep: once it is fixed, the flush asks."
    ),
    "the WM restored from a backup, rolled forward": (
        "The WM's state is replaced by a backup taken three changes behind the chain. Device 1 "
        "must notice during its sync, ask the user, sign the missing changes "
        "again (roll-forward) and show when the WM last confirmed them; the WM, the replica and "
        "the device then agree."
    ),
}


@dataclass(frozen=True)
class About:
    """What a step tests. `refusal`: the step passes when a component REFUSES something."""

    text: str
    refusal: bool = False
    fallback: bool = False
    """A feature for extreme circumstances -- the WM cannot be reached -- that standard
    operation does not need: tagged FALLBACK."""
    infra: bool = False
    """A check of the host side or the services (wardd, the WM, the relay) that needs no
    Trezor: tagged INFRA."""
    queue: bool = False
    """Exercises the device's offline queue (F6): tagged QUEUE."""
    cache: bool = False
    """Exercises the device's offline cache of sticky records -- BIP-388 policies registered
    once and reused offline (F1): tagged CACHE."""
    revisit: bool = False
    """Records a known gap as it behaves today, to revisit: once the gap is fixed, the step's
    expectation flips. Tagged REVISIT."""


def _key(label: str) -> str:
    """Labels carry counters and dates; explanations are looked up with every number as `#`."""
    return re.sub(r"\d+", "#", label)


_STEPS = {
    "device 1 wrote vault1 in two applications of the wallet, stack_app and other_app": About(
        "Device 1 writes the same identifier, vault1, in two applications: two leaves at two paths, each value sealed under its own application's key. The WM accepts both transitions."
    ),
    "device 1 exported stack_app's content key after its user held to confirm": About(
        "WardExportKeys for stack_app: the device shows the application, says the computer can read its values without the Trezor and that the release is permanent, and releases K_data(stack_app) only after the user holds to confirm. Nothing else leaves: no path or name key, no other application's key, nothing that authorises a change."
    ),
    "with the exported key alone, host 1 decrypted stack_app's vault1 from its wardd replica": About(
        "The host asks its wardd for the leaf at vault1's path and opens the sealed content with the released key (AES-256-GCM, bound to the path), as any holder of the key can -- no device involved. The value device 1 wrote comes out."
    ),
    "the exported key does not open other_app's vault1 in the same replica": About(
        "The same key on other_app's leaf in the same replica: the tag does not verify, so nothing opens. A released key reads its own application and no other."
    ),
    "host 2 decrypted stack_app's vault1 with the exported key from its replica, filled from the relay": About(
        "Host 2's replica holds only what the relay carried. The released key opens stack_app's value there too: what is stored at the relay is readable to the key's holder, and only to it."
    ),
    "MVP: the Evolu relay admits the wallet once its Quota Manager holds storage for the owner": About(
        "As in the WM session: the relay admits the wallet's owner only while its Quota Manager holds storage for it."
    ),
    "MVP: device 1 caught up to the wallet's head along its own chain and persisted it, with no WARD Manager in the stack": About(
        "With no WM, device 1's sync is a catch-up along the wallet's own signed chain, genesis included, and the device persists the head it reaches: there is nothing to attest it."
    ),
    "MVP: device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup": About(
        "Device 1 confirms the policy on its screen; it goes into the device's offline store as a queued record, waiting for the next flush."
    ),
    "MVP: device 1's next flush backed policy alice-bob-2of2 up to WARD without asking, with no WARD Manager": About(
        "The backup is automatic: the next flush publishes the policy as one transition. With no WM, nothing accepts or attests it -- the transition carries the wallet's own authorisation -- and nothing about the policy is asked."
    ),
    "MVP: the stack starts device 2 and host 2's wardd": About(
        "The adapter asks the stack to start device 2 and host 2's wardd, also without a WM."
    ),
    "MVP: host 2's wardd received device 1's policy backup from the relay": About(
        "The backup reaches host 2's wardd through the Evolu relay: its replica builds the head that carries it."
    ),
    "MVP: device 2 caught up to the policy backup along the wallet's own chain and persisted it": About(
        "Device 2 catches up along the wallet's own chain to the backup's head and persists it: in the MVP that is what lets it keep entries offline."
    ),
    "MVP: device 2 restored policy alice-bob-2of2 from WARD after its user confirmed, with no WARD Manager": About(
        "Device 2 asks for the policy to be kept offline: it is proved against the head the device persisted, its user confirms 'Keep for offline use?', and only then is it written. The MVP variant of the restore with a WM."
    ),
    "MVP: device 2 reads policy alice-bob-2of2 from its own offline store, with no host proof": About(
        "Device 2 reads the policy from its own offline store: the kept copy, with no host proof -- and in the MVP no WM ever. The MVP variant of reading it with the WM down."
    ),
    "MVP: device 2 keeping the identical policy alice-bob-2of2 again is a no-op that asks nothing": About(
        "Keeping the same policy again finds the identical copy already there: no screen, nothing written. The MVP variant of the same check with a WM."
    ),
    "device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup": About(
        "Device 1 confirms the policy on its screen. It goes into the device's offline store as a queued record: usable offline at once, and waiting for the next flush to back it up."
    ),
    "device 1's next flush backed policy alice-bob-2of2 up to WARD without asking: one transition, accepted by the WM": About(
        "The backup is automatic: device 1's next flush publishes the queued policy as one transition, which the WM accepts, and no screen asks the user anything more."
    ),
    "device 1 still keeps policy alice-bob-2of2 offline after the backup: its queued record became a kept copy": About(
        "Published, the policy stays on device 1: its queued record became a kept copy, with nothing pending."
    ),
    "host 2's wardd received device 1's policy backup from the relay": About(
        "The backup reaches host 2's wardd through the Evolu relay: its replica builds the head that carries the policy."
    ),
    "device 2 restored policy alice-bob-2of2 from WARD after its user confirmed: verified against #0 and kept on the device": About(
        "Device 2 syncs, then asks for the policy to be kept offline: the value is proved against the head it adopted, its user confirms 'Keep for offline use?', and only then is it written to the device."
    ),
    "device 2 reads policy alice-bob-2of2 from its own offline store, with no host proof and no Manager": About(
        "With the WM down and nothing synced in this session, device 2 reads the policy from its own offline store: the kept copy, not a pending change."
    ),
    "device 2 keeping the identical policy alice-bob-2of2 again is a no-op that asks nothing": About(
        "Keeping the same policy again finds the identical copy already there: no screen, nothing written."
    ),
    "host 1's wardd opened the wallet's store for device 1": About(
        "The adapter opens the wallet's WARD store through wardd. Over THP it first pairs by code "
        "entry and gets a credential, which the device asks for before it derives the Evolu "
        "identity; the device's Evolu node owns wardd's persistent replica, which wardd opens "
        "and connects to the relay. The device shows the pairing, Suite Sync and WARD access "
        "prompts."
    ),
    "the Evolu relay admits the wallet once its Quota Manager holds storage for the owner": About(
        "The relay admits an owner only while its Quota Manager holds storage for it. The adapter "
        "gives the wallet's owner storage (the QM's test control), and wardd starts replicating "
        "once it sees it."
    ),
    "device 1 wrote #0 while the relay was full, and the WM accepted it": About(
        "Device 1 writes the section's late entry (late1, late2 or late3). wardd publishes it "
        "once the WM accepts it, whatever the relay does: the WM's head moves to the new "
        "counter."
    ),
    "the relay refused device 1's records; host 1's wardd holds them, waiting": About(
        "The relay refuses the transition and its attestation for lack of storage. Device 1's "
        "wardd keeps them in its own store and reports quota_full, with records waiting."
    ),
    "host 2's wardd cannot build the WM's head #0 from the relay: behind": About(
        "Device 2's wardd asks the WM for its head, which is one counter above anything the "
        "relay gave it. It must say it cannot build that head (behind) and keep its replica at "
        "the last head it can build, not jump to one it cannot prove."
    ),
    "device 2 cannot sync to the WM's head, which host 2's wardd cannot build": About(
        "Device 2 asks to sync. Its wardd opens the WM's session with the device's WardSync "
        "answer and gets the WM's attestation of the new head, which is genuine, but holds no "
        "transition into it: wardd refuses the sync ('does not hold the link into the WM head') "
        "before it hands the device anything to verify, rather than serve a head it cannot "
        "prove. The device sees only WardSync and keeps its stored head.",
        refusal=True,
    ),
    "storage added at the relay: host 1's wardd sent its waiting records": About(
        "The owner's storage is restored. On its next status, device 1's wardd sees more storage "
        "than when the relay refused it and starts a full synchronization, which carries the "
        "waiting records: nothing is left waiting."
    ),
    "host 2's wardd received the missing transition from the relay: no longer behind": About(
        "The missing transition and its attestation reach device 2's wardd through the relay: "
        "its replica builds the WM's head and is no longer behind."
    ),
    "device 2 synced to #0 through host 2's wardd": About(
        "Device 2 syncs to the WM's head, now that its wardd can prove it."
    ),
    "device 2 read late1, written while the relay was full, with no warning": About(
        "Device 2 reads late1 = while_full, proven against the head it just synced to, with no "
        "warning."
    ),
    "host 2's wardd offers #0, the newest head it can build, as a recovery target": About(
        "wardd lists the earlier heads it can serve with a kept WM attestation. With the WM's "
        "head out of reach, the newest is the head its replica already holds."
    ),
    "device 2 rolled the wallet back to #0 through host 2's wardd: the WM accepted #0 with its root": About(
        "Device 2 confirms the rollback on screen (WardRollback): a revert transition from the "
        "WM's head to the next counter with the target's root, checked against the WM's kept "
        "attestation of the target. The WM accepts it as its new head."
    ),
    "host 1's wardd cannot build the rollback #0 yet: behind": About(
        "The relay refuses device 2's rollback records as well, so device 1's wardd, which holds "
        "the late transition, cannot build the WM's new head either."
    ),
    "storage added at the relay: the wardds of hosts 1 and 2 sent their waiting records": About(
        "Storage is restored: each wardd, on its next status, starts a full synchronization that "
        "carries its waiting records -- device 1's late transition, device 2's rollback."
    ),
    "the replicas of hosts 1 and 2 build #0 with #0's root: the late #0 arrived reverted": About(
        "Both replicas now hold the late transition AND the rollback after it, and must build "
        "the WM's head: the rollback's counter, with the target's root."
    ),
    "device 1 adopted the rollback, which undoes its own #15": About(
        "Device 1 holds the head it wrote, which the rollback reverts. Its sync must adopt the "
        "rollback: the WM's head, with the target's root."
    ),
    "device 1 read late2 as not found: the rollback removed it": About(
        "The entry device 1 wrote in the reverted transition is gone: the device proves its "
        "absence against the rolled-back root."
    ),
    "device 2 still read late1, written before the rollback target": About(
        "The rollback restores the target's state, not an older one: late1, written before the "
        "target, is still there."
    ),
    "device 2, plugged into host 1, wrote #0 on top of #0": About(
        "Device 2 opens the store on device 1's wardd, the only host holding device 1's late "
        "write, syncs to it and writes late4 on top. The relay refuses these records too."
    ),
    "device 2, back on host 2, rolled the wallet back to #0: the WM accepted #0": About(
        "Back on its own wardd, which can build nothing above the head before device 1's late "
        "write, device 2 rolls the wallet back to that head. It stands on the WM's head -- its "
        "own write -- so it needs no history to do so: the WM accepts the revert, one counter "
        "above, with the target's root."
    ),
    "STRANDED: device 1 cannot sync through host 2's wardd": About(
        "Device 1 holds its late write, which the rollback removed: adopting the rollback means "
        "walking back from it, link by link, to that write. Device 2's wardd holds the rollback "
        "but not the two transitions below it. Device 1 verifies the WM's attestation of the "
        "rollback and asks for the links back: it is given the rollback, then nothing into "
        "device 2's write below it, so it refuses: the host cannot continue the chain. GAP: "
        "refused.",
        refusal=True,
    ),
    "STRANDED: device 1 cannot rejoin through host 2's wardd": About(
        "Asked to rejoin, device 2's wardd cannot name a fork point from what it holds, so it "
        "never asks for a rejoin and falls back to the same sync, refused the same way. "
        "(That the device refuses a rejoin itself without the links is shown by the firmware "
        "test test_ward_gap_a_rolled_back_device_cannot_adopt_without_its_links.) GAP: refused.",
        refusal=True,
    ),
    "STRANDED: device 1 cannot roll back to #0 through host 2's wardd": About(
        "A rollback to the attested target checks it against device 1's own history -- the "
        "link from the target to device 1's late write -- which this host does not hold: the "
        "host cannot continue the chain. GAP: refused.",
        refusal=True,
    ),
    "STRANDED: device 1 cannot sync through host 1's wardd (it lacks the rollback)": About(
        "Device 1's own wardd holds device 1's late write and device 2's write on top of it, but "
        "not the rollback, which the relay refused to carry: it cannot build the WM's head and "
        "refuses the sync ('does not hold the link into the WM head'). GAP: refused.",
        refusal=True,
    ),
    "storage added at the relay: the replicas of hosts 1 and 2 build #0": About(
        "The relay takes records again: each wardd sends what it held, and both replicas now "
        "hold the whole path -- device 1's late write, device 2's write on top and the rollback "
        "-- and build the WM's head."
    ),
    "with the whole path on its host, device 1 adopts #0 across the rollback": About(
        "Served the whole path, device 1's ordinary sync walks back from the rollback to its "
        "late write and adopts the rolled-back head, saying what was discarded. This is what the "
        "gap withholds while the records stay apart."
    ),
    "device 1 synced to the WM's head through host 1's wardd": About(
        "The device syncs: wardd fetches the WM's attested head and the device walks back from it "
        "to its stored head and adopts it. Passes when the device reports a counter."
    ),
    "device 1 wrote addr1 = label_one; the WM accepted it and device 1 adopted the new head": About(
        "The device authorises a new entry (addr1 = label_one) on screen. wardd stores and "
        "publishes the transition, the WM accepts and attests it, and the device adopts the new "
        "head: the counter moves by one."
    ),
    "device 1 read addr1 back: label_one shown, proved against its root": About(
        "wardd answers a read of addr1 with a Merkle proof from its replica; the device verifies "
        "it against its root and shows the value. Passes when label_one is on the screen."
    ),
    "device 1's read of addr1 carries no freshness warning: the WM attested this session's head": About(
        "The same read shows no 'Manager-signed date' warning: the WM attested the head in this "
        "session, so the value is proven current."
    ),
    "device 1 wrote pointer alias -> addr1 and adopted the new head": About(
        "A pointer (alias -> addr1) is written like any entry: the counter moves by one."
    ),
    "device 1 read pointer alias: it follows one hop to addr1's value": About(
        "Reading alias shows the pointer and its target's value, resolved by the device in one "
        "hop and proven against the root."
    ),
    "device 1 updated addr1 to label_two and adopted the new head": About(
        "addr1 changes to label_two; the screen shows the value it replaces and the new one."
    ),
    "device 1 read pointer alias: it shows addr1's new value label_two": About(
        "Reading alias now shows label_two: a pointer resolves to its target's current value."
    ),
    "device 1 flushed three queued changes as one transition, published once": About(
        "Three changes are queued on the device, then flushed: they must land as ONE transition, "
        "published once, that moves the counter by three."
    ),
    "device 1 deleted addr1 and adopted the new head": About(
        "addr1 is deleted on screen; the counter moves by one."
    ),
    "device 1 read pointer alias to the deleted addr1: not found, the absence proved": About(
        "Reading alias shows 'Entry not found': the device verified a proof that the target is "
        "absent from the tree."
    ),
    "host 1's wardd replica and the WM hold the same head and root": About(
        "wardd's status: its replica's head and root equal the WM's attested head, and it is "
        "not behind."
    ),
    "host 1's wardd reports the WM unavailable (wmAvailable=false)": About(
        "With the WM down, wardd's status reports wmAvailable=false.", infra=True
    ),
    "device 1's sync with the WM down fails: host 1's wardd answers wm_unavailable": About(
        "A new session holds no attested head, and only the WM can give it one: wardd must "
        "refuse the sync with wm_unavailable rather than make a head up.",
        refusal=True,
    ),
    "with the WM down, device 1's read proves against its last adopted head, under the warning": About(
        "Without a sync, a read still proves against the head the device adopted last, and the "
        "screen carries the 'Manager-signed date' warning: later changes and reverts may be "
        "missing."
    ),
    "every wardd call the adapter expected to succeed did": About(
        "Recorded only when wardd refused a call the adapter did not expect to fail; its error "
        "is the detail."
    ),
    "the adapter's session ran to its end with no unexpected exception": About(
        "Recorded only when the session stopped on an exception the adapter did not expect; the "
        "exception is the detail."
    ),
    "the stack starts device 2 and host 2's wardd": About(
        "The adapter asks the stack to start device 2: its own emulator, seeded with the same "
        "wallet, and its own wardd with its own Evolu replica."
    ),
    "host 2's wardd filled its replica from the Evolu relay, with the WM down": About(
        "Device 2's wardd has never seen this wallet: it must fill its replica from the Evolu "
        "relay alone, the WM being down, up to the head device 1 left.",
        fallback=True,
    ),
    "device 2 caught up to host 2's replica head without the WM, for this session only": About(
        "Device 2 follows the wallet's own signed chain up to the replica's head, without the WM "
        "(catch-up). The head holds for this session only: persisted is false.",
        fallback=True,
    ),
    "device 2 read q0 at the head it caught up to, under the warning": About(
        "Device 2 reads q0 at the head it caught up to; the screen carries the warning, dated "
        "by the WM's last attestation.",
        fallback=True,
    ),
    "devices 1 and 2 queued contact1 and contact2 offline, with different values": About(
        "Both devices queue contact1 and contact2 offline with different values: the same entry "
        "keys (wallet, domain, identifier), so the second to publish meets a conflict."
    ),
    "device 1 flushed its queued contact1 and contact2 as one transition": About(
        "Device 1 syncs and flushes first: both queued contacts land as one transition."
    ),
    "the WM accepted device 1's contacts transition as its new head": About(
        "The WM's attested head is device 1's new head."
    ),
    "the Evolu relay stored device 1's contacts transition": About(
        "The Evolu relay logged storing new rows: the change is replicated, not only held by "
        "device 1's wardd."
    ),
    "host 2's wardd received device 1's contacts transition from the relay": About(
        "Device 2's wardd picks device 1's transition up from the relay, together with the WM's "
        "attestation of it."
    ),
    "device 2 synced to the WM's head through host 2's wardd": About(
        "Device 2 syncs to the WM's head by verifying the chain of transitions from its own."
    ),
    "flushing its queue, device 2 was shown both contact conflicts": About(
        "Flushing its queue, device 2 finds that both queued changes conflict with published "
        "ones and shows each: the published value, its own, and the choice between them."
    ),
    "device 2 resolved contact1 KEEP ORIGINAL and contact2 KEEP NEW in one transition": About(
        "The adapter keeps the published value of contact1 and device 2's own value of "
        "contact2; the resolution lands as one transition."
    ),
    "device 2 read contact1 = alice_from_A: the original it kept": About(
        "Device 2 reads contact1: the published value it chose to keep."
    ),
    "device 2 read contact2 = bob_from_B: its own value it kept": About(
        "Device 2 reads contact2: its own queued value, which it chose to publish."
    ),
    "device 2's queued contact1 became an offline copy of the original": About(
        "Device 2's offline queue now holds contact1 as a copy of the kept published value, "
        "with nothing pending."
    ),
    "device 1 read contact1 = alice_from_A: device 2's resolution": About(
        "Device 1 syncs and reads contact1: it sees device 2's resolution."
    ),
    "device 1 read contact2 = bob_from_B with no warning: the WM attested the head": About(
        "Device 1 reads contact2 = bob_from_B without a warning: the WM attested that head."
    ),
    "device 1 wrote contact3 = carol_from_A with the WM up": About(
        "Device 1 writes contact3 with the WM up: the counter moves by one."
    ),
    "with the WM down, host 2's wardd received device 1's contact3 transition from the relay": About(
        "With the WM down, device 2's wardd still receives the new transition and its "
        "attestation from the relay."
    ),
    "device 2 caught up #0 -> #0 without the WM, for this session only": About(
        "Device 2 catches up one transition along the chain, without the WM, for this session "
        "only.",
        fallback=True,
    ),
    "device 2 read contact3 = carol_from_A, under the warning dated by the WM's last attestation": About(
        "The read shows carol_from_A under the warning dated by the WM's last attestation.",
        fallback=True,
    ),
    "ADVERSARIAL: device 2 refused an older head (#0) that host 2's wardd offered as a catch-up": About(
        "Device 2's hostile wardd offers a head older than the one the device holds, as a "
        "catch-up. The device must refuse it: accepting would roll the wallet back.",
        refusal=True,
    ),
    "ADVERSARIAL: device 2 refused a read answered from the older tree": About(
        "The hostile wardd answers a read with a proof from the older tree. The device must "
        "refuse it: the proof does not match the root it trusts.",
        refusal=True,
    ),
    "the WM refused device 1's write from a session opened before the WM restarted": About(
        "Device 1 authorised a write in a session that synced before the WM restarted. The WM's "
        "sessions do not survive a restart, so it must refuse the write and wardd must report "
        "'no session ... sync first'.",
        refusal=True,
    ),
    "device 1 added entry temp: the counter and the root moved": About(
        "After a sync, an entry 'temp' is added: the counter moves and the root changes."
    ),
    "device 1 deleted temp and adopted exactly the root from before the add": About(
        "Deleting 'temp' brings the root back to exactly its value before the add: the tree is "
        "a function of what it holds, not of its history."
    ),
    "host 2's replica, rebuilt from the relay, reached the same root": About(
        "Device 2's replica, rebuilt from the relay, reaches the same root."
    ),
    "the stack restored the WM from its backup at #0": About(
        "The stack stopped the WM, replaced its state with the backup taken three changes back "
        "and started it again (the unnumbered preparations before this step): wardd sees the "
        "WM at the backup's head, behind the chain."
    ),
    "device 1 found the restored WM behind its head during sync, and the user approved the roll-forward": About(
        "Syncing, device 1 finds the WM behind its own head and shows 'Restore WARD history': "
        "the WM's change, its own, and how many it will sign again. The adapter approves."
    ),
    "device 1 signed #0 -> #0 again and the WM accepted them in order": About(
        "The device signs the missing transitions again and the WM accepts them in order."
    ),
    "device 1 showed when the WM last confirmed the last restored change": About(
        "The final 'WARD history restored' screen shows when the WM last confirmed the last "
        "restored change."
    ),
    "the WM and host 1's replica are back at #0, with the root from before the add": About(
        "The WM, the replica and the root are back at the head and the root from before the add."
    ),
    "device 1's next sync is a plain adoption at the restored head: nothing is left to roll forward": About(
        "One more sync is a plain adoption at the same head: nothing is left to roll forward."
    ),
}
# Checks of the host side or the services that need no Trezor: tagged INFRA.
_INFRA = (
    "with the exported key alone, host 1 decrypted stack_app's vault1 from its wardd replica",
    "the exported key does not open other_app's vault1 in the same replica",
    "host 2 decrypted stack_app's vault1 with the exported key from its replica, filled from the relay",
    "MVP: the Evolu relay admits the wallet once its Quota Manager holds storage for the owner",
    "MVP: host 2's wardd received device 1's policy backup from the relay",
    "host 2's wardd received device 1's policy backup from the relay",
    "the relay refused device 1's records; host 1's wardd holds them, waiting",
    "the Evolu relay admits the wallet once its Quota Manager holds storage for the owner",
    "host 1's wardd replica and the WM hold the same head and root",
    "the WM accepted device 1's contacts transition as its new head",
    "the Evolu relay stored device 1's contacts transition",
    "host 2's wardd received device 1's contacts transition from the relay",
    "with the WM down, host 2's wardd received device 1's contact3 transition from the relay",
    "host 2's replica, rebuilt from the relay, reached the same root",
    "the stack restored the WM from its backup at #0",
    "the WM and host 1's replica are back at #0, with the root from before the add",
    "host 2's wardd cannot build the WM's head #0 from the relay: behind",
    "storage added at the relay: host 1's wardd sent its waiting records",
    "host 2's wardd received the missing transition from the relay: no longer behind",
    "host 2's wardd offers #0, the newest head it can build, as a recovery target",
    "host 1's wardd cannot build the rollback #0 yet: behind",
    "storage added at the relay: the wardds of hosts 1 and 2 sent their waiting records",
    "the replicas of hosts 1 and 2 build #0 with #0's root: the late #0 arrived reverted",
    "storage added at the relay: the replicas of hosts 1 and 2 build #0",
)
_STEPS.update({label: replace(_STEPS[label], infra=True) for label in _INFRA})

# Steps that exercise the device's offline queue (F6): tagged QUEUE.
_QUEUE = (
    "device 1 flushed three queued changes as one transition, published once",
    "devices 1 and 2 queued contact1 and contact2 offline, with different values",
    "device 1 flushed its queued contact1 and contact2 as one transition",
    "flushing its queue, device 2 was shown both contact conflicts",
    "device 2 resolved contact1 KEEP ORIGINAL and contact2 KEEP NEW in one transition",
    "device 2's queued contact1 became an offline copy of the original",
)
_STEPS.update({label: replace(_STEPS[label], queue=True) for label in _QUEUE})

# Steps that exercise the offline cache of sticky records (F1): tagged CACHE; the three on device
# 1 also exercise its offline queue.
_CACHE = (
    "device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup",
    "device 1's next flush backed policy alice-bob-2of2 up to WARD without asking: one transition, accepted by the WM",
    "device 1 still keeps policy alice-bob-2of2 offline after the backup: its queued record became a kept copy",
    "device 2 restored policy alice-bob-2of2 from WARD after its user confirmed: verified against #0 and kept on the device",
    "device 2 reads policy alice-bob-2of2 from its own offline store, with no host proof and no Manager",
    "device 2 keeping the identical policy alice-bob-2of2 again is a no-op that asks nothing",
)
_STEPS.update({label: replace(_STEPS[label], cache=True) for label in _CACHE})
_STEPS.update({label: replace(_STEPS[label], queue=True) for label in _CACHE[:3]})
_STEPS.update(
    {
        label: replace(_STEPS[label], cache=True)
        for label in (
            "MVP: device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup",
            "MVP: device 1's next flush backed policy alice-bob-2of2 up to WARD without asking, with no WARD Manager",
            "MVP: device 2 restored policy alice-bob-2of2 from WARD after its user confirmed, with no WARD Manager",
            "MVP: device 2 reads policy alice-bob-2of2 from its own offline store, with no host proof",
            "MVP: device 2 keeping the identical policy alice-bob-2of2 again is a no-op that asks nothing",
        )
    }
)
_STEPS.update(
    {
        label: replace(_STEPS[label], queue=True)
        for label in (
            "MVP: device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup",
            "MVP: device 1's next flush backed policy alice-bob-2of2 up to WARD without asking, with no WARD Manager",
        )
    }
)

# GAP: a revert hides a queued conflict -- every step tagged REVISIT; the queue's too QUEUE
_REVISIT = {
    "device 1 queued revisit_x = v3 and revisit_y = y2 with v2 and y1 in view": About(
        "Device 1 queues two changes while it is synced: revisit_x = v3 over v2, and "
        "revisit_y = y2 over y1. Each queued record keeps the head it was queued on as its base: "
        "the user formed both changes with v2 and y1 in view.",
        queue=True,
    ),
    "device 2 reverted the wallet to the head where revisit_x = v1 and revisit_y is absent": About(
        "Device 2 rolls the wallet back to the head written before v2 and y1: its user holds to "
        "confirm, and the WM accepts the revert as a new head that carries the older root. In "
        "that tree revisit_x is v1, with the counter of the write that made it, and revisit_y "
        "does not exist."
    ),
    "device 1 synced across the revert, was told changes were discarded, and still holds its queued changes": About(
        "Device 1 adopts the revert and shows that changes were discarded by a revert. Its "
        "queued changes are not touched: they stay pending, with the base they were queued on."
    ),
    "GAP: device 1 flushed both changes over the revert, and no conflict question was asked": About(
        "THE GAP. The flush asks the user only when the published leaf was written after the "
        "change's base. revisit_x's leaf is the revert's v1, written at a counter below the "
        "base, so it counts as already seen; revisit_y is absent, so there is nothing to "
        "overwrite. Both changes are published in one transition without a conflict screen. "
        "When the gap is fixed, this flush asks about both.",
        queue=True,
    ),
    "device 2 reads revisit_x = v3: for this entry the revert no longer holds": About(
        "Device 2 syncs and reads revisit_x: v3, a value derived from the state the revert "
        "discarded, while every other entry stays reverted."
    ),
    "device 2 reads revisit_y = y2: the entry the revert removed is back": About(
        "Device 2 reads revisit_y: the entry the revert removed exists again, re-created by a "
        "change queued before the revert."
    ),
}
_STEPS.update(
    {label: replace(about, revisit=True) for label, about in _REVISIT.items()}
)

STEPS = {_key(label): about for label, about in _STEPS.items()}


def explain(label: str) -> About | None:
    """The explanation whose label is the longest prefix of `label`, numbers aside."""
    key = _key(label)
    matches = [k for k in STEPS if key.startswith(k)]
    return STEPS[max(matches, key=len)] if matches else None


@dataclass
class Record:
    time: datetime
    source: str
    text: str


# (counter, root, remark): root None where it was not said, "-" or "empty" for the empty tree
# and a last line: for a wardd, the transitions its replica holds; for a Trezor, its session --
# a sync round, attested or not, or a head caught up to without the WM -- as last logged
Head = tuple[int, "str | None", str, str]


@dataclass
class Step:
    session: int
    number: int
    section: str
    ok: bool
    label: str
    detail: str
    records: list[Record] = field(default_factory=list)
    """The window: what the components logged since the previous step, this step's line last."""
    plugged: dict[str, str] = field(default_factory=dict)
    """The host each Trezor is plugged into as the step starts (`flow` carries it on)."""
    heads: dict[str, Head] = field(default_factory=dict)
    """As the step starts: each Trezor's stored head, where a reply reported it, and each
    wardd's local head, as its last rebuild or status said."""
    mvp: bool = False
    """The step holds without a WARD Manager, so it applies to the MVP (`_mvp`)."""
    setup: bool = False
    """Run as the setup of a later step (`--target`), not checked as a test of its own."""
    setup_steps: list["Step"] = field(default_factory=list)
    """The setup steps run, on a fresh stack, before this one: what brought it here."""

    @property
    def about(self) -> About | None:
        return explain(self.label)

    @property
    def refusals(self) -> list[Record]:
        return [
            r for r in self.records if r.source != "adapter" and _REFUSAL.search(r.text)
        ]

    @property
    def verdict(self) -> str:
        if not self.ok:
            return "FAILED"
        return "CAUGHT" if self.about and self.about.refusal else "PASSED"

    @property
    def tags(self) -> list[str]:
        """What the verdict does not say: MVP (holds without a WM), FALLBACK (a feature for
        extreme circumstances only), INFRA (the host side or the services, no Trezor), QUEUE
        (the offline queue), CACHE (the offline cache of sticky records), REVISIT (a known gap,
        recorded as it behaves today)."""
        about = self.about
        return (
            (["MVP"] if self.mvp else [])
            + (["FALLBACK"] if about and about.fallback else [])
            + (["INFRA"] if about and about.infra else [])
            + (["QUEUE"] if about and about.queue else [])
            + (["CACHE"] if about and about.cache else [])
            + (["REVISIT"] if about and about.revisit else [])
        )

    @property
    def stem(self) -> str:
        slug = (
            re.sub(r"[^a-z0-9]+", "-", self.label.lower()).strip("-")[:60].rstrip("-")
        )
        return f"s{self.session}-{self.number:02}-{slug}"

    @property
    def filename(self) -> str:
        return f"{self.stem}.md"

    @property
    def diagram_filename(self) -> str:
        return f"{self.stem}.diagram.md"


def read_records(path: Path) -> list[Record]:
    records = []
    for line in path.read_text(errors="replace").splitlines():
        match = _RECORD.match(line)
        if match is None:
            continue
        try:
            time = datetime.fromisoformat(match.group(1))
        except ValueError:
            continue
        text = _OWN_TIME.sub("", _ANSI.sub("", match.group(3))).rstrip()
        records.append(Record(time, match.group(2), text))
    return records


def split_steps(records: list[Record]) -> tuple[list[Step], dict[int, str]]:
    """Cut the timeline at the adapter's step lines. Returns the steps and each session's
    result line ("all steps passed" or "N FAILED")."""
    steps: list[Step] = []
    results: dict[int, str] = {}
    session, section, window = 0, "", []
    pending: list[Step] = []  # setup steps not yet followed by the step they set up
    numbered: dict[int, int] = {}  # the last step number of each session
    for record in records:
        if record.source == "adapter":
            header = _HEADER.match(record.text)
            if header:
                title = header.group(1)
                if _RESULT.match(title):
                    results[session] = title
                    continue
                jump = _JUMP.match(title)
                if jump:
                    numbered[session] = int(jump.group(1)) - 1
                    continue
                if title == "one session through wardd":
                    session += 1
                elif title == "MVP session: sticky policies with no WARD Manager":
                    session = (
                        2  # its own: stems, pages and indexes stay apart from the WM's
                    )
                section = title
                continue
            step = _STEP.match(record.text)
            setup = _SETUP_STEP.match(record.text)
            if (step or setup) and session:
                found = step or setup
                assert found is not None
                label, _, detail = found.group(2).partition(" -- ")
                window.append(record)
                # a preparation has no number (0): no session without a target runs it
                prepared = record.text.lstrip().startswith("prep ")
                number = 0 if prepared else numbered.get(session, 0) + 1
                if not prepared:
                    numbered[session] = number
                made = Step(
                    session,
                    number,
                    section,
                    found.group(1) == "ok",
                    label,
                    detail,
                    window,
                    setup=setup is not None,
                )
                if not made.setup:
                    made.setup_steps = list(pending)
                    pending = []
                else:
                    pending.append(made)
                steps.append(made)
                window = []
                continue
        window.append(record)
    _plug(steps)
    return steps, results


# Sections whose scenario stands on a revert: reverts are WARD3 (F8.4), not in the MVP.
_REVERT_SECTIONS = {
    "a rollback before the local replica catches up",
    "GAP: a device stranded on a rolled-back branch",
    "GAP: a revert hides a queued conflict",
}
# anything that is the WM's: its own lines, wardd's or the adapter's words for it, an attestation
_WM_INVOLVED = re.compile(
    r"\bWM\b|wm_unavailable|wmAvailable|Manager|WardVerifyChain", re.IGNORECASE
)
# what a wardd says when it rebuilds with no WM to ask: the WM's absence, not its part in a step
_WM_ABSENT = re.compile(r"\(no WM head; highest buildable\)")


def _mvp(step: Step, previous: Step | None) -> bool:
    """Whether a step holds without a WM, from what was logged -- conservatively. The exchange
    it checks is its own messages, or, when it logged none but housekeeping (`_housekeeping`),
    the previous step's. It holds without a WM when nothing in that exchange is the WM's, its
    label and section do not name the WM, and its section does not stand on a revert."""
    if step.section == "MVP session: sticky policies with no WARD Manager":
        return True  # the MVP stack has no WARD Manager at all
    if step.section in _REVERT_SECTIONS:
        return False
    if _WM_INVOLVED.search(step.label) or _WM_INVOLVED.search(step.section):
        return False
    own = [
        r for r in step.records if r.source != "adapter" and not _housekeeping(r, step)
    ]
    exchange = own or (previous.records if previous is not None else [])
    if not exchange or any(r.source == "wm" for r in exchange):
        return False
    return not any(
        _WM_INVOLVED.search(_WM_ABSENT.sub("", r.text)) for r in step.records + exchange
    )


# a wardd's client connection closing: logged whenever the adapter lets one go
_W_CLOSED = re.compile(r"^\[\d+\] closed$")


def _housekeeping(record: Record, step: Step) -> bool:
    """A wardd line that is no part of the exchange a step checks, and whose timing decides
    whether it lands in the step's window: a connection closing, or the end of a call that
    began before the window (the previous step's)."""
    if record.source not in ("wardd", "wardd2"):
        return False
    if _W_CLOSED.match(record.text):
        return True
    call = _W_CALL.match(record.text)
    if call is None or call.group(3) is None:
        return False
    return not any(
        r.source == record.source
        and (begun := _W_CALL.match(r.text)) is not None
        and begun.group(1) == call.group(1)
        and begun.group(3) is None
        for r in step.records
    )


def _plug(steps: list[Step]) -> None:
    """Carry state from step to step: which host each Trezor is plugged into -- a session's
    devices start at home (device 1 in host 1, device 2 in host 2), and `flow` moves one when
    another host's wardd talks to it -- each Trezor's stored head, as its replies last reported
    it, and each wardd's local head."""
    plugged: dict[str, str] = {}
    heads: dict[str, Head] = {}
    session = 0
    previous: Step | None = None
    for step in steps:
        if step.session != session:
            session, plugged, heads, previous = step.session, dict(_HOME), {}, None
        # a session the adapter opens before anything is exchanged is the one the step starts in
        for record in step.records:
            if record.source != "adapter":
                break
            _renew(record.text, heads)
        step.plugged, step.heads = dict(plugged), dict(heads)
        step.mvp = _mvp(step, previous)
        flow(step, plugged, heads)
        previous = step


def _cell(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace("|", "\\|") or " "


def _time(record: Record) -> str:
    return record.time.strftime("%H:%M:%S.") + f"{record.time.microsecond // 1000:03}"


def setup_records(step: Step) -> list[Record]:
    """What the components logged while a test's setup steps ran, in time order."""
    return [r for s in step.setup_steps for r in s.records]


def _messages(records: list[Record]) -> list[str]:
    """A table of messages: one row per message, one column per component that logged."""
    if not records:
        return []
    shown = [c for c in COMPONENTS if any(r.source == c for r in records)]
    silent = [name for c, name in COMPONENTS.items() if c not in shown]
    first, last = records[0], records[-1]
    lines = [
        f"{len(records)} message{'s' if len(records) != 1 else ''}, "
        f"{_time(first)} to {_time(last)} UTC. One row per "
        "message, one column per component"
        + (f"; silent: {', '.join(silent)}." if silent else "."),
        "",
        "| Time (UTC) | " + " | ".join(COMPONENTS[c] for c in shown) + " |",
        "| --- |" + " --- |" * len(shown),
    ]
    for record in records:
        cells = [_cell(record.text) if c == record.source else " " for c in shown]
        lines.append(f"| {_time(record)} | " + " | ".join(cells) + " |")
    lines.append("")
    return lines


def render(step: Step, previous: Step | None) -> str:
    about = step.about
    lines = [
        f"# Step {step.number}: {step.label}",
        "",
        f"Session {step.session} · section *{step.section}* · **{step.verdict}**"
        + "".join(f" · **{tag}**" for tag in step.tags),
        "",
        "## What is tested",
        "",
        f"**This section.** {SECTIONS.get(step.section, '(no description of this section)')}",
        "",
        f"**This step.** {about.text if about else '(no description of this step)'}",
        "",
        "## Test setup",
        "",
        *setup(step),
        "",
    ]
    if step.setup_steps:
        lines += [
            "## Setup messages",
            "",
            "What the components logged while the setup ran.",
            "",
            *_messages(setup_records(step)),
        ]
    lines += ["## Test messages", ""]
    own = [r for r in step.records if r.source != "adapter"]
    if not own and previous is not None:
        lines += [
            "No component logged anything during this step: it checks the exchange recorded in "
            f"[step {previous.number}]({previous.filename}).",
            "",
        ]
    lines += _messages(step.records)

    lines += ["## Verdict", ""]
    refusals = step.refusals
    refused = [f"- {COMPONENTS[r.source]}: `{r.text}`" for r in refusals]
    if about and about.refusal:
        if step.ok:
            lines += [
                "**Caught.** The stack refused what this step attempts, which is what the step "
                "checks:",
                "",
                *(
                    refused
                    or ["- (the refusal reached the adapter; see its detail below)"]
                ),
                "",
            ]
        else:
            lines += ["**Not caught.** This step expects a refusal and none came.", ""]
    elif refused:
        lines += [
            "**Refused along the way.** Not what this step checks; part of the flow it runs in:",
            "",
            *refused,
            "",
        ]
    else:
        lines += [
            "**Caught.** Nothing: no component refused anything during this step.",
            "",
        ]
    lines += [
        (
            "**Passed.** The adapter's check held."
            if step.ok
            else "**FAILED.** The adapter's check did not hold."
        ),
        "",
        f"- {step.label}",
    ]
    if step.detail:
        lines.append(f"- what it saw: `{step.detail}`")
    lines += [
        "",
        "## Test scenario",
        "",
        f"[The messages of this step as a sequence diagram (Mermaid)]({step.diagram_filename})",
        "",
    ]
    return "\n".join(lines)


# ---- test scenario ---------------------------------------------------------------------------

# The diagram's participants, left to right. The adapter is drawn as the host it acts for:
# `host1`/`host2` are Suite/Connect of that host, boxed with the host's wardd; the box names the
# host, so the participants inside it do not.
_PARTICIPANTS = {
    "host1": ("H1", "Suite/Connect"),
    "wardd": ("W1", "wardd"),
    "emulator": ("T1", "Trezor (device 1)"),
    "wm": ("M", "WARD Manager"),
    "relay": ("R", "Evolu relay"),
    "emulator2": ("T2", "Trezor (device 2)"),
    "wardd2": ("W2", "wardd"),
    "host2": ("H2", "Suite/Connect"),
}
_BOXES = (("host 1", ("host1", "wardd")), ("host 2", ("wardd2", "host2")))
_HOST_OF = {"wardd": "host1", "wardd2": "host2"}
_HOME = {"emulator": "host1", "emulator2": "host2"}
_DEVICE_OF = {"wardd": "emulator", "wardd2": "emulator2"}
# what wardd asks while it opens a store: the wallet of the device plugged in
_LOOKUP = {
    "WardSync": "WardSync (ward_id lookup)",
    "WardSyncAck": "WardSyncAck (ward_id)",
}

_W_CALL = re.compile(r"^\[\d+\] #(\d+) (\w+)(?: (ok|FAILED)\b ?(.*)| (.*))?$")
# a relayed device message; a reply that reports the device's stored head carries it (its
# root too, except a `WardSyncAck` above genesis, which does not say it); a request may say
# what it carries (the attestation a `WardVerifyChain` delivers)
_W_RELAY = re.compile(
    r"^\[\d+\] #(\d+)\s+(->|<-)\s+(\w+)(?: counter=(\d+)(?: root=(\S+))?)?(.*)$"
)
_W_REPLICA = re.compile(r"^(rebuild|replica):")
# wardd's local head: where a rebuild ends, and what `openStore` and `status` report
_W_REBUILT = re.compile(
    r"^rebuild: \d+ stored transition\(s\); head #?(\d+) root=(\S+)(?: \((.*)\))?"
)
_W_LOCAL = re.compile(r"counter=(\d+) root=(\S+)")
_W_HOLDS = re.compile(r"^replica: holds \d+ transition\(s\): (.+)$")
_M_ADVANCE = re.compile(r"^\[advance\] ward=\S+ (#\d+ -> #\d+) (.*)$")
_M_OTHER = re.compile(r"^\[(enrol|attest|open|challenge)\] ward=\S+ ?(.*)$")
_M_HEAD = re.compile(r"head #(\d+) root=(\S+)")
_M_NONCE = re.compile(r"device nonce (\S+?):?(?:\s|$)")
_R_TRAFFIC = re.compile(r"^\[(store|retrieve)\] message (#\d+) .*? (\d+B)")
# the relay's Quota Manager says no: the owner's storage is used up
_R_REFUSED = re.compile(r"refused a write for owner \S+: (needs \d+ B, limit \d+ B)")
_T_LINE = re.compile(r"^\d+\.\d+ (\S+) (INF|DBG|WRN|ERR) (.*)$")
# a message in or out, as THP logs it (T3W1) and as codec v1 does (T3T1): a received request, a
# wait for the host's answer to a pull (`expected type`, `expect:`; codec v1 logs `read:` again as
# it arrives, which is left out), and a reply
_T_IN = re.compile(r"received message: (\w+)|(?:expected type|^\[\w+\] expect:) (\w+)")
_T_OUT = re.compile(r"(?:write message|^\[\w+\] write): (\w+)")
_T_SCREEN = re.compile(r"ButtonRequest sent: (\w+)")


def _mermaid(text: str, limit: int = 90) -> str:
    """Text Mermaid shows verbatim: `#`, `;` and angle brackets as entity codes."""
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    codes = {"#": "#35;", ";": "#59;", "<": "#60;", ">": "#62;"}
    return re.sub(r"[#;<>]", lambda m: codes[m.group()], text) or " "


@dataclass
class Arrow:
    """One row of the diagram. `arrow` is Mermaid's (`->>`, `-->>`, `--x`), or "note" (over
    `sender`), "replica" (a run of wardd's replica lines, `count` of them, from `text`), or
    "batch" (a run of relay messages of one `kind`, `count` of them, from `text`)."""

    sender: str
    arrow: str
    receiver: str
    text: str
    count: int = 1
    kind: str = ""


# what the adapter logs when it opens a new session on a device (`ward_stack_adapter.new_session`)
_NEW_SESSION = re.compile(r"^\s*device ([12]): new session$")
_NEW_SESSION_NOTE = "new: no sync round, nothing attested or caught up in it"
# the WM's register replaced by a backup: the stack's preparation, or the step that checks it
_WM_RESTORED = re.compile(
    r"^the stack (?:restored the WM from its backup|replaced the WM's register with its backup)"
    r" at #(\d+)"
)


def _renew(text: str, heads: dict[str, Head]) -> str | None:
    """The adapter's line that it opened a new session on a device: the device's session, its
    sync round and what was attested or caught up to in it, starts afresh; its stored head
    stays. The device, or None for any other line."""
    renewed = _NEW_SESSION.match(text)
    if renewed is None:
        return None
    device = "emulator" if renewed.group(1) == "1" else "emulator2"
    if device in heads:
        c, r, why, _ = heads[device]
        heads[device] = (c, r, why, _NEW_SESSION_NOTE)
    return device


def _named_host(label: str, plugged: dict[str, str]) -> str | None:
    """The host a step's label names first -- itself, or the one its device is plugged into --
    where the adapter's note goes; None when it names neither."""
    named = re.search(r"\b(host|device)s? ([12])\b", label)
    if named is None:
        return None
    if named.group(1) == "host":
        return f"host{named.group(2)}"
    device = "emulator" if named.group(2) == "1" else "emulator2"
    return plugged.get(device, _HOME[device])


def _relayed(step: Step) -> tuple[dict[tuple[str, str], str], set[int]]:
    """Which device each wardd call's relayed messages reached, and which device lines are those
    same messages.

    The adapter can route either wardd to either device (device 1 through device 2's wardd), so
    the device is read from the logs, not assumed: when wardd logs `-> Name` for call #N, the
    next device to log receiving `Name` is that call's device, and its replies until the call
    ends are the relay's too. A device logs that it EXPECTS a message as it starts waiting,
    which can be a moment before wardd logs sending it, so a `-> Name` up to a second later
    also counts; a receipt logged in the same few milliseconds as the send can land before it in
    the merged timeline. A device line that matches no relayed message is the host driving its
    own device call. A reply the device logs with no request of the host's before it in the
    window answers a relayed one: codec v1 (T3T1) logs a reply as it has sent it, which can be
    after wardd logged receiving it and ended the call, or after the step that sent it ended."""
    devices: dict[tuple[str, str], str] = {}
    relayed: set[int] = set()
    # (wardd, call, message): sent, not yet received
    pending: list[tuple[str, str, str]] = []
    answering: dict[str, tuple[str, str]] = {}  # device -> the (wardd, call) it answers
    direct: set[str] = (
        set()
    )  # devices whose last request in the window came from the host
    # `-> Name` lines already matched by a device line logged before them
    early: set[int] = set()
    sends = [
        (index, r, relay)
        for index, r in enumerate(step.records)
        if r.source in ("wardd", "wardd2")
        and (relay := _W_RELAY.match(r.text))
        and relay.group(2) == "->"
    ]
    for index, r in enumerate(step.records):
        if r.source in ("wardd", "wardd2"):
            relay, call = _W_RELAY.match(r.text), _W_CALL.match(r.text)
            if relay and relay.group(2) == "->" and index not in early:
                pending.append((r.source, relay.group(1), relay.group(3)))
            elif call and call.group(3) is not None:  # the call ended
                ended = (r.source, call.group(1))
                answering = {d: c for d, c in answering.items() if c != ended}
                pending = [p for p in pending if (p[0], p[1]) != ended]
        elif r.source in ("emulator", "emulator2"):
            line = _T_LINE.match(r.text)
            if line is None:
                continue
            body = line.group(3)
            inbound, outbound = _T_IN.search(body), _T_OUT.search(body)
            if inbound:
                name = inbound.group(1) or inbound.group(2)
                match = next((p for p in pending if p[2] == name), None)
                if match is not None:
                    pending.remove(match)
                else:
                    # a wait can come up to a second before the send; a receipt only within
                    # the processes' clock jitter, logged in the same few milliseconds
                    window = 1.0 if inbound.group(2) else 0.005
                    later = next(
                        (
                            (i, w, m)
                            for i, w, m in sends
                            if i > index
                            and i not in early
                            and m.group(3) == name
                            and (w.time - r.time).total_seconds() <= window
                        ),
                        None,
                    )
                    if not later:
                        answering.pop(r.source, None)  # the host, directly
                        direct.add(r.source)
                        continue
                    early.add(later[0])
                    match = (later[1].source, later[2].group(1), name)
                devices[(match[0], match[1])] = r.source
                answering[r.source] = (match[0], match[1])
                direct.discard(r.source)
                relayed.add(index)
            elif outbound and (r.source in answering or r.source not in direct):
                relayed.add(index)
    return devices, relayed


def flow(
    step: Step,
    plugged: dict[str, str] | None = None,
    heads: dict[str, Head] | None = None,
) -> list[Arrow]:
    """The step's messages as diagram rows.

    The adapter is drawn as the host it acts for: Suite/Connect of host N calls host N's wardd.
    wardd logs both ends of every call it serves and every device message it relays, drawn
    between wardd and the device that received them (`_relayed`); that device's own lines for
    the same messages are left out, and the device is now plugged into wardd's host. Other
    device lines are the host the device is plugged into driving its own device call (a write
    or a read, with wardd serving the entries). The WM and the relay do not log who asked: their
    traffic is drawn to the wardd that called last. `plugged` and `heads` (default: as the step
    starts) are updated as the step moves a device, a reply reports a device's stored head, or
    wardd reports its local one."""
    out: list[Arrow] = []
    plugged = dict(step.plugged or _HOME) if plugged is None else plugged
    # the host the step last went through -- a wardd's, or the one a device is plugged into --
    # where the adapter's note goes when its label names no host or device
    last_host = ""
    heads = dict(step.heads) if heads is None else heads
    devices, relayed = _relayed(step)
    methods: dict[tuple[str, str], str] = {}
    # each device's last relayed request, which says what its `WardAdoptAck` answers: the one
    # that opened the conversation, as the host's answers to the device's pulls do not
    asked: dict[str, str] = {}
    last_wardd = "wardd"
    for index, r in enumerate(step.records):
        src, text = r.source, r.text
        if src in ("wardd", "wardd2"):
            last_host = _HOST_OF[src]
            relay = _W_RELAY.match(text)
            call = _W_CALL.match(text)
            if relay:
                number, arrow, name, counter, root, carried = relay.groups()
                # unmatched (a device line the emulator log left out): the device in this host
                device = devices.get((src, number)) or next(
                    (d for d, h in plugged.items() if h == _HOST_OF[src]),
                    _DEVICE_OF[src],
                )
                plugged[device] = _HOST_OF[src]
                if arrow == "->" and name not in _PULL_ANSWERS:
                    asked[device] = name
                if methods.get((src, number)) == "openStore":
                    name = _LOOKUP.get(name, name)
                known = heads.get(device)
                session = known[3] if known else ""
                if counter is not None:
                    # a root not said: the one it adopted at this counter, if any was seen
                    if root is None and known is not None and known[0] == int(counter):
                        root = known[1]
                    if (
                        name == "WardAdoptAck"
                        and asked.get(device) in _ADOPTING
                        and "wm_behind" not in (carried or "")
                    ):
                        session = _keep_nonce(
                            f"fresh: adopted #{counter}, attested by the WM", session
                        )
                    heads[device] = (int(counter), root, "", session)
                    name = f"{name} #{counter}"
                nonce = _NONCE.search(carried or "")
                if arrow == "<-" and nonce and device in heads:
                    c, r, why, _ = heads[device]
                    session = f"sync round open, nonce {nonce.group(1)}"
                    heads[device] = (c, r, why, session)
                if arrow == "<-" and carried:
                    name = f"{name}{carried}"
                if arrow == "->":
                    out.append(Arrow(src, "->>", device, f"{name}{carried}"))
                else:
                    out.append(
                        Arrow(device, "--x" if name == "Failure" else "-->>", src, name)
                    )
            elif call:
                number, name, outcome, result, args = call.groups()
                last_wardd = src
                host = _HOST_OF[src]
                if outcome is None:
                    methods[(src, number)] = name
                    out.append(Arrow(host, "->>", src, f"{name} {args or ''}"))
                else:
                    arrow = "-->>" if outcome == "ok" else "--x"
                    out.append(Arrow(src, arrow, host, f"{name} {outcome} {result}"))
                    local = _W_LOCAL.search(result or "")
                    caught_up = heads.get(devices.get((src, number), ""))
                    if (
                        outcome == "ok"
                        and name in _DEVICE_HEAD_CALLS
                        and local
                        and caught_up is not None
                        and caught_up[0] == int(local.group(1))
                        and caught_up[1] is None
                    ):
                        # the root of the head a persisted catch-up stored: the device's line
                        # says only its counter, the call's result says both
                        device = devices[(src, number)]
                        heads[device] = (
                            caught_up[0],
                            local.group(2),
                            caught_up[2],
                            caught_up[3],
                        )
                    if outcome == "ok" and name in ("openStore", "status") and local:
                        n = int(local.group(1))
                        known = heads.get(src)
                        held = known[3] if known else ""
                        heads[src] = (n, local.group(2), "", held)
            elif _W_REPLICA.match(text):
                rebuilt = _W_REBUILT.match(text)
                if rebuilt:
                    n, root, why = rebuilt.groups()
                    remark = (
                        "cannot build the WM's head"
                        if "cannot be built" in (why or "")
                        else "no WM head"
                        if "no WM head" in (why or "")
                        else ""
                    )
                    known = heads.get(src)
                    heads[src] = (int(n), root, remark, known[3] if known else "")
                holds = _W_HOLDS.match(text)
                if holds:
                    known = heads.get(src)
                    c, r, why = known[:3] if known else (0, None, "")
                    heads[src] = (c, r, why, holds.group(1))
                if out and out[-1].sender == src and out[-1].arrow == "replica":
                    out[-1].count += 1
                else:
                    out.append(Arrow(src, "replica", src, text))
            else:
                out.append(Arrow(src, "note", src, text))
        elif src in ("emulator", "emulator2"):
            line = _T_LINE.match(text)
            if line is None:
                if text.startswith("Emulator ready"):
                    out.append(Arrow(src, "note", src, text))
                continue  # a message's fields, printed after its name
            last_host = plugged.get(src, _HOME[src])
            logger, _, body = line.groups()
            screen = _T_SCREEN.search(body)
            inbound, outbound = _T_IN.search(body), _T_OUT.search(body)
            if screen:
                out.append(Arrow(src, "note", src, f"screen: {screen.group(1)}"))
            elif index in relayed:
                continue  # drawn from wardd's side of the relay
            elif inbound:
                name = inbound.group(1) or inbound.group(2)
                out.append(Arrow(plugged.get(src, _HOME[src]), "->>", src, name))
            elif outbound:
                name = outbound.group(1)
                out.append(Arrow(src, "-->>", plugged.get(src, _HOME[src]), name))
            elif logger.startswith("apps."):
                shown = _EPOCH.sub(
                    lambda m: f"{m.group(1)} {_utc(int(m.group(2)))}", body
                )
                out.append(Arrow(src, "note", src, shown))
                session = _device_session(body, heads.get(src))
                caught = _CAUGHT_UP.match(body)
                if caught and caught.group(3) == "persisted":
                    # the stored head moves; its root comes with the call's result, below
                    c, r = heads[src][:2] if src in heads else (0, None)
                    to = int(caught.group(1))
                    heads[src] = (to, r if to == c else None, "", session or "")
                elif session is not None and src in heads:
                    c, r, why, before = heads[src]
                    if session.startswith("fresh"):
                        session = _keep_nonce(session, before)
                    heads[src] = (c, r, why, session)
        elif src == "wm":
            advance, other = _M_ADVANCE.match(text), _M_OTHER.match(text)
            if advance:
                change, outcome = advance.groups()
                out.append(Arrow(last_wardd, "->>", "wm", f"advance {change}"))
                refused = "REFUSED" in outcome or "CONFLICT" in outcome
                out.append(
                    Arrow("wm", "--x" if refused else "-->>", last_wardd, outcome)
                )
                to = re.search(r"-> #(\d+)", change)
                accepted = re.search(r"root=([^\s,]+)", outcome)
                if not refused and to and accepted:
                    known = heads.get("wm")
                    session = known[3] if known else ""
                    heads["wm"] = (int(to.group(1)), accepted.group(1), "", session)
            elif other:
                kind, said = other.groups()
                refused = "REFUSED" in said
                head = _M_HEAD.search(said)
                nonce = _M_NONCE.search(said)
                if head and not refused:
                    known = heads.get("wm")
                    session = known[3] if known else ""
                    if kind == "open" and nonce:
                        when = f"step {step.number}" if step.number else "the setup"
                        session = f"open for device nonce {nonce.group(1)} ({when})"
                    heads["wm"] = (int(head.group(1)), head.group(2), "", session)
                bound = f" for nonce {nonce.group(1)}" if nonce else ""
                attestation = (
                    f"attestation: head #{head.group(1)} root={head.group(2)}{bound}"
                    if head
                    else ""
                )
                if kind == "open" and not refused:
                    # the WM verified the wallet's signature over its challenge and the nonce
                    answer = f"session proof verified, session opened; {attestation}"
                else:
                    answer = attestation or (
                        f"challenge {said}" if kind == "challenge" else said
                    )
                at = f"nonce {nonce.group(1)}" if nonce else "the device's nonce"
                request = {
                    "enrol": "enrol",
                    "challenge": "challenge",
                    "open": f"open ({at} + session proof)",
                    "attest": f"attest ({at})",
                }[kind]
                out.append(Arrow(last_wardd, "->>", "wm", request))
                out.append(
                    Arrow("wm", "--x" if refused else "-->>", last_wardd, answer)
                )
            else:
                out.append(Arrow("wm", "note", "wm", text))
        elif src == "relay":
            traffic, refused = _R_TRAFFIC.match(text), _R_REFUSED.search(text)
            if refused:
                out.append(Arrow(last_wardd, "->>", "relay", "write (replica changes)"))
                out.append(
                    Arrow(
                        "relay",
                        "--x",
                        last_wardd,
                        f"write refused: storage used up ({refused.group(1)})",
                    )
                )
                continue
            if traffic is None:
                out.append(Arrow("relay", "note", "relay", text))
                continue
            kind, _, size = traffic.groups()
            sender, receiver = (
                (last_wardd, "relay") if kind == "store" else ("relay", last_wardd)
            )
            prev = out[-1] if out else None
            if prev and prev.arrow == "batch" and prev.kind == kind:
                prev.count += 1
                prev.text = str(int(prev.text) + int(size[:-1]))
            else:
                # the relay numbers messages across the whole run; a step counts its own
                out.append(Arrow(sender, "batch", receiver, size[:-1], kind=kind))
        elif src == "adapter":
            device = _renew(text, heads)
            if device is not None:
                if any(device in (row.sender, row.receiver) for row in out):
                    # opened after the device took part: said where it begins
                    out.append(Arrow(device, "note", device, "new session"))
                continue
            # the stack's own actions (taking the WM down, bringing it back) are unnumbered
            # preparations: no note of their own, but they change the WM's state as a step does
            numbered = _STEP.match(text)
            match = numbered or _SETUP_STEP.match(text)
            if match:
                label = match.group(2).partition(" -- ")[0]
                if numbered:
                    host = _named_host(label, plugged) or last_host or "host1"
                    out.append(Arrow(host, "note", host, f"{match.group(1)}: {label}"))
                # the stack takes the WM down, brings it back, or restores its register from a
                # backup; its sessions live in memory only, so none survives
                down = label == "the stack takes the WM down"
                up = label == "the stack brings the WM back up"
                restored = _WM_RESTORED.match(label)
                if restored or ("wm" in heads and (down or up)):
                    c, r, remark, session = heads.get("wm", (0, None, "", ""))
                    if down or restored:
                        session = "none (sessions do not survive a WM restart)"
                    if restored and int(restored.group(1)) != c:
                        # the backup's head, whose root the stack does not say
                        c, r = int(restored.group(1)), None
                    heads["wm"] = (
                        c,
                        r,
                        "down" if down else "" if up else remark,
                        session,
                    )
    return out


# the request by which a device adopts a head the WM attested this round (a rejoin included); it
# is answered with a `WardAdoptAck`, as is WardCatchUp, which adopts nothing the WM attested
_ADOPTING = ("WardVerifyChain",)
# the host's answers to the device's pulls: a conversation goes on through them, so the reply after
# one answers the request that opened the conversation
_PULL_ANSWERS = ("WardChainLinkAck", "WardEntryAck")
_NONCE = re.compile(r"nonce=(\S+)")
_FRESHNESS = re.compile(
    r"^freshness: .*?#\d+ -> #(\d+).*?: (the round is attested|the WM is behind)"
)
_READ = re.compile(
    r"^read: \w+ proved against (?:the stored )?#(\d+), (the head the WM attested|caught up"
    r"|not attested)"
)
_EPOCH = re.compile(r"(Manager-signed date|attested at) (\d{9,})")
# the wardd calls whose result is the head the device was left at (openStore and status report
# wardd's own)
_DEVICE_HEAD_CALLS = ("sync", "flush", "catchUp", "revert")
# a catch-up without the WM: for this session only, or persisted (the MVP; a device set to), when
# the stored head moves -- wardd's ack does not say so; the date is the WM's attestation, "-" without
_CAUGHT_UP = re.compile(
    r"^caught up without the WM: #\d+ -> #(\d+).*?attested at ([^\s,]+), (persisted|this session only)"
)


def _utc(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def _keep_nonce(session: str, before: str) -> str:
    """A device's session, still naming the nonce of the round it was attested in: the nonce
    the WM's session holds, and the one a write's wm_sig is bound to."""
    nonce = re.search(r"nonce (\S+?)(?:,|$)", before or "")
    return f"{session}, nonce {nonce.group(1)}" if nonce else session


def _device_session(body: str, known: Head | None) -> str | None:
    """A device's own WARD log line that changes its session, as the session now stands."""
    fresh = _FRESHNESS.match(body)
    if fresh:
        nonce = re.search(r"nonce[= ](\S+?)(?:,|$)", known[3]) if known else None
        at = f", nonce {nonce.group(1)}" if nonce else ""
        if fresh.group(2) == "the WM is behind":
            return f"round not attested: the WM is behind (#{fresh.group(1)}){at}"
        return f"round attested by the WM at #{fresh.group(1)}{at}"
    read = _READ.match(body)
    if read:
        # the device's own word on the session it read in -- a new session may have begun
        if read.group(2) == "the head the WM attested":
            return f"fresh at #{read.group(1)}, attested by the WM"
        if read.group(2) == "not attested":
            return "not attested this session: reads carry the warning"
    caught = _CAUGHT_UP.match(body)
    if caught:
        to, stamp, kept = caught.groups()
        dated = (
            f"; dated by the WM's attestation at {_utc(int(stamp))}"
            if stamp.isdigit()
            else ""
        )
        if kept == "persisted":
            return f"caught up to #{to} without the WM and persisted it{dated}"
        return f"caught up to #{to} without the WM, this session only{dated}"
    return None


def _start(role: str, counter: int, root: str | None, remark: str, held: str) -> str:
    """A note on where a Trezor (its stored head), a wardd (its local head, and the
    transitions its replica holds) or the WM (its head) starts a step; lines split at
    newlines."""
    if root is None:
        said = "root not reported"
    elif root in ("-", "empty"):
        said = "empty tree"
    else:
        said = f"root {root}"
    if role == "wm" and remark == "down":
        return f"start: DOWN -- its register holds #{counter}, {said}" + (
            f"\nsession: {held}" if held else ""
        )
    kind = "stored " if role in _HOME else "" if role == "wm" else "local "
    note = f"start: {kind}head #{counter}, {said}" + (f" ({remark})" if remark else "")
    if held and role in _HOME:
        note += f"\nsession: {held}, as last logged"
    elif held and role == "wm":
        note += f"\nsession: {held}"
    elif held:
        note += f"\nholds {held}"
    return note


def setup(step: Step) -> list[str]:
    """`## Test setup`: where each component stands as the step starts -- the Trezors (the host
    each is plugged into, its stored head, its session), each wardd (its local head and what
    its replica holds) and the WM (its head, or down, and its session). A step that needs no
    Trezor (INFRA) leaves them out."""
    infra = "INFRA" in step.tags
    rows = []
    for role in _PARTICIPANTS:
        if role not in step.heads or (infra and role in _HOME):
            continue
        state = (
            _start(role, *step.heads[role]).removeprefix("start: ").replace("\n", "; ")
        )
        if role in _HOME:
            host = step.plugged.get(role, _HOME[role])
            state = f"plugged into host {host[-1]}; {state}"
        rows.append(f"| {_cell(COMPONENTS[role])} | {_cell(state)} |")
    lines = (
        ["| Component | State as the step starts |", "| --- | --- |", *rows]
        if rows
        else ["Nothing is known yet: this is where the stack starts."]
    )
    if step.setup_steps and not any(s.number for s in step.setup_steps):
        # a session's own preparations before this step (the stack taking the WM down, ...)
        lines += [
            "",
            "Before this step the session ran these preparations (unnumbered: they change the "
            "stack and check nothing):",
            "",
            *(
                f"- prepared, {'ok' if s.ok else 'FAILED'}: {_cell(s.label)}"
                for s in step.setup_steps
            ),
        ]
    elif step.setup_steps:
        prepared = [s for s in step.setup_steps if not s.number]
        lines += [
            "",
            "The stack started fresh -- new emulators, new wardd stores, a new WM and relay -- "
            f"and ran these {len(step.setup_steps)} step(s) as the setup"
            + (
                ": the session's first steps, the preparations (unnumbered) that rebuild what "
                "the sections before this one leave behind, then this section's steps before it:"
                if prepared
                else ":"
            ),
            "",
            *(
                f"- {f'step {s.number}' if s.number else 'prepared'}, "
                f"{'ok' if s.ok else 'FAILED'}: {_cell(s.label)}"
                for s in step.setup_steps
            ),
        ]
    return lines


def not_taking_part(step: Step, taking_part: set[str] | None = None) -> str:
    """The components that were set up -- each has a state as the step starts, or logged while
    the setup ran -- but take no part in the step itself: left out of its diagram, and named
    above it, each with what it did in the setup, if anything."""
    if taking_part is None:
        taking_part = {r for row in flow(step) for r in (row.sender, row.receiver)}
    in_setup = {r.source for r in setup_records(step)}
    names = []
    for role, name in COMPONENTS.items():
        if role == "adapter" or role in taking_part:
            continue
        if role not in step.heads and role not in in_setup:
            continue
        names.append(
            name + (" (took part in the setup only)" if role in in_setup else "")
        )
    return ", ".join(names)


def render_diagram(step: Step, previous: Step | None) -> str:
    # where each Trezor and each wardd stands as the step starts
    # Only what takes part in the step is drawn -- a component that neither sends, receives
    # nor logs anything here is in the Test setup alone -- each starting with where it stands.
    scenario = flow(step)
    taking_part = {role for row in scenario for role in (row.sender, row.receiver)}
    bystanders = not_taking_part(step, taking_part)
    arrows = [
        Arrow(role, "note", role, _start(role, *step.heads[role]))
        for role in _PARTICIPANTS
        if role in step.heads and role in taking_part
    ]
    arrows += scenario
    rows = []
    for row in arrows:
        a, b = _PARTICIPANTS[row.sender][0], _PARTICIPANTS[row.receiver][0]
        more = row.count - 1
        if row.arrow == "note":
            text = "<br/>".join(_mermaid(part, 200) for part in row.text.split("\n"))
            rows.append(f"    Note over {a}: {text}")
        elif row.arrow == "replica":
            lines_more = f" (+{more} lines)" if more else ""
            rows.append(f"    Note over {a}: {_mermaid(row.text, 70)}{lines_more}")
        elif row.arrow == "batch":
            label = (
                f"{row.kind} {row.count} message{'s' if row.count != 1 else ''},"
                f" {row.text} B"
            )
            rows.append(f"    {a}->>{b}: {_mermaid(label)}")
        else:
            rows.append(f"    {a}{row.arrow}{b}: {_mermaid(row.text, 130)}")
    used = {role for row in arrows for role in (row.sender, row.receiver)}
    header: list[str] = []
    boxed: set[str] = set()
    for role, (alias, title) in _PARTICIPANTS.items():
        if role in boxed:
            continue
        box = next((b for b in _BOXES if role in b[1]), None)
        if box is None:
            if role in used:
                header.append(f"    participant {alias} as {title}")
            continue
        boxed.update(box[1])
        members = [m for m in box[1] if m in used]
        if members:
            header.append(f"    box transparent {box[0]}")
            header += [
                f"        participant {_PARTICIPANTS[m][0]} as {_PARTICIPANTS[m][1]}"
                for m in members
            ]
            header.append("    end")
    lines = [
        f"# Step {step.number}: {step.label} (test scenario)",
        "",
        f"Back to the [step log]({step.filename}).",
        "",
        *([f"**Not part of this test step:** {bystanders}.", ""] if bystanders else []),
        "Drawn from the step's messages in `full.log`. The stack simulates two hosts, each "
        "Suite with Connect and wardd integrated in it (a box); one adapter process plays "
        "Suite/Connect of both, drawn as the host it acts for. A Trezor is plugged into one "
        "host at a time, and the adapter can plug either Trezor into either host. wardd asks "
        "the device what it needs -- the wallet's `ward_id` when it opens a store, every sync "
        "and flush message -- through Connect's connection to the device (drawn between wardd "
        "and the Trezor); for a write or a read the host drives its own device call and wardd "
        "serves the entries. The WM and the relay do not log who called them: their traffic, a "
        "write the relay refuses included, is drawn to the wardd that called last. The emulator logs WARD messages only, unless the "
        "stack ran with `--emulator-full-log`.",
        "",
    ]
    if not [r for r in step.records if r.source != "adapter"] and previous is not None:
        lines += [
            f"Nothing was exchanged in this step: it checks the flow of [step {previous.number}]"
            f"({previous.diagram_filename}).",
            "",
        ]
    lines += ["```mermaid", "sequenceDiagram", *header, *rows, "```", ""]
    return "\n".join(lines)


LEGEND = (
    "PASSED: the check held. CAUGHT: the step attempts something the stack must refuse, and "
    "it did. FAILED: the check did not hold. MVP: the step holds without a WARD Manager -- "
    "nothing it checks is the WM's, and its scenario needs no revert -- so it applies to the "
    "MVP. "
    "FALLBACK: a feature for extreme circumstances (the WM cannot be reached), not needed in "
    "standard operation. INFRA: a check of the host side or the services (wardd, the WM, the "
    "relay) that needs no Trezor. QUEUE: exercises the device's offline queue (F6). CACHE: "
    "exercises the device's offline cache of sticky records, such as BIP-388 policies (F1). "
    "REVISIT: records a known gap as it behaves today; once the gap is fixed, the step's "
    "expectation flips."
)


def _counts(steps: list[Step]) -> str:
    counts = {
        v: sum(s.verdict == v for s in steps) for v in ("PASSED", "CAUGHT", "FAILED")
    }
    return (
        ", ".join(f"{n} {v.lower()}" for v, n in counts.items() if n)
        + f"; {sum(s.mvp for s in steps)} MVP"
        + f", {sum('FALLBACK' in s.tags for s in steps)} fallback"
        + f", {sum('INFRA' in s.tags for s in steps)} infra"
        + f", {sum('QUEUE' in s.tags for s in steps)} queue"
        + f", {sum('CACHE' in s.tags for s in steps)} cache"
        + f", {sum('REVISIT' in s.tags for s in steps)} revisit."
    )


def write_step_logs(run_dir: Path) -> Path | None:
    """Write `RUN_DIR/steps/*.md` from `RUN_DIR/full.log`; returns the index, or None when the
    run has no timeline or no step yet."""
    timeline = run_dir / "full.log"
    if not timeline.is_file():
        return None
    steps, results = split_steps(read_records(timeline))
    if not steps:
        return None
    directory = run_dir / "steps"
    directory.mkdir(exist_ok=True)
    for stale in directory.glob("s*-*.md"):
        stale.unlink()
    index = [
        "# WARD stack: step logs",
        "",
        f"Run directory: `{run_dir}`. Each step's file says what it tests, lists every message "
        "the components logged while it ran (rows by time, columns by component), and ends with "
        "what was caught and what passed.",
        "",
        LEGEND,
        "",
    ]
    previous: Step | None = None
    for session in sorted({s.session for s in steps}):
        mine = [s for s in steps if s.session == session and not s.setup]
        index += [
            f"## Session {session}: {results.get(session, 'did not finish')}",
            "",
            _counts(mine),
            "",
            "| # | Section | Step | Result |",
            "| --- | --- | --- | --- |",
        ]
        previous = None
        for step in mine:
            (directory / step.filename).write_text(render(step, previous))
            (directory / step.diagram_filename).write_text(
                render_diagram(step, previous)
            )
            index.append(
                f"| {step.number} | {step.section} | [{_cell(step.label)}]({step.filename}) "
                f"| {step.verdict}{''.join(f' · {tag}' for tag in step.tags)} |"
            )
            previous = step
        index.append("")
    path = directory / "index.md"
    path.write_text("\n".join(index))
    # the same steps as HTML pages, with their diagrams drawn, for a browser: RUN_DIR/report/
    try:
        from tools.ward_stack_report import write_report
    except ImportError:  # run as a script from tools/
        from ward_stack_report import write_report
    write_report(run_dir)
    return path


def tested_step(run_dir: Path) -> Step | None:
    """The step a test run checked (`ward_stack.py --target`): its one step that is not setup,
    or None when the run has none -- its setup failed, or it never got that far."""
    timeline = run_dir / "full.log"
    if not timeline.is_file():
        return None
    steps, _ = split_steps(read_records(timeline))
    tested = [s for s in steps if not s.setup]
    return tested[-1] if tested else None


# The sessions a run's tests come from: the WM's, and the MVP's (`ward_stack.py --mvp`).
SESSIONS = {1: "the WM session", 2: "MVP build, no WARD Manager"}


def write_tests_index(root: Path, tests: list[tuple[int, int, Path, str]]) -> Path:
    """`ROOT/steps/`: one test per step, each run on a fresh stack in its own directory --
    `tests` are (session, step number, run directory, what went wrong or "") -- with each
    test's step file and diagram, and `index.md` over them all, session by session. A test that
    checked nothing (its setup failed, it timed out) is listed FAILED with the reason."""
    directory = root / "steps"
    directory.mkdir(exist_ok=True)
    index = [
        "# WARD stack: one test per step",
        "",
        f"Run directory: `{root}`. Every step is a test of its own: the stack starts fresh -- "
        "new emulators, new wardd stores, a new WM and relay -- runs a short setup, only what "
        "the step's section stands on (the session's first steps, the section's preparations, "
        "and its steps before this one), and checks that one step (`tests/<NN>/`, the MVP's `tests/mvp-<NN>/`). Each "
        "step's file says what it tests, its setup, the messages of the setup and of the test, "
        "and the verdict.",
        "",
        LEGEND,
        "",
    ]
    for session in sorted({t[0] for t in tests}):
        rows, checked, problems = [], [], 0
        for _, number, run_dir, problem in (t for t in tests if t[0] == session):
            step = tested_step(run_dir)
            if step is None or step.number != number:
                problems += 1
                rows.append(
                    f"| {number} | | {_cell(problem or 'the test checked nothing')} "
                    f"(run: `{run_dir.name}`) | FAILED |"
                )
                continue
            checked.append(step)
            (directory / step.filename).write_text(render(step, None))
            (directory / step.diagram_filename).write_text(render_diagram(step, None))
            rows.append(
                f"| {step.number} | {step.section} | [{_cell(step.label)}]({step.filename}) "
                f"| {step.verdict}{''.join(f' · {tag}' for tag in step.tags)} |"
            )
        failed = problems + sum(s.verdict == "FAILED" for s in checked)
        index += [
            f"## Session {session}: {'all steps passed' if not failed else f'{failed} FAILED'}",
            "",
            f"{SESSIONS.get(session, '')}: "
            + _counts(checked)
            + (f" {problems} test(s) checked nothing." if problems else ""),
            "",
            "| # | Section | Step | Result |",
            "| --- | --- | --- | --- |",
            *rows,
            "",
        ]
    path = directory / "index.md"
    path.write_text("\n".join(index))
    return path


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    index = write_step_logs(Path(sys.argv[1]))
    if index is None:
        print("No steps: the run has no full.log, or the adapter recorded no step yet.")
        return 1
    print(f"Step logs: {index}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
