from typing import TYPE_CHECKING

from trezor import TR
from trezor.messages import Address
from trezor.ui.layouts import show_address

from apps.ward import WardApp, with_ward

from ..keychain import with_keychain
from . import derive_node, load_policy, validate_miniscript_path

if TYPE_CHECKING:
    from trezor.messages import MiniscriptDerivation, MiniscriptGetAddress

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain
    from apps.ward import WardStore

    from . import RegisteredPolicy


async def _derive_address(
    keychain: Keychain,
    coin: CoinInfo,
    registered: RegisteredPolicy,
    derivation: MiniscriptDerivation,
    show_display: bool,
) -> str:
    for path in registered.own_paths(derivation):
        if show_display:
            await validate_miniscript_path(keychain, coin, path, registered.script_type)
        else:
            keychain.verify_path(path)

    return registered.address_wsh(derivation)


@with_keychain
@with_ward(WardApp.BITCOIN)
async def get_address(
    msg: MiniscriptGetAddress, keychain: Keychain, coin: CoinInfo, ward: WardStore
) -> Address:
    registered = await load_policy(coin, msg.policy, ward)  # must be registered

    address = await _derive_address(
        keychain, coin, registered, msg.derivation, bool(msg.show_display)
    )

    if msg.show_display:
        xpubs = [
            derive_node(key).serialize_public(coin.xpub_magic)
            for key in registered.policy.keys
        ]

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
