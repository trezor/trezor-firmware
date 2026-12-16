from typing import TYPE_CHECKING

from apps.ward import WardApp, with_ward

from ..keychain import with_keychain
from ..sign_tx.layout import address_n_to_str
from . import derive_node, store_policy, validate_policy

if TYPE_CHECKING:
    from trezor.messages import (
        MiniscriptRegisterPolicy,
        Success,
    )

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
    from trezor import TR
    from trezor.messages import (
        Success,
    )
    from trezor.ui.layouts import (
        confirm_address,
        confirm_properties,
        confirm_value,
        show_continue_in_app,
        show_warning,
    )
    from trezorminiscript import lift

    policy = msg.policy

    info = validate_policy(keychain, coin, policy, msg.name)

    # TODO: Make sure the policy is valid and can be compiled into a script, before user confirmation (derive external & internal address #0)

    summary = [
        (TR.bitcoin__policy_name, info.name, False),
        (TR.bitcoin__policy_keys, str(len(policy.keys)), False),
    ]
    view_descriptor = [
        (TR.bitcoin__view_descriptor, policy.descriptor, TR.bitcoin__descriptor)
    ]
    await confirm_properties(
        title=TR.bitcoin__title_register_policy,
        props=summary,
        br_name="register_policy",
        verb=TR.buttons__continue,
        info_items=view_descriptor,
    )
    await confirm_value(
        TR.bitcoin__title_register_policy,
        lift(policy.descriptor),
        TR.bitcoin__policy,
        "register_policy",
        verb=TR.buttons__continue,
    )
    await show_warning(
        "register_policy",
        TR.bitcoin__check_every_key,
        TR.bitcoin__compare_cosigner_keys,
        button=TR.buttons__continue,
        danger=False,
    )
    for i, key in enumerate(policy.keys):
        fpr = key.root_fingerprint
        origin = address_n_to_str(key.derivation_path, prefix=f"{fpr:08x}")
        xpub = derive_node(key).serialize_public(coin.xpub_magic)

        if i == policy.own_index:
            label = TR.address__title_yours
            hint = TR.bitcoin__key_matches_this_trezor
        else:
            label = TR.address__title_cosigner
            hint = TR.bitcoin__key_compare_with_cosigner
        await confirm_address(
            f"{TR.bitcoin__title_key_template.format(i)} {label}",
            xpub,
            verb=TR.buttons__continue,
            footer=(hint, False),
            chunkify=False,
            br_name="register_policy",
            info_items=[(TR.bitcoin__key_origin, origin, None)],
            info_title=TR.bitcoin__key_origin,
        )

    await confirm_properties(
        title=TR.bitcoin__title_register_policy,
        props=summary,
        br_name="register_policy",
        hold=True,
        verb=TR.bitcoin__hold_to_register,
        info_items=view_descriptor,
    )

    await store_policy(coin, policy, info, ward)
    show_continue_in_app(TR.bitcoin__policy_registered)
    return Success()
