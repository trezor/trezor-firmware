import utime
from micropython import const
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from typing import NoReturn

    from trezor.messages import RebootToBootloader


_REBOOT_SUCCESS_TIMEOUT_MS = const(500)


async def install_upgrade(
    header: AnyBytes,
    header_proof: AnyBytes | None,
    manifest: AnyBytes | None,
    manifest_proof: AnyBytes | None,
) -> AnyBytes:
    from trezor import TR, utils, wire
    from trezor.ui.layouts import confirm_firmware_update

    # check and parse received firmware header
    try:
        hdr = utils.check_firmware_update(
            header, header_proof, manifest, manifest_proof
        )
    except Exception:
        raise wire.DataError("Invalid firmware header.")

    # vendor must be the same
    if hdr.vendor != utils.firmware_vendor():
        raise wire.DataError("Different firmware vendor.")

    # firmware must be newer
    if hdr.release_version <= utils.VERSION:
        raise wire.DataError("Not a firmware upgrade.")

    version_str = ".".join(map(str, hdr.firmware_version[:3]))

    await confirm_firmware_update(
        description=TR.reboot_to_bootloader__version_by_template.format(
            version_str, hdr.vendor
        ),
        fingerprint=hdr.fingerprint.hex(),
    )

    return hdr.hash


async def reboot_to_bootloader(msg: RebootToBootloader) -> NoReturn:
    from trezor import TR, io, loop, utils
    from trezor.enums import BootCommand
    from trezor.messages import Success
    from trezor.ui.layouts import confirm_action
    from trezor.wire.context import get_context

    # Bootloader will only allow the INSTALL_UPGRADE flow for official images.
    # This is to prevent a problematic custom signed firmware from self-updating
    # through this code path.
    # For convenience, we block unofficial firmwares from jumping to bootloader
    # this way, so that the user doesn't get mysterious "install failed" errors.
    # (It would be somewhat nicer if this was a compile-time flag, but oh well.)
    # any UNSAFE-prefixed vendor (custom, prodtest) is not an official image
    is_official = not utils.firmware_vendor().startswith("UNSAFE")
    # each scheme reads only its own fields
    if utils.USE_PQ_SECURE_BOOT:
        header = msg.boot_header_auth
        parts = (msg.boot_header_proof, msg.manifest, msg.manifest_proof)
    else:
        header, parts = msg.firmware_header, (None, None, None)
    if (
        msg.boot_command == BootCommand.INSTALL_UPGRADE
        and header is not None
        and is_official
    ):
        fw_hash = await install_upgrade(header, *parts)

    else:
        await confirm_action(
            "reboot",
            TR.reboot_to_bootloader__title,
            TR.reboot_to_bootloader__restart,
            verb=TR.buttons__restart,
            prompt_screen=True,
        )
        fw_hash = None

    ctx = get_context()
    # After ACK-ing the `Success` message (over THP), the host may already be waiting for the bootloader to start.
    # In case this THP ACK packet is lost, the device should stop retransmissions, and reboot anyway.
    res = await loop.race(
        ctx.write(Success(message="Rebooting")), loop.sleep(_REBOOT_SUCCESS_TIMEOUT_MS)
    )
    if res is None:
        # make sure the outgoing buffer is flushed
        await loop.wait(ctx.iface.iface_num() | io.POLL_WRITE)

    utime.sleep_ms(10)
    # reboot to the bootloader, pass the firmware header hash if any
    if fw_hash is not None:
        utils.reboot_and_upgrade(fw_hash)
    else:
        utils.reboot_to_bootloader()
    raise RuntimeError
