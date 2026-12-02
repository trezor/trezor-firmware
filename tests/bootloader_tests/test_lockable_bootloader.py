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

"""A locked bootloader runs and installs only firmware allowed to see secrets.

The emulator starts locked with `-l` (`BootloaderStartup.lock_bootloader`);
the lock lasts for that one run. The `dev` test vendor may run with the
secrets, the `unsafe` one may not.
"""

from __future__ import annotations

import typing as t

import pytest

from trezorlib import messages
from trezorlib._internal.bootargs import BootCommand
from trezorlib._internal.bootloader_emulator import BootloaderStartup, ExitKind
from trezorlib.exceptions import TrezorFailure

from .common import (
    CALL_TIMEOUT,
    FW_VERSION,
    FW_VERSION_NEWER,
    FW_VERSION_TEXT,
    all_text,
    cancel,
    confirm,
    start_with_firmware,
    upload_rejected,
    wait_for_screen,
)

if t.TYPE_CHECKING:
    from .conftest import BootloaderRunner


@pytest.fixture(autouse=True)
def _lockable(bootloader: "BootloaderRunner") -> None:
    if not bootloader.properties["lockable_bootloader"]:
        pytest.skip("the model's bootloader cannot be locked")


def test_locked_refuses_untrusted_install(bootloader: "BootloaderRunner") -> None:
    """A locked bootloader does not install firmware barred from the secrets."""
    emu = start_with_firmware(
        bootloader, bootloader.make_firmware(version=FW_VERSION), lock_bootloader=True
    )
    reason = upload_rejected(
        emu.ctx, bootloader.make_firmware(version=FW_VERSION_NEWER, vendor="unsafe")
    )
    assert reason == "Install restricted"

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is False


def test_locked_installs_trusted(bootloader: "BootloaderRunner") -> None:
    """A locked bootloader upgrades firmware allowed to see the secrets."""
    emu = start_with_firmware(
        bootloader, bootloader.make_firmware(version=FW_VERSION), lock_bootloader=True
    )
    ctx = emu.ctx
    with ctx.debug.wait_for_layout_change():
        upload = ctx.firmware_update_in_background(
            bootloader.make_firmware(version=FW_VERSION_NEWER)
        )
    confirm(ctx)
    upload.result(timeout=CALL_TIMEOUT)

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.REBOOT
    assert record.bootargs is not None
    assert record.bootargs.command == BootCommand.REBOOT
    assert record.storage_erased is False


def test_locked_refuses_untrusted_boot(bootloader: "BootloaderRunner") -> None:
    """Installed firmware barred from the secrets does not run when locked."""
    image = bootloader.profile_dir / "firmware.bin"
    image.write_bytes(bootloader.make_firmware(version=FW_VERSION, vendor="unsafe"))
    bootloader.start(BootloaderStartup(firmware=image, lock_bootloader=True))

    # the "install restricted" screen instead of the jump
    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is False


def test_unlock_bootloader(bootloader: "BootloaderRunner") -> None:
    """Unlocking asks first and erases the seed."""
    emu = start_with_firmware(
        bootloader, bootloader.make_firmware(version=FW_VERSION), lock_bootloader=True
    )
    ctx = emu.ctx
    with ctx.debug.wait_for_layout_change():
        reply = ctx.wire.call_in_background(
            messages.UnlockBootloader(), timeout=CALL_TIMEOUT
        )
    wait_for_screen(ctx, lambda s: "unlock" in all_text(s))
    confirm(ctx)
    assert isinstance(reply.result(timeout=CALL_TIMEOUT), messages.Success)

    wait_for_screen(ctx, lambda s: "bootloader unlocked" in all_text(s))
    # the success screen waits for the user
    record = bootloader.abort()
    assert record.storage_erased is True


def test_unlock_bootloader_cancel(bootloader: "BootloaderRunner") -> None:
    """Cancelling the unlock keeps the seed."""
    emu = start_with_firmware(
        bootloader, bootloader.make_firmware(version=FW_VERSION), lock_bootloader=True
    )
    ctx = emu.ctx
    with ctx.debug.wait_for_layout_change():
        reply = ctx.wire.call_in_background(
            messages.UnlockBootloader(), timeout=CALL_TIMEOUT
        )
    wait_for_screen(ctx, lambda s: "unlock" in all_text(s))
    cancel(ctx)
    with pytest.raises(TrezorFailure) as e:
        reply.result(timeout=CALL_TIMEOUT)
    assert e.value.code == messages.FailureType.ActionCancelled

    wait_for_screen(ctx, lambda s: FW_VERSION_TEXT in all_text(s))
    record = bootloader.abort()
    assert record.storage_erased is False
