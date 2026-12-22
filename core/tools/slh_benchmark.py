#!/usr/bin/env python3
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

"""Run the SLH-DSA benchmarks of a --benchmark firmware and print a table.

Each operation runs `--repeat` times (one operation per request); the table
shows the median in milliseconds. The device or emulator is found as
trezorctl finds it (TREZOR_PATH, or the first one connected).

    core/tools/slh_benchmark.py --params 128s --params shrincs --json results.json
"""

from __future__ import annotations

import json
import statistics
import sys
import time
import typing as t
from pathlib import Path

import click

from trezorlib import benchmark, messages
from trezorlib.client import (
    AppManifest,
    TrezorClient,
    get_client,
    get_default_session,
)
from trezorlib.thp.pairing import SkipPairing, default_pairing_flow
from trezorlib.transport import get_transport

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slh_names  # noqa: E402

if t.TYPE_CHECKING:
    from trezorlib.client import Session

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
# One operation per request, at most about 75 s on hardware (SHA-2 128s in
# software; raise it for SHAKE).
TIMEOUT = 300
# How long to wait for the reply of a USB-stopped run before reconnecting.
STOP_REPLY_TIMEOUT = 5
LAST_RESULT = PREFIX + "last-result"
TITLES = {
    "128s": "SLH-DSA-128s",
    "shrincs": "SHRINCS fallback",
    "bonsai": "Bonsai",
    "leansphincs128": "leanSPHINCS-128",
    "leansphincs160": "leanSPHINCS-160 standard",
    "128f": "SLH-DSA-128f",
}
# The parameters behind each set (core/embed/sec/slh/slh_params.c).
PARAM_INFO = {
    "128s": "n 16, h 63, d 7, h' 9, FORS k 14 a 12, WOTS w 16, sig 7,856 B",
    "shrincs": "n 16, h 45, d 5, h' 9, FORS k 10 a 13, WOTS w 16, sig 5,776 B",
    "128f": "n 16, h 66, d 22, h' 3, FORS k 33 a 6, WOTS w 16, sig 17,088 B",
    "bonsai": (
        "n 20, layers 8/8/16 (kept 7/7/9), FORS k 18 a 10, "
        "WOTS+C w 8 (53 chains, sum 232), sig 7,812 B"
    ),
    "leansphincs128": (
        "n 16, layers 8/8/10, FORS k 24 a 10, "
        "WOTS+C w 4 (64 chains, sum 128), Keccak-256, sig 7,740 B"
    ),
    "leansphincs160": (
        "n 20, layers 5/5/20 (kept 5/5/10), FORS k 17 a 10, "
        "WOTS+C w 16 (40 chains, sum 375), Keccak-256 over ADRSc, sig 6,772 B"
    ),
}


def connect(path: str | None, app: AppManifest) -> tuple[TrezorClient, "Session"]:
    """Client and session, pairing on first use. A THP pairing by code also
    asks for a credential, kept in app, so reconnecting needs no code."""
    client = get_client(app, get_transport(path, prefix_search=True))
    if not client.pairing.is_paired():
        skip = SkipPairing in client.pairing.methods
        credential = default_pairing_flow(
            client.pairing,
            code_entry_callback=lambda: click.prompt("Code from the Trezor screen"),
            request_credential=not skip,
        )
        if credential is not None:
            app.credentials = [credential]
    return client, get_default_session(client)


class Device:
    def __init__(self, path: str | None) -> None:
        self.app = AppManifest(app_name="slh_benchmark")
        self.client, self.session = connect(path, self.app)
        self.path = self.client.transport.get_path()
        # The firmware lists the benchmarks by number: readable name -> the
        # name to send (slh_names.py).
        self.listed = slh_names.readable(benchmark.list_names(self.session).names)

    def call(self, name: str, timeout: float = TIMEOUT) -> str:
        result = self.session.call(
            messages.BenchmarkRun(name=self.listed.get(name, name)),
            expect=messages.BenchmarkResult,
            timeout=timeout,
        )
        if result.value is None:
            raise click.ClickException(f"{name}: no result")
        return result.value

    def reconnect(self) -> None:
        """After a USB-stopped run the device re-enumerates: new transport,
        client and THP channel."""
        try:
            self.client.transport.close()
        except Exception:
            pass
        deadline = time.monotonic() + TIMEOUT
        while True:
            try:
                self.client, self.session = connect(self.path, self.app)
                return
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)

    def run(self, name: str) -> float:
        """A reply lost on the way (seen once after a long operation over
        WebUSB) costs a reconnect and one retry."""
        try:
            return self._run(name)
        except Exception:
            self.reconnect()
            return self._run(name)

    def _run(self, name: str) -> float:
        if name.endswith("-usb-stopped"):
            # Runs between usb_stop() and usb_start(): the reply is normally
            # lost; reconnect and read the result.
            try:
                self.call(name, timeout=STOP_REPLY_TIMEOUT)
            except Exception:
                pass
            self.reconnect()
            return float(self.call(LAST_RESULT))
        return float(self.call(name))


@click.command()
@click.option("--params", "params_list", multiple=True, default=("128s",))
@click.option("--backend", "backend_list", multiple=True, help="Default: all.")
@click.option("--repeat", default=3, show_default=True)
@click.option("--json", "json_out", type=click.Path(dir_okay=False))
@click.option("-p", "--path", help="Transport path, as trezorctl takes it.")
@click.option(
    "--list",
    "list_only",
    is_flag=True,
    help="Print each benchmark with the name the firmware lists it by "
    "(what trezorctl benchmark run takes), and stop.",
)
def main(
    params_list: tuple[str, ...],
    backend_list: tuple[str, ...],
    repeat: int,
    json_out: str | None,
    path: str | None,
    list_only: bool,
) -> None:
    dev = Device(path)
    names = [n for n in dev.listed if n.startswith(PREFIX)]
    if not names:
        raise click.ClickException("firmware built without the SLH-DSA benchmarks")
    if list_only:
        for name in sorted(names):
            click.echo(f"{name}  {dev.listed[name]}")
        return
    backends = [n[len(PREFIX + "kat/") :] for n in names if "/kat/" in n]
    if backend_list:
        backends = [b for b in backends if b in backend_list]
    f = dev.client.features
    model = f.internal_model
    version = f"{f.major_version}.{f.minor_version}.{f.patch_version}"

    results: dict[str, list[float]] = {}
    for backend in backends:
        if dev.call(f"{PREFIX}kat/{backend}") != "ok":
            raise click.ClickException(f"{backend}: known answers differ")
    for params in params_list:
        for backend in backends:
            for op in OPS:
                name = f"{PREFIX}{params}/{backend}/{op}"
                if name not in names:
                    continue  # the drafts: cached-top-tree signing only
                samples = [dev.run(name) for _ in range(repeat)]
                results[name] = samples
                click.echo(f"{name}: {statistics.median(samples):.3f} ms", err=True)

    click.echo(f"\n{model}, firmware {version}, median of {repeat} runs")
    for params in params_list:
        # (On the *blake2s backends the two FIPS 205 sets are Starknet L1's
        # SLH-BLAKE2s-128s and SLH-BLAKE2s-128f, in the same table.)
        click.echo(f"\n{TITLES.get(params, params)} ({PARAM_INFO.get(params, '')})\n")
        click.echo(f"| {TITLES.get(params, params)} | " + " | ".join(OPS) + " |")
        click.echo("|---" * (len(OPS) + 1) + "|")
        for backend in backends:
            cells = [
                f"{statistics.median(results[key]):,.3f} ms"
                if (key := f"{PREFIX}{params}/{backend}/{op}") in results
                else ""
                for op in OPS
            ]
            click.echo(f"| {backend} | " + " | ".join(cells) + " |")
        click.echo()

    if json_out:
        with open(json_out, "w") as out:
            json.dump(
                {"model": model, "version": version, "ms": results},
                out,
                indent=2,
                sort_keys=True,
            )


if __name__ == "__main__":
    main()
