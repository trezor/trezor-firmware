from typing import TYPE_CHECKING

from trezor import TR
from trezor.messages import Address
from trezor.ui.layouts import show_address

from apps.common.paths import validate_path
from apps.ward import WardApp, with_ward

from ..keychain import validate_path_against_script_type, with_keychain
from . import derive_node, load_policy

if TYPE_CHECKING:
    from trezor.messages import MiniscriptGetAddress

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain
    from apps.ward import WardStore


@with_keychain
@with_ward(WardApp.BITCOIN)
async def get_address(
    msg: MiniscriptGetAddress, keychain: Keychain, coin: CoinInfo, ward: WardStore
) -> Address:
    registered = await load_policy(coin, msg.policy, ward)  # must be registered
    derivation = msg.derivation

    for path in registered.own_paths(derivation):
        if msg.show_display:
            await validate_path(
                keychain,
                path,
                validate_path_against_script_type(
                    coin,
                    msg=None,
                    address_n=path,
                    script_type=registered.script_type,
                    miniscript=True,
                ),
            )
        else:
            keychain.verify_path(path)

    address = registered.address_wsh(derivation)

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
