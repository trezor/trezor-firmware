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

from __future__ import annotations

import time
import typing as t

import pytest

from trezorlib import messages
from trezorlib._internal.bootargs import BootArgs, BootCommand
from trezorlib._internal.bootloader_emulator import (
    BootloaderEmulator,
    BootloaderStartup,
    ExitKind,
    ExitRecord,
)
from trezorlib.exceptions import TrezorFailure

from .common import (
    all_text,
    cancel,
    confirm,
    start_with_firmware,
    upload_rejected,
    wait_for_screen,
)
from .images import IMAGE_HEADER_SIZE, make_firmware, vendor_header

if t.TYPE_CHECKING:
    from .conftest import BootloaderRunner

VERSION = (2, 9, 0, 0)
NEWER_VERSION = (2, 9, 1, 0)


def test_install_on_empty_device(bootloader: "BootloaderRunner") -> None:
    """A trusted image installs on an empty device without a confirmation."""
    emu = bootloader.start(BootloaderStartup())
    ctx = emu.ctx
    assert not ctx.features.firmware_present

    # the vendor is fully trusted and there is nothing to replace, so the
    # bootloader asks nothing and the call returns after the upload
    ctx.firmware_update(bootloader.make_firmware(version=VERSION))

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.REBOOT
    assert record.bootargs is not None
    assert record.bootargs.command == BootCommand.REBOOT
    # a fresh install starts with empty storage
    assert record.storage_erased is True


def test_boot_installed_firmware(bootloader: "BootloaderRunner") -> None:
    """With trusted firmware present the bootloader boots it straight away."""
    image = bootloader.profile_dir / "firmware.bin"
    image.write_bytes(bootloader.make_firmware(version=VERSION))

    emu = bootloader.start(BootloaderStartup(firmware=image))
    # no screen to interact with: the run is over before the debug link
    # answers, the storage marker written at startup must survive
    assert not emu.running

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.JUMP
    assert record.bootargs is not None
    assert record.bootargs.command == BootCommand.NONE
    assert record.storage_erased is False


def test_install_on_device_with_firmware(bootloader: "BootloaderRunner") -> None:
    """Upgrading installed firmware asks for a confirmation and keeps the seed."""
    installed = bootloader.profile_dir / "firmware-installed.bin"
    installed.write_bytes(bootloader.make_firmware(version=VERSION))
    # stay in the bootloader on the screen that talks to the host
    connect = BootArgs.stop_and_connect().write(
        bootloader.profile_dir / "connect.bootargs"
    )

    emu = bootloader.start(BootloaderStartup(firmware=installed, bootargs=connect))
    ctx = emu.ctx
    features = ctx.features
    assert features.firmware_present
    assert (features.fw_major, features.fw_minor, features.fw_patch) == VERSION[:3]

    # firmware is present, so the bootloader asks before replacing it
    with ctx.debug.wait_for_layout_change():
        upload = ctx.firmware_update_in_background(
            bootloader.make_firmware(version=NEWER_VERSION)
        )
    confirm(ctx)
    upload.result(timeout=60)

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.REBOOT
    assert record.bootargs is not None
    assert record.bootargs.command == BootCommand.REBOOT
    # same vendor: the seed survives the upgrade
    assert record.storage_erased is False


def _confirm_install(
    bootloader: "BootloaderRunner",
    emu: BootloaderEmulator,
    image: bytes,
    expect: list[str],
) -> ExitRecord:
    """Upload `image`, check the confirmation screen says `expect`, confirm."""
    ctx = emu.ctx
    with ctx.debug.wait_for_layout_change():
        upload = ctx.firmware_update_in_background(image)
    screen = wait_for_screen(ctx, lambda s: "firmware version" in all_text(s))
    for text in expect:
        assert text in all_text(screen), all_text(screen)
    confirm(ctx)
    upload.result(timeout=60)

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.REBOOT
    assert record.bootargs is not None
    assert record.bootargs.command == BootCommand.REBOOT
    return record


def test_vendor_change_wipes_seed(bootloader: "BootloaderRunner") -> None:
    """Firmware from another vendor installs only with the seed erased."""
    emu = start_with_firmware(bootloader, bootloader.make_firmware(version=VERSION))
    record = _confirm_install(
        bootloader,
        emu,
        bootloader.make_firmware(version=NEWER_VERSION, vendor="unsafe"),
        ["change fw vendor", "seed will be erased"],
    )
    assert record.storage_erased is True


def test_downgrade_keeps_seed(bootloader: "BootloaderRunner") -> None:
    """A downgrade down to the installed fix version keeps the seed."""
    emu = start_with_firmware(
        bootloader,
        bootloader.make_firmware(version=NEWER_VERSION, fix_version=VERSION),
    )
    record = _confirm_install(
        bootloader, emu, bootloader.make_firmware(version=VERSION), ["downgrade"]
    )
    assert record.storage_erased is False


def test_downgrade_below_fix_version_wipes_seed(
    bootloader: "BootloaderRunner",
) -> None:
    """A downgrade below the installed fix version erases the seed."""
    emu = start_with_firmware(
        bootloader,
        bootloader.make_firmware(version=NEWER_VERSION, fix_version=NEWER_VERSION),
    )
    record = _confirm_install(
        bootloader,
        emu,
        bootloader.make_firmware(version=VERSION),
        ["downgrade", "seed will be erased"],
    )
    assert record.storage_erased is True


def test_cancel_install(bootloader: "BootloaderRunner") -> None:
    """Cancelling the confirmation keeps the installed firmware and the seed."""
    emu = start_with_firmware(bootloader, bootloader.make_firmware(version=VERSION))
    ctx = emu.ctx
    with ctx.debug.wait_for_layout_change():
        upload = ctx.firmware_update_in_background(
            bootloader.make_firmware(version=NEWER_VERSION)
        )
    cancel(ctx)
    with pytest.raises(TrezorFailure) as e:
        upload.result(timeout=60)
    assert e.value.code == messages.FailureType.ActionCancelled

    # back on the bootloader's home screen, with the old firmware
    wait_for_screen(ctx, lambda s: "2.9.0" in all_text(s))
    record = bootloader.abort()
    assert record.storage_erased is False


def test_downgrade_protection(bootloader: "BootloaderRunner") -> None:
    """Once firmware has run, images with a lower monotonic version are refused."""
    image = bootloader.profile_dir / "firmware.bin"
    image.write_bytes(bootloader.make_firmware(version=NEWER_VERSION, monotonic=5))
    # booting the firmware raises the device's minimum monotonic version
    bootloader.start(BootloaderStartup(firmware=image))
    assert bootloader.wait_exit().kind is ExitKind.JUMP

    connect = BootArgs.stop_and_connect().write(
        bootloader.profile_dir / "connect.bootargs"
    )
    emu = bootloader.start(BootloaderStartup(bootargs=connect))
    reason = upload_rejected(
        emu.ctx, bootloader.make_firmware(version=NEWER_VERSION, monotonic=4)
    )
    assert reason == "Firmware downgrade protection"

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is False


def _bad_signature(bootloader: "BootloaderRunner") -> bytes:
    image = bytearray(bootloader.make_firmware(version=NEWER_VERSION))
    # the last byte of the image header belongs to its signature
    image[len(vendor_header(bootloader.model)) + IMAGE_HEADER_SIZE - 1] ^= 1
    return bytes(image)


def _other_model(bootloader: "BootloaderRunner") -> bytes:
    other = "T3B1" if bootloader.model != "T3B1" else "T3T1"
    return make_firmware(other, version=NEWER_VERSION)


@pytest.mark.parametrize(
    "make_image, reason",
    [
        (_bad_signature, "Invalid firmware signature"),
        (_other_model, "Wrong model"),
    ],
    ids=["bad_signature", "other_model"],
)
def test_invalid_image_refused(
    bootloader: "BootloaderRunner",
    make_image: t.Callable[["BootloaderRunner"], bytes],
    reason: str,
) -> None:
    """An image that fails verification is refused, before anything is erased."""
    emu = start_with_firmware(bootloader, bootloader.make_firmware(version=VERSION))
    assert upload_rejected(emu.ctx, make_image(bootloader)) == reason

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.HALT
    assert record.storage_erased is False

    # the installed firmware still boots
    bootloader.start(BootloaderStartup())
    assert bootloader.wait_exit().kind is ExitKind.JUMP


def test_boot_untrusted_firmware(bootloader: "BootloaderRunner") -> None:
    """Untrusted firmware boots only after a warning that needs a click."""
    image = bootloader.profile_dir / "firmware.bin"
    image.write_bytes(bootloader.make_firmware(version=VERSION, vendor="unsafe"))

    emu = bootloader.start(BootloaderStartup(firmware=image))
    ctx = emu.ctx
    # the warning stays until clicked
    time.sleep(1)
    assert emu.running
    confirm(ctx)

    record = bootloader.wait_exit()
    assert record.kind is ExitKind.JUMP
    assert record.storage_erased is False
