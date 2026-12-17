from typing import TYPE_CHECKING

from trezor import TR
from trezor.messages import Address
from trezor.ui.layouts import (
    confirm_address,
    confirm_properties,
    confirm_value,
    show_continue_in_app,
    show_warning,
)

from apps.ward import WardApp, with_ward

from ..keychain import with_keychain
from . import load_policy, validate_miniscript_path
from .register_policy import confirm_xpub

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
    derivation = msg.derivation
    policy = registered.policy

    address = await _derive_address(
        keychain, coin, registered, derivation, bool(msg.show_display)
    )

    if msg.show_display:
        title = TR.address__title_receive_address

        await show_warning(
            "warning_policy",
            TR.bitcoin__receiving_to_policy,
            button=TR.buttons__continue,
            danger=False,
        )

        async def _info_items() -> None:
            await confirm_value(
                title=TR.bitcoin__descriptor,
                value=policy.descriptor,
                description=TR.bitcoin__policy,
                br_name="confirm_descriptor",
                verb=TR.buttons__continue,
            )
            for i in range(len(policy.keys)):
                await confirm_xpub(i, policy, coin)

        await confirm_properties(
            title=title,
            subtitle=f"{TR.words__internal if derivation.internal else TR.words__external} #{derivation.index}",
            props=[(TR.bitcoin__policy_name, registered.info.name, False)],
            br_name="confirm_policy",
            verb=TR.buttons__continue,
            info_items=[(TR.bitcoin__view_descriptor, _info_items, None)],
        )

        await confirm_address(
            title,
            address,
            subtitle=TR.address__coin_address_template.format(coin.coin_shortcut),
            verb=TR.buttons__confirm,
            chunkify=bool(msg.chunkify),
            qr=True,
            qr_case_sensitive=False,
        )
        show_continue_in_app(TR.address__confirmed)

    return Address(address=address)
