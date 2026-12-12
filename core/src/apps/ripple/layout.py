from typing import TYPE_CHECKING

from trezor import TR, wire
from trezor.enums import ButtonRequestType
from trezor.strings import format_amount, format_amount_unit
from trezor.ui.layouts import confirm_metadata, confirm_total

from .helpers import DECIMALS

if TYPE_CHECKING:
    from trezor.messages import PaymentRequest, RippleSignerEntry
    from trezor.ui.layouts import StrPropertyType

    from apps.common.paths import Bip32Path


async def require_confirm_total(total: int, fee: int) -> None:
    await confirm_total(
        format_amount_unit(format_amount(total, DECIMALS), "XRP"),
        format_amount_unit(format_amount(fee, DECIMALS), "XRP"),
    )


async def require_confirm_destination_tag(tag: int) -> None:
    from trezor import TR

    await confirm_metadata(
        "confirm_destination_tag",
        TR.ripple__confirm_tag,
        TR.ripple__destination_tag_template.format(str(tag)),
        ButtonRequestType.ConfirmOutput,
    )


async def require_confirm_tx(to: str, value: int, chunkify: bool = False) -> None:
    from trezor.ui.layouts import confirm_output

    await confirm_output(
        to, format_amount_unit(format_amount(value, DECIMALS), "XRP"), chunkify=chunkify
    )


async def require_confirm_payment_request(
    provider_address: str,
    verified_payment_request: PaymentRequest,
    address_n: Bip32Path | None,
) -> None:
    from trezor.ui.layouts import confirm_payment_request
    from trezor.ui.layouts.slip24 import Refund, Trade

    from apps.common.paths import address_n_to_str
    from apps.common.payment_request import parse_amount

    total_amount = format_amount_unit(
        format_amount(parse_amount(verified_payment_request), DECIMALS),
        "XRP",
    )

    texts = []
    refunds = []
    trades = []
    for memo in verified_payment_request.memos:
        if memo.text_memo is not None:
            texts.append((None, memo.text_memo.text))
        elif memo.text_details_memo is not None:
            texts.append((memo.text_details_memo.title, memo.text_details_memo.text))
        elif memo.refund_memo:
            refund_account_path = address_n_to_str(memo.refund_memo.address_n)
            refunds.append(Refund(memo.refund_memo.address, None, refund_account_path))
        elif memo.coin_purchase_memo:
            coin_purchase_account_path = address_n_to_str(
                memo.coin_purchase_memo.address_n
            )
            trades.append(
                Trade(
                    f"-\u00a0{total_amount}",
                    f"+\u00a0{memo.coin_purchase_memo.amount}",
                    memo.coin_purchase_memo.address,
                    None,
                    coin_purchase_account_path,
                )
            )
        else:
            raise wire.DataError("Unrecognized memo type in payment request memo.")

    account_path = address_n_to_str(address_n) if address_n else None
    account_items: list[StrPropertyType] = []
    if account_path:
        account_items.append((TR.address_details__derivation_path, account_path, True))

    await confirm_payment_request(
        verified_payment_request.recipient_name,
        provider_address,
        texts,
        refunds,
        trades,
        account_items,
        None,
        None,
    )


async def confirm_account_deletion(
    source_address: str,
    source_account_path: list[int],
    destination_address: str,
    fee: int,
    chunkify: bool,
) -> None:
    from trezor import TR
    from trezor.ui.layouts import confirm_address, confirm_value, show_warning

    from apps.common.paths import address_n_to_str

    await show_warning(
        br_name="account_deletion_warning",
        content=TR.ripple__account_deletion_warning,
    )
    await confirm_address(
        title=TR.words__account_deletion,
        subtitle=TR.ripple__account_to_be_deleted,
        address=source_address,
        chunkify=chunkify,
        br_name="ripple/AccountDelete/source_address",
    )
    await confirm_address(
        title=TR.words__account_deletion,
        subtitle=TR.words__recipient,
        address=destination_address,
        chunkify=chunkify,
        br_name="ripple/AccountDelete/recipient_address",
    )
    await confirm_value(
        title=TR.words__account_deletion,
        value=format_amount_unit(format_amount(fee, DECIMALS), "XRP"),
        br_name="ripple/AccountDelete/fee",
        description=TR.words__fee_limit,
        info_items=[
            (
                TR.address_details__derivation_path,
                address_n_to_str(source_account_path),
                False,
            )
        ],
    )


async def confirm_multisign(
    account: str,
    signer_address: str,
    signer_path: list[int],
    chunkify: bool,
) -> None:
    """Make it unmistakable that the user is authorizing a transaction for an
    account whose key is not on this device."""
    from trezor import TR
    from trezor.ui.layouts import confirm_address, show_warning

    from apps.common.paths import address_n_to_str

    await show_warning(
        br_name="ripple_multisign_warning",
        content=TR.ripple__multisign_warning,
    )
    await confirm_address(
        title=TR.ripple__multisign_title,
        subtitle=TR.ripple__multisign_account,
        address=account,
        chunkify=chunkify,
        br_name="ripple/multisign/account",
        info_items=[
            (TR.ripple__multisign_signer, signer_address, True),
            (TR.address_details__derivation_path, address_n_to_str(signer_path), True),
        ],
    )


async def confirm_signer_list_set(
    quorum: int,
    entries: list[RippleSignerEntry],
    fee: int,
    chunkify: bool,
) -> None:
    from trezor import TR
    from trezor.ui.layouts import confirm_address, confirm_value, show_warning

    title = TR.ripple__signer_list

    if quorum == 0:
        await show_warning(
            br_name="ripple_signer_list_delete",
            content=TR.ripple__signer_list_delete,
        )
    else:
        count = len(entries)
        total_weight = sum(entry.signer_weight for entry in entries)
        await confirm_value(
            title=title,
            value=TR.ripple__signer_quorum_template.format(quorum, total_weight),
            description=TR.ripple__signer_quorum,
            br_name="ripple/SignerListSet/quorum",
            is_data=False,
        )
        for i, entry in enumerate(entries, 1):
            await confirm_address(
                title=title,
                subtitle=TR.ripple__signer_template.format(i, count),
                address=entry.account,
                description=TR.ripple__signer_weight_template.format(
                    entry.signer_weight
                ),
                chunkify=chunkify,
                br_name="ripple/SignerListSet/signer",
            )

    await confirm_value(
        title=title,
        value=format_amount_unit(format_amount(fee, DECIMALS), "XRP"),
        description=TR.words__fee_limit,
        br_name="ripple/SignerListSet/fee",
        hold=True,
    )
