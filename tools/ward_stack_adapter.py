#!/usr/bin/env python3
"""The WARD ADAPTER of `tools/ward_stack.py`: one WARD session through wardd, step by step.

    ward_stack_adapter.py --port 37744 --wardd ~/.trezor-ward/wardd.sock --token-file F

It stands in for Suite with Connect, running the WARD app, of BOTH HOSTS the stack simulates: each
host is that and its own wardd, and a Trezor is plugged into one host at a time (either Trezor
into either host). Like Connect, it lets wardd ask the device what it needs -- the wallet's
`ward_id` when it opens a store, every sync and flush message -- and drives its own device call
only for a write or a read, with wardd serving the entries. Every write goes through the device
and is stored and published by wardd
(`WarddProvider.apply_result`); the device adopts the new head on the next sync. Every read
is a pull the device verifies against its root, served by wardd from its Evolu replica. Screens are
confirmed over the emulator's debuglink (wire port + 1), and what each one showed is kept, so a
read is checked on the screen it produced rather than on its acknowledgement alone.

Arc: sync -> write an entry -> read it, fresh: no warning -> point an alias at it -> read the
alias -> update the entry -> read the alias again -> queue three changes and flush them as one
batch -> delete the entry -> read the alias as "not found" -> replica and WM agree -> TAKE THE WM
DOWN -> a new session cannot sync (wm_unavailable) and reads its last head under the
"Manager-signed date" warning -> START A SECOND DEVICE of the same wallet, with its own wardd,
whose replica fills from the relay -> the second device CATCHES UP WITHOUT THE WM (session only,
warned) -> both devices queue different values for the same two contacts -> bring the WM back ->
the first device syncs and flushes: the relay stores it and the WM accepts it -> the second
device syncs and flushes: contact1 is resolved KEEP ORIGINAL, contact2 KEEP NEW -> both devices
read the same resolved values -> the first device progresses -> WM DOWN -> the second device
catches up to it without the WM -> serving the second device a root OLDER than it stored is
refused, as a head and as a read -> after the WM restarted, a write from the session before is
refused -> an entry added and then deleted leaves exactly the root from before the add, on the
device and in both replicas -> THE WM IS RESTORED FROM A BACKUP taken three changes back -> the
first device detects it during its sync, the user approves, the device signs the changes since
again (roll-forward) and shows when the WM last confirmed the last of them -> the WM is back at
the head, and the next sync just adopts it -> THE RELAY MISSES A TRANSITION: the wallet's
storage at the relay's Quota Manager is used up, so the relay refuses device 1's next transition
while the WM accepts it -> device 2's wardd sees the WM's head but cannot build it from the relay
(behind), and refuses to sync device 2 to it -> storage is added, device 1's wardd re-sends the
waiting records, and device 2 syncs and reads the entry -> A ROLLBACK BEFORE THE LOCAL REPLICA
CATCHES UP: the relay misses device 1's next transition again, device 2 rolls the wallet back to
the newest head its wardd can build, and device 1 adopts the rollback that undoes its change once
the records arrive -> GAP: device 1 STRANDED on a branch device 2 rolled back, with the records
split between the two wardds: every way forward is refused until they meet -> STICKY POLICIES:
device 1 registers a wallet policy, its next flush backs it up, device 2 restores it on its
user's confirmation and reads it offline -> KEY EXPORT: device 1 releases one application's
content key, and a host opens that application's values, and no other's, from the stored bytes
-> GAP (REVISIT): device 1 queues changes, device 2 reverts the wallet, and device 1's flush
publishes them over the revert without the conflict question.

The relay runs with its development Quota Manager (`WARD_QM_URL`), as Suite Sync does: the
adapter gives the wallet's owner storage once the store is open, and takes it away and back with
the QM's test control (`/dev/owner-limit`).

Counters are relative to the head the session starts at, so the arc can be rerun on the same
device. The WM steps need the stack's run directory (`WARD_STACK_RUN_DIR`) and are skipped
without it.

Exits 0 when every step passed; prints one line per step either way, and `device N: new session`
whenever it opens a new session on a device (`new_session`): the device's sync round lives in it.

ONE STEP AS A TEST (`--target N`, or `WARD_STACK_TARGET`): step N is the test's one check, after
which the session stops, and what runs before it is SETUP -- logged `setup ok|FAIL <label>`, and
a failed one ends the test. The setup is only what step N's section stands on (`wm_session`):
the session's first steps (`bootstrap`), the section's PREPARATIONS (`Section.enter`, logged
`prep ok|FAIL <label>`, unnumbered), which rebuild in a few actions what the sections before it
leave behind, and the section's own steps before N. Steps keep the session's numbers. Run on a
fresh stack, it tests that step on its own: `tools/ward_stack_test.py` does that for every step.
A target past the last step says so. A full session checks the section table against the steps
it takes.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
import typing as t
import urllib.request
from pathlib import Path


def _import_paths() -> None:
    root = os.environ.get("TREZOR_FIRMWARE")
    root = root or str(Path(__file__).resolve().parents[1])
    sys.path.insert(0, str(Path(root) / "python" / "src"))


_import_paths()

from trezorlib import (  # noqa: E402
    evolu,
    exceptions,
    ward,
    ward_adversarial,
    ward_relay,
)
from trezorlib.debuglink import DebugLink, LayoutType  # noqa: E402
from trezorlib.transport.udp import UdpTransport  # noqa: E402

if t.TYPE_CHECKING:
    from trezorlib.client import Session, TrezorClient

APP_ID = "stack_app"
# the freshness warning without the WM, as `Screens.take` squashes it: dated by the WM's timestamp
# for the head the read proves against ("Manager-signed date: <date> UTC. Later changes and reverts
# may be missing.")
WARNING = "manager-signeddate"


# what the wallet's owner may store at the relay; far above a WARD replica, as the stack's relay
# admitted any owner up to 16 MiB before it ran with a Quota Manager
STORAGE = 16 * 1024 * 1024


def owner_limit(owner: str, limit: int | None) -> None:
    """Set the wallet owner's storage at the relay's Quota Manager (its test control)."""
    request = urllib.request.Request(
        f"{os.environ['WARD_QM_URL']}/dev/owner-limit",
        data=json.dumps({"ownerId": owner, "limit": limit}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read()


def wait_status(
    client: ward_relay.WarddClient, done: t.Callable[[dict], bool], timeout: float = 30
) -> dict:
    """Poll a wardd's status until `done` holds (or time runs out); the last status."""
    deadline = time.monotonic() + timeout
    st = ward_relay.status(client)
    while time.monotonic() < deadline and not done(st):
        time.sleep(1)
        st = ward_relay.status(client)
    return st


def replication(st: dict) -> dict:
    return st.get("replication") or {}


def switch_wm(run_dir: Path, down: bool, timeout: float = 60) -> bool:
    """Ask the stack to take the WM down (or bring it back) and wait until it has."""
    request = run_dir / "wm.down"
    if down:
        request.touch()
    else:
        request.unlink(missing_ok=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if (run_dir / "wm.stopped").exists() == down:
            return True
        time.sleep(0.2)
    return False


def connect(
    app_name: str,
    port: int,
    debug: DebugLink,
    button_callback: t.Callable[[t.Any], None] | None,
    identity: Path | None = None,
) -> tuple["TrezorClient", bytes | None]:
    """A client on the emulator at `port`, and the THP credential Evolu asks for.

    Over codec v1 (T3T1) there is no pairing and no credential. Over THP (T3W1) the adapter pairs
    by code entry, reading the code over debuglink as the THP device tests do, and asks for a
    credential: `EvoluGetDelegatedIdentityKey` requires one bound to this channel's host key.
    Skip-pairing, which `get_default_client` takes on a debug build, gives no credential.

    `identity` keeps that host key and credential (a file in the run directory). The WARD app
    role belongs to ONE host key, so a rerun of the session, or `ward_shell`, must present the
    key that took it: with the file present the channel opens with the saved credential, as the
    same host, and nothing is paired again."""
    from trezorlib.client import AppManifest, get_client
    from trezorlib.thp.client import TrezorClientThp
    from trezorlib.thp.credentials import StaticCredential
    from trezorlib.thp.pairing import CodeEntry

    saved = None
    if identity is not None and identity.exists():
        fields = json.loads(identity.read_text())
        saved = StaticCredential(**{k: bytes.fromhex(v) for k, v in fields.items()})
    client = get_client(
        AppManifest(
            app_name=app_name,
            button_callback=button_callback,
            credentials=[saved] if saved else (),
        ),
        UdpTransport(f"127.0.0.1:{port}"),
    )
    # the debuglink pages by layout (`Screens._next_page`), which it knows from the model
    debug.model = client.model
    if not isinstance(client, TrezorClientThp):
        return client, None
    pairing = client.pairing
    client.connect()
    if saved is not None and pairing.is_paired():
        return client, saved.credential
    if not pairing.is_paired():
        method = CodeEntry(pairing)
        info = debug.pairing_info(
            thp_channel_id=client.channel.channel_id.to_bytes(2, "big")
        )
        if info.code_entry_code is None:
            raise RuntimeError("debuglink did not report the THP pairing code")
        method.send_code(f"{info.code_entry_code:06}")
    credential = pairing.request_credential()
    pairing.finish()
    if identity is not None:
        identity.write_text(
            json.dumps(
                {
                    "trezor_pubkey": credential.trezor_pubkey.hex(),
                    "host_privkey": credential.host_privkey.hex(),
                    "credential": credential.credential.hex(),
                }
            )
        )
        identity.chmod(0o600)
    return client, credential.credential


def new_session(client: "TrezorClient", device: int) -> "Session":
    """A new session on device 1 or 2. The device's sync round, and the head it attested or
    caught up to for the session, live in the session: the adapter says it opened one, so the
    step logs start that device's session afresh (`ward_stack_steps.flow`)."""
    print(f"  device {device}: new session", flush=True)
    return client.get_session(passphrase="")


def identity_file(device: int) -> Path | None:
    """Where the THP identity of the stack's device 1 or 2 is kept (`connect`)."""
    run_dir = os.environ.get("WARD_STACK_RUN_DIR")
    return Path(run_dir) / f"thp-device{device}.json" if run_dir else None


def evolu_node(session: "Session", thp_credential: bytes | None = None) -> bytes:
    """The device's Evolu node, which owns wardd's persistent replica. `EvoluGetNode` wants a
    proof of the delegated identity: its key, from the device, signs the request header (as the
    Evolu device tests do). Over THP the key needs the channel's credential (`connect`)."""
    from hashlib import sha256

    from ecdsa import NIST256p, SigningKey

    from trezorlib.tools import compact_size

    key = evolu.get_delegated_identity_key(
        session, thp_credential=thp_credential
    ).private_key
    header = b"EvoluGetNode"
    digest = sha256(compact_size(len(header)) + header).digest()
    proof = SigningKey.from_string(key, curve=NIST256p).sign_digest(digest)
    return evolu.get_node(session, proof=proof, node_rotation_index=0)


class Screens:
    """Confirms every screen over debuglink and keeps what it showed.

    `answers` declines chosen screens: a list of yes/no per ButtonRequest name, used in order;
    every other screen is confirmed.
    """

    def __init__(self, debug: DebugLink, delay: float) -> None:
        self.debug = debug
        self.delay = delay
        self.seen: list[str] = []
        self.answers: dict[str, list[bool]] = {}

    def _read(self) -> tuple[str, str]:
        layout = self.debug.read_layout()
        return layout.title(), layout.text_content()

    def _page(self) -> tuple[str, str]:
        try:
            return self._read()
        except Exception as e:  # a screen we cannot read is still confirmed
            return "", f"<unreadable: {e}>"

    def _next_page(self, current: tuple[str, str]) -> None:
        """Go to the next page, then wait until it has actually changed: with the display shown
        the next page animates in, and paging stays within one layout, so nothing else waits.
        Eckhart (T3W1) pages with the action bar's right button, the others by swiping up (as
        `DebugUI._paginate_and_confirm`); a swipe on Eckhart leaves page one up."""
        if (
            self.debug.model is not None
            and self.debug.layout_type is LayoutType.Eckhart
        ):
            self.debug.click(self.debug.screen_buttons.actionbar_right())
        else:
            self.debug.swipe_up()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                if self._read() != current:
                    return
            except Exception:
                return
            time.sleep(0.05)

    def __call__(self, br: object) -> None:
        # a long screen is several pages; read each before confirming the last. They are kept as
        # ONE screen -- the title once, the bodies run together -- because a page may break a
        # word ("Manager-sig" | "ned date" on Eckhart)
        pages = [self._page()]
        for _ in range((getattr(br, "pages", None) or 1) - 1):
            self._next_page(pages[-1])
            pages.append(self._page())
        self.seen.append(f"{pages[0][0]} {''.join(body for _, body in pages)}")
        if self.delay:
            time.sleep(self.delay)
        queued = self.answers.get(getattr(br, "name", None) or "")
        if queued and not queued.pop(0):
            self.debug.press_no()
        else:
            self.debug.press_yes()

    def take(self) -> str:
        shown, self.seen = " | ".join(self.seen), []
        return "".join(
            shown.split()
        )  # wrapped values gain spaces; compare without them


def wait_files(run_dir: Path, names: tuple[str, ...], timeout: float = 120) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all((run_dir / name).exists() for name in names):
            return True
        time.sleep(0.5)
    return False


def wait_replica(
    client: ward_relay.WarddClient, counter: int, timeout: float = 90
) -> dict:
    """Poll a wardd until its replica reaches `counter` and holds the WM's attestation of it (both
    fill from the relay, as separate rows): `catch_up` goes only as far as a kept attestation.
    A wardd without a WM (the MVP) has no attestation to wait for."""
    deadline = time.monotonic() + timeout
    st = ward_relay.status(client)
    while time.monotonic() < deadline and (
        st.get("counter") != counter
        or (not st.get("withoutWm") and st.get("attestedCounter") != counter)
    ):
        time.sleep(1)
        st = ward_relay.status(client)
    return st


def count_lines(path: Path, needle: str) -> int:
    try:
        return sum(needle in line for line in path.read_text().splitlines())
    except OSError:
        return 0


class _TargetReached(BaseException):
    """The target step has run: the test is over. A BaseException, so that no `except
    Exception` in a section takes it for a failure of its own."""


class _SetupFailed(BaseException):
    """A step before the target did not hold: the test cannot run."""


class _SessionDone(BaseException):
    """The MVP session ran instead of the main arc: nothing else to do."""


class Steps:
    """The session's steps, numbered as they run, and the test's target among them.

    `step` is a numbered step: a check, or -- before the target -- setup. `prep` is a setup action
    with no number: one of a test that started at its target's section (`Section.enter`), or one
    the session itself takes, such as taking the WM down -- it changes the stack, it checks
    nothing. `jump` makes the next step the given one."""

    def __init__(self, target: int) -> None:
        self.target = target
        self.failures = 0
        self.taken = 0
        self.reached = False

    def step(self, label: str, ok: bool, detail: str = "") -> None:
        self.taken += 1
        said = f"{label}{f' -- {detail}' if detail else ''}"
        if self.target and self.taken < self.target:
            print(f"  setup {'ok  ' if ok else 'FAIL'} {said}", flush=True)
            if not ok:
                self.failures += 1
                raise _SetupFailed
            return
        print(f"  {'ok  ' if ok else 'FAIL'} {said}", flush=True)
        if not ok:
            self.failures += 1
        if self.target and self.taken == self.target:
            self.reached = True
            raise _TargetReached

    def prep(self, label: str, ok: bool, detail: str = "") -> None:
        said = f"{label}{f' -- {detail}' if detail else ''}"
        print(f"  prep {'ok  ' if ok else 'FAIL'} {said}", flush=True)
        if not ok:
            self.failures += 1
            raise _SetupFailed

    def jump(self, number: int) -> None:
        print(f"== WARD stack: the setup continues at step {number}", flush=True)
        self.taken = number - 1

    def final(self, label: str, detail: str) -> None:
        """A failure the session ends on: as a step -- in a test, as the setup that failed or as
        the check -- with the test's own ending absorbed."""
        try:
            self.step(label, False, detail)
        except (_TargetReached, _SetupFailed):
            pass


class Ctx:
    """What the sections share: device 1 -- its client, the session the sections write and read
    with (`a`), its wardd -- device 2 once the stack started it, and what a section leaves for
    a later one: `base`, the counter the session's checks count from, the WM backup and the
    root from before the add."""

    def __init__(
        self,
        steps: Steps,
        args: argparse.Namespace,
        token: str,
        run_dir: Path | None,
        client: t.Any,
        credential: bytes | None,
        a: "Session",
        wardd_a: ward_relay.WarddClient,
        screens_a: Screens,
        exits: contextlib.ExitStack,
    ) -> None:
        self.steps = steps
        self.step = steps.step
        self.prep = steps.prep
        self.args = args
        self.token = token
        self.run_dir = run_dir
        self.client = client
        self.credential_a = credential
        self.a = a
        self.wardd_a = wardd_a
        self.provider_a = ward_relay.WarddProvider(wardd_a)
        self.screens_a = screens_a
        self.exits = exits
        self.base = 0
        self.client_b: t.Any = None
        self.credential_b: bytes | None = None
        self.wardd_b: ward_relay.WarddClient | None = None
        self.provider_b: ward_relay.WarddProvider | None = None
        self.screens_b: Screens | None = None
        self.root_before: str | None = None

    @property
    def wm_backup(self) -> Path:
        assert self.run_dir is not None
        return self.run_dir / "wm-backup.json"

    def write(self, call: t.Callable[[ward_relay.WarddProvider], t.Any]) -> int:
        result = call(self.provider_a)
        # wardd publishes and, given the session, syncs the device in the same call
        applied = self.provider_a.apply_result(result, self.a)
        synced = applied.get("synced") or ward_relay.sync(self.a, self.wardd_a)
        return synced["counter"]

    def read(self, identifier: bytes) -> str:
        ward.get_entry(self.a, APP_ID, identifier, self.provider_a)
        return self.screens_a.take()

    def start_device_2(self, report: t.Callable[..., None]) -> None:
        """Ask the stack for device 2 and host 2's wardd, and connect to both: as a step of the
        session, or as a test's preparation (`report`)."""
        assert self.run_dir is not None
        (self.run_dir / "second.ready").touch()
        report(
            "the stack starts device 2 and host 2's wardd",
            wait_files(self.run_dir, ("wardd2.ready", "emulator2.ready")),
        )
        port_b = int(os.environ.get("TREZOR_UDP_PORT2") or self.args.port + 8)
        debug_b = DebugLink(UdpTransport(f"127.0.0.1:{port_b + 1}"), auto_interact=True)
        self.exits.callback(debug_b.close)
        self.screens_b = Screens(debug_b, self.args.confirm_delay)
        self.client_b, self.credential_b = connect(
            "ward-stack-adapter-2", port_b, debug_b, self.screens_b, identity_file(2)
        )
        url_b = os.environ["WARDD2_SOCKET"]
        self.wardd_b = self.exits.enter_context(
            ward_relay.WarddClient(self.token, url_b)
        )
        self.provider_b = ward_relay.WarddProvider(self.wardd_b)


class Section(t.NamedTuple):
    """A section of the WM session: its title, how many steps it checks, the steps themselves,
    and how a test of one of them reaches its start from a fresh stack (None: only by running
    the sections before it). `first` is its first step's number in the session."""

    title: str
    count: int
    run: t.Callable[[Ctx], None]
    enter: t.Callable[[Ctx], None] | None
    first: int = 0


def wm_session(run_dir: bool, qm: bool) -> list[Section]:
    """The WM session's sections, in order, with each one's first step: what runs depends on
    whether the stack gave a run directory (the WM steps) and a Quota Manager (the relay
    steps). A full session checks these counts against the steps it took (`main`)."""
    sections = [Section("one session through wardd", 14 if qm else 13, main_arc, None)]
    if run_dir:
        sections += [
            Section("the same device with the WM down", 3, wm_down, enter_wm_down),
            Section(
                "a second device, and conflicting changes queued offline",
                17,
                conflicts,
                enter_conflicts,
            ),
            Section(
                "device 1 moves on; device 2 without the WM",
                4,
                moves_on,
                enter_moves_on,
            ),
            Section(
                "adversarial tests (wardd serves an older state)",
                2,
                adversarial,
                enter_adversarial,
            ),
            Section("add an entry, then delete it", 4, add_delete, enter_add_delete),
            Section(
                "the WM restored from a backup, rolled forward",
                6,
                wm_restored,
                enter_wm_restored,
            ),
        ]
        if qm:
            sections += [
                Section(
                    "the relay is missing a transition",
                    8,
                    lambda c: missing_transition(
                        c.step,
                        c.prep,
                        c.a,
                        c.wardd_a,
                        c.provider_a,
                        c.screens_a,
                        c.client_b,
                        c.wardd_b,
                        c.provider_b,
                        c.screens_b,
                        c.base + 13,
                    ),
                    lambda c: enter_with_device_2(c, 13),
                ),
                Section(
                    "a rollback before the local replica catches up",
                    11,
                    lambda c: rollback_before_catch_up(
                        c.step,
                        c.prep,
                        c.a,
                        c.wardd_a,
                        c.provider_a,
                        c.screens_a,
                        c.client_b,
                        c.wardd_b,
                        c.provider_b,
                        c.screens_b,
                        c.base + 14,
                    ),
                    lambda c: enter_with_device_2(
                        c, 14, key=b"late1", value=b"while_full"
                    ),
                ),
                Section(
                    "GAP: a device stranded on a rolled-back branch",
                    11,
                    lambda c: stranded_on_a_rolled_back_branch(
                        c.step,
                        c.prep,
                        c.token,
                        c.client,
                        c.a,
                        c.credential_a,
                        c.wardd_a,
                        c.provider_a,
                        c.screens_a,
                        c.client_b,
                        c.credential_b,
                        c.wardd_b,
                        c.screens_b,
                        c.base + 16,
                    ),
                    lambda c: enter_with_device_2(c, 16),
                ),
            ]
        sections.append(
            Section(
                "sticky policies: backed up automatically, restored on confirmation",
                7,
                lambda c: sticky_policy(
                    c.step,
                    c.prep,
                    t.cast(Path, c.run_dir),
                    c.client,
                    c.credential_a,
                    c.wardd_a,
                    c.screens_a,
                    c.client_b,
                    c.credential_b,
                    c.wardd_b,
                    c.screens_b,
                ),
                enter_sticky,
            )
        )
        sections.append(
            Section(
                "key export: a host reads one application's values with its released key",
                5,
                key_export,
                enter_key_export,
            )
        )
        sections.append(
            Section(
                "GAP: a revert hides a queued conflict",
                6,
                revert_hides_a_queued_conflict,
                enter_revert_hides_a_queued_conflict,
            )
        )
    first, numbered = 1, []
    for section in sections:
        numbered.append(section._replace(first=first))
        first += section.count
    return numbered


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--port", type=int, default=int(os.environ.get("TREZOR_UDP_PORT", 21324))
    )
    ap.add_argument(
        "--wardd",
        default=os.environ.get("WARDD_SOCKET", ward_relay.WARDD_DEFAULT_SOCKET),
    )
    ap.add_argument(
        "--token-file",
        type=Path,
        default=Path(os.environ.get("WARD_TOKEN_FILE", ward_relay.DEFAULT_TOKEN_FILE)),
    )
    ap.add_argument(
        "--confirm-delay",
        type=float,
        default=float(os.environ.get("WARD_CONFIRM_DELAY", 0)),
        help="seconds to leave each screen up before confirming it",
    )
    ap.add_argument(
        "--target",
        type=int,
        default=int(os.environ.get("WARD_STACK_TARGET") or 0),
        help="test only step N, after what its section stands on as setup (0: every step is a check)",
    )
    args = ap.parse_args()

    steps = Steps(args.target)
    mvp = bool(os.environ.get("WARD_STACK_MVP"))
    run_dir = os.environ.get("WARD_STACK_RUN_DIR")
    sections = wm_session(run_dir is not None, bool(os.environ.get("WARD_QM_URL")))
    last = sections[-1].first + sections[-1].count - 1
    if args.target > last and not mvp:
        print(
            f"== WARD stack: no step {args.target}: the session has {last}", flush=True
        )
        return 3
    # the section the target is in: a test starts there, after its own short setup
    entered = next(
        (s for s in reversed(sections) if args.target and s.first <= args.target), None
    )

    debug = DebugLink(UdpTransport(f"127.0.0.1:{args.port + 1}"), auto_interact=True)
    screens = Screens(debug, args.confirm_delay)
    try:
        with contextlib.ExitStack() as exits:
            client, credential = connect(
                "ward-stack-adapter", args.port, debug, screens, identity_file(1)
            )
            session = new_session(client, 1)
            token = args.token_file.read_text().strip()
            wardd = exits.enter_context(ward_relay.WarddClient(token, args.wardd))
            if mvp:
                # the MVP stack has no WARD Manager: it runs its own session, not the main arc
                mvp_session(steps.step, args, token, client, credential, wardd, screens)
                raise _SessionDone
            ctx = Ctx(
                steps,
                args,
                token,
                Path(run_dir) if run_dir else None,
                client,
                credential,
                session,
                wardd,
                screens,
                exits,
            )
            bootstrap(ctx)
            if entered is not None and entered.enter is not None:
                entered.enter(ctx)
                steps.jump(entered.first)
                entered.run(ctx)
            else:
                for section in sections:
                    if steps.taken + 1 != section.first and section is not sections[0]:
                        # the table a test jumps by must be the session's own numbering
                        steps.final(
                            "the adapter's section table matches the steps the session took",
                            f"{section.title!r} starts at step {steps.taken + 1}, "
                            f"not {section.first}",
                        )
                        break
                    section.run(ctx)
    except (_TargetReached, _SetupFailed, _SessionDone):
        pass
    except ward_relay.WarddError as e:
        steps.final(
            "every wardd call the adapter expected to succeed did", f"{e.code}: {e}"
        )
    except Exception as e:
        steps.final(
            "the adapter's session ran to its end with no unexpected exception",
            f"{type(e).__name__}: {e}",
        )
    finally:
        debug.close()

    if args.target and not steps.reached and not steps.failures:
        print(
            f"== WARD stack: no step {args.target}: the session has {steps.taken}",
            flush=True,
        )
        return 3
    print(
        "== WARD stack: all steps passed"
        if not steps.failures
        else f"== WARD stack: {steps.failures} FAILED",
        flush=True,
    )
    return 0 if not steps.failures else 1


def bootstrap(ctx: Ctx) -> None:
    """The session's first steps, and every test's: open the wallet's store, have the relay
    admit it, sync device 1. `base` is the counter they leave."""
    print("== WARD stack: one session through wardd", flush=True)
    step, session, wardd = ctx.step, ctx.a, ctx.wardd_a
    opened = ward_relay.open_store(
        session, wardd, evolu_node=evolu_node(session, ctx.credential_a)
    )
    step(
        "host 1's wardd opened the wallet's store for device 1",
        "counter" in opened,
        f"counter={opened.get('counter')}",
    )
    if os.environ.get("WARD_QM_URL"):
        # the relay admits the owner only while its Quota Manager holds storage for it;
        # wardd starts replicating once it sees that storage
        owner = str(replication(ward_relay.status(wardd))["ownerId"])
        owner_limit(owner, STORAGE)
        st = wait_status(wardd, lambda s: replication(s).get("state") == "replicating")
        step(
            "the Evolu relay admits the wallet once its Quota Manager holds storage for the owner",
            replication(st).get("state") == "replicating",
            str(replication(st)),
        )
    synced = ward_relay.sync(session, wardd)
    ctx.base = synced.get("counter", 0)
    step(
        "device 1 synced to the WM's head through host 1's wardd",
        "counter" in synced,
        str(synced),
    )


def main_arc(ctx: Ctx) -> None:
    step, base, read, write, session = ctx.step, ctx.base, ctx.read, ctx.write, ctx.a
    counter = write(
        lambda p: ward.set_entry(session, APP_ID, b"addr1", b"label_one", p)
    )
    step(
        "device 1 wrote addr1 = label_one; the WM accepted it and device 1 adopted the new head",
        counter == base + 1,
        f"counter={counter}",
    )
    shown = read(b"addr1")
    step(
        "device 1 read addr1 back: label_one shown, proved against its root",
        "label_one" in shown,
        shown,
    )
    step(
        "device 1's read of addr1 carries no freshness warning: the WM attested this session's head",
        WARNING not in shown.lower(),
        shown,
    )

    counter = write(lambda p: ward.set_pointer(session, APP_ID, b"alias", b"addr1", p))
    step(
        "device 1 wrote pointer alias -> addr1 and adopted the new head",
        counter == base + 2,
        f"counter={counter}",
    )
    shown = read(b"alias")
    step(
        "device 1 read pointer alias: it follows one hop to addr1's value",
        "label_one" in shown and "Pointstoaddr1" in shown,
        shown,
    )

    counter = write(
        lambda p: ward.set_entry(session, APP_ID, b"addr1", b"label_two", p)
    )
    step(
        "device 1 updated addr1 to label_two and adopted the new head",
        counter == base + 3,
        f"counter={counter}",
    )
    shown = read(b"alias")
    step(
        "device 1 read pointer alias: it shows addr1's new value label_two",
        "label_two" in shown,
        shown,
    )

    for i in range(3):
        ward.queue_set_entry(session, APP_ID, b"q%d" % i, b"queued_%d" % i)
    ctx.screens_a.take()
    flushed = ward_relay.flush(session, ctx.wardd_a, max_batch=8)
    # ONE transition carrying three changes: the counter moves by three, published once
    step(
        "device 1 flushed three queued changes as one transition, published once",
        flushed.get("counter") == base + 6 and flushed.get("published") == 1,
        str(flushed),
    )
    ward_relay.sync(session, ctx.wardd_a)

    counter = write(lambda p: ward.delete_entry(session, APP_ID, b"addr1", p))
    step(
        "device 1 deleted addr1 and adopted the new head",
        counter == base + 7,
        f"counter={counter}",
    )
    shown = read(b"alias")
    step(
        "device 1 read pointer alias to the deleted addr1: not found, the absence proved",
        "notfound" in shown.lower(),
        shown,
    )

    st = ward_relay.status(ctx.wardd_a)
    step(
        "host 1's wardd replica and the WM hold the same head and root",
        st.get("counter") == st.get("wmCounter") == base + 7 and not st.get("behind"),
        str(st),
    )
    if ctx.run_dir is None:
        print("  skip the WM steps: no WARD_STACK_RUN_DIR", flush=True)


def wm_down(ctx: Ctx) -> None:
    step = ctx.step
    print("== WARD stack: the same device with the WM down", flush=True)
    _prep_wm(ctx, down=True)
    st = ward_relay.status(ctx.wardd_a)
    step(
        "host 1's wardd reports the WM unavailable (wmAvailable=false)",
        st.get("wmAvailable") is False,
        str(st),
    )
    # A NEW SESSION starts with no attested head: only a sync could give it one. The sections
    # after this one go on in it: device 1 queues its conflicting changes offline
    offline = ctx.a = new_session(ctx.client, 1)
    try:
        ward_relay.sync(offline, ctx.wardd_a)
        step(
            "device 1's sync with the WM down fails: host 1's wardd answers wm_unavailable",
            False,
            "it succeeded",
        )
    except ward_relay.WarddError as e:
        step(
            "device 1's sync with the WM down fails: host 1's wardd answers wm_unavailable",
            e.code == "wm_unavailable",
            str(e),
        )
    ward.get_entry(offline, APP_ID, b"q0", ctx.provider_a)
    shown = ctx.screens_a.take()
    step(
        "with the WM down, device 1's read proves against its last adopted head, under the warning",
        "queued_0" in shown and WARNING in shown.lower(),
        shown,
    )


def conflicts(ctx: Ctx) -> None:
    """Two devices of one wallet queue different values for the same entries while the WM is
    down; the second resolves them at its flush. `ctx.a` is the first device's offline
    session."""
    step, run_dir, base = ctx.step, t.cast(Path, ctx.run_dir), ctx.base
    a, wardd_a, provider_a, screens_a = (
        ctx.a,
        ctx.wardd_a,
        ctx.provider_a,
        ctx.screens_a,
    )
    print(
        "== WARD stack: a second device, and conflicting changes queued offline",
        flush=True,
    )
    ctx.start_device_2(step)
    client_b, wardd_b = ctx.client_b, t.cast(ward_relay.WarddClient, ctx.wardd_b)
    provider_b, screens_b = (
        t.cast(ward_relay.WarddProvider, ctx.provider_b),
        t.cast(Screens, ctx.screens_b),
    )
    b = new_session(client_b, 2)

    # THE SECOND DEVICE JOINS WITH THE WM DOWN: its wardd fills from the relay, and the
    # device follows the wallet's own chain up to that head, for this session only
    ward_relay.open_store(b, wardd_b, evolu_node=evolu_node(b, ctx.credential_b))
    st_b = wait_replica(wardd_b, base + 7)
    step(
        "host 2's wardd filled its replica from the Evolu relay, with the WM down",
        st_b.get("counter") == base + 7 and st_b.get("wmAvailable") is False,
        str(st_b),
    )
    caught = ward_relay.catch_up(b, wardd_b)
    step(
        "device 2 caught up to host 2's replica head without the WM, for this session only",
        caught.get("counter") == base + 7,
        str(caught),
    )
    ward.get_entry(b, APP_ID, b"q0", provider_b)
    shown = screens_b.take()
    step(
        "device 2 read q0 at the head it caught up to, under the warning",
        "queued_0" in shown and WARNING in shown.lower(),
        shown,
    )

    # the same entry_key -- same wallet, domain and identifier -- different values
    for name, value in ((b"contact1", b"alice_from_A"), (b"contact2", b"bob_from_A")):
        ward.queue_set_entry(a, APP_ID, name, value)
    for name, value in ((b"contact1", b"alice_from_B"), (b"contact2", b"bob_from_B")):
        ward.queue_set_entry(b, APP_ID, name, value)
    screens_a.take()
    screens_b.take()
    step(
        "devices 1 and 2 queued contact1 and contact2 offline, with different values",
        True,
    )

    stored_before = count_lines(run_dir / "relay.log", "[store] message")
    _prep_wm(ctx, down=False)
    ward_relay.sync(a, wardd_a)
    flushed = ward_relay.flush(a, wardd_a, max_batch=8)
    step(
        "device 1 flushed its queued contact1 and contact2 as one transition",
        flushed.get("counter") == base + 9 and flushed.get("published") == 1,
        str(flushed),
    )
    st = ward_relay.status(wardd_a)
    step(
        "the WM accepted device 1's contacts transition as its new head",
        st.get("counter") == st.get("wmCounter") == base + 9,
        str(st),
    )
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if count_lines(run_dir / "relay.log", "[store] message") > stored_before:
            break
        time.sleep(0.5)
    step(
        "the Evolu relay stored device 1's contacts transition",
        count_lines(run_dir / "relay.log", "[store] message") > stored_before,
    )

    st_b = wait_replica(wardd_b, base + 9)
    step(
        "host 2's wardd received device 1's contacts transition from the relay",
        st_b.get("counter") == st_b.get("wmCounter") == base + 9,
        str(st_b),
    )
    synced = ward_relay.sync(b, wardd_b)
    step(
        "device 2 synced to the WM's head through host 2's wardd",
        synced.get("counter") == base + 9,
        str(synced),
    )

    # contact1 first: decline "keep yours", confirm "keep published"; contact2: keep yours
    screens_b.answers = {"ward_conflict_keep_new": [False, True]}
    flushed = ward_relay.flush(b, wardd_b, max_batch=8)
    shown = screens_b.take()
    step(
        "flushing its queue, device 2 was shown both contact conflicts",
        shown.count("Conflictingchange") >= 2
        and "alice_from_A" in shown
        and "alice_from_B" in shown
        and "bob_from_B" in shown,
        shown,
    )
    step(
        "device 2 resolved contact1 KEEP ORIGINAL and contact2 KEEP NEW in one transition",
        flushed.get("counter") == base + 10 and flushed.get("published") == 1,
        str(flushed),
    )

    def read(
        session: "Session",
        wardd_provider: ward_relay.WarddProvider,
        screens: Screens,
        name: bytes,
    ) -> str:
        ward.get_entry(session, APP_ID, name, wardd_provider)
        return screens.take()

    shown = read(b, provider_b, screens_b, b"contact1")
    step(
        "device 2 read contact1 = alice_from_A: the original it kept",
        "alice_from_A" in shown,
        shown,
    )
    shown = read(b, provider_b, screens_b, b"contact2")
    step(
        "device 2 read contact2 = bob_from_B: its own value it kept",
        "bob_from_B" in shown,
        shown,
    )
    copy = ward.queue_get_entry(b, APP_ID, b"contact1")
    screens_b.take()
    step(
        "device 2's queued contact1 became an offline copy of the original",
        copy.value == b"alice_from_A" and not copy.pending,
        f"value={copy.value!r} pending={copy.pending}",
    )

    ward_relay.sync(a, wardd_a)
    shown = read(a, provider_a, screens_a, b"contact1")
    step(
        "device 1 read contact1 = alice_from_A: device 2's resolution",
        "alice_from_A" in shown,
        shown,
    )
    shown = read(a, provider_a, screens_a, b"contact2")
    step(
        "device 1 read contact2 = bob_from_B with no warning: the WM attested the head",
        "bob_from_B" in shown and WARNING not in shown.lower(),
        shown,
    )
    st_a, st_b = ward_relay.status(wardd_a), ward_relay.status(wardd_b)
    # A BACKUP OF THE WM'S REGISTER at this head, restored later in the session
    ctx.wm_backup.write_bytes((run_dir / "wm" / "wm.json").read_bytes())
    # NOT A CHECK of its own: the guard that the backup above is of the head the last section
    # restores; a mismatch ends the session
    ctx.prep(
        "the replicas of hosts 1 and 2 and the WM hold the same head and root",
        st_a.get("counter") == st_b.get("counter") == st_a.get("wmCounter") == base + 10
        and st_a.get("root") == st_b.get("root"),
        f"{st_a} / {st_b}",
    )


def moves_on(ctx: Ctx) -> None:
    step, base = ctx.step, ctx.base
    a, wardd_a, provider_a = ctx.a, ctx.wardd_a, ctx.provider_a
    wardd_b, screens_b = (
        t.cast(ward_relay.WarddClient, ctx.wardd_b),
        t.cast(Screens, ctx.screens_b),
    )
    print("== WARD stack: device 1 moves on; device 2 without the WM", flush=True)
    result = ward.set_entry(a, APP_ID, b"contact3", b"carol_from_A", provider_a)
    provider_a.apply_result(result)
    counter = ward_relay.sync(a, wardd_a)["counter"]
    ctx.screens_a.take()
    step(
        "device 1 wrote contact3 = carol_from_A with the WM up",
        counter == base + 11,
        f"counter={counter}",
    )
    _prep_wm(ctx, down=True)

    b2 = new_session(ctx.client_b, 2)
    st_b = wait_replica(wardd_b, base + 11)
    step(
        "with the WM down, host 2's wardd received device 1's contact3 transition from the relay",
        st_b.get("counter") == base + 11,
        str(st_b),
    )
    caught = ward_relay.catch_up(b2, wardd_b)
    step(
        f"device 2 caught up #{base + 10} -> #{base + 11} without the WM, for this session only",
        caught.get("counter") == base + 11,
        str(caught),
    )
    ward.get_entry(
        b2, APP_ID, b"contact3", t.cast(ward_relay.WarddProvider, ctx.provider_b)
    )
    shown = screens_b.take()
    step(
        "device 2 read contact3 = carol_from_A, under the warning dated by the WM's last attestation",
        "carol_from_A" in shown and WARNING in shown.lower(),
        shown,
    )


def adversarial(ctx: Ctx) -> None:
    """ADVERSARIAL TESTS: device 2's wardd (`--adversarial-tests`) turns hostile and serves device
    2 (stored head above #base+7) an OLDER state, #base+7, two ways. Both must be refused."""
    step, base = ctx.step, ctx.base
    wardd_b, screens_b = (
        t.cast(ward_relay.WarddClient, ctx.wardd_b),
        t.cast(Screens, ctx.screens_b),
    )
    print("== WARD stack: adversarial tests (wardd serves an older state)", flush=True)
    older = base + 7
    b3 = new_session(ctx.client_b, 2)
    try:
        ward_adversarial.adversarial_catch_up_to_older_head(b3, wardd_b, older)
        step(
            f"ADVERSARIAL: device 2 refused an older head (#{older}) that host 2's wardd offered as a catch-up",
            False,
            "it was accepted",
        )
    except ward_relay.WarddError as e:
        step(
            f"ADVERSARIAL: device 2 refused an older head (#{older}) that host 2's wardd offered as a catch-up",
            e.code == "device_failure" and "older than" in str(e),
            str(e),
        )
    try:
        ward.get_entry(
            b3,
            APP_ID,
            b"q0",
            ward_adversarial.AdversarialOlderTreeProvider(wardd_b, older),
        )
        step(
            "ADVERSARIAL: device 2 refused a read answered from the older tree",
            False,
            "it was shown",
        )
    except exceptions.TrezorFailure as e:
        step(
            f"ADVERSARIAL: device 2 refused a read answered from the older tree at #{older}",
            "trusted root" in str(e),
            str(e),
        )
    screens_b.take()
    _prep_wm(ctx, down=False)


def add_delete(ctx: Ctx) -> None:
    """ADD, THEN DELETE: the tree depends on what it holds, not on what it once held."""
    step, base = ctx.step, ctx.base
    a, wardd_a, provider_a = ctx.a, ctx.wardd_a, ctx.provider_a
    print("== WARD stack: add an entry, then delete it", flush=True)
    # THE WM RESTARTED, and its sessions are volatile: a write device 1 authorises in the
    # session it synced before the restart is refused, so it syncs before it writes
    # (docs/ward/ward_transitions.md, sessions)
    stale = ward.set_entry(a, APP_ID, b"temp", b"stale", provider_a)
    try:
        provider_a.apply_result(stale)
        step(
            "the WM refused device 1's write from a session opened before the WM restarted",
            False,
            "it landed",
        )
    except ward_relay.WarddError as e:
        step(
            "the WM refused device 1's write from a session opened before the WM restarted",
            "no session" in str(e),
            str(e),
        )
    ward_relay.sync(a, wardd_a)
    root_before = ctx.root_before = ward_relay.status(wardd_a).get("root")
    result = ward.set_entry(a, APP_ID, b"temp", b"short_lived", provider_a)
    provider_a.apply_result(result)
    added = ward_relay.sync(a, wardd_a)
    step(
        "device 1 added entry temp: the counter and the root moved",
        added.get("counter") == base + 12 and added.get("root") != root_before,
        str(added),
    )
    result = ward.delete_entry(a, APP_ID, b"temp", provider_a)
    provider_a.apply_result(result)
    deleted = ward_relay.sync(a, wardd_a)
    ctx.screens_a.take()
    step(
        "device 1 deleted temp and adopted exactly the root from before the add",
        deleted.get("counter") == base + 13 and deleted.get("root") == root_before,
        f"{deleted} vs before {root_before}",
    )
    st_b = wait_replica(t.cast(ward_relay.WarddClient, ctx.wardd_b), base + 13)
    step(
        "host 2's replica, rebuilt from the relay, reached the same root",
        st_b.get("root") == root_before,
        str(st_b),
    )


def wm_restored(ctx: Ctx) -> None:
    """THE WM IS RESTORED FROM A BACKUP: its register goes back to #base+10 and its sessions are
    gone. Device 1 detects it during its sync, the user approves, the device signs the changes
    the WM accepted since again for this session, and finally shows when the WM last confirmed
    the last of them (docs/ward/ward_roll_forward.md)."""
    step, run_dir, base = ctx.step, t.cast(Path, ctx.run_dir), ctx.base
    a, wardd_a, screens_a, root_before = (
        ctx.a,
        ctx.wardd_a,
        ctx.screens_a,
        ctx.root_before,
    )
    print("== WARD stack: the WM restored from a backup, rolled forward", flush=True)
    restored_to = base + 10
    _prep_wm(ctx, down=True)
    (run_dir / "wm" / "wm.json").write_bytes(ctx.wm_backup.read_bytes())
    ctx.prep(
        f"the stack replaced the WM's register with its backup at #{restored_to}",
        True,
    )
    _prep_wm(ctx, down=False)
    st = ward_relay.status(wardd_a)
    step(
        f"the stack restored the WM from its backup at #{restored_to}",
        st.get("wmCounter") == restored_to,
        str(st),
    )
    screens_a.take()
    rolled = ward_relay.sync(a, wardd_a)
    shown = screens_a.take()
    outcome = rolled.get("rolledForward") or {}
    step(
        "device 1 found the restored WM behind its head during sync, and the user approved the roll-forward",
        "RestoreWARDhistory" in shown,
        shown,
    )
    step(
        f"device 1 signed #{restored_to} -> #{base + 13} again and the WM accepted them in order",
        outcome.get("steps") == 3 and outcome.get("toCounter") == base + 13,
        str(rolled),
    )
    accepted = outcome.get("lastTimestamp") or 0
    day = time.strftime("%Y-%m-%d", time.gmtime(accepted))
    step(
        f"device 1 showed when the WM last confirmed the last restored change ({time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(accepted))} UTC)",
        "WARDhistoryrestored" in shown and "Lastconfirmed" in shown and day in shown,
        shown,
    )
    st_a = ward_relay.status(wardd_a)
    step(
        f"the WM and host 1's replica are back at #{base + 13}, with the root from before the add",
        st_a.get("wmCounter") == st_a.get("counter") == base + 13
        and st_a.get("wmRoot") == st_a.get("root") == root_before,
        str(st_a),
    )
    step(
        "device 1's next sync is a plain adoption at the restored head: nothing is left to roll forward",
        ward_relay.sync(a, wardd_a).get("counter") == base + 13,
    )


# ENTERING A SECTION FROM A FRESH STACK. A test of a step runs only what its section stands on:
# the session's first steps (`bootstrap`), a few preparations that rebuild the state the
# sections before it leave behind -- the entries the section reads, device 2 and how far it
# synced, the WM up or down -- and the section's own steps before the target. Every check counts
# from `base`, so each recipe sets it from the head it reached: that head is the section's
# entry counter in the full session, minus the base.


def _prep_write(ctx: Ctx, key: bytes, value: bytes) -> int:
    before = ward_relay.status(ctx.wardd_a).get("counter")
    counter = ctx.write(lambda p: ward.set_entry(ctx.a, APP_ID, key, value, p))
    ctx.screens_a.take()
    ctx.prep(
        f"device 1 wrote {key.decode()} = {value.decode()}; the WM accepted it and device 1 "
        "adopted the new head",
        before is not None and counter == before + 1,
        f"counter={counter}",
    )
    return counter


def _prep_wm(ctx: Ctx, down: bool) -> None:
    ctx.prep(
        "the stack takes the WM down" if down else "the stack brings the WM back up",
        switch_wm(t.cast(Path, ctx.run_dir), down=down),
    )


def _prep_device_2(
    ctx: Ctx, head: int | None, sync: bool = True, back_to_1: bool = False
) -> None:
    """Device 2 and host 2's wardd, with the wallet's store open; with `head`, its replica
    built to it, and with `sync`, device 2 synced to it. The WM keeps one session per wallet:
    `back_to_1` has device 1 sync again after device 2, to write next."""
    ctx.start_device_2(ctx.prep)
    wardd_b, screens_b = (
        t.cast(ward_relay.WarddClient, ctx.wardd_b),
        t.cast(Screens, ctx.screens_b),
    )
    b = new_session(ctx.client_b, 2)
    opened = ward_relay.open_store(
        b, wardd_b, evolu_node=evolu_node(b, ctx.credential_b)
    )
    ctx.prep(
        "host 2's wardd opened the wallet's store for device 2",
        "counter" in opened,
        str(opened),
    )
    if head is None:
        return
    st_b = wait_replica(wardd_b, head)
    ctx.prep(
        f"host 2's wardd built #{head} from the Evolu relay",
        st_b.get("counter") == head,
        str(st_b),
    )
    if not sync:
        return
    synced = ward_relay.sync(b, wardd_b)
    screens_b.take()
    ctx.prep(
        f"device 2 synced to the WM's head #{head} through host 2's wardd",
        synced.get("counter") == head,
        str(synced),
    )
    if back_to_1:
        synced = ward_relay.sync(ctx.a, ctx.wardd_a)
        ctx.screens_a.take()
        ctx.prep(
            "device 1 synced again: the WM's session is device 1's, to write next",
            synced.get("counter") == head,
            str(synced),
        )


def enter_wm_down(ctx: Ctx) -> None:
    # the read with the WM down shows q0
    ctx.base = _prep_write(ctx, b"q0", b"queued_0") - 7


def enter_conflicts(ctx: Ctx) -> None:
    # device 2 reads q0; device 1 queues in a session that never synced, with the WM down
    ctx.base = _prep_write(ctx, b"q0", b"queued_0") - 7
    _prep_wm(ctx, down=True)
    ctx.a = new_session(ctx.client, 1)


def enter_moves_on(ctx: Ctx) -> None:
    # device 2 stored the head device 1 writes on; device 1 holds the WM's session
    head = _prep_write(ctx, b"q0", b"queued_0")
    ctx.base = head - 10
    _prep_device_2(ctx, head, back_to_1=True)


def enter_adversarial(ctx: Ctx) -> None:
    # the older state is a head with q0; device 2 stored one above it; the WM is down
    older = _prep_write(ctx, b"q0", b"queued_0")
    ctx.base = older - 7
    head = _prep_write(ctx, b"q1", b"queued_1")
    _prep_device_2(ctx, head)
    _prep_wm(ctx, down=True)


def enter_add_delete(ctx: Ctx) -> None:
    # device 1 synced before the WM restarted; host 2's wardd replicates the add and the delete
    head = _prep_write(ctx, b"q0", b"queued_0")
    ctx.base = head - 11
    _prep_device_2(ctx, head, sync=False)
    _prep_wm(ctx, down=True)
    _prep_wm(ctx, down=False)


def enter_wm_restored(ctx: Ctx) -> None:
    # a backup three changes back: one entry, then temp added and deleted, so the head's root
    # is the one from before the add
    run_dir = t.cast(Path, ctx.run_dir)
    backed_up = _prep_write(ctx, b"q0", b"queued_0")
    ctx.base = backed_up - 10
    ctx.wm_backup.write_bytes((run_dir / "wm" / "wm.json").read_bytes())
    ctx.prep(
        f"the stack backed up the WM's register at #{backed_up}",
        ctx.wm_backup.is_file(),
    )
    _prep_write(ctx, b"contact3", b"carol_from_A")
    ctx.root_before = ward_relay.status(ctx.wardd_a).get("root")
    _prep_write(ctx, b"temp", b"short_lived")
    counter = ctx.write(lambda p: ward.delete_entry(ctx.a, APP_ID, b"temp", p))
    ctx.screens_a.take()
    root = ward_relay.status(ctx.wardd_a).get("root")
    ctx.prep(
        f"device 1 deleted temp: #{counter} has the root from before the add",
        counter == backed_up + 3 and root == ctx.root_before,
        f"counter={counter} root={root}",
    )


def enter_with_device_2(
    ctx: Ctx, offset: int, key: bytes = b"q0", value: bytes = b"queued_0"
) -> None:
    # the relay and rollback scenarios: device 2 synced to the head device 1 builds on
    head = _prep_write(ctx, key, value)
    ctx.base = head - offset
    _prep_device_2(ctx, head)


def enter_sticky(ctx: Ctx) -> None:
    # device 2 and its wardd, with the wallet's store open to receive the backup
    _prep_device_2(ctx, None)


def enter_key_export(ctx: Ctx) -> None:
    # host 2's wardd, with the wallet's store open, replicating from the relay
    _prep_device_2(ctx, None)


# A second application of the same wallet: its value must not open under stack_app's key.
OTHER_APP_ID = "other_app"


def key_export(ctx: Ctx) -> None:
    """KEY EXPORT (F5.3): device 1 releases stack_app's content key, K_data(app), on its user's
    held confirmation; a host holding it opens stack_app's values from the bytes wardd stores --
    host 1's replica, and host 2's, filled from the relay alone -- with no device, and the same key
    does not open another application's value in the same tree."""
    step = ctx.step
    wardd_a, provider_a, screens_a = ctx.wardd_a, ctx.provider_a, ctx.screens_a
    wardd_b = t.cast(ward_relay.WarddClient, ctx.wardd_b)
    print(
        "== WARD stack: key export: a host reads one application's values with its released key",
        flush=True,
    )
    a = new_session(ctx.client, 1)
    ward_relay.open_store(a, wardd_a, evolu_node=evolu_node(a, ctx.credential_a))
    before = ward_relay.sync(a, wardd_a)["counter"]
    written = {}
    for app_id, value in (
        (APP_ID, b"kept_by_stack_app"),
        (OTHER_APP_ID, b"kept_by_other_app"),
    ):
        result = ward.set_entry(a, app_id, b"vault1", value, provider_a)
        provider_a.apply_result(result, a)
        written[app_id] = result.entry_key
    counter = ward_relay.sync(a, wardd_a)["counter"]
    screens_a.take()
    step(
        "device 1 wrote vault1 in two applications of the wallet, stack_app and other_app",
        counter == before + 2,
        f"counter={counter}",
    )

    key = ward.export_keys(a, APP_ID)
    shown = screens_a.take()
    step(
        "device 1 exported stack_app's content key after its user held to confirm",
        len(key) == 32 and "ExportWARDkey" in shown and APP_ID in shown,
        shown,
    )

    def opened(wardd: ward_relay.WarddClient, app_id: str) -> str:
        leaf = ward_relay.WarddProvider(wardd)(written[app_id]).leaf
        if leaf is None or leaf.content is None:
            return "no leaf served"
        try:
            got = ward.open_released(key, written[app_id], leaf.content)
        except ValueError as e:
            return f"not opened: {e}"
        return f"opened: {got.entry_type} {got.value.decode(errors='replace')} (#{got.c_leaf})"

    said = opened(wardd_a, APP_ID)
    step(
        "with the exported key alone, host 1 decrypted stack_app's vault1 from its wardd replica",
        said.startswith("opened:") and "kept_by_stack_app" in said,
        said,
    )
    said = opened(wardd_a, OTHER_APP_ID)
    step(
        "the exported key does not open other_app's vault1 in the same replica",
        said.startswith("not opened:"),
        said,
    )
    st_b = wait_replica(wardd_b, counter)
    said = opened(wardd_b, APP_ID)
    step(
        "host 2 decrypted stack_app's vault1 with the exported key from its replica, filled from the relay",
        st_b.get("counter") == counter and "kept_by_stack_app" in said,
        f"{said} | replica #{st_b.get('counter')}",
    )


def write_while_full(
    step: t.Callable[..., None],
    prep: t.Callable[..., None],
    a: "Session",
    wardd_a: ward_relay.WarddClient,
    provider_a: ward_relay.WarddProvider,
    screens_a: Screens,
    wardd_b: ward_relay.WarddClient,
    head: int,
    key: bytes,
    value: bytes,
) -> str:
    """Use up the wallet's storage at the relay, then have device 1 write `key` = `value` on top
    of `head`: the WM accepts it, the relay refuses its records, and device 2's wardd cannot
    build the WM's new head. Returns the wallet's Evolu owner."""
    # the WM holds one session per wallet: device 2's last sync replaced device 1's
    ward_relay.sync(a, wardd_a)
    screens_a.take()
    owner = str(replication(ward_relay.status(wardd_a))["ownerId"])
    owner_limit(owner, 1)
    # the stack's own action, not a check: it changes the relay, it verifies nothing
    prep(
        "the stack used up the wallet's storage at the relay (limit 1 B)",
        True,
        f"owner {owner}: limit 1 B",
    )

    result = ward.set_entry(a, APP_ID, key, value, provider_a)
    provider_a.apply_result(result)
    counter = ward_relay.sync(a, wardd_a)["counter"]
    screens_a.take()
    st_a = wait_status(wardd_a, lambda s: replication(s).get("reason") == "quota_full")
    step(
        f"device 1 wrote #{head + 1} while the relay was full, and the WM accepted it",
        counter == head + 1 and st_a.get("wmCounter") == head + 1,
        f"counter={counter} wmCounter={st_a.get('wmCounter')}",
    )
    step(
        "the relay refused device 1's records; host 1's wardd holds them, waiting",
        replication(st_a).get("reason") == "quota_full"
        and replication(st_a).get("waiting", 0) > 0,
        str(replication(st_a)),
    )

    st_b = wait_status(wardd_b, lambda s: s.get("wmCounter") == head + 1)
    step(
        f"host 2's wardd cannot build the WM's head #{head + 1} from the relay: behind",
        st_b.get("wmCounter") == head + 1
        and st_b.get("counter") == head
        and st_b.get("behind"),
        str(st_b),
    )
    return owner


def missing_transition(
    step: t.Callable[..., None],
    prep: t.Callable[..., None],
    a: "Session",
    wardd_a: ward_relay.WarddClient,
    provider_a: ward_relay.WarddProvider,
    screens_a: Screens,
    client_b: t.Any,
    wardd_b: ward_relay.WarddClient,
    provider_b: ward_relay.WarddProvider,
    screens_b: Screens,
    head: int,
) -> None:
    """THE RELAY MISSES A TRANSITION the WM accepted: device 2's wardd must see that it cannot
    build the WM's head, refuse to sync device 2 to it, and recover once the records arrive.

    The wallet's storage at the relay is used up (the Quota Manager's test control), so the relay
    refuses device 1's next write -- the transition and its attestation -- while the WM accepts
    it: wardd publishes a write once the WM accepts it, whatever the relay does. Adding storage is
    what makes device 1's wardd send the waiting records again."""
    print("== WARD stack: the relay is missing a transition", flush=True)
    owner = write_while_full(
        step,
        prep,
        a,
        wardd_a,
        provider_a,
        screens_a,
        wardd_b,
        head,
        b"late1",
        b"while_full",
    )
    b = new_session(client_b, 2)
    try:
        synced = ward_relay.sync(b, wardd_b)
        step(
            "device 2 cannot sync to the WM's head, which host 2's wardd cannot build",
            False,
            str(synced),
        )
    except ward_relay.WarddError as e:
        # wardd answers with the WM's attested head, then cannot give the link into it
        step(
            "device 2 cannot sync to the WM's head, which host 2's wardd cannot build",
            e.code == "internal"
            and "does not hold the link into the WM head" in str(e),
            f"{e.code}: {e}",
        )
    screens_b.take()

    owner_limit(owner, STORAGE)
    st_a = wait_status(
        wardd_a,
        lambda s: (
            replication(s).get("state") == "replicating"
            and replication(s).get("waiting") == 0
        ),
    )
    step(
        "storage added at the relay: host 1's wardd sent its waiting records",
        replication(st_a).get("state") == "replicating"
        and replication(st_a).get("waiting") == 0,
        str(replication(st_a)),
    )
    st_b = wait_replica(wardd_b, head + 1)
    step(
        "host 2's wardd received the missing transition from the relay: no longer behind",
        st_b.get("counter") == st_b.get("wmCounter") == head + 1
        and not st_b.get("behind"),
        str(st_b),
    )
    b = new_session(client_b, 2)
    synced = ward_relay.sync(b, wardd_b)
    step(
        f"device 2 synced to #{head + 1} through host 2's wardd",
        synced.get("counter") == head + 1,
        str(synced),
    )
    ward.get_entry(b, APP_ID, b"late1", provider_b)
    shown = screens_b.take()
    step(
        "device 2 read late1, written while the relay was full, with no warning",
        "while_full" in shown and WARNING not in shown.lower(),
        shown,
    )


def rollback_before_catch_up(
    step: t.Callable[..., None],
    prep: t.Callable[..., None],
    a: "Session",
    wardd_a: ward_relay.WarddClient,
    provider_a: ward_relay.WarddProvider,
    screens_a: Screens,
    client_b: t.Any,
    wardd_b: ward_relay.WarddClient,
    provider_b: ward_relay.WarddProvider,
    screens_b: Screens,
    head: int,
) -> None:
    """ROLL BACK BEFORE THE LOCAL REPLICA CATCHES UP: the relay misses device 1's transition
    #head+1 again, and this time device 2 does not wait for it. Its wardd offers the newest
    WM-attested head it can build (#head) as a recovery target; the user rolls back to it on
    device 2, and the WM accepts the revert #head+2 with #head's root (`WardRollback`). The
    missing records arrive only after that: #head+1 is then a reverted change, device 1 -- which
    wrote and adopted it -- adopts the rollback on its next sync, and every replica builds
    #head+2 with #head's root."""
    print("== WARD stack: a rollback before the local replica catches up", flush=True)
    owner = write_while_full(
        step,
        prep,
        a,
        wardd_a,
        provider_a,
        screens_a,
        wardd_b,
        head,
        b"late2",
        b"rolled_back",
    )
    st = ward_relay.status(wardd_b)
    kept_root = st.get("root")

    targets = ward_relay.recovery_targets(wardd_b)
    newest = targets[0] if targets else {}
    step(
        f"host 2's wardd offers #{head}, the newest head it can build, as a recovery target",
        newest.get("counter") == head and newest.get("root") == kept_root,
        str(targets[:3]),
    )

    b = new_session(client_b, 2)
    rolled = ward_relay.revert(
        b, wardd_b, head, bytes.fromhex(kept_root) if kept_root else None
    )
    shown = screens_b.take()
    step(
        f"device 2 rolled the wallet back to #{head} through host 2's wardd: the WM accepted #{head + 2} with its root",
        rolled.get("counter") == head + 2
        and rolled.get("root") == kept_root
        and ward_relay.status(wardd_b).get("wmCounter") == head + 2,
        f"{rolled} | {shown}",
    )

    # the relay refuses device 2's rollback records too: device 1's wardd has #head+1, not +2
    st_a = wait_status(wardd_a, lambda s: s.get("wmCounter") == head + 2)
    step(
        f"host 1's wardd cannot build the rollback #{head + 2} yet: behind",
        st_a.get("wmCounter") == head + 2 and st_a.get("behind"),
        str(st_a),
    )

    owner_limit(owner, STORAGE)

    def done(st: dict) -> bool:
        return (
            replication(st).get("state") == "replicating"
            and replication(st).get("waiting") == 0
        )

    st_a, st_b = wait_status(wardd_a, done), wait_status(wardd_b, done)
    step(
        "storage added at the relay: the wardds of hosts 1 and 2 sent their waiting records",
        done(st_a) and done(st_b),
        f"{replication(st_a)} / {replication(st_b)}",
    )
    st_a, st_b = wait_replica(wardd_a, head + 2), wait_replica(wardd_b, head + 2)
    step(
        f"the replicas of hosts 1 and 2 build #{head + 2} with #{head}'s root: the late #{head + 1} arrived reverted",
        st_a.get("counter") == st_b.get("counter") == head + 2
        and st_a.get("root") == st_b.get("root") == kept_root
        and not st_a.get("behind")
        and not st_b.get("behind"),
        f"{st_a} / {st_b}",
    )

    synced = ward_relay.sync(a, wardd_a)
    shown = screens_a.take()
    step(
        f"device 1 adopted the rollback, which undoes its own #{head + 1}",
        synced.get("counter") == head + 2 and synced.get("root") == kept_root,
        f"{synced} | {shown}",
    )
    ward.get_entry(a, APP_ID, b"late2", provider_a)
    shown = screens_a.take()
    step(
        "device 1 read late2 as not found: the rollback removed it",
        "notfound" in shown.lower(),
        shown,
    )
    b = new_session(client_b, 2)
    ward_relay.sync(b, wardd_b)
    ward.get_entry(b, APP_ID, b"late1", provider_b)
    shown = screens_b.take()
    step(
        "device 2 still read late1, written before the rollback target",
        "while_full" in shown and WARNING not in shown.lower(),
        shown,
    )


def stranded_on_a_rolled_back_branch(
    step: t.Callable[..., None],
    prep: t.Callable[..., None],
    token: str,
    client_a: t.Any,
    a: "Session",
    credential_a: bytes | None,
    wardd_a: ward_relay.WarddClient,
    provider_a: ward_relay.WarddProvider,
    screens_a: Screens,
    client_b: t.Any,
    credential_b: bytes | None,
    wardd_b: ward_relay.WarddClient,
    screens_b: Screens,
    head: int,
) -> None:
    """GAP: A DEVICE STRANDED ON A ROLLED-BACK BRANCH, while no host holds the whole path.

    Device 1 writes #head+1 while the relay refuses records. Device 2, through device 1's wardd
    (which holds #head+1), writes #head+2 on top of it, then -- through its own wardd, which can
    build only #head -- rolls the wallet back to #head: the WM accepts #head+3 with #head's root.
    Device 1 is left on #head+1, a state the rollback removed, and the records are split: device
    2's wardd holds the rollback but not #head -> #head+1 -> #head+2; device 1's wardd holds those
    but not the rollback. Every way forward for device 1 -- sync, rejoin, its own rollback --
    walks links one host lacks, so each is refused, and device 1 cannot adopt the wallet's head
    until the records meet (here, once the relay accepts them again). If they never did -- a
    wardd that lost its store -- device 1 would stay stranded: that is the gap.
    See `test_ward_gap_a_rolled_back_device_cannot_adopt_without_its_links`."""
    print("== WARD stack: GAP: a device stranded on a rolled-back branch", flush=True)
    url_a = os.environ.get("WARDD_SOCKET", ward_relay.WARDD_DEFAULT_SOCKET)
    url_b = os.environ["WARDD2_SOCKET"]
    owner = write_while_full(
        step,
        prep,
        a,
        wardd_a,
        provider_a,
        screens_a,
        wardd_b,
        head,
        b"late3",
        b"stranded",
    )

    with (
        ward_relay.WarddClient(token, url_a) as b_via_a,
        ward_relay.WarddClient(token, url_b) as a_via_b,
    ):
        # device 2 builds on device 1's #head+1, through device 1's wardd: the only host holding it
        b = new_session(client_b, 2)
        ward_relay.open_store(b, b_via_a, evolu_node=evolu_node(b, credential_b))
        ward_relay.sync(b, b_via_a)
        provider = ward_relay.WarddProvider(b_via_a)
        result = ward.set_entry(b, APP_ID, b"late4", b"on_top", provider)
        provider.apply_result(result)
        counter = ward_relay.sync(b, b_via_a)["counter"]
        screens_b.take()
        step(
            f"device 2, plugged into host 1, wrote #{head + 2} on top of #{head + 1}",
            counter == head + 2,
            f"counter={counter}",
        )

        # ...and rolls back to #head through its own wardd, which can build nothing above it
        targets = ward_relay.recovery_targets(wardd_b)
        kept = targets[0] if targets else {}
        root = kept.get("root")
        kept_root = bytes.fromhex(root) if root else None
        b = new_session(client_b, 2)
        rolled = ward_relay.revert(b, wardd_b, kept.get("counter", head), kept_root)
        screens_b.take()
        step(
            f"device 2, back on host 2, rolled the wallet back to #{head}: the WM accepted #{head + 3}",
            kept.get("counter") == head and rolled.get("counter") == head + 3,
            f"targets={targets[:2]} rolled={rolled}",
        )

        # DEVICE 1 IS ON #head+1, which the rollback removed. Device 2's wardd holds the
        # rollback, not #head -> #head+1 -> #head+2; device 1's wardd holds those, not the rollback
        def session_a() -> "Session":
            return new_session(client_a, 1)

        a1 = session_a()
        ward_relay.open_store(a1, a_via_b, evolu_node=evolu_node(a1, credential_a))
        # each with the refusal it meets today: when the gap is closed, these steps say so
        attempts: list[tuple[str, t.Callable[[], t.Any], str]] = [
            (
                f"STRANDED: device 1 cannot sync through host 2's wardd (it lacks #{head} -> #{head + 2})",
                lambda: ward_relay.sync(session_a(), a_via_b),
                "the host cannot continue the chain",
            ),
            (
                "STRANDED: device 1 cannot rejoin through host 2's wardd",
                lambda: ward_relay.sync(session_a(), a_via_b, rejoin=True),
                "the host cannot continue the chain",
            ),
            (
                f"STRANDED: device 1 cannot roll back to #{head} through host 2's wardd",
                lambda: ward_relay.revert(session_a(), a_via_b, head, kept_root),
                "the host cannot continue the chain",
            ),
            (
                "STRANDED: device 1 cannot sync through host 1's wardd (it lacks the rollback)",
                lambda: ward_relay.sync(session_a(), wardd_a),
                "does not hold the link into the WM head",
            ),
        ]
        for label, attempt, refusal in attempts:
            try:
                outcome = attempt()
                step(label, False, f"it went through: {outcome}")
            except (ward_relay.WarddError, exceptions.TrezorFailure) as e:
                code = getattr(e, "code", type(e).__name__)
                step(label, refusal in str(e), f"{code}: {e}")
            screens_a.take()

    # THE RECORDS MEET: storage is back, both wardds send theirs, and device 1 adopts the head
    owner_limit(owner, STORAGE)
    st_a, st_b = wait_replica(wardd_a, head + 3), wait_replica(wardd_b, head + 3)
    step(
        f"storage added at the relay: the replicas of hosts 1 and 2 build #{head + 3}",
        st_a.get("counter") == st_b.get("counter") == head + 3
        and not st_a.get("behind")
        and not st_b.get("behind"),
        f"{st_a} / {st_b}",
    )
    synced = ward_relay.sync(session_a(), wardd_a)
    shown = screens_a.take()
    step(
        f"with the whole path on its host, device 1 adopts #{head + 3} across the rollback",
        synced.get("counter") == head + 3 and "discarded" in shown.lower(),
        f"{synced} | {shown}",
    )


# A BIP-388 wallet policy as a sticky record: what F1.6 keeps under the policy's name. The
# registration itself (parsing, the policy screen) is not in this firmware yet; the record is.
POLICY_ID = b"policy:alice-bob-2of2"
POLICY = b"wsh(sortedmulti(2,@0/**,@1/**)) @0=[d34db33f/48'/0'/0'/2']xpubA @1=[b0b0cafe/48'/0'/0'/2']xpubB"


def sticky_policy(
    step: t.Callable[..., None],
    prep: t.Callable[..., None],
    run_dir: Path,
    client_a: t.Any,
    credential_a: bytes | None,
    wardd_a: ward_relay.WarddClient,
    screens_a: Screens,
    client_b: t.Any,
    credential_b: bytes | None,
    wardd_b: ward_relay.WarddClient,
    screens_b: Screens,
) -> None:
    """STICKY POLICIES: a wallet policy kept on the device, backed up automatically, restored on
    another device of the wallet only on its user's confirmation.

    Device 1 registers the policy -- held in its offline store, queued -- and its next flush backs
    it up to WARD without asking anything more: the WM accepts the transition and the relay
    carries it to host 2's wardd. Device 1 keeps its own copy. Device 2, synced, restores the
    policy from WARD into its own offline store only after its user confirms, verified against
    the head it adopted; then it reads it with no host proof and no WM, and keeping the identical
    policy again is a no-op that asks nothing."""
    print(
        "== WARD stack: sticky policies: backed up automatically, restored on confirmation",
        flush=True,
    )

    # device 1 registers the policy: on its screen, into its offline store, queued for backup
    a = new_session(client_a, 1)
    ward_relay.open_store(a, wardd_a, evolu_node=evolu_node(a, credential_a))
    before = ward_relay.sync(a, wardd_a)["counter"]
    ward.queue_set_entry(a, APP_ID, POLICY_ID, POLICY)
    shown = screens_a.take()
    held = ward.queue_get_entry(a, APP_ID, POLICY_ID)
    screens_a.take()
    step(
        "device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup",
        held.value == POLICY and bool(held.pending),
        shown,
    )

    # its next flush backs it up to WARD: nothing more is asked of the user
    flushed = ward_relay.flush(a, wardd_a)
    asked = screens_a.take()
    step(
        "device 1's next flush backed policy alice-bob-2of2 up to WARD without asking: one transition, accepted by the WM",
        # nothing about the policy: a notice left by an earlier scenario (a rollback another
        # device made) may still show as the flush syncs, and is not a question about this
        flushed.get("counter") == before + 1
        and flushed.get("published") == 1
        and "alice-bob-2of2" not in asked,
        f"{flushed} screens={asked!r}",
    )
    kept = ward.queue_get_entry(a, APP_ID, POLICY_ID)
    screens_a.take()
    step(
        "device 1 still keeps policy alice-bob-2of2 offline after the backup: its queued record became a kept copy",
        kept.value == POLICY and not kept.pending,
        f"pending={kept.pending}",
    )
    st_b = wait_replica(wardd_b, before + 1)
    step(
        "host 2's wardd received device 1's policy backup from the relay",
        st_b.get("counter") == before + 1,
        str(st_b),
    )

    # device 2 restores it from WARD: verified against the head it adopts, on its user's say
    b = new_session(client_b, 2)
    ward_relay.open_store(b, wardd_b, evolu_node=evolu_node(b, credential_b))
    synced = ward_relay.sync(b, wardd_b)
    screens_b.take()
    ward.pin_cached_entry(b, APP_ID, POLICY_ID, ward_relay.WarddProvider(wardd_b))
    shown = screens_b.take()
    step(
        f"device 2 restored policy alice-bob-2of2 from WARD after its user confirmed: verified against #{synced.get('counter', -1)} and kept on the device",
        "Keepforofflineuse" in shown and "alice-bob-2of2" in shown,
        shown,
    )

    # offline: no host proof, no WM -- the device's own copy
    prep("the stack takes the WM down", switch_wm(run_dir, down=True))
    offline = new_session(client_b, 2)
    copy = ward.queue_get_entry(offline, APP_ID, POLICY_ID)
    screens_b.take()
    step(
        "device 2 reads policy alice-bob-2of2 from its own offline store, with no host proof and no Manager",
        copy.value == POLICY and not copy.pending,
        f"pending={copy.pending}",
    )
    prep("the stack brings the WM back up", switch_wm(run_dir, down=False))

    # keeping the identical policy again changes nothing and asks nothing
    again = new_session(client_b, 2)
    ward_relay.open_store(again, wardd_b, evolu_node=evolu_node(again, credential_b))
    ward_relay.sync(again, wardd_b)
    screens_b.take()
    done = ward.pin_cached_entry(
        again, APP_ID, POLICY_ID, ward_relay.WarddProvider(wardd_b)
    )
    asked = screens_b.take()
    step(
        "device 2 keeping the identical policy alice-bob-2of2 again is a no-op that asks nothing",
        not asked and "already kept offline" in str(done),
        f"{done} screens={asked!r}",
    )


def revert_hides_a_queued_conflict(ctx: Ctx) -> None:
    """GAP: A REVERT HIDES A QUEUED CONFLICT (docs/ward/use-cases/issues/
    revert_hides_a_queued_conflict.md). Device 1 queues changes to revisit_x and revisit_y with
    their current values in view; device 2 reverts the wallet to a head where revisit_x held an
    older value and revisit_y did not exist. Device 1's flush then publishes both over the revert
    without the conflict question: a reverted leaf keeps the `C_leaf` of the write that first made
    it, at or below the queued change's base, and an absent entry is "nothing to overwrite". The
    REVISIT steps record the gap, not protections to keep: once it is fixed, the flush asks."""
    step = ctx.step
    print("== WARD stack: GAP: a revert hides a queued conflict", flush=True)
    wardd_a, screens_a = ctx.wardd_a, ctx.screens_a
    wardd_b, screens_b = (
        t.cast(ward_relay.WarddClient, ctx.wardd_b),
        t.cast(Screens, ctx.screens_b),
    )
    provider_b = t.cast(ward_relay.WarddProvider, ctx.provider_b)
    a = ctx.a = new_session(ctx.client, 1)
    ward_relay.sync(a, wardd_a)
    screens_a.take()
    # the revert target holds revisit_x = v1 and no revisit_y; the head holds v2 and y1
    target = _prep_write(ctx, b"revisit_x", b"v1")
    target_root = ward_relay.status(wardd_a).get("root")
    _prep_write(ctx, b"revisit_x", b"v2")
    head = _prep_write(ctx, b"revisit_y", b"y1")

    ward.queue_set_entry(a, APP_ID, b"revisit_x", b"v3")
    ward.queue_set_entry(a, APP_ID, b"revisit_y", b"y2")
    screens_a.take()
    queued = [
        ward.queue_get_entry(a, APP_ID, name) for name in (b"revisit_x", b"revisit_y")
    ]
    screens_a.take()
    step(
        "device 1 queued revisit_x = v3 and revisit_y = y2 with v2 and y1 in view",
        all(q.pending for q in queued),
        " / ".join(f"value={q.value!r} pending={q.pending}" for q in queued),
    )

    wait_replica(wardd_b, head)
    b = new_session(ctx.client_b, 2)
    ward_relay.sync(b, wardd_b)
    screens_b.take()
    rolled = ward_relay.revert(
        b, wardd_b, target, bytes.fromhex(target_root) if target_root else None
    )
    shown = screens_b.take()
    step(
        "device 2 reverted the wallet to the head where revisit_x = v1 and revisit_y is absent",
        rolled.get("counter") == head + 1 and rolled.get("root") == target_root,
        f"{rolled} | {shown}",
    )

    wait_replica(wardd_a, head + 1)
    synced = ward_relay.sync(a, wardd_a)
    shown = screens_a.take()
    still = ward.queue_get_entry(a, APP_ID, b"revisit_x")
    screens_a.take()
    step(
        "device 1 synced across the revert, was told changes were discarded, and still holds its queued changes",
        synced.get("counter") == head + 1
        and "discarded" in shown.lower()
        and bool(still.pending),
        f"{synced} | pending={still.pending} | {shown}",
    )

    flushed = ward_relay.flush(a, wardd_a, max_batch=8)
    shown = screens_a.take()
    # the revert is #head+1; the batch moves the counter once per change it carries
    step(
        "GAP: device 1 flushed both changes over the revert, and no conflict question was asked",
        flushed.get("counter") == head + 3
        and flushed.get("published") == 1
        and "conflicting" not in shown.lower(),
        f"{flushed} | {shown}",
    )

    wait_replica(wardd_b, head + 3)
    b = new_session(ctx.client_b, 2)
    ward_relay.sync(b, wardd_b)
    screens_b.take()
    ward.get_entry(b, APP_ID, b"revisit_x", provider_b)
    shown = screens_b.take()
    step(
        "device 2 reads revisit_x = v3: for this entry the revert no longer holds",
        "v3" in shown and "v1" not in shown,
        shown,
    )
    ward.get_entry(b, APP_ID, b"revisit_y", provider_b)
    shown = screens_b.take()
    step(
        "device 2 reads revisit_y = y2: the entry the revert removed is back",
        "y2" in shown and "notfound" not in shown.lower().replace(" ", ""),
        shown,
    )


def enter_revert_hides_a_queued_conflict(ctx: Ctx) -> None:
    # host 2's wardd, with the wallet's store open; the section writes and syncs both devices
    _prep_device_2(ctx, None)


def mvp_session(
    step: t.Callable[..., None],
    args: argparse.Namespace,
    token: str,
    client_a: t.Any,
    credential_a: bytes | None,
    wardd_a: ward_relay.WarddClient,
    screens_a: Screens,
) -> None:
    """THE MVP: sticky policies with no WARD Manager in the stack at all.

    The firmware is built `--ward-without-wm` and both wardds run `--without-wm`: nothing is ever
    attested, and a sync is a catch-up along the wallet's own chain that the device persists.
    Device 1 registers the policy and its next flush backs it up; device 2 catches up to the
    backup, restores the policy on its user's confirmation, reads it offline, and keeping the
    identical policy again asks nothing -- the MVP variants of the WM session's last steps."""
    run_dir = Path(os.environ["WARD_STACK_RUN_DIR"])
    print(
        "== WARD stack: MVP session: sticky policies with no WARD Manager", flush=True
    )
    a = new_session(client_a, 1)
    ward_relay.open_store(a, wardd_a, evolu_node=evolu_node(a, credential_a))
    if os.environ.get("WARD_QM_URL"):
        owner = str(replication(ward_relay.status(wardd_a))["ownerId"])
        owner_limit(owner, STORAGE)
        st = wait_status(
            wardd_a, lambda s: replication(s).get("state") == "replicating"
        )
        step(
            "MVP: the Evolu relay admits the wallet once its Quota Manager holds storage for the owner",
            replication(st).get("state") == "replicating",
            str(replication(st)),
        )
    caught = ward_relay.catch_up(a, wardd_a)
    screens_a.take()
    before = caught.get("counter", -1)
    step(
        "MVP: device 1 caught up to the wallet's head along its own chain and persisted it, with no WARD Manager in the stack",
        before >= 0,
        str(caught),
    )

    ward.queue_set_entry(a, APP_ID, POLICY_ID, POLICY)
    shown = screens_a.take()
    held = ward.queue_get_entry(a, APP_ID, POLICY_ID)
    screens_a.take()
    step(
        "MVP: device 1 registered policy alice-bob-2of2 on its screen: kept in its offline store, queued for backup",
        held.value == POLICY and bool(held.pending),
        shown,
    )
    flushed = ward_relay.flush(a, wardd_a)
    asked = screens_a.take()
    step(
        "MVP: device 1's next flush backed policy alice-bob-2of2 up to WARD without asking, with no WARD Manager",
        flushed.get("counter") == before + 1
        and flushed.get("published") == 1
        and "alice-bob-2of2" not in asked,
        f"{flushed} screens={asked!r}",
    )

    # device 2 joins: host 2's wardd fills its replica from the relay
    (run_dir / "second.ready").touch()
    step(
        "MVP: the stack starts device 2 and host 2's wardd",
        wait_files(run_dir, ("wardd2.ready", "emulator2.ready")),
    )
    port_b = int(os.environ.get("TREZOR_UDP_PORT2") or args.port + 8)
    debug_b = DebugLink(UdpTransport(f"127.0.0.1:{port_b + 1}"), auto_interact=True)
    screens_b = Screens(debug_b, args.confirm_delay)
    try:
        client_b, credential_b = connect(
            "ward-stack-adapter-2", port_b, debug_b, screens_b, identity_file(2)
        )
        url_b = os.environ["WARDD2_SOCKET"]
        with ward_relay.WarddClient(token, url_b) as wardd_b:
            b = new_session(client_b, 2)
            ward_relay.open_store(b, wardd_b, evolu_node=evolu_node(b, credential_b))
            st_b = wait_replica(wardd_b, before + 1)
            step(
                "MVP: host 2's wardd received device 1's policy backup from the relay",
                st_b.get("counter") == before + 1,
                str(st_b),
            )
            synced = ward_relay.catch_up(b, wardd_b)
            screens_b.take()
            step(
                "MVP: device 2 caught up to the policy backup along the wallet's own chain and persisted it",
                synced.get("counter") == before + 1,
                str(synced),
            )
            ward.pin_cached_entry(
                b, APP_ID, POLICY_ID, ward_relay.WarddProvider(wardd_b)
            )
            shown = screens_b.take()
            step(
                "MVP: device 2 restored policy alice-bob-2of2 from WARD after its user confirmed, with no WARD Manager",
                "Keepforofflineuse" in shown and "alice-bob-2of2" in shown,
                shown,
            )
            offline = new_session(client_b, 2)
            copy = ward.queue_get_entry(offline, APP_ID, POLICY_ID)
            screens_b.take()
            step(
                "MVP: device 2 reads policy alice-bob-2of2 from its own offline store, with no host proof",
                copy.value == POLICY and not copy.pending,
                f"pending={copy.pending}",
            )
            again = new_session(client_b, 2)
            ward_relay.open_store(
                again, wardd_b, evolu_node=evolu_node(again, credential_b)
            )
            ward_relay.catch_up(again, wardd_b)
            screens_b.take()
            done = ward.pin_cached_entry(
                again, APP_ID, POLICY_ID, ward_relay.WarddProvider(wardd_b)
            )
            asked = screens_b.take()
            step(
                "MVP: device 2 keeping the identical policy alice-bob-2of2 again is a no-op that asks nothing",
                not asked and "already kept offline" in str(done),
                f"{done} screens={asked!r}",
            )
    finally:
        debug_b.close()


if __name__ == "__main__":
    sys.exit(main())
