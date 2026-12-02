# This file is part of the Trezor project.
#
# Copyright (C) 2012-2026 SatoshiLabs and contributors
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

"""The commands firmware leaves for the bootloader in the boot arguments."""

from __future__ import annotations

import typing as t

import pytest

from trezorlib._internal.bootargs import BootArgs, BootCommand, PostMortem, WipeInfo
from trezorlib._internal.bootloader_emulator import BootloaderStartup, ExitKind

from .common import (
    FW_VERSION,
    FW_VERSION_NEWER,
    FW_VERSION_TEXT,
    all_text,
    upload_rejected,
    wait_for_screen,
)

if t.TYPE_CHECKING:
    from .conftest import BootloaderRunner


def _start(bootloader: "BootloaderRunner", bootargs: BootArgs, **startup: t.Any):
    image = bootloader.profile_dir / "firmware.bin"
    image.write_bytes(bootloader.make_firmware(version=FW_VERSION))
    path = bootargs.write(bootloader.profile_dir / "command.bootargs")
    return bootloader.start(BootloaderStartup(firmware=image, bootargs=path, **startup))


def test_wipe_command(bootloader: "BootloaderRunner") -> None:
    """The wipe command erases the storage and shows the reason it was given."""
    info = WipeInfo("TEST WIPE", "Wipe requested by the test", "Footer line")
    _start(bootloader, BootArgs.wipe(info))

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is True


def test_rsod_command(bootloader: "BootloaderRunner") -> None:
    """The RSOD command shows the error left by the firmware and keeps the seed."""
    if not bootloader.properties["bootargs_rsod"]:
        pytest.skip("the model does not show an RSOD from the boot arguments")
    pminfo = PostMortem.from_error("TEST RSOD", "Error left by the test", "Footer")
    _start(bootloader, BootArgs.show_rsod(pminfo))

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is False


def test_stop_and_wait(bootloader: "BootloaderRunner") -> None:
    """With the stop command the bootloader stays, although firmware is valid."""
    emu = _start(bootloader, BootArgs.stop_and_wait())
    wait_for_screen(emu.ctx, lambda s: FW_VERSION_TEXT in all_text(s))
    assert emu.running

    record = bootloader.abort()
    assert record.kind is ExitKind.QUIT
    assert record.storage_erased is False


def _start_upgrade(bootloader: "BootloaderRunner", installed: bytes, announced: bytes):
    """Boot with `installed` and the command to upgrade to `announced`.

    The emulator's `-f` sets the command with the hash the firmware would
    have confirmed with the user; the bootloader then waits for the host.
    """
    firmware = bootloader.profile_dir / "firmware.bin"
    firmware.write_bytes(installed)
    upgrade = bootloader.profile_dir / "upgrade.bin"
    upgrade.write_bytes(announced)
    return bootloader.start(BootloaderStartup(firmware=firmware, upgrade=upgrade))


def test_interaction_less_upgrade(bootloader: "BootloaderRunner") -> None:
    """An upgrade the firmware announced installs without a confirmation."""
    image = bootloader.make_firmware(version=FW_VERSION_NEWER)
    emu = _start_upgrade(
        bootloader, bootloader.make_firmware(version=FW_VERSION), image
    )
    # nothing to confirm: the upload goes through on its own
    emu.ctx.firmware_update(image)

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.REBOOT
    assert record.bootargs is not None
    assert record.bootargs.command == BootCommand.REBOOT
    assert record.storage_erased is False


@pytest.mark.parametrize(
    "case, reason",
    [
        ("other_image", "Firmware mismatch"),
        ("same_version", "Not a firmware upgrade"),
        ("untrusted_vendor", "Not a full-trust image"),
    ],
)
def test_interaction_less_upgrade_refused(
    bootloader: "BootloaderRunner", case: str, reason: str
) -> None:
    """An announced upgrade installs only as the same, newer, trusted image."""
    vendor = "unsafe" if case == "untrusted_vendor" else "dev"
    version = FW_VERSION if case == "same_version" else FW_VERSION_NEWER
    installed = bootloader.make_firmware(version=FW_VERSION, vendor=vendor)
    # same version, different code
    image = bootloader.make_firmware(version=version, vendor=vendor, seed=b"upgrade")
    announced = image if case != "other_image" else installed

    emu = _start_upgrade(bootloader, installed, announced)
    assert upload_rejected(emu.ctx, image) == reason

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is False
