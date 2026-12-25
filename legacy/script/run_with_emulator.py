#!/usr/bin/env python3
"""Run a command against the emulator, started with empty storage and loaded with the
SLIP-14 seed, similar to `core/emu.py --temporary-profile --slip0014 --command`.

Usage: script/run_with_emulator.py COMMAND [ARGS]...

The emulator is `firmware/trezor.elf`, or `EMULATOR_BINARY` if set. The command finds it
using `TREZOR_PATH`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import trezorlib.debuglink
from trezorlib._internal.emulator import LegacyEmulator

LEGACY_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    executable = Path(
        os.environ.get("EMULATOR_BINARY", LEGACY_ROOT / "firmware" / "trezor.elf")
    )
    with tempfile.TemporaryDirectory() as profile_dir:
        emulator = LegacyEmulator(executable, profile_dir, headless=True)
        emulator.start()
        try:
            # Confirmations on the device are done using the DebugLink.
            trezorlib.debuglink.load_device(
                emulator.client.get_session(passphrase=None),
                [" ".join(["all"] * 12)],
                pin=None,
                passphrase_protection=False,
                label="SLIP-0014",
            )
            env = dict(os.environ, TREZOR_PATH="udp:127.0.0.1:21324")
            return subprocess.call(sys.argv[1:], env=env)
        finally:
            emulator.stop()


if __name__ == "__main__":
    sys.exit(main())
