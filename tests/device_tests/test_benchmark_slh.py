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

"""SLH-DSA benchmarks of a firmware built with --benchmark.

The firmware checks keys and signatures against known answers after each
timed run, so a passing run is also a correctness check. Each set is marked
slow: an operation takes seconds on the HASH peripheral, a minute in
software. The SPHINCS-family drafts (SHRINCS fallback, Bonsai, leanSPHINCS)
sign with the top tree cached only.

SLH_BENCH_BACKENDS=<comma-separated> limits the backends of the sets.
test_slh_names runs the benchmarks named by SLH_BENCH_NAMES instead (globs
over "<params>/<backend>/<op>"), SLH_BENCH_REPEAT times each.
SLH_BENCH_JSON=<file> saves every result as it arrives: "ms" (the mean),
"samples" (every run), "vectors" (known answers); core/tools/slh_tables.py
and slh_bench_summary.py make the tables.
"""

import fnmatch
import hashlib
import json
import os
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


# The FIPS 205 sets: official (ACVP) vectors and every operation.
FIPS_PARAMS = ("128s", "128f")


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
            # "ACVP ok" / "BIP 363 ok": also the official vectors.
            assert result.value.endswith("ok"), name
            # (None for Starknet L1's BLAKE2s: its known answers are the
            # host tests' reference, slh_blake2s_ref.py.)
            if (params in FIPS_PARAMS and not backend.endswith("blake2s")) or (
                params == "shrincs" and backend.startswith("sha2")
            ):
                assert result.value != "ok", f"{name}: no official vectors"
            VECTORS[f"{params}/{backend}"] = result.value
            save()
        for op in OPS:
            name = f"{PREFIX}{params}/{backend}/{op}"
            if name not in names:
                # The drafts have only the cached-top-tree signing.
                assert params not in FIPS_PARAMS, name
                continue
            session, result = run_one(session, name)
            assert result.unit == "ms" and result.value is not None
            assert float(result.value) > 0
            RESULTS[name] = float(result.value)
            save()
    save()


def test_slh_backends(session: Session) -> None:
    found = backends(slh_names(session))
    # One SHA-2 backend: the HASH peripheral, or software, fast or small.
    sha2 = {"sha2-hw-reseed", "sha2-opt", "sha2-small"} & set(found)
    assert len(sha2) == 1, found


def test_slh_kat(session: Session) -> None:
    for backend in selected(slh_names(session)):
        result = call(session, f"{PREFIX}kat/{backend}")
        assert result.value == "ok", backend


@pytest.mark.slow
def test_slh_128s(session: Session) -> None:
    run_params(session, "128s")


@pytest.mark.slow
def test_slh_128f(session: Session) -> None:
    """SLH-DSA-128f, in a build with it (SLH_HAVE_128F); skipped otherwise."""
    run_params(session, "128f")


@pytest.mark.slow
@pytest.mark.parametrize(
    "params", ("shrincs", "bonsai", "leansphincs128", "leansphincs160")
)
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
    short = [n[len(PREFIX) :] for n in slh_names(session) if n != LAST_RESULT]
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
