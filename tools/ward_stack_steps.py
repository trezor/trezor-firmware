#!/usr/bin/env python3
"""Per-step logs of a `tools/ward_stack.py` run: one Markdown file per adapter step.

    tools/ward_stack_steps.py RUN_DIR

Each file says what the step tests, then lays out every message the components logged while it
ran -- ONE ROW PER MESSAGE, in time order, ONE COLUMN PER COMPONENT -- and ends with the verdict:
what the stack CAUGHT (a component refused something: an attack, a stale session, a missing WM)
and what PASSED (the adapter's check, with what it saw). Its last section links the step's
PROTOCOL FLOW, `<step>.diagram.md`: the same messages as a Mermaid sequence diagram.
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
from dataclasses import dataclass, field
from datetime import datetime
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
        "build that head (behind), and device 2 must not sync to it. Once storage is added, "
        "device 1's wardd sends the waiting records again and device 2 catches up."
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
    "the WM restored from a backup, rolled forward": (
        "The WM's state is replaced by a backup taken at change #10, three changes behind the "
        "chain. Device 1 must notice during its sync, ask the user, sign the missing changes "
        "again (roll-forward) and show when the WM last confirmed them; the WM, the replica and "
        "the device then agree."
    ),
}


@dataclass(frozen=True)
class About:
    """What a step tests. `refusal`: the step passes when a component REFUSES something."""

    text: str
    refusal: bool = False


def _key(label: str) -> str:
    """Labels carry counters and dates; explanations are looked up with every number as `#`."""
    return re.sub(r"\d+", "#", label)


_STEPS = {
    "store opened": About(
        "The adapter opens the wallet's WARD store through wardd. Over THP it first pairs by code "
        "entry and gets a credential, which the device asks for before it derives the Evolu "
        "identity; the device's Evolu node owns wardd's persistent replica, which wardd opens "
        "and connects to the relay. The device shows the pairing, Suite Sync and WARD access "
        "prompts."
    ),
    "the relay admits the wallet: storage at its Quota Manager": About(
        "The relay admits an owner only while its Quota Manager holds storage for it. The adapter "
        "gives the wallet's owner storage (the QM's test control), and wardd starts replicating "
        "once it sees it."
    ),
    "the wallet's storage at the relay is used up": About(
        "The adapter sets the owner's limit to 1 byte at the Quota Manager: from now on the relay "
        "refuses every new record of this wallet."
    ),
    "device 1 wrote #14 and the WM accepted it": About(
        "Device 1 writes late1 = while_full. wardd publishes it once the WM accepts it, whatever "
        "the relay does: the WM's head moves to the new counter."
    ),
    "the relay refused device 1's records: wardd 1 holds them, waiting": About(
        "The relay refuses the transition and its attestation for lack of storage. Device 1's "
        "wardd keeps them in its own store and reports quota_full, with records waiting."
    ),
    "device 2's wardd cannot build the WM's head #14 from the relay: behind": About(
        "Device 2's wardd asks the WM for its head, which is one counter above anything the "
        "relay gave it. It must say it cannot build that head (behind) and keep its replica at "
        "the last head it can build, not jump to one it cannot prove."
    ),
    "device 2 cannot sync to a head its wardd cannot build": About(
        "Device 2 asks to sync. Its wardd hands the device the WM's attestation of the new head, "
        "which is genuine, but holds no transition into it, so it cannot give the device the link "
        "to verify: wardd refuses the sync ('does not hold the link into the WM head') rather "
        "than serve a head it cannot prove.",
        refusal=True,
    ),
    "storage added: wardd 1 sent the waiting records again": About(
        "The owner's storage is restored. On its next status, device 1's wardd sees more storage "
        "than when the relay refused it and starts a full synchronization, which carries the "
        "waiting records: nothing is left waiting."
    ),
    "device 2's wardd received the missing transition: no longer behind": About(
        "The missing transition and its attestation reach device 2's wardd through the relay: "
        "its replica builds the WM's head and is no longer behind."
    ),
    "device 2 synced to #14": About(
        "Device 2 syncs to the WM's head, now that its wardd can prove it."
    ),
    "device 2 reads the entry written while the relay was full": About(
        "Device 2 reads late1 = while_full, proven against the head it just synced to, with no "
        "warning."
    ),
    "device 2's wardd offers #14, the newest head it can build, as a recovery target": About(
        "wardd lists the earlier heads it can serve with a kept WM attestation. With the WM's "
        "head out of reach, the newest is the head its replica already holds."
    ),
    "device 2 rolled back to #14: the WM accepted #16 with its root": About(
        "Device 2 confirms the rollback on screen (WardRollback): a revert transition from the "
        "WM's head to the next counter with the target's root, checked against the WM's kept "
        "attestation of the target. The WM accepts it as its new head."
    ),
    "device 1's wardd cannot build the rollback #16 yet: behind": About(
        "The relay refuses device 2's rollback records as well, so device 1's wardd, which holds "
        "the late transition, cannot build the WM's new head either."
    ),
    "storage added: both wardds sent their waiting records": About(
        "Storage is restored: each wardd, on its next status, starts a full synchronization that "
        "carries its waiting records -- device 1's late transition, device 2's rollback."
    ),
    "both replicas build #16 with #14's root: the late #15 arrived reverted": About(
        "Both replicas now hold the late transition AND the rollback after it, and must build "
        "the WM's head: the rollback's counter, with the target's root."
    ),
    "device 1 adopted the rollback, which undoes its own #15": About(
        "Device 1 holds the head it wrote, which the rollback reverts. Its sync must adopt the "
        "rollback: the WM's head, with the target's root."
    ),
    "device 1 reads late2 as not found: rolled back": About(
        "The entry device 1 wrote in the reverted transition is gone: the device proves its "
        "absence against the rolled-back root."
    ),
    "device 2 still reads late1, written before the rollback target": About(
        "The rollback restores the target's state, not an older one: late1, written before the "
        "target, is still there."
    ),
    "synced with the WM": About(
        "The device syncs: wardd fetches the WM's attested head and the device reconciles its "
        "stored head with it. Passes when the device reports a counter."
    ),
    "entry written and adopted": About(
        "The device authorises a new entry (addr1 = label_one) on screen. wardd stores and "
        "publishes the transition, the WM accepts and attests it, and the device adopts the new "
        "head: the counter moves by one."
    ),
    "entry read back on screen": About(
        "wardd answers a read of addr1 with a Merkle proof from its replica; the device verifies "
        "it against its root and shows the value. Passes when label_one is on the screen."
    ),
    "the WM attested this session's head: no freshness warning": About(
        "The same read shows no 'Manager-signed date' warning: the WM attested the head in this "
        "session, so the value is proven current."
    ),
    "pointer written and adopted": About(
        "A pointer (alias -> addr1) is written like any entry: the counter moves by one."
    ),
    "pointer read follows one hop to the target's value": About(
        "Reading alias shows the pointer and its target's value, resolved by the device in one "
        "hop and proven against the root."
    ),
    "entry updated and adopted": About(
        "addr1 changes to label_two; the screen shows the value it replaces and the new one."
    ),
    "pointer sees the update": About(
        "Reading alias now shows label_two: a pointer resolves to its target's current value."
    ),
    "three queued changes flushed as one batch": About(
        "Three changes are queued on the device, then flushed: they must land as ONE transition, "
        "published once, that moves the counter by three."
    ),
    "entry deleted and adopted": About(
        "addr1 is deleted on screen; the counter moves by one."
    ),
    "pointer to a deleted entry reads as not found": About(
        "Reading alias shows 'Entry not found': the device verified a proof that the target is "
        "absent from the tree."
    ),
    "replica and WM agree": About(
        "wardd's status: its replica's head and root equal the WM's attested head, and it is "
        "not behind."
    ),
    "WM taken down": About("The stack stops the WM process (its terminal says so)."),
    "WM back up": About("The stack starts the WM again."),
    "wardd reports the WM unavailable": About(
        "With the WM down, wardd's status reports wmAvailable=false."
    ),
    "sync without the WM fails": About(
        "A new session holds no attested head, and only the WM can give it one: wardd must "
        "refuse the sync with wm_unavailable rather than make a head up.",
        refusal=True,
    ),
    "read proves against the last adopted head, with the warning": About(
        "Without a sync, a read still proves against the head the device adopted last, and the "
        "screen carries the 'Manager-signed date' warning: later changes and reverts may be "
        "missing."
    ),
    "wardd answered": About(
        "Recorded only when wardd refused a call the adapter did not expect to fail; its error "
        "is the detail."
    ),
    "the session ran": About(
        "Recorded only when the session stopped on an exception the adapter did not expect; the "
        "exception is the detail."
    ),
    "second device started: its own wardd and emulator": About(
        "The adapter asks the stack to start device 2: its own emulator, seeded with the same "
        "wallet, and its own wardd with its own Evolu replica."
    ),
    "device 2's wardd filled its replica from the relay, without the WM": About(
        "Device 2's wardd has never seen this wallet: it must fill its replica from the Evolu "
        "relay alone, the WM being down, up to the head device 1 left."
    ),
    "device 2 caught up without the WM": About(
        "Device 2 follows the wallet's own signed chain up to the replica's head, without the WM "
        "(catch-up). The head holds for this session only: persisted is false."
    ),
    "device 2 reads what it caught up to, under the warning": About(
        "Device 2 reads q0 at the head it caught up to; the screen carries the warning, dated "
        "by the WM's last attestation."
    ),
    "both devices queued contact1 and contact2 offline, with different values": About(
        "Both devices queue contact1 and contact2 offline with different values: the same entry "
        "keys (wallet, domain, identifier), so the second to publish meets a conflict."
    ),
    "device 1 flushed its queue: one transition with both contacts": About(
        "Device 1 syncs and flushes first: both queued contacts land as one transition."
    ),
    "the WM accepted it": About("The WM's attested head is device 1's new head."),
    "the relay stored it (Evolu)": About(
        "The Evolu relay logged storing new rows: the change is replicated, not only held by "
        "device 1's wardd."
    ),
    "device 2's wardd received device 1's transition from the relay": About(
        "Device 2's wardd picks device 1's transition up from the relay, together with the WM's "
        "attestation of it."
    ),
    "device 2 synced to the WM head": About(
        "Device 2 syncs to the WM's head by verifying the chain of transitions from its own."
    ),
    "device 2 was shown both conflicts": About(
        "Flushing its queue, device 2 finds that both queued changes conflict with published "
        "ones and shows each: the published value, its own, and the choice between them."
    ),
    "contact1 resolved KEEP ORIGINAL, contact2 KEEP NEW: one transition": About(
        "The adapter keeps the published value of contact1 and device 2's own value of "
        "contact2; the resolution lands as one transition."
    ),
    "device 2 reads contact1 = alice_from_A (original kept)": About(
        "Device 2 reads contact1: the published value it chose to keep."
    ),
    "device 2 reads contact2 = bob_from_B (new kept)": About(
        "Device 2 reads contact2: its own queued value, which it chose to publish."
    ),
    "device 2's queued contact1 became an offline copy of the original": About(
        "Device 2's offline queue now holds contact1 as a copy of the kept published value, "
        "with nothing pending."
    ),
    "device 1 reads contact1 = alice_from_A": About(
        "Device 1 syncs and reads contact1: it sees device 2's resolution."
    ),
    "device 1 reads contact2 = bob_from_B, fresh": About(
        "Device 1 reads contact2 = bob_from_B without a warning: the WM attested that head."
    ),
    "both wardd replicas and the WM agree": About(
        "Both replicas and the WM hold the same head and root. The adapter also backs up the "
        "WM's state here; the last section restores it."
    ),
    "device 1 progressed: contact3 written": About(
        "Device 1 writes contact3 with the WM up: the counter moves by one."
    ),
    "device 2's wardd received it from the relay": About(
        "With the WM down, device 2's wardd still receives the new transition and its "
        "attestation from the relay."
    ),
    "device 2 caught up #10 -> #11 without the WM": About(
        "Device 2 catches up one transition along the chain, without the WM, for this session "
        "only."
    ),
    "device 2 reads contact3, dated by the WM's last attestation": About(
        "The read shows carol_from_A under the warning dated by the WM's last attestation."
    ),
    "ADVERSARIAL: an older head (#7) is refused": About(
        "Device 2's hostile wardd offers a head older than the one the device holds, as a "
        "catch-up. The device must refuse it: accepting would roll the wallet back.",
        refusal=True,
    ),
    "ADVERSARIAL: a read": About(
        "The hostile wardd answers a read with a proof from the older tree. The device must "
        "refuse it: the proof does not match the root it trusts.",
        refusal=True,
    ),
    "a write from the session before the WM restart is refused": About(
        "Device 1 authorised a write in a session that synced before the WM restarted. The WM's "
        "sessions do not survive a restart, so it must refuse the write and wardd must report "
        "'no session ... sync first'.",
        refusal=True,
    ),
    "entry added: the root moved": About(
        "After a sync, an entry 'temp' is added: the counter moves and the root changes."
    ),
    "entry deleted: device 1 adopted the root from before the add": About(
        "Deleting 'temp' brings the root back to exactly its value before the add: the tree is "
        "a function of what it holds, not of its history."
    ),
    "device 2's replica rebuilt the same root from the relay": About(
        "Device 2's replica, rebuilt from the relay, reaches the same root."
    ),
    "WM restored from the backup at #10": About(
        "The WM is stopped, its state replaced by the backup taken at #10, and started again: "
        "wardd sees the WM at #10, behind the chain."
    ),
    "device 1 detected the restored WM during sync, and the user approved": About(
        "Syncing, device 1 finds the WM behind its own head and shows 'Restore WARD history': "
        "the WM's change, its own, and how many it will sign again. The adapter approves."
    ),
    "device 1 signed #10 -> #13 again; the WM accepted them": About(
        "The device signs the missing transitions again and the WM accepts them in order."
    ),
    "device 1 showed when the WM last confirmed the last restored change": About(
        "The final 'WARD history restored' screen shows when the WM last confirmed the last "
        "restored change."
    ),
    "the WM is back at #13, and the replica agrees": About(
        "The WM, the replica and the root are back at the head and the root from before the add."
    ),
    "device 1 adopted it: the next sync just reconciles": About(
        "One more sync is a plain reconcile at the same head: nothing is left to roll forward."
    ),
}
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
    for record in records:
        if record.source == "adapter":
            header = _HEADER.match(record.text)
            if header:
                title = header.group(1)
                if _RESULT.match(title):
                    results[session] = title
                    continue
                if title == "one session through wardd":
                    session += 1
                section = title
                continue
            step = _STEP.match(record.text)
            if step and session:
                label, _, detail = step.group(2).partition(" -- ")
                window.append(record)
                number = sum(s.session == session for s in steps) + 1
                steps.append(
                    Step(
                        session,
                        number,
                        section,
                        step.group(1) == "ok",
                        label,
                        detail,
                        window,
                    )
                )
                window = []
                continue
        window.append(record)
    _plug(steps)
    return steps, results


def _plug(steps: list[Step]) -> None:
    """Carry which host each Trezor is plugged into from step to step: a session's devices start
    at home (device 1 in host 1, device 2 in host 2), and `flow` moves one when another host's
    wardd talks to it."""
    plugged: dict[str, str] = {}
    session = 0
    for step in steps:
        if step.session != session:
            session, plugged = step.session, dict(_HOME)
        step.plugged = dict(plugged)
        flow(step, plugged)


def _cell(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace("|", "\\|") or " "


def _time(record: Record) -> str:
    return record.time.strftime("%H:%M:%S.") + f"{record.time.microsecond // 1000:03}"


def render(step: Step, previous: Step | None) -> str:
    about = step.about
    lines = [
        f"# Step {step.number}: {step.label}",
        "",
        f"Session {step.session} · section *{step.section}* · **{step.verdict}**",
        "",
        "## What is tested",
        "",
        f"**This section.** {SECTIONS.get(step.section, '(no description of this section)')}",
        "",
        f"**This step.** {about.text if about else '(no description of this step)'}",
        "",
        "## Messages",
        "",
    ]
    own = [r for r in step.records if r.source != "adapter"]
    if not own and previous is not None:
        lines += [
            "No component logged anything during this step: it checks the exchange recorded in "
            f"[step {previous.number}]({previous.filename}).",
            "",
        ]
    shown = [c for c in COMPONENTS if any(r.source == c for r in step.records)]
    silent = [COMPONENTS[c] for c in COMPONENTS if c not in shown]
    if step.records:
        first, last = step.records[0], step.records[-1]
        lines += [
            f"{len(step.records)} message{'s' if len(step.records) != 1 else ''}, "
            f"{_time(first)} to {_time(last)} UTC. One row per "
            "message, one column per component"
            + (f"; silent: {', '.join(silent)}." if silent else "."),
            "",
            "| Time (UTC) | " + " | ".join(COMPONENTS[c] for c in shown) + " |",
            "| --- |" + " --- |" * len(shown),
        ]
        for record in step.records:
            cells = [_cell(record.text) if c == record.source else " " for c in shown]
            lines.append(f"| {_time(record)} | " + " | ".join(cells) + " |")
        lines.append("")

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
        "## Protocol flow",
        "",
        f"[The messages of this step as a sequence diagram (Mermaid)]({step.diagram_filename})",
        "",
    ]
    return "\n".join(lines)


# ---- protocol flow ---------------------------------------------------------------------------

# The diagram's participants, left to right. The adapter is drawn as the host it acts for:
# `host1`/`host2` are Suite/Connect of that host, boxed with the host's wardd.
_PARTICIPANTS = {
    "host1": ("H1", "Suite/Connect (host 1)"),
    "wardd": ("W1", WARDD_1),
    "emulator": ("T1", "Trezor (device 1)"),
    "wm": ("M", "WARD Manager"),
    "relay": ("R", "Evolu relay"),
    "emulator2": ("T2", "Trezor (device 2)"),
    "wardd2": ("W2", WARDD_2),
    "host2": ("H2", "Suite/Connect (host 2)"),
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
_W_RELAY = re.compile(r"^\[\d+\] #(\d+)\s+(->|<-)\s+(\w+)")
_W_REPLICA = re.compile(r"^(rebuild|replica):")
_M_ADVANCE = re.compile(r"^\[advance\] ward=\S+ (#\d+ -> #\d+) (.*)$")
_M_OTHER = re.compile(r"^\[(enrol|attest)\] ward=\S+ (.*)$")
_R_TRAFFIC = re.compile(r"^\[(store|retrieve)\] message (#\d+) .*? (\d+B)")
_T_LINE = re.compile(r"^\d+\.\d+ (\S+) (INF|DBG|WRN|ERR) (.*)$")
_T_IN = re.compile(r"received message: (\w+)|expected type (\w+)")
_T_OUT = re.compile(r"write message: (\w+)")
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
    own device call."""
    devices: dict[tuple[str, str], str] = {}
    relayed: set[int] = set()
    # (wardd, call, message): sent, not yet received
    pending: list[tuple[str, str, str]] = []
    answering: dict[str, tuple[str, str]] = {}  # device -> the (wardd, call) it answers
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
                        continue
                    early.add(later[0])
                    match = (later[1].source, later[2].group(1), name)
                devices[(match[0], match[1])] = r.source
                answering[r.source] = (match[0], match[1])
                relayed.add(index)
            elif outbound and r.source in answering:
                relayed.add(index)
    return devices, relayed


def flow(step: Step, plugged: dict[str, str] | None = None) -> list[Arrow]:
    """The step's messages as diagram rows.

    The adapter is drawn as the host it acts for: Suite/Connect of host N calls host N's wardd.
    wardd logs both ends of every call it serves and every device message it relays, drawn
    between wardd and the device that received them (`_relayed`); that device's own lines for
    the same messages are left out, and the device is now plugged into wardd's host. Other
    device lines are the host the device is plugged into driving its own device call (a write
    or a read, with wardd serving the entries). The WM and the relay do not log who asked: their
    traffic is drawn to the wardd that called last. `plugged` (default: as the step starts) is
    updated as the step moves a device."""
    out: list[Arrow] = []
    plugged = dict(step.plugged or _HOME) if plugged is None else plugged
    devices, relayed = _relayed(step)
    methods: dict[tuple[str, str], str] = {}
    last_wardd = "wardd"
    for index, r in enumerate(step.records):
        src, text = r.source, r.text
        if src in ("wardd", "wardd2"):
            relay = _W_RELAY.match(text)
            call = _W_CALL.match(text)
            if relay:
                number, arrow, name = relay.groups()
                # unmatched (a device line the emulator log left out): the device in this host
                device = devices.get((src, number)) or next(
                    (d for d, h in plugged.items() if h == _HOST_OF[src]),
                    _DEVICE_OF[src],
                )
                plugged[device] = _HOST_OF[src]
                if methods.get((src, number)) == "openStore":
                    name = _LOOKUP.get(name, name)
                if arrow == "->":
                    out.append(Arrow(src, "->>", device, name))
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
            elif _W_REPLICA.match(text):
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
                out.append(Arrow(src, "note", src, body))
        elif src == "wm":
            advance, other = _M_ADVANCE.match(text), _M_OTHER.match(text)
            if advance:
                change, outcome = advance.groups()
                out.append(Arrow(last_wardd, "->>", "wm", f"advance {change}"))
                refused = "REFUSED" in outcome
                out.append(
                    Arrow("wm", "--x" if refused else "-->>", last_wardd, outcome)
                )
            elif other and other.group(1) == "enrol":
                out.append(Arrow(last_wardd, "->>", "wm", "enrol"))
                out.append(Arrow("wm", "-->>", last_wardd, other.group(2)))
            elif other:
                out.append(Arrow("wm", "-->>", last_wardd, f"attest {other.group(2)}"))
            else:
                out.append(Arrow("wm", "note", "wm", text))
        elif src == "relay":
            traffic = _R_TRAFFIC.match(text)
            if traffic is None:
                out.append(Arrow("relay", "note", "relay", text))
                continue
            kind, number, size = traffic.groups()
            sender, receiver = (
                (last_wardd, "relay") if kind == "store" else ("relay", last_wardd)
            )
            prev = out[-1] if out else None
            if prev and prev.arrow == "batch" and prev.kind == kind:
                prev.count += 1
            else:
                first = f"{number} ({size})"
                out.append(Arrow(sender, "batch", receiver, first, kind=kind))
        elif src == "adapter":
            match = _STEP.match(text)
            if match:
                label = match.group(2).partition(" -- ")[0]
                host = _HOST_OF[last_wardd]
                out.append(Arrow(host, "note", host, f"{match.group(1)}: {label}"))
    return out


def render_diagram(step: Step, previous: Step | None) -> str:
    rows = []
    arrows = flow(step)
    for row in arrows:
        a, b = _PARTICIPANTS[row.sender][0], _PARTICIPANTS[row.receiver][0]
        more = row.count - 1
        if row.arrow == "note":
            rows.append(f"    Note over {a}: {_mermaid(row.text)}")
        elif row.arrow == "replica":
            lines_more = f" (+{more} lines)" if more else ""
            rows.append(f"    Note over {a}: {_mermaid(row.text, 70)}{lines_more}")
        elif row.arrow == "batch":
            label = f"{row.kind} message {row.text}" + (
                f" and {more} more" if more else ""
            )
            rows.append(f"    {a}->>{b}: {_mermaid(label)}")
        else:
            rows.append(f"    {a}{row.arrow}{b}: {_mermaid(row.text)}")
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
        f"# Step {step.number}: {step.label} (protocol flow)",
        "",
        f"Back to the [step log]({step.filename}).",
        "",
        "Drawn from the step's messages in `full.log`. The stack simulates two hosts, each "
        "Suite with Connect and wardd integrated in it (a box); one adapter process plays "
        "Suite/Connect of both, drawn as the host it acts for. A Trezor is plugged into one "
        "host at a time, and the adapter can plug either Trezor into either host. wardd asks "
        "the device what it needs -- the wallet's `ward_id` when it opens a store, every sync "
        "and flush message -- through Connect's connection to the device (drawn between wardd "
        "and the Trezor); for a write or a read the host drives its own device call and wardd "
        "serves the entries. The WM and the relay do not log who called them: their traffic is "
        "drawn to the wardd that called last. The emulator logs WARD messages only, unless the "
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
        "PASSED: the check held. CAUGHT: the step attempts something the stack must refuse, and "
        "it did. FAILED: the check did not hold.",
        "",
    ]
    previous: Step | None = None
    for session in sorted({s.session for s in steps}):
        mine = [s for s in steps if s.session == session]
        counts = {
            v: sum(s.verdict == v for s in mine) for v in ("PASSED", "CAUGHT", "FAILED")
        }
        index += [
            f"## Session {session}: {results.get(session, 'did not finish')}",
            "",
            ", ".join(f"{n} {v.lower()}" for v, n in counts.items() if n) + ".",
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
                f"| {step.verdict} |"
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
