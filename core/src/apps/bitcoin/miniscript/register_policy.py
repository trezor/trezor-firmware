from typing import TYPE_CHECKING

from trezor import TR
from trezor.messages import Success
from trezor.ui.layouts import (
    confirm_address,
    confirm_properties,
    confirm_value,
    show_continue_in_app,
    show_warning,
)
from trezor.wire import ProcessError

from apps.common.paths import address_n_to_str
from apps.ward import WardApp, with_ward

from ..keychain import with_keychain
from . import (
    UnregisteredPolicy,
    derive_node,
    load_policy,
    store_policy,
    validate_policy,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from trezor.messages import MiniscriptPolicy, MiniscriptRegisterPolicy

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain
    from apps.ward import WardStore


@with_keychain
@with_ward(WardApp.BITCOIN)
async def register_policy(
    msg: MiniscriptRegisterPolicy,
    keychain: Keychain,
    coin: CoinInfo,
    ward: WardStore,
) -> Success:
    policy = msg.policy

    try:
        info = await load_policy(coin, policy, ward)
    except UnregisteredPolicy:
        pass  # not registered yet
    else:
        raise ProcessError("Policy already registered")

    # validate policy before confirmation
    info = await validate_policy(keychain, coin, policy, msg.name)

    summary = [
        (TR.bitcoin__policy_name, info.name, False),
        (TR.bitcoin__policy_keys, str(len(policy.keys)), False),
    ]
    await confirm_properties(
        title=TR.bitcoin__title_register_policy,
        props=summary,
        br_name="register_policy",
        verb=TR.buttons__continue,
    )

    # TODO: show lifted semantic policy, move the full descriptor to menu (here and below)
    await confirm_value(
        TR.bitcoin__title_register_policy,
        policy.descriptor,
        TR.bitcoin__policy,
        "register_policy",
        verb=TR.buttons__continue,
    )
    # each xpub must be identified by its own signing device
    await show_warning(
        "register_policy",
        TR.bitcoin__check_every_key,
        TR.bitcoin__compare_cosigner_keys,
        button=TR.buttons__continue,
        danger=False,
    )
    for i in range(len(policy.keys)):
        await confirm_xpub(i, policy, coin)

    await confirm_properties(
        title=TR.bitcoin__title_register_policy,
        props=summary,
        br_name="register_policy",
        hold=True,
        verb=TR.bitcoin__hold_to_register,
    )

    await store_policy(coin, policy, info, ward)
    show_continue_in_app(TR.bitcoin__policy_registered)
    return Success()


def confirm_xpub(
    index: int, policy: MiniscriptPolicy, coin: CoinInfo
) -> Awaitable[None]:
    key = policy.keys[index]
    fpr = key.root_fingerprint
    origin = address_n_to_str(key.derivation_path, prefix=f"{fpr:08x}")
    xpub = derive_node(key).serialize_public(coin.xpub_magic)

    if index == policy.own_index:
        label = TR.address__title_yours
        hint = TR.bitcoin__key_matches_this_trezor
    else:
        label = TR.address__title_cosigner
        hint = TR.bitcoin__key_compare_with_cosigner
    return confirm_address(
        f"{TR.bitcoin__title_key_template.format(index)} {label}",
        xpub,
        verb=TR.buttons__continue,
        footer=(hint, False),
        chunkify=False,
        br_name="confirm_xpub",
        info_items=[(TR.bitcoin__key_origin, origin, None)],
        info_title=TR.bitcoin__key_origin,
    )
