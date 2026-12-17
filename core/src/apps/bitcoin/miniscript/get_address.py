from typing import TYPE_CHECKING

from trezor import TR
from trezor.enums import ButtonRequestType
from trezor.messages import Address
from trezor.ui.layouts import (
    confirm_address,
    confirm_properties,
    show_continue_in_app,
    show_warning,
)

from apps.common.paths import validate_path
from apps.ward import WardApp, with_ward

from ..keychain import validate_path_against_script_type, with_keychain
from . import derive_node, load_policy

if TYPE_CHECKING:
    from trezor.messages import MiniscriptGetAddress
    from trezor.ui.layouts.common import InfoMenuItem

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
        policy = registered.policy
        title = TR.address__title_receive_address
        br_name = "show_address"
        br_code = ButtonRequestType.Address

        await show_warning(
            "warning_policy",
            TR.bitcoin__receiving_to_policy,
            button=TR.buttons__continue,
            danger=False,
        )

        # The descriptor and every key of the policy are in the menu.
        keys: list[InfoMenuItem] = []
        for i, key in enumerate(policy.keys):
            label = (
                TR.address__title_yours
                if i == policy.own_index
                else TR.address__title_cosigner
            )
            key_title = f"{TR.bitcoin__title_key_template.format(i)} {label}"
            xpub = derive_node(key).serialize_public(coin.xpub_magic)
            keys.append((key_title, xpub, None))
        info_items: list[InfoMenuItem] = [
            (TR.bitcoin__view_descriptor, policy.descriptor, TR.bitcoin__descriptor),
            (TR.bitcoin__policy_keys, keys, None),
        ]

        await confirm_properties(
            title=title,
            props=[(TR.bitcoin__policy_name, registered.info.name, False)],
            br_name=br_name,
            br_code=br_code,
            verb=TR.buttons__continue,
            info_items=info_items,
        )
        await confirm_address(
            title,
            address,
            subtitle=TR.address__coin_address_template.format(coin.coin_shortcut),
            verb=TR.buttons__confirm,
            chunkify=bool(msg.chunkify),
            br_name=br_name,
            br_code=br_code,
            qr=True,
            qr_case_sensitive=False,
        )
        show_continue_in_app(TR.address__confirmed)

    return Address(address=address)
