from micropython import const
from typing import TYPE_CHECKING

from apps.ward import WardApp, with_ward

from ..keychain import with_keychain
from ..miniscript import derive_node

if TYPE_CHECKING:
    from trezor.messages import (
        Address,
        MiniscriptGetAddress,
    )

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain
    from apps.ward import WardStore

# The maximum allowed change address. This should be large enough for normal
# use and still allow to quickly brute-force the correct BIP32 path.
_MAX_DERIVATION_INDEX = const(1_000_000)


@with_keychain
@with_ward(WardApp.BITCOIN)
async def get_address(
    msg: MiniscriptGetAddress, keychain: Keychain, coin: CoinInfo, ward: WardStore
) -> Address:
    from trezor import TR
    from trezor.messages import Address
    from trezor.ui.layouts import show_address
    from trezor.wire import DataError

    from . import load_policy

    registered = await load_policy(coin, msg.policy, ward)  # must be registered

    # Own derivation paths were checked during registration using index=0.
    # TODO: should we use `validate_path()` here as well?
    if 0 <= msg.derivation.index <= _MAX_DERIVATION_INDEX:
        address = registered.address_wsh(msg.derivation)
    else:
        raise DataError("Invalid derivation index")

    xpubs = [
        derive_node(key).serialize_public(coin.xpub_magic)
        for key in registered.policy.keys
    ]

    if msg.show_display:
        subtitle = TR.address__coin_address_template.format(coin.coin_shortcut)
        # TODO: warn about miniscript?
        await show_address(
            address=address,
            subtitle=subtitle,
            case_sensitive=False,
            xpubs=xpubs,
            multisig_index=registered.policy.own_index,
            account=registered.info.name,
            chunkify=bool(msg.chunkify),
        )

    return Address(address=address)
