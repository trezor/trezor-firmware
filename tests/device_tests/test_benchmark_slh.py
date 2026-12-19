# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""SLH-DSA (FIPS 205) benchmarks of a firmware built with --benchmark.

Every backend of one hash family must sign the same bytes; the firmware
checks keys and signatures against known answers after each timed run, so
a passing run is also a correctness check. 128f runs by default; 128s takes
seconds per operation on hardware (a minute in software) and is marked slow,
as are the SPHINCS-family drafts (SHRINCS fallback, Bonsai, leanSPHINCS,
SHRIMPS: cost models, top-tree-cached signing only).

SLH_BENCH_BACKENDS=sha2-opt,sha2-hw-ctx limits the backends of the sets.
test_slh_names runs the benchmarks named by SLH_BENCH_NAMES instead (globs
over "<params>/<backend>/<op>"), SLH_BENCH_REPEAT times each.
SLH_BENCH_JSON=<file> saves every result as it arrives: "ms" (the mean),
"samples" (every run), "vectors" (known answers); core/tools/slh_tables.py
makes the tables, core/tools/slh_experiments.py runs whole experiments.
"""

import fnmatch
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

import pytest

from trezorlib import benchmark, device, messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import TrezorFailure
from trezorlib.transport import get_transport

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "tools"))
from slh_names import readable  # noqa: E402  # pyright: ignore[reportMissingImports]

pytestmark = pytest.mark.models("core")

PREFIX = "slh/"
OPS = (
    "keygen",
    "sign",
    "sign-usb-masked",
    "sign-usb-stopped",
    "sign-cached",
    "sign-cached-usb-masked",
    "sign-cached-usb-stopped",
    "verify",
)
# "-usb-masked": the kernel masks the USB interrupt for the call;
# "-usb-stopped": usb_stop() ... usb_start() around it.
RESULTS: dict[str, float] = {}
SAMPLES: dict[str, list[float]] = {}
VECTORS: dict[str, str] = {}
# "-steptimes" benchmarks: per run, [begin us, [step us, ...], finish us].
STEPS: dict[str, list] = {}
# One operation per request; the device replies only when it is done. SHA-2
# 128s in software takes about 75 s, on SHAKE (6.5 times slower) a signature
# about 8 min and a cached redundant one about 14 min.
# One benchmark call: a redundant signature on software SHAKE runs well past
# 15 min. SLH_BENCH_TIMEOUT (seconds) overrides.
TIMEOUT = int(os.environ.get("SLH_BENCH_TIMEOUT", "7200"))
# How long to wait for the reply of a USB-stopped run before reconnecting.
STOP_REPLY_TIMEOUT = 5
LAST_RESULT = PREFIX + "last-result"
HASH_CONTEXT_TESTS = (PREFIX + "hash-context", PREFIX + "hash-context-usb-masked")
HASH_CONTEXT_SOAK = PREFIX + "hash-context-soak"
HASH_LIVENESS_TEST = PREFIX + "hash-liveness"
HASH_START_BENCHES = (
    PREFIX + "hash-start-bench",
    PREFIX + "hash-start-bench-usb-masked",
)
HASH_PREEMPTION_TEST = PREFIX + "hash-preemption"
# slh_hw_context_test (core/embed/sec/slh/tests/slh_hw_context_probe.c): two
# seed blocks, 48 first words, 129 tails, 8 start methods; then four rounds
# of three assembly digests, each started three ways; one register poisoned
# in one method and sixteen in another.
HASH_CONTEXT_DIGESTS = 2 * 48 * 129 * 8
HASH_CONTEXT_ROUTINES = 2 * 48 * 4 * 9
HASH_CONTEXT_POISONS = 2 * 48 * 129 * (1 + 16)
# Context registers the driver restores (CSR0..21).
HASH_CONTEXT_RESTORED = (1 << 22) - 1


# The firmware lists the SLH-DSA benchmarks by number (core/tools/slh_names.py):
# readable name -> the name to send.
LISTED: dict[str, str] = {}


def slh_names(session: Session) -> list[str]:
    try:
        listed = benchmark.list_names(session).names
    except TrezorFailure:
        pytest.skip("firmware built without --benchmark")
    LISTED.clear()
    LISTED.update(readable(listed))
    names = [name for name in LISTED if name.startswith(PREFIX)]
    if not names:
        pytest.skip("firmware built without the SLH-DSA benchmarks")
    return names


def backends(names: list[str]) -> list[str]:
    return [name[len(PREFIX + "kat/") :] for name in names if "/kat/" in name]


def selected(names: list[str]) -> list[str]:
    """The backends to time: SLH_BENCH_BACKENDS (comma-separated), or all."""
    only = os.environ.get("SLH_BENCH_BACKENDS")
    found = backends(names)
    if not only:
        return found
    return [b for b in found if b in only.split(",")]


def call(session: Session, name: str) -> messages.BenchmarkResult:
    return session.call(
        messages.BenchmarkRun(name=LISTED.get(name, name)),
        expect=messages.BenchmarkResult,
        timeout=TIMEOUT,
    )


def reconnect(session: Session) -> Session:
    """A new session once the device is back on the bus: a USB-stopped run
    re-enumerates it, so the transports, the client and the THP channel are
    all new (debuglink pairs again)."""
    ctx = session.test_ctx
    path = ctx.transport.get_path()
    for transport in (ctx.transport, ctx.debug.transport):
        try:
            transport.close()
        except Exception:
            pass
    deadline = time.monotonic() + TIMEOUT
    while True:
        try:
            transport = get_transport(path)
            ctx.transport = transport
            ctx.debug.transport = transport.find_debug()
            ctx.debug.open()
            ctx.reset_instance()
            return ctx.get_session()
        except Exception:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def run_usb_stopped(
    session: Session, name: str
) -> tuple[Session, messages.BenchmarkResult]:
    """The device runs the benchmark between usb_stop() and usb_start(), so
    the reply to the request is normally lost; reconnect and read the result."""
    try:
        session.call(
            messages.BenchmarkRun(name=LISTED.get(name, name)),
            expect=messages.BenchmarkResult,
            timeout=STOP_REPLY_TIMEOUT,
        )
    except Exception:
        pass  # the device left the bus
    session = reconnect(session)
    return session, call(session, LAST_RESULT)


def run_one(session: Session, name: str) -> tuple[Session, messages.BenchmarkResult]:
    """Run one benchmark. A reply lost on the way (seen once after a long
    operation over WebUSB) costs a reconnect and one retry."""
    for attempt in (1, 2):
        try:
            if name.endswith("-usb-stopped"):
                return run_usb_stopped(session, name)
            return session, call(session, name)
        except Exception:
            if attempt == 2:
                raise
            session = reconnect(session)
    raise AssertionError  # not reached


def save() -> None:
    """Write what is measured so far to SLH_BENCH_JSON (after every
    result: a long run that fails late keeps its timings)."""
    out = os.environ.get("SLH_BENCH_JSON")
    if out:
        with open(out, "w") as f:
            json.dump(
                {
                    "ms": RESULTS,
                    "samples": SAMPLES,
                    "vectors": VECTORS,
                    "steps": STEPS,
                },
                f,
                indent=2,
                sort_keys=True,
            )


def run_params(session: Session, params: str) -> None:
    names = slh_names(session)
    if not any(name.startswith(f"{PREFIX}{params}/") for name in names):
        pytest.skip(f"{params} not built (the firmware's SLH profiles leave it out)")
    for backend in selected(names):
        if not any(n.startswith(f"{PREFIX}{params}/{backend}/") for n in names):
            continue  # e.g. blake2: Bonsai's hash only
        # The set's test vectors on this backend first: key, signature and
        # verification against the known answers.
        name = f"{PREFIX}{params}/{backend}/known-answers"
        if name in names:
            session, result = run_one(session, name)
            # "ACVP ok" / "BIP ok": also the official vectors.
            assert result.value.endswith("ok"), name
            if params in ("128s", "128f") or (
                params == "shrincs" and backend.startswith("sha2")
            ):
                assert result.value != "ok", f"{name}: no official vectors"
            VECTORS[f"{params}/{backend}"] = result.value
            save()
        for op in OPS:
            name = f"{PREFIX}{params}/{backend}/{op}"
            if name not in names:
                # The drafts have only the cached-top-tree signing.
                assert params not in ("128s", "128f"), name
                continue
            session, result = run_one(session, name)
            assert result.unit == "ms" and result.value is not None
            assert float(result.value) > 0
            RESULTS[name] = float(result.value)
            save()
    save()


def test_slh_backends(session: Session) -> None:
    names = slh_names(session)
    found = backends(names)
    # Software backends are built everywhere.
    for backend in ("sha2-opt", "shake"):
        assert backend in found
    # The HASH peripheral backends come together, or not at all.
    assert ("sha2-hw-reseed" in found) == ("sha2-hw-ctx" in found)
    if "sha2-hw-ctx-exact" in found:
        assert "sha2-hw-ctx" in found


def test_slh_kat(session: Session) -> None:
    for backend in selected(slh_names(session)):
        result = call(session, f"{PREFIX}kat/{backend}")
        assert result.value == "ok", backend


def check_hash_context(result: messages.BenchmarkResult) -> str:
    """Checks one slh_hw_context_test record and returns a line about it."""
    assert result.unit == "silicon ID/digests/routines/poison kept/lost/after INIT/seed"
    assert result.value is not None
    silicon, digests, routines, kept, lost, survived, seed = result.value.split("/")
    assert int(silicon, 16) != 0
    assert int(digests) == HASH_CONTEXT_DIGESTS
    assert int(routines) == HASH_CONTEXT_ROUTINES
    assert int(kept) + int(lost) == HASH_CONTEXT_POISONS
    return (
        f"silicon {silicon}, seed {seed}: {digests} digests and {routines} routine "
        f"results match; of {HASH_CONTEXT_POISONS} other values written into "
        f"unrestored registers {kept} read back, {survived} survived INIT"
    )


@pytest.mark.parametrize("name", HASH_CONTEXT_TESTS)
def test_slh_hash_context(session: Session, name: str) -> None:
    names = slh_names(session)
    if "sha2-hw-ctx" not in backends(names):
        pytest.skip("firmware has no hardware context backend")
    assert name in names
    print(f"{name}: {check_hash_context(call(session, name))}")


def test_slh_hash_context_soak(session: Session) -> None:
    """SLH_HASH_SOAK_ROUNDS runs (default 3) of the context test, each with
    new seed blocks, first words, tails and predecessor states. A failure
    names its seed."""
    names = slh_names(session)
    if HASH_CONTEXT_SOAK not in names:
        pytest.skip("firmware has no hardware context soak test")
    rounds = int(os.environ.get("SLH_HASH_SOAK_ROUNDS", "3"))
    seeds = set()
    for i in range(rounds):
        result = call(session, HASH_CONTEXT_SOAK)
        line = check_hash_context(result)
        assert result.value is not None
        seeds.add(result.value.split("/")[-1])
        print(f"round {i + 1}/{rounds}: {line}")
    assert len(seeds) == rounds or rounds > 1000
    print(
        f"{rounds} rounds, {rounds * (HASH_CONTEXT_DIGESTS + HASH_CONTEXT_ROUTINES)} "
        "results compared with software SHA-256"
    )


def test_slh_hash_liveness(session: Session) -> None:
    """Which context registers a restore has to write: the ones whose
    captured value is not what INIT leaves in them. Read-only on purpose (a
    wrong value in a restored register froze a Safe 7 until a power cycle).
    Then the digests with only those of CSR0..21 written."""
    if HASH_LIVENESS_TEST not in slh_names(session):
        pytest.skip("firmware has no hardware context liveness test")
    result = call(session, HASH_LIVENESS_TEST)
    assert result.unit == "HASH context liveness" and result.value is not None
    words = [int(word) for word in result.value.split("/")]
    silicon, states = words[0], words[1]
    differs = words[2] | words[3] << 32
    varies = words[4] | words[5] << 32
    init_nonzero = words[6] | words[7] << 32
    joint_cases, joint_failures, baseline_failures = words[8:11]

    def registers(mask: int) -> str:
        return ",".join(str(i) for i in range(38) if mask >> i & 1) or "none"

    print(
        f"silicon {silicon:08x}, {states} states\n"
        f"  captured value differs from the value after INIT: CSR {registers(differs)}\n"
        f"  captured value depends on the state: CSR {registers(varies)}\n"
        f"  not zero after INIT: CSR {registers(init_nonzero)}\n"
        f"  restored by the driver although INIT already leaves the value: "
        f"CSR {registers(HASH_CONTEXT_RESTORED & ~differs)}\n"
        f"  differ but are left out by the driver (the engine ignores them): "
        f"CSR {registers(differs & ~HASH_CONTEXT_RESTORED)}\n"
        f"  only the differing registers of CSR0..21 written: "
        f"{joint_cases - joint_failures}/{joint_cases} digests match"
    )
    assert silicon != 0 and states == 18 and joint_cases == 18
    assert baseline_failures == 0
    # CSR1 is the pending data word, and none of the test's is zero.
    assert differs >> 1 & 1
    assert joint_failures == 0


@pytest.mark.parametrize("name", HASH_START_BENCHES)
def test_slh_hash_start_bench(session: Session, name: str) -> None:
    """Cycles per F and per tree node of the assembly digests, from the
    seed block, from the driver's context and from a context captured with
    the first word; SLH_HASH_BENCH_BATCHES batches (default 10). The firmware
    compares every result with software SHA-256."""
    if name not in slh_names(session):
        pytest.skip("firmware has no hardware start benchmark")
    batches = int(os.environ.get("SLH_HASH_BENCH_BATCHES", "10"))
    kinds = ("seed block", "context", "context, own first word")
    chain: list[list[float]] = [[], [], []]
    node: list[list[float]] = [[], [], []]
    silicon = 0
    for _ in range(batches):
        result = call(session, name)
        assert result.unit == "HASH start cycles" and result.value is not None
        words = [int(word) for word in result.value.split("/")]
        silicon, steps, nodes = words[0:3]
        assert silicon != 0 and steps > 0 and nodes > 0
        for kind in range(3):
            chain[kind].append(words[3 + kind] / steps)
            node[kind].append(words[6 + kind] / nodes)
    print(f"{name}: silicon {silicon:08x}, {batches} batches, cycles per digest")
    for title, samples in (("F", chain), ("H", node)):
        base = statistics.median(samples[0])
        for kind in range(3):
            values = samples[kind]
            median = statistics.median(values)
            assert min(values) > 0
            print(
                f"  {title} {kinds[kind]:24s} median {median:7.1f}  "
                f"min {min(values):7.1f}  max {max(values):7.1f}  "
                f"{100 * (median / base - 1):+6.1f}% vs seed block"
            )


def test_slh_hash_preemption(session: Session) -> None:
    if HASH_PREEMPTION_TEST not in slh_names(session):
        pytest.skip("requires a T3W1 benchmark build with SLH_HW_TIM6_PROBE=1")
    result = call(session, HASH_PREEMPTION_TEST)
    assert result.unit == "HASH timer sweep" and result.value is not None
    silicon, unmasked, masked, hits, masked_hits, sites, masked_sites, _, _ = map(
        int, result.value.split("/")
    )
    assert silicon != 0
    assert unmasked == masked == 2 * 384
    assert hits > 0 and masked_hits == masked_sites == 0
    print(f"silicon {silicon:08x}, {hits} in-burst IRQs, STRD PC bitmap {sites:03x}")


@pytest.mark.slow
def test_slh_checked_signing(session: Session) -> None:
    """128s on the saved context with every signed root rebuilt in software
    and a software verification (about a minute)."""
    names = slh_names(session)
    name = f"{PREFIX}128s/sha2-hw-ctx/sign-checked"
    if name not in names:
        pytest.skip("firmware has no hardware SHA-256 backend")
    session, result = run_one(session, name)
    assert result.unit == "ms" and result.value is not None
    assert float(result.value) > 0
    print(f"{name}: {result.value} ms")


def test_slh_128f(session: Session) -> None:
    run_params(session, "128f")


@pytest.mark.slow
def test_slh_128s(session: Session) -> None:
    run_params(session, "128s")


@pytest.mark.slow
@pytest.mark.parametrize("params", ("shrincs", "bonsai", "lean", "shrimps"))
def test_slh_drafts(session: Session, params: str) -> None:
    """SPHINCS-family drafts (cost models): signing with the top tree cached;
    the SHRINCS fallback also without it."""
    run_params(session, params)


def _cache_path(name: str) -> str | None:
    """SLH_BENCH_CACHE_DIR/<SLH_BENCH_FW_HASH>__<name>.json: one benchmark's
    result for one firmware image, so a restarted run skips it."""
    cache = os.environ.get("SLH_BENCH_CACHE_DIR")
    fw = os.environ.get("SLH_BENCH_FW_HASH")
    if not cache or not fw:
        return None
    return os.path.join(cache, f"{fw}__{name.replace('/', '_')}.json")


def _cache_write(path: str | None, data: dict) -> None:
    if path is None:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(path + ".tmp", path)


def test_slh_names(session: Session) -> None:
    """The benchmarks named by SLH_BENCH_NAMES: comma-separated globs over
    "<params>/<backend>/<op>" (or "kat/<backend>"), each SLH_BENCH_REPEAT
    times (default 1); the mean in "ms", every run in "samples". With
    SLH_BENCH_CACHE_DIR and SLH_BENCH_FW_HASH every result is also kept in a
    file of its own per firmware image, and a benchmark that has one is not
    run again; the benchmarks the patterns select are recorded too
    (<hash>__selected__<patterns hash>.json), so a caller can tell a
    finished firmware without asking the device."""
    patterns = os.environ.get("SLH_BENCH_NAMES")
    if not patterns:
        pytest.skip("SLH_BENCH_NAMES not set")
    repeat = int(os.environ.get("SLH_BENCH_REPEAT", "1"))
    # Resume: what an earlier, interrupted run saved is kept and not timed
    # again.
    out = os.environ.get("SLH_BENCH_JSON")
    if out and os.path.exists(out):
        with open(out) as f:
            old = json.load(f)
        RESULTS.update(old.get("ms", {}))
        SAMPLES.update(old.get("samples", {}))
        VECTORS.update(old.get("vectors", {}))
        STEPS.update(old.get("steps", {}))
    untimed = (
        LAST_RESULT,
        HASH_PREEMPTION_TEST,
        HASH_CONTEXT_SOAK,
        HASH_LIVENESS_TEST,
        *HASH_START_BENCHES,
        *HASH_CONTEXT_TESTS,
    )
    short = [n[len(PREFIX) :] for n in slh_names(session) if n not in untimed]
    chosen = [
        n for n in short if any(fnmatch.fnmatchcase(n, p) for p in patterns.split(","))
    ]
    selected = _cache_path(
        "selected__" + hashlib.sha256(f"{patterns}|{repeat}".encode()).hexdigest()[:8]
    )
    if not chosen and os.environ.get("SLH_BENCH_OPTIONAL") == "1":
        # Recorded too: a caller sees this firmware is done with them.
        _cache_write(selected, {"patterns": patterns, "repeat": repeat, "names": []})
        pytest.skip(f"no benchmark matches {patterns}")
    assert chosen, f"no benchmark matches {patterns}"
    _cache_write(selected, {"patterns": patterns, "repeat": repeat, "names": chosen})
    for short_name in chosen:
        name = PREFIX + short_name
        cached = _cache_path(name)
        if cached and os.path.exists(cached):
            with open(cached) as f:
                c = json.load(f)
            if "vector" in c:
                VECTORS[short_name.removesuffix("/known-answers")] = c["vector"]
            elif len(c.get("samples", ())) >= repeat:
                RESULTS[name] = c["ms"]
                SAMPLES[name] = c["samples"]
                if "steps" in c:
                    STEPS[name] = c["steps"]
            save()
            continue  # this firmware's result, kept from an earlier run
        if short_name.removesuffix("/known-answers") in VECTORS or (
            len(SAMPLES.get(name, ())) >= repeat
        ):
            continue  # saved by an earlier run
        if short_name.startswith("kat/") or short_name.endswith("/known-answers"):
            session, result = run_one(session, name)
            assert result.value is not None and result.value.endswith("ok"), name
            key = short_name.removesuffix("/known-answers")
            VECTORS[key] = result.value
            _cache_write(cached, {"name": name, "vector": result.value})
            save()
            continue
        runs = []
        steps = []
        for _ in range(repeat):
            session, result = run_one(session, name)
            assert result.unit == "ms" and result.value is not None
            # "-steptimes": "<ms>;<begin us>;<step us>,...;<finish us>".
            ms, *parts = result.value.split(";")
            runs.append(float(ms))
            if len(parts) == 3:
                begin, each, finish = parts
                steps.append(
                    [int(begin), [int(x) for x in each.split(",")], int(finish)]
                )
            elif parts:
                # "-grind": every message's profile fields.
                steps.append([[int(x) for x in m.split(",")] for m in parts])
        RESULTS[name] = sum(runs) / len(runs)
        SAMPLES[name] = runs
        entry = {"name": name, "ms": RESULTS[name], "samples": runs}
        if steps:
            STEPS[name] = entry["steps"] = steps
        _cache_write(cached, entry)
        save()


def test_slh_reboot_to_bootloader(session: Session) -> None:
    """For core/tools/slh_experiments.py, before it flashes a variant."""
    if os.environ.get("SLH_BENCH_REBOOT") != "1":
        pytest.skip("SLH_BENCH_REBOOT not set")
    device.reboot_to_bootloader(session)
