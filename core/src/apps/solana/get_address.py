from typing import TYPE_CHECKING

from trezor.crypto import base58

from apps.common.keychain import with_slip44_keychain

from . import CURVE, PATTERNS, SLIP44_ID

if TYPE_CHECKING:
    from trezor.messages import SolanaAddress, SolanaGetAddress

    from apps.common.keychain import Keychain


@with_slip44_keychain(
    *PATTERNS, slip44_id=SLIP44_ID, curve=CURVE, slip21_namespaces=[[b"SLIP-0024"]]
)
async def get_address(
    msg: SolanaGetAddress,
    keychain: Keychain,
) -> SolanaAddress:
    from trezor import TR
    from trezor.messages import SolanaAddress
    from trezor.ui.layouts import show_address

    from apps.common import paths
    from apps.common.address_mac import get_address_mac

    from .get_public_key import derive_public_key

    address_n = msg.address_n  # local_cache_attribute

    if msg.show_display:
        # skip soft-validation for silent calls
        await paths.validate_path(keychain, address_n)

    public_key = derive_public_key(keychain, address_n)
    address = base58.encode(public_key)

    # Attach a MAC only if the path is standard or if the user explicitly
    # confirms a non-standard path.
    mac: bytes | None = None
    if msg.show_display or keychain.is_in_keychain(address_n):
        mac = get_address_mac(address, SLIP44_ID, address_n, keychain)

    if msg.show_display:
        await show_address(
            address,
            subtitle=TR.address__coin_address_template.format("SOL"),
            path=paths.address_n_to_str(address_n),
            chunkify=bool(msg.chunkify),
        )

    return SolanaAddress(address=address, mac=mac)
