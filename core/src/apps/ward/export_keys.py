"""Releasing one application's content key, K_data(app), to the host (F5.3).

The holder opens that application's values itself, from any copy of the tree, without the device.
Nothing else is released: K_path and K_ident stay on the device (names are listed through it),
another application's key is never derived here, and no key that authorises a change leaves.

THE RELEASE IS PERMANENT -- the key is derived from the seed, so revoking it means re-keying the
application's data -- so the screen names the application and holds. On THP only the WARD app may
ask (`app_role`). Stateless: nothing is recorded, and asking again asks the user again.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardExportKeys, WardExportKeysAck


async def export_keys(msg: WardExportKeys) -> WardExportKeysAck:
    """Release K_data(msg.app_id) after a held confirmation that names the application."""
    from trezor import log
    from trezor.messages import WardExportKeysAck
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from apps.common.seed import raise_if_not_initialized

    from .keys import derive_k_data

    raise_if_not_initialized()
    app_id = msg.app_id
    # the same rule as an entry's app_id (`require_key`): a key for "" or a NUL-split name would
    # be one no entry is ever sealed under, or another application's in disguise
    if not app_id or "\x00" in app_id:
        raise DataError("app_id is required and must not contain NUL")

    await confirm_properties(
        "ward_export_keys",
        "Export WARD key",
        [
            ("Application", app_id, False),
            (
                "Effect",
                "The computer can read every value this application keeps in WARD, without "
                "this Trezor.",
                False,
            ),
            ("Permanent", "A released key cannot be taken back.", False),
            ("Kept", "Names and other applications' values stay private.", False),
        ],
        hold=True,
    )

    log.info(__name__, "released the content key of one application")
    return WardExportKeysAck(k_data=await derive_k_data(app_id))
