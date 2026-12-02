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

"""Screen interaction shared by the bootloader tests.

The bootloader's confirmation screens (wipe, install, unlock) put the
confirming button bottom-right on touch layouts, where trezorlib's
`ScreenButtons` finds it as it does in firmware tests; on Caesar both
physical buttons together confirm, and cancelling goes through the menu of
the left button when the screen has one. Which screen is up comes from the
layout tokens in DebugLinkState, see `wait_for_screen()`.
"""

from __future__ import annotations

import time
import typing as t

from trezorlib import messages
from trezorlib._internal.bootargs import BootArgs
from trezorlib._internal.bootloader_emulator import BootloaderStartup
from trezorlib.debuglink import LayoutContent, LayoutType
from trezorlib.exceptions import TrezorFailure

if t.TYPE_CHECKING:
    from trezorlib._internal.bootloader_emulator import (
        BootloaderEmulator,
        BootloaderTestContext,
    )

    from .conftest import BootloaderRunner

# Firmware versions for the images the tests install.
FW_VERSION = (2, 9, 0, 0)
FW_VERSION_NEWER = (2, 9, 1, 0)
# How the bootloader shows FW_VERSION: major.minor.patch.
FW_VERSION_TEXT = ".".join(str(n) for n in FW_VERSION[:3])

# Seconds to wait for the reply to a call confirmed on screen: installs, wipes
# and unlocks erase and write flash before replying.
CALL_TIMEOUT = 60


def wait_for_screen(
    ctx: "BootloaderTestContext",
    accept: t.Callable[[LayoutContent], bool],
    timeout: float = 10,
) -> LayoutContent:
    """Read the screen until `accept` takes it, and return it.

    The bootloader reports the screen on display, also while a workflow keeps
    it busy, so polling sees every screen that stays up long enough to read.
    Each read is bounded by the deadline too, so a stalled debug link fails
    the test instead of hanging it.
    """
    deadline = time.monotonic() + timeout
    while True:
        state = ctx.debug._call(
            messages.DebugLinkGetState(wait_layout=messages.DebugWaitType.IMMEDIATE),
            timeout=max(deadline - time.monotonic(), 0.1),
            expect=messages.DebugLinkState,
        )
        layout = LayoutContent(state.tokens)
        if accept(layout):
            return layout
        if time.monotonic() >= deadline:
            raise TimeoutError(f"screen not reached, showing: {layout.dict}")
        time.sleep(0.05)


def all_text(screen: LayoutContent) -> str:
    """Every string on the screen, lowercase, with whitespace collapsed.

    Covers the title and alert lines too, which `text_content()` leaves out,
    and evens out how the layouts break and capitalize the same message.
    """

    def strings(value: t.Any) -> t.Iterator[str]:
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)

    return " ".join(" ".join(strings(screen.dict)).split()).lower()


def confirm(ctx: "BootloaderTestContext") -> None:
    """Press the confirming button of a bootloader confirmation screen."""
    layout = ctx.layout_type
    if layout in (LayoutType.Bolt, LayoutType.Delizia, LayoutType.Eckhart):
        ctx.debug.click(ctx.debug.screen_buttons.ok())
    elif layout is LayoutType.Caesar:
        ctx.debug.press_middle()
    else:
        raise NotImplementedError(layout)


def cancel(ctx: "BootloaderTestContext") -> None:
    """Press the cancelling button of a bootloader confirmation screen."""
    layout = ctx.layout_type
    if layout in (LayoutType.Bolt, LayoutType.Delizia, LayoutType.Eckhart):
        ctx.debug.click(ctx.debug.screen_buttons.cancel())
    elif layout is LayoutType.Caesar:
        _caesar_cancel(ctx)
    else:
        raise NotImplementedError(layout)


def _caesar_cancel(ctx: "BootloaderTestContext") -> None:
    # The left button cancels a plain confirmation; on one with more info it
    # opens a menu that lists "Cancel" next to the info item.
    ctx.debug.press_left()
    screen = wait_for_screen(ctx, lambda s: s.top_level_value("state") != "main")
    if screen.top_level_value("state") != "menu":
        return
    menu = screen.find_objects_with_key_and_value("component", "Menu")[0]
    for _ in range(menu["items"].index("Cancel") - menu["index"]):
        ctx.debug.press_right()
    ctx.debug.press_middle()


def start_with_firmware(
    bootloader: "BootloaderRunner", image: bytes, **startup: t.Any
) -> "BootloaderEmulator":
    """Start on the screen that talks to the host, with `image` installed.

    An empty device erases its storage on boot, so tests that check whether
    the seed survives start with firmware installed.
    """
    installed = bootloader.profile_dir / "installed.bin"
    installed.write_bytes(image)
    connect = BootArgs.stop_and_connect().write(
        bootloader.profile_dir / "connect.bootargs"
    )
    return bootloader.start(
        BootloaderStartup(firmware=installed, bootargs=connect, **startup)
    )


def upload_rejected(ctx: "BootloaderTestContext", image: bytes) -> str:
    """Upload an image the bootloader refuses before any screen; its reason."""
    try:
        ctx.firmware_update(image)
    except TrezorFailure as e:
        assert e.code == messages.FailureType.ProcessError
        return e.message or ""
    raise AssertionError("the image was accepted")
