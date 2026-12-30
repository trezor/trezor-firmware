from typing import TYPE_CHECKING

import trezorui_api
from trezor import TR, ui, utils, workflow
from trezor.enums import ButtonRequestType, RecoveryType
from trezor.wire import ActionCancelled

from ..common import (
    confirm_linear_flow,
    interact,
    interact_simple,
    raise_if_not_confirmed,
)

if TYPE_CHECKING:
    from buffer_types import AnyBytes, StrOrBytes
    from collections.abc import Awaitable, Iterable, Sequence
    from typing import Any, NoReturn, TypeVar

    from trezor.ui.layouts.menu import MenuLeaf
    from trezorui_api import PropertyType, StrPropertyType

    from apps.stellar.tokens import StellarToken

    from ..common import ExceptionType
    from ..properties import AboveThreshold
    from ..slip24 import Refund, Trade

    T = TypeVar("T")


BR_CODE_OTHER = ButtonRequestType.Other  # global_import_cache

CONFIRMED = trezorui_api.CONFIRMED
CANCELLED = trezorui_api.CANCELLED
BACK = trezorui_api.BACK
INFO = trezorui_api.INFO


async def confirm_action(
    br_name: str,
    title: str,
    action: str | None = None,
    description: str | None = None,
    subtitle: str | None = None,
    verb: str | None = None,
    verb_cancel: str | None = None,
    hold: bool = False,
    danger: bool = False,
    reverse: bool = False,
    exc: ExceptionType = ActionCancelled,
    br_code: ButtonRequestType = BR_CODE_OTHER,
    prompt_screen: bool = False,
    prompt_title: str | None = None,
) -> None:
    with trezorui_api.confirm_action(
        title=title,
        action=action,
        description=description,
        subtitle=subtitle,
        verb=verb,
        cancel=False,
        hold=hold,
        danger=danger,
        reverse=reverse,
        prompt_screen=prompt_screen,
        prompt_title=prompt_title or title,
        external_menu=True,
    ) as layout:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

        menu = Menu([cancel_leaf(verb_cancel or TR.buttons__cancel, exc)])
        return await confirm_with_menu(
            layout, menu, br_name, br_code, raise_on_cancel=exc
        )


async def confirm_reset_device(recovery: bool = False) -> None:
    with trezorui_api.confirm_reset_device(recovery=recovery) as layout:
        return await raise_if_not_confirmed(layout, None)


async def prompt_recovery_check(recovery_type: RecoveryType) -> None:
    assert recovery_type in (RecoveryType.DryRun, RecoveryType.UnlockRepeatedBackup)
    title = (
        TR.reset__check_wallet_backup_title
        if recovery_type == RecoveryType.DryRun
        else TR.recovery__title_unlock_repeated_backup
    )
    await confirm_action(
        "confirm_seedcheck",
        title,
        description=TR.recovery__check_dry_run,
        br_code=ButtonRequestType.ProtectCall,
        verb=TR.buttons__continue,
    )


async def show_wallet_created_success() -> None:
    with trezorui_api.show_success(
        title=TR.words__title_done,
        description=TR.backup__new_wallet_created,
        button=TR.buttons__continue,
        allow_cancel=False,
    ) as layout:
        await interact(
            layout,
            "backup_device",
            ButtonRequestType.ResetDevice,
        )


async def prompt_backup() -> bool:
    with trezorui_api.prompt_backup() as layout:
        result = await interact(
            layout,
            "backup_device",
            ButtonRequestType.ResetDevice,
            raise_on_cancel=None,
        )
    return result is CONFIRMED


def confirm_path_warning(
    path: str,
    path_type: str | None = None,
) -> Awaitable[None]:
    description = (
        TR.addr_mismatch__wrong_derivation_path
        if not path_type
        else f"{TR.words__unknown} {path_type.lower()}."
    )
    return show_danger(
        "path_warning",
        description,
        value=path,
        title=TR.words__important,
        menu_title=TR.words__receive,
        verb_cancel=TR.buttons__cancel_and_exit,
        br_code=ButtonRequestType.UnknownDerivationPath,
    )


def confirm_xpub_export_warning(path: str) -> Awaitable[None]:
    return show_danger(
        "warning_xpub_export",
        TR.address__xpub_export_warning,
        value=path,
        title=TR.words__important,
        verb_cancel=TR.buttons__cancel_and_exit,
        br_code=ButtonRequestType.UnknownDerivationPath,
    )


def confirm_multisig_warning() -> Awaitable[None]:
    return show_warning(
        "warning_multisig",
        TR.send__receiving_to_multisig,
    )


def confirm_multisig_different_paths_warning() -> Awaitable[None]:
    return show_danger(
        "warning_multisig_different_paths",
        content=TR.send__multisig_different_paths,
        title=TR.words__important,
        menu_title=TR.words__receive,
        br_code=ButtonRequestType.Warning,
        verb_cancel=TR.buttons__cancel_and_exit,
    )


def confirm_multiple_accounts_warning() -> Awaitable[None]:
    return show_warning(
        "sending_from_multiple_accounts",
        TR.send__from_multiple_accounts,
        br_code=ButtonRequestType.SignTx,
    )


def lock_time_disabled_warning() -> Awaitable[None]:
    return show_warning(
        "nondefault_locktime",
        TR.bitcoin__locktime_no_effect,
        br_code=ButtonRequestType.SignTx,
    )


async def confirm_homescreen(image: AnyBytes) -> None:
    with trezorui_api.confirm_homescreen(
        title=TR.homescreen__title_set,
        image=image,
    ) as layout:
        return await raise_if_not_confirmed(
            layout,
            "set_homesreen",
            ButtonRequestType.ProtectCall,
        )


async def confirm_change_label(
    br_name: str, title: str, template: str, param: str
) -> None:

    await confirm_action(
        br_name=br_name,
        title=title,
        description=template.format(param),
        verb=None,
    )


def confirm_change_passphrase(use: bool) -> Awaitable[None]:
    description = TR.passphrase__turn_on if use else TR.passphrase__turn_off

    return confirm_action(
        "set_passphrase",
        TR.passphrase__title_settings,
        description=description,
        br_code=ButtonRequestType.ProtectCall,
        verb=TR.buttons__confirm,
    )


def confirm_hide_passphrase_from_host() -> Awaitable[None]:
    return confirm_action(
        "set_hide_passphrase_from_host",
        TR.passphrase__title_settings,
        description=TR.passphrase__hide,
        br_code=ButtonRequestType.ProtectCall,
        prompt_screen=True,
    )


async def confirm_hidden_passphrase_from_host() -> None:
    await confirm_action(
        "passphrase_host1_hidden",
        TR.passphrase__wallet,
        description=TR.passphrase__from_host_not_shown,
        verb=TR.passphrase__access_wallet,
    )


async def show_passphrase_from_host(passphrase: str | None) -> None:
    await confirm_action(
        "passphrase_host1",
        TR.passphrase__wallet,
        description=TR.passphrase__next_screen_will_show_passphrase,
        verb=TR.passphrase__show,
    )

    await confirm_value(
        TR.passphrase__wallet,
        passphrase or "",
        description="",
        br_name="passphrase_host2",
        verb=TR.passphrase__title_confirm,
    )


def confirm_change_passphrase_source(
    passphrase_always_on_device: bool,
) -> Awaitable[None]:
    description = (
        TR.passphrase__always_on_device
        if passphrase_always_on_device
        else TR.passphrase__revoke_on_device
    )
    return confirm_action(
        "set_passphrase_source",
        TR.passphrase__title_settings,
        description=description,
        br_code=ButtonRequestType.ProtectCall,
        verb=TR.buttons__confirm,
    )


async def show_address(
    address: str,
    *,
    title: str | None = None,
    subtitle: str | None = None,
    address_qr: str | None = None,
    case_sensitive: bool = True,
    path: str | None = None,
    account: str | None = None,
    network: str | None = None,
    multisig_index: int | None = None,
    xpubs: Sequence[str] = (),
    mismatch_title: str | None = None,
    details_title: str | None = None,
    warning: str | None = None,
    br_name: str = "show_address",
    br_code: ButtonRequestType = ButtonRequestType.Address,
    chunkify: bool = False,
) -> None:
    def xpub_title(i: int) -> str:
        result = TR.address__title_multisig_xpub_template.format(i + 1)
        result += (
            TR.address__title_yours
            if i == multisig_index
            else TR.address__title_cosigner
        )
        return result

    if warning is None and multisig_index is not None:
        warning = TR.send__receiving_to_multisig
    with trezorui_api.flow_get_address(
        address=address,
        title=title or TR.words__receive,
        subtitle=subtitle,
        description=network or "",
        hint=warning,
        chunkify=chunkify,
        address_qr=address if address_qr is None else address_qr,
        case_sensitive=case_sensitive,
        account=account,
        path=path,
        xpubs=[(xpub_title(i), xpub) for i, xpub in enumerate(xpubs)],
        br_name=br_name,
        br_code=br_code,
    ) as obj:
        await raise_if_not_confirmed(obj, br_name=None)

    show_continue_in_app(TR.address__confirmed)


async def show_pubkey(
    pubkey: str,
    title: str | None = None,
    *,
    account: str | None = None,
    path: str | None = None,
    mismatch_title: str | None = None,
    warning: str | None = None,
    br_name: str = "show_pubkey",
) -> None:

    with trezorui_api.flow_get_pubkey(
        pubkey=pubkey,
        title=title or TR.address__public_key,
        subtitle=account,
        description=None,
        hint=warning,
        chunkify=False,
        pubkey_qr=pubkey,
        case_sensitive=True,
        account=account,
        path=path,
        br_name=br_name,
        br_code=ButtonRequestType.PublicKey,
    ) as layout:
        await raise_if_not_confirmed(layout, None)

    show_continue_in_app(TR.address__public_key_confirmed)


async def show_error_and_raise(
    br_name: str,
    content: str,
    subheader: str | None = None,
    button: str | None = None,
    exc: ExceptionType = ActionCancelled,
) -> NoReturn:
    button = button or TR.buttons__try_again  # def_arg
    with trezorui_api.show_error(
        title=subheader or "",
        description=content,
        button=button,
        allow_cancel=False,
    ) as layout:
        await interact(layout, br_name, BR_CODE_OTHER, raise_on_cancel=None)
    raise exc


async def show_warning(
    br_name: str,
    content: str,
    subheader: str | None = None,
    button: str | None = None,
    br_code: ButtonRequestType = ButtonRequestType.Warning,
    danger: bool = True,
) -> None:
    """`danger=False` draws the less severe (yellow) variant."""
    button = button or TR.buttons__continue_anyway  # def_arg
    with trezorui_api.show_warning(
        title=TR.words__important,
        button=button,
        description=content,
        value=subheader or "",
        danger=danger,
    ) as layout:
        return await raise_if_not_confirmed(
            layout,
            br_name,
            br_code,
        )


async def show_danger(
    br_name: str,
    content: str,
    value: str | None = None,
    title: str | None = None,
    menu_title: str | None = None,
    verb_cancel: str | None = None,
    br_code: ButtonRequestType = ButtonRequestType.Warning,
) -> None:
    title = title or TR.words__warning
    verb_cancel = verb_cancel or TR.buttons__cancel
    with trezorui_api.show_danger(
        title=title,
        description=content,
        value=(value or ""),
        menu_title=menu_title,
        verb_cancel=verb_cancel,
    ) as layout:
        return await raise_if_not_confirmed(layout, br_name, br_code)


async def show_success(
    br_name: str | None,
    content: str,
    subheader: str | None = None,
    button: str | None = None,
    time_ms: int = 0,
) -> None:
    button = button or TR.buttons__continue  # def_arg
    with trezorui_api.show_success(
        title=subheader if subheader else TR.words__title_done,
        button=button,
        description=content,
        allow_cancel=False,
        time_ms=time_ms,
    ) as layout:
        return await raise_if_not_confirmed(
            layout,
            br_name,
            ButtonRequestType.Success,
        )


def show_continue_in_app(
    content: str,
    subtext: str | None = None,
    muted: bool = False,
    time_ms: int = 3200,
) -> None:
    """`subtext` is shown below `content` in a smaller font, `muted` greys out the
    title."""

    async def show() -> None:
        with trezorui_api.show_success(
            title=TR.words__title_done,
            button=TR.instructions__continue_in_app,
            description=content,
            allow_cancel=False,
            time_ms=time_ms,
            subtext=subtext,
            muted=muted,
        ) as layout:
            await raise_if_not_confirmed(layout, None, ButtonRequestType.Success)

    workflow.spawn(show())


async def confirm_payment_request(
    recipient_name: str,
    recipient_address: str | None,
    texts: Iterable[tuple[str | None, str]],
    refunds: Iterable[Refund],
    trades: list[Trade],
    account_items: Sequence[StrPropertyType],
    transaction_fee: str | None,
    fee_info_items: Sequence[StrPropertyType] | None,
    extra_menu_items: list[tuple[str, str]] | None = None,
) -> None:
    from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

    from ..slip24 import is_swap

    title, summary_title = (
        (TR.words__swap, TR.words__swap)
        if is_swap(trades)
        else (TR.words__confirm, TR.words__title_summary)
    )

    for t, text in texts:
        with trezorui_api.confirm_value(
            title=t or title,
            value=text,
            description=None,
            verb=TR.buttons__confirm,
        ) as obj:
            await raise_if_not_confirmed(obj, "confirm_payment_request")

    main_ctx = trezorui_api.confirm_value(
        title=title,
        subtitle=TR.words__provider,
        value=recipient_name,
        description=None,
        verb=TR.buttons__continue,
        verb_cancel=None,
        chunkify=False,
        external_menu=True,
    )

    menu_items = []
    if recipient_address is not None:
        menu_items.append(
            create_info_menu_leaf(TR.address__title_provider_address, recipient_address)
        )
    for refund in refunds:
        refund_account_info: list[StrPropertyType] = [("", refund.address, True)]
        if refund.account:
            refund_account_info.append((TR.words__account, refund.account, True))
        if refund.account_path:
            refund_account_info.append(
                (TR.address_details__derivation_path, refund.account_path, True)
            )
        menu_items.append(
            create_info_menu_leaf(
                TR.address__title_refund_address,
                refund_account_info,
            )
        )
    menu_items.append(cancel_leaf(TR.buttons__cancel_sign))
    menu = Menu(menu_items)

    with main_ctx as main_layout:
        while True:
            back_from_confirm_trade = False
            await confirm_with_menu(main_layout, menu, "confirm_payment_request")

            while True:
                back_from_confirm_trade = False

                # HACK: if we have multiple trades to confirm, we disable the back button
                # to simplify the mechanism we use here to handle it.
                # In practice, this should never happen, since normally there is only one trade in a transaction,
                # but in theory it can (since SLIP-24 supports multiple CoinPurchaseMemos...)
                can_go_back_from_trade = len(trades) == 1

                for trade in trades:
                    res = await confirm_trade(
                        title,
                        TR.words__assets,
                        trade,
                        extra_menu_items or [],
                        can_go_back_from_trade,
                    )
                    if res is BACK:
                        back_from_confirm_trade = True
                        break

                if back_from_confirm_trade:
                    break

                if transaction_fee is not None:
                    res = await _confirm_summary(
                        amount=None,
                        amount_label=None,
                        fee=transaction_fee,
                        fee_label=TR.words__transaction_fee,
                        title=summary_title,
                        account_items=account_items,
                        extra_items=fee_info_items,
                        extra_title=TR.confirm_total__title_fee,
                        back_button=True,
                        br_name="confirm_payment_request",
                    )
                    if res is BACK:
                        continue
                    else:
                        break
                else:
                    break
            if back_from_confirm_trade:
                continue
            else:
                break


async def confirm_output(
    address: str,
    amount: str,
    title: str | None = None,
    br_code: ButtonRequestType = ButtonRequestType.ConfirmOutput,
    address_label: str | None = None,
    output_index: int | None = None,
    chunkify: bool = False,
    source_account: str | None = None,
    source_account_path: str | None = None,
    cancel_text: str | None = None,
    description: str | None = None,
) -> None:
    from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

    if address_label is not None:
        title = address_label
    elif title is not None:
        pass
    elif output_index is not None:
        title = f"{TR.words__recipient} #{output_index + 1}"
    else:
        title = TR.send__title_sending_to

    account_properties: list[StrPropertyType] = []
    if source_account:
        account_properties.append((TR.words__wallet, source_account, None))
    if source_account_path and source_account_path != source_account:
        # the reason for this check is account_label in bitcoin/sign_tx/layout.py
        # which can return the derivation path instead of the account
        account_properties.append(
            (
                TR.address_details__derivation_path,
                source_account_path,
                None,
            )
        )
    if account_properties:
        menu_items = [
            create_info_menu_leaf(
                TR.address_details__account_info,
                account_properties,
                title=TR.address_details__account_info,
                subtitle=TR.send__send_from,
            )
        ]
    else:
        menu_items = []

    menu = Menu(
        menu_items
        + [
            cancel_leaf(
                cancel_text or TR.buttons__cancel,
                confirm=trezorui_api.confirm_cancel,
            )
        ]
    )

    address_ctx = trezorui_api.confirm_value(
        title=TR.words__send,
        value=address,
        description=description,
        subtitle=title,
        verb=TR.buttons__continue,
        chunkify=chunkify,
        page_counter=True,  # TODO: this is for test_cardano_sign_tx_show_details - maybe we can do without?
        external_menu=True,
    )

    amount_ctx = trezorui_api.confirm_value(
        title=TR.words__send,
        value=amount,
        description=TR.words__amount,
        is_data=False,
        subtitle=title,
        external_menu=True,
        back_button=True,
    )

    with address_ctx as address_layout, amount_ctx as amount_layout:
        try:
            await confirm_linear_flow(
                lambda: interact_with_menu(
                    address_layout, menu, "confirm_output", br_code
                ),
                lambda: interact_with_menu(
                    amount_layout, menu, "confirm_output", br_code
                ),
            )
        except ActionCancelled:
            show_continue_in_app(TR.send__sign_cancelled)
            raise


async def should_show_more(
    title: str,
    para: Iterable[tuple[str | bytes, bool]],
    button_text: str | None = None,
    br_name: str = "should_show_more",
    br_code: ButtonRequestType = BR_CODE_OTHER,
    confirm: str | bytes | None = None,
) -> bool:
    """Return True if the user wants to show more (they click a special button)
    and False when the user wants to continue without showing details.

    Raises ActionCancelled if the user cancels.
    """
    button_text = button_text or TR.buttons__show_all  # def_arg
    if confirm is None or not isinstance(confirm, str):
        confirm = TR.buttons__confirm

    with trezorui_api.confirm_with_info(
        title=title,
        items=para,
        verb=confirm,
        verb_info=button_text,
    ) as layout_obj:
        result = await interact(layout_obj, br_name, br_code)

    if result is CONFIRMED:
        return False
    elif result is INFO:
        return True
    else:
        assert result is CANCELLED
        raise ActionCancelled


async def confirm_blob_intro(
    title: str,
    value: AnyBytes,
    *,
    subtitle: str,
    verb: str,
    verb_cancel: str,
    verb_view_all: str,
    br_name: str,
    br_code: ButtonRequestType = BR_CODE_OTHER,
) -> bool:
    """
    Introduce blob to be confirmed, allowing the user to:
    - view (returns `False`)
    - confirm (returns `True`)
    - cancel (raises `ActionCancelled`)
    """

    with trezorui_api.confirm_value_intro(
        title=title,
        value=value,
        subtitle=subtitle,
        verb=verb,
        verb_cancel=verb_cancel,
        verb_view_all=verb_view_all,
    ) as layout:
        res = await interact(
            layout,
            br_name=br_name,
            br_code=br_code,
        )
        return res is CONFIRMED


async def confirm_blob(
    br_name: str,
    title: str,
    data: StrOrBytes,
    description: str | None = None,
    subtitle: str | None = None,
    verb: str | None = None,
    verb_cancel: str | None = None,
    hold: bool = False,
    br_code: ButtonRequestType = BR_CODE_OTHER,
    ask_pagination: bool = False,
    verb_skip_pagination: str | None = None,
    chunkify: bool = False,
) -> None:

    if ask_pagination:
        from trezor.ui.layouts.menu import (
            Menu,
            MenuResult,
            cancel_leaf,
            interact_with_menu,
            leaf_from_layout,
        )

        def view_all_layout() -> trezorui_api.LayoutContext[trezorui_api.UiResult]:
            return trezorui_api.confirm_value(
                title=subtitle or title,
                description=None,
                value=data,
                info=False,
                hold=hold,
                chunkify=chunkify,
                page_counter=True,
                cancel=True,
            )

        menu = Menu(
            [
                # all the data can be confirmed at its end, too
                leaf_from_layout(
                    TR.buttons__view_all_data, view_all_layout, return_result=True
                ),
                cancel_leaf(verb_cancel or TR.buttons__cancel),
            ]
        )
        with trezorui_api.confirm_value_intro(
            title=title,
            value=data,
            subtitle=description,
            verb=verb_skip_pagination or verb,
            hold=hold,
            chunkify=chunkify,
            external_menu=True,
        ) as layout:
            result = await interact_with_menu(layout, menu, br_name, br_code)
        if isinstance(result, MenuResult):
            result = result.value
        if result is not CONFIRMED:
            raise RuntimeError  # unexpected result
    else:
        return await confirm_value(
            br_name=br_name,
            title=title,
            value=data,
            description=description or "",
            subtitle=subtitle,
            verb=verb,
            hold=hold,
            chunkify=chunkify,
            br_code=br_code,
        )


def confirm_address(
    title: str,
    address: str,
    subtitle: str | None = None,
    description: str | None = None,
    verb: str | None = None,
    footer: tuple[str, bool] | None = None,
    chunkify: bool = True,
    br_name: str | None = None,
    br_code: ButtonRequestType = BR_CODE_OTHER,
    info_items: Iterable[StrPropertyType] | None = None,
    info_title: str | None = None,
    qr: bool = False,
    qr_address: str | None = None,
    qr_case_sensitive: bool = True,
) -> Awaitable[None]:
    """`qr` adds a "QR code" menu entry, of `qr_address` if given, else `address`."""
    from trezor.ui.layouts.menu import qr_leaf

    qr_items = [qr_leaf(title, qr_address or address, qr_case_sensitive)] if qr else []
    return confirm_value(
        title,
        address,
        description or "",
        br_name or "confirm_address",
        br_code,
        subtitle=subtitle,
        verb=verb,
        chunkify=chunkify,
        footer=footer,
        info_items=info_items,
        info_title=info_title,
        extra_menu_items=qr_items,
    )


def confirm_text(
    br_name: str,
    title: str,
    data: str,
    description: str | None = None,
    br_code: ButtonRequestType = BR_CODE_OTHER,
) -> Awaitable[None]:
    return confirm_value(
        title,
        data,
        description or "",
        br_name,
        br_code,
    )


async def confirm_value(
    title: str,
    value: StrOrBytes,
    description: str,
    br_name: str,
    br_code: ButtonRequestType = BR_CODE_OTHER,
    *,
    verb: str | None = None,
    subtitle: str | None = None,
    hold: bool = False,
    is_data: bool = True,
    chunkify: bool = False,
    info_items: Iterable[StrPropertyType] | None = None,
    info_title: str | None = None,
    footer: tuple[str, bool] | None = None,
    extra_menu_items: Sequence[MenuLeaf[Any]] = (),
) -> None:
    """General confirmation dialog, used by many other confirm_* functions."""
    from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

    menu_items = (
        [
            create_info_menu_leaf(
                info_title or TR.words__title_information, list(info_items)
            )
        ]
        if info_items
        else []
    )
    menu_items[:0] = extra_menu_items
    menu_items.append(cancel_leaf(TR.buttons__cancel))
    menu = Menu(menu_items)

    with trezorui_api.confirm_value(
        title=title,
        value=value,
        is_data=is_data,
        description=description,
        subtitle=subtitle,
        verb=verb,
        info=False,
        hold=hold,
        chunkify=chunkify,
        footer=footer,
        external_menu=True,
    ) as layout:
        return await confirm_with_menu(
            layout,
            menu,
            br_name,
            br_code,
        )


async def confirm_properties(
    br_name: str,
    title: str,
    props: Sequence[PropertyType],
    subtitle: str | None = None,
    hold: bool = False,
    br_code: ButtonRequestType = ButtonRequestType.ConfirmOutput,
    verb: str | None = None,
    info_items: Sequence[tuple[str, str, str | None]] | None = None,
) -> None:
    """`info_items` are menu entries: (menu label, content, page title)."""

    assert props
    from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

    menu_items = []
    for name, value, page_title in info_items or ():
        page_title = page_title or name
        # A property labelled with the page title is drawn in plain monospace
        # without the label; a bare string would be chunked like an address.
        menu_items.append(
            create_info_menu_leaf(name, [(page_title, value, True)], page_title)
        )
    menu_items.append(cancel_leaf(TR.buttons__cancel))
    menu = Menu(menu_items)

    with trezorui_api.confirm_properties(
        title=title,
        subtitle=subtitle,
        items=list(props),
        hold=hold,
        verb=verb,
        external_menu=True,
    ) as layout:
        await confirm_with_menu(layout, menu, br_name, br_code)


async def confirm_total(
    total_amount: str | None,
    fee_amount: str,
    title: str | None = None,
    total_label: str | None = None,
    fee_label: str | None = None,
    account_title: str | None = None,
    account_items: Iterable[StrPropertyType] | None = None,
    fee_items: Iterable[StrPropertyType] | None = None,
    back_button: bool = False,
    br_name: str = "confirm_total",
    br_code: ButtonRequestType = ButtonRequestType.SignTx,
) -> ui.UiResult:
    title = title or TR.words__send  # def_arg
    total_label = total_label or TR.send__total_amount  # def_arg
    fee_label = fee_label or TR.send__incl_transaction_fee  # def_arg

    with trezorui_api.confirm_summary(
        amount=total_amount,
        amount_label=total_label,
        fee=fee_amount,
        fee_label=fee_label,
        title=title,
        account_title=account_title,
        account_items=account_items,
        extra_items=fee_items,
        extra_title=TR.confirm_total__title_fee,
        back_button=back_button,
    ) as layout:
        return await interact(
            layout,
            br_name,
            br_code,
        )


async def _confirm_summary(
    amount: str | None,
    amount_label: str | None,
    fee: str,
    fee_label: str,
    title: str | None = None,
    account_items: Iterable[StrPropertyType] | None = None,
    account_title: str | None = None,
    extra_items: Iterable[StrPropertyType] | None = None,
    extra_title: str | None = None,
    back_button: bool = False,
    br_name: str = "confirm_total",
    br_code: ButtonRequestType = ButtonRequestType.SignTx,
) -> None:
    title = title or TR.words__send  # def_arg
    with trezorui_api.confirm_summary(
        amount=amount,
        amount_label=amount_label,
        fee=fee,
        fee_label=fee_label,
        title=title,
        account_items=list(account_items) if account_items else None,
        account_title=account_title,
        extra_items=list(extra_items) if extra_items else None,
        extra_title=extra_title or None,
        back_button=back_button,
    ) as layout:
        return await raise_if_not_confirmed(
            layout,
            br_name,
            br_code,
        )


async def confirm_trade(
    title: str,
    subtitle: str,
    trade: Trade,
    extra_menu_items: list[tuple[str, str]],
    back_button: bool,
) -> ui.UiResult:
    from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

    trade_ctx = trezorui_api.confirm_trade(
        title=title,
        subtitle=subtitle,
        sell_amount=trade.sell_amount,
        buy_amount=trade.buy_amount,
        back_button=back_button,
    )

    account_info: list[StrPropertyType] = [("", trade.address, True)]
    if trade.account:
        account_info.append((TR.words__account, trade.account, True))
    if trade.account_path:
        account_info.append(
            (TR.address_details__derivation_path, trade.account_path, True)
        )
    menu_items = [
        create_info_menu_leaf(TR.address__title_receive_address, account_info)
    ]
    for k, v in extra_menu_items:
        menu_items.append(create_info_menu_leaf(k, v))
    menu_items.append(cancel_leaf(TR.buttons__cancel_sign))
    menu = Menu(menu_items)

    with trade_ctx as trade_layout:
        return await interact_with_menu(trade_layout, menu, "confirm_trade")


if not utils.BITCOIN_ONLY:

    async def confirm_blob_prefix(
        data: memoryview,
        *,
        total_len: int,
        confirmed_len: int,
        br_name: str,
        br_code: ButtonRequestType = BR_CODE_OTHER,
    ) -> int | None:
        """
        Returns the number of bytes confirmed, or `None` if confirmation should be skipped.
        """
        prefix = data[: 9 * 9]  # 9 rows x 18 hex digits
        confirmed_len += len(prefix)
        verb = (
            TR.buttons__show_next if confirmed_len < total_len else TR.buttons__continue
        )

        show_more = not await should_show_more(
            title=TR.ethereum__title_input_data_bytes.format(confirmed_len, total_len),
            para=[(utils.hexlify_if_bytes(prefix), True)],
            confirm=verb,  # will return False
            button_text=TR.ethereum__skip_to_hash,  # will return True
            br_name=br_name,
            br_code=br_code,
        )
        if show_more:
            return len(prefix)
        return None

    async def confirm_calldata_digest(digest: AnyBytes, size: int) -> None:
        await confirm_blob(
            title=TR.ethereum__title_input_data,
            subtitle=TR.ethereum__data_size_template.format(size),
            description=TR.ethereum__calldata_digest,
            data=digest,
            br_name="confirm_digest",
            br_code=ButtonRequestType.SignTx,
        )

    def _get_account_info_items(
        account: str | None, account_path: str | None
    ) -> list[StrPropertyType]:
        account_properties: list[StrPropertyType] = []
        if account:
            account_properties.append((TR.words__account, account, None))
        if account_path:
            account_properties.append(
                (
                    TR.address_details__derivation_path,
                    account_path,
                    None,
                )
            )
        return account_properties

    def confirm_ethereum_unknown_contract_warning(title: str | None) -> Awaitable[None]:
        return show_danger(
            "unknown_contract_warning",
            f"{TR.ethereum__unknown_contract_address} {TR.words__know_what_your_doing}",
            title=TR.words__important,
            menu_title=title,
            verb_cancel=TR.buttons__cancel_sign,
        )

    def confirm_solana_unknown_token_warning() -> Awaitable[None]:
        return show_danger(
            "unknown_token_warning",
            content=f"{TR.solana__unknown_token_address} {TR.words__know_what_your_doing}",
            verb_cancel=TR.buttons__cancel_sign,
        )

    async def confirm_solana_blind_signing() -> bool:
        """Warn about blind signing.

        Return True if the user chooses to sign without reviewing the details,
        False to review them. Raises ActionCancelled if the user cancels.
        """
        from trezor.ui.layouts.menu import (
            Menu,
            MenuLeaf,
            MenuResult,
            cancel_leaf,
            interact_with_menu,
        )

        async def chosen() -> bool:
            return True  # any value leaves the menu

        with trezorui_api.confirm_action(
            title=TR.solana__title_blind_signing,
            action=TR.solana__transaction_contains_unknown_instructions,
            description=None,
            subtitle=TR.solana__skip_details_hint,
            verb=TR.buttons__continue,
            danger=True,
            external_menu=True,
        ) as layout:
            result = await interact_with_menu(
                layout,
                Menu(
                    [
                        MenuLeaf(
                            TR.solana__skip_details,
                            chosen,
                            intent=trezorui_api.MenuItemIntent.DANGER,
                        ),
                        cancel_leaf(TR.buttons__cancel),
                    ]
                ),
                "warning_blind_signing",
                ButtonRequestType.Warning,
            )
        if result is CONFIRMED:
            return False  # review the details
        if not isinstance(result, MenuResult):
            raise RuntimeError  # unexpected result

        with trezorui_api.confirm_action(
            title=TR.solana__title_blind_signing,
            action=TR.solana__details_not_reviewed,
            description=None,
            subtitle=TR.solana__view_details_in_menu,
            verb=TR.instructions__hold_to_sign,
            hold=True,
            danger=True,
            external_menu=True,
        ) as layout:
            result = await interact_with_menu(
                layout,
                Menu(
                    [
                        MenuLeaf(TR.buttons__show_details, chosen),
                        cancel_leaf(TR.buttons__cancel),
                    ]
                ),
                "confirm_blind_signing",
                ButtonRequestType.SignTx,
            )
        if result is CONFIRMED:
            return True  # sign without the review
        if not isinstance(result, MenuResult):
            raise RuntimeError  # unexpected result
        return False  # back to the details

    async def confirm_ethereum_tx(
        recipient: str | None,
        total_amount: str,
        account: str | None,
        account_path: str | None,
        maximum_fee: str,
        fee_info_items: Iterable[StrPropertyType],
        is_send: bool,
        br_name: str = "confirm_total",
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
        chunkify: bool = False,
        native_amount: str | None = None,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

        if native_amount is not None:
            # A non-zero native ETH value carried alongside a token transfer;
            # show it next to the token amount so it can't be signed unseen.
            total_amount = f"{total_amount}\n{native_amount}"

        subtitle = (
            None
            if not is_send and recipient is None
            else (TR.words__recipient if is_send else TR.ethereum__contract_address)
        )
        title = TR.words__send

        account_properties = _get_account_info_items(account, account_path)
        if account_properties:
            menu_items = [
                create_info_menu_leaf(
                    TR.address_details__account_info,
                    account_properties,
                    title=TR.address_details__account_info,
                    subtitle=TR.send__send_from,
                )
            ]
        else:
            menu_items = []
        menu_items.append(cancel_leaf(TR.buttons__cancel_sign))

        async def _step1() -> trezorui_api.UiResult:
            with trezorui_api.confirm_value(
                title=title,
                value=recipient or TR.ethereum__new_contract,
                is_data=bool(recipient),
                description="",
                subtitle=subtitle,
                verb=TR.buttons__continue,
                info=False,
                hold=False,
                chunkify=chunkify if recipient else False,
                external_menu=True,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    "confirm_output",
                    br_code,
                )

        async def _step2() -> trezorui_api.UiResult:
            with trezorui_api.confirm_summary(
                amount=total_amount,
                amount_label=TR.words__amount,
                fee=maximum_fee,
                fee_label=TR.send__maximum_fee,
                extra_title=TR.confirm_total__title_fee,
                extra_items=list(fee_info_items),
                title=title,
                back_button=True,
            ) as layout:
                return await interact(
                    layout,
                    br_name,
                    br_code,
                )

        await confirm_linear_flow(_step1, _step2)

    async def confirm_ethereum_approve(
        recipient_addr: str,
        recipient_str: str | None,
        is_unknown_token: bool,
        token_address: str,
        token_symbol: str,
        is_unknown_network: bool,
        chain_id: str,
        network_name: str,
        is_revoke: bool,
        total_amount: str | AboveThreshold | None,
        account: str | None,
        account_path: str | None,
        maximum_fee: str,
        fee_info_items: Iterable[StrPropertyType],
        chunkify: bool = False,
        native_amount: str | None = None,
    ) -> None:
        from ..properties import AboveThreshold

        br_name = "confirm_ethereum_approve"
        br_code = ButtonRequestType.Other
        title = (
            TR.ethereum__approve_intro_title_revoke
            if is_revoke
            else TR.ethereum__approve_intro_title
        )

        await confirm_action(
            br_name,
            title,
            (
                TR.ethereum__approve_intro_revoke
                if is_revoke
                else TR.ethereum__approve_intro
            ),
            verb=TR.buttons__continue,
        )

        if recipient_str is None:
            await confirm_value(
                title,
                recipient_addr,
                "",
                subtitle=(
                    TR.ethereum__approve_revoke_from
                    if is_revoke
                    else TR.ethereum__approve_to
                ),
                chunkify=chunkify,
                br_name=br_name,
                verb=TR.buttons__continue,
            )
        else:
            from trezor.ui.layouts.menu import (
                Menu,
                cancel_leaf,
                confirm_with_menu,
                leaf_from_layout,
            )

            def contract_address_layout() -> trezorui_api.LayoutContext:
                # chunkified when requested, unlike `create_info_menu_leaf()`
                return trezorui_api.show_info_with_cancel(
                    title=title,
                    items=[("", recipient_addr, True)],
                    chunkify=chunkify,
                )

            menu = Menu(
                [
                    leaf_from_layout(
                        TR.ethereum__contract_address, contract_address_layout
                    ),
                    cancel_leaf(TR.buttons__cancel),
                ]
            )
            with trezorui_api.confirm_with_info(
                title=title,
                subtitle=(
                    TR.ethereum__approve_revoke_from
                    if is_revoke
                    else TR.ethereum__approve_to
                ),
                items=[(recipient_str, True)],
                verb=TR.buttons__continue,
                external_menu=True,
            ) as layout:
                await confirm_with_menu(layout, menu, br_name, br_code)

        if isinstance(total_amount, AboveThreshold):
            await show_warning(
                br_name,
                TR.ethereum__approve_unlimited_template.format(token_symbol),
            )

        if is_unknown_token:
            await confirm_value(
                TR.words__send,
                token_address,
                "",
                subtitle=TR.ethereum__token_contract,
                chunkify=chunkify,
                br_name=br_name,
            )

        if is_unknown_network:
            assert is_unknown_token
            await confirm_value(
                title,
                chain_id,
                TR.ethereum__approve_chain_id,
                br_name=br_name,
            )

        properties: list[PropertyType] = (
            [(TR.words__token, token_symbol, True)]
            if is_revoke
            else [
                (
                    TR.ethereum__approve_amount_allowance,
                    (
                        total_amount.message
                        if isinstance(total_amount, AboveThreshold)
                        else total_amount
                    ),
                    False,
                )
            ]
        )
        if not is_unknown_network:
            properties.append((TR.words__chain, network_name, True))
        await confirm_properties(
            br_name,
            title,
            properties,
            None,
            False,
            verb=TR.buttons__continue,
        )

        account_items: tuple[StrPropertyType] | None = (
            ((TR.address_details__derivation_path, account_path, True),)
            if account_path
            else None
        )

        await _confirm_summary(
            native_amount,
            TR.words__amount if native_amount else None,
            maximum_fee,
            TR.send__maximum_fee,
            title,
            account_items,
            None,
            fee_info_items,
            TR.confirm_total__title_fee,
        )

    async def confirm_ethereum_clear_signing(
        contract_name: str,
        intent: str,
        properties: list[StrPropertyType],
        maximum_fee: str,
        contract_address: str,
        chain_info: StrPropertyType,
        amount: str | None = None,
        account: str | None = None,
        account_path: str | None = None,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

        br_name = "ethereum/clear_signing"

        contract_properties: list[StrPropertyType] = [
            (TR.words__address, contract_address, None),
            chain_info,
        ]

        def _menu() -> Menu[None]:
            menu_items: list[MenuLeaf[None]] = []
            account_properties = _get_account_info_items(account, account_path)
            if account_properties:
                menu_items.append(
                    create_info_menu_leaf(
                        TR.address_details__account_info,
                        account_properties,
                        title=TR.address_details__account_info,
                        subtitle=TR.send__send_from,
                    )
                )
            menu_items.append(
                create_info_menu_leaf(
                    TR.ethereum__contract_address,
                    contract_properties,
                    title=TR.ethereum__contract_address,
                )
            )
            menu_items.append(cancel_leaf(TR.buttons__cancel))
            return Menu(menu_items)

        for screen, title, value in (
            ("provider", TR.ethereum__contract_address, contract_name),
            ("intent", TR.words__intent, intent),
        ):
            with trezorui_api.confirm_action(
                title=title,
                action=value,
                description=None,
                cancel=False,
                prompt_title=title,
                external_menu=True,
            ) as layout:
                await confirm_with_menu(
                    layout, _menu(), f"{br_name}/{screen}", BR_CODE_OTHER
                )

        if properties:
            with trezorui_api.confirm_properties(
                title=TR.ethereum__confirm_contract,
                subtitle=None,
                items=properties,
                hold=False,
                external_menu=True,
            ) as layout:
                await confirm_with_menu(
                    layout, _menu(), br_name, ButtonRequestType.ConfirmOutput
                )

        with trezorui_api.confirm_summary(
            amount=amount,
            amount_label=TR.words__amount if amount is not None else None,
            fee=maximum_fee,
            fee_label=TR.send__maximum_fee,
            extra_items=None,
            extra_title=None,
            external_menu=True,
        ) as layout:
            await confirm_with_menu(layout, _menu(), f"{br_name}/summary")

    async def confirm_ethereum_vault_tx(
        title: str,
        intro_question: str,
        verb: str,
        vault_str: str,
        amount: str,
        amount_label: str,
        account: str | None,
        account_path: str | None,
        maximum_fee: str,
        info_items: Iterable[StrPropertyType],
        chain: str,
        br_name: str = "ethereum/vault",
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
        extra_data: str | None = None,
        receiver_address: str | None = None,
        owner_address: str | None = None,
        chunkify: bool = True,
        vault_is_address: bool = False,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

        menu_items = []
        account_properties = _get_account_info_items(account, account_path)
        if account_properties:
            menu_items.append(
                create_info_menu_leaf(
                    TR.address_details__account_info,
                    account_properties,
                    title=TR.address_details__account_info,
                    subtitle=TR.send__send_from,
                )
            )
        menu_items.append(cancel_leaf(TR.buttons__cancel_sign))

        async def _step1() -> trezorui_api.UiResult:
            with trezorui_api.confirm_action(
                title=title,
                action=intro_question,
                description=None,
                external_menu=True,
                cancel=False,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/intro",
                    br_code,
                )

        async def _step2() -> trezorui_api.UiResult:
            vault_layout = trezorui_api.confirm_value(
                title=title,
                value=vault_str,
                description=verb,
                is_data=True,
                hold=False,
                verb=TR.buttons__continue,
                chunkify=vault_is_address and chunkify,
                cancel=False,
                external_menu=True,
            )
            with vault_layout as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/vault_name",
                    br_code,
                )

        async def _step3() -> trezorui_api.UiResult:
            with trezorui_api.confirm_properties(
                title=title,
                items=[
                    (amount_label, amount, False),
                    (TR.words__chain, chain, False),
                ],
                hold=False,
                verb=TR.buttons__continue,
                external_menu=True,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/amount",
                    br_code,
                )

        steps = [_step1, _step2, _step3]

        if receiver_address is not None:

            async def _step3a() -> trezorui_api.UiResult:
                with trezorui_api.confirm_value(
                    title=title,
                    value=receiver_address,
                    description=TR.words__recipient,
                    is_data=True,
                    hold=False,
                    verb=TR.buttons__continue,
                    chunkify=chunkify,
                    footer=(TR.address__warning_not_yours, True),
                    external_menu=True,
                ) as layout:
                    return await interact_with_menu(
                        layout,
                        Menu(menu_items),
                        f"{br_name}/receiver_address",
                        br_code,
                    )

            steps.append(_step3a)

        if owner_address is not None:

            async def _step3b() -> trezorui_api.UiResult:
                with trezorui_api.confirm_value(
                    title=title,
                    value=owner_address,
                    description=TR.ethereum__vault_owner_address,
                    is_data=True,
                    hold=False,
                    verb=TR.buttons__continue,
                    chunkify=chunkify,
                    footer=(TR.address__warning_not_yours, True),
                    external_menu=True,
                ) as layout:
                    return await interact_with_menu(
                        layout,
                        Menu(menu_items),
                        f"{br_name}/owner_address",
                        br_code,
                    )

            steps.append(_step3b)

        if extra_data is not None:

            async def _step4() -> trezorui_api.UiResult:
                with trezorui_api.confirm_properties(
                    title=title,
                    items=[(TR.ethereum__calldata_suffix, extra_data, True)],
                    hold=False,
                    verb=TR.buttons__continue,
                    external_menu=True,
                ) as layout:
                    return await interact_with_menu(
                        layout,
                        Menu(menu_items),
                        f"{br_name}/extra_data",
                        br_code,
                    )

            steps.append(_step4)

        async def _step5() -> trezorui_api.UiResult:
            with trezorui_api.confirm_summary(
                amount=None,
                amount_label=None,
                fee=maximum_fee,
                fee_label=TR.send__maximum_fee,
                extra_title=TR.confirm_total__title_fee,
                extra_items=list(info_items),
                title=title,
                back_button=False,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/summary",
                    br_code,
                )

        steps.append(_step5)

        await confirm_linear_flow(*steps)

    async def confirm_ethereum_vault_claim(
        title: str,
        intro_question: str,
        account: str | None,
        account_path: str | None,
        maximum_fee: str,
        info_items: Iterable[StrPropertyType],
        token_list: str,
        br_name: str,
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
    ) -> None:

        from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

        menu_items = []
        account_properties = _get_account_info_items(account, account_path)
        if account_properties:
            menu_items.append(
                create_info_menu_leaf(
                    TR.address_details__account_info,
                    account_properties,
                    title=TR.address_details__account_info,
                    subtitle=TR.send__send_from,
                )
            )
        menu_items.append(cancel_leaf(TR.buttons__cancel_sign))

        async def _step1() -> trezorui_api.UiResult:
            with trezorui_api.confirm_action(
                title=title,
                action=intro_question,
                description=None,
                external_menu=True,
                cancel=False,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/intro",
                    br_code,
                )

        async def _step2() -> trezorui_api.UiResult:
            with trezorui_api.confirm_properties(
                title=title,
                items=[
                    (TR.ethereum__reward_tokens, token_list, False),
                ],
                hold=False,
                verb=TR.buttons__continue,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/tokens",
                    br_code,
                )

        async def _step3() -> trezorui_api.UiResult:
            with trezorui_api.confirm_summary(
                amount=None,
                amount_label=None,
                fee=maximum_fee,
                fee_label=TR.send__maximum_fee,
                extra_title=TR.confirm_total__title_fee,
                extra_items=list(info_items),
                title=title,
                back_button=False,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    f"{br_name}/summary",
                    br_code,
                )

        await confirm_linear_flow(_step1, _step2, _step3)

    async def confirm_ethereum_eip7702_auth(
        delegate_name: str,
        delegate_addr: str,
        network_item: StrPropertyType,
        account: str,
        account_path: str,
        nonce: int,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

        with trezorui_api.show_warning(
            title=TR.words__warning,
            button=TR.buttons__confirm,
            description=TR.ethereum__auth_warn,
            value=TR.words__know_what_your_doing,
            allow_cancel=True,
            danger=True,
        ) as layout:
            await raise_if_not_confirmed(layout, "ethereum/auth7702/warn")

        with trezorui_api.confirm_properties(
            title=TR.ethereum__auth_title,
            items=[
                (TR.ethereum__delegating, account, False),
                (TR.ethereum__to, delegate_name, False),
                network_item,
            ],
            hold=True,
            external_menu=True,
        ) as layout:
            account_info = [
                (TR.words__account, account, False),
                (TR.address_details__derivation_path, account_path, False),
            ]
            more_info = [
                (TR.ethereum__smart_info, delegate_addr, False),
                # TODO: switch to non-Cardano specific string
                (TR.cardano__nonce, str(nonce), False),
            ]
            children = [
                create_info_menu_leaf(TR.address_details__account_info, account_info),
                create_info_menu_leaf(TR.buttons__more_info, more_info),
                cancel_leaf(TR.buttons__cancel),
            ]
            await confirm_with_menu(
                layout,
                Menu(children),
                "ethereum/auth7702/details",
                ButtonRequestType.SignTx,
            )

    async def confirm_ethereum_eip7702_revoke(
        network_item: StrPropertyType,
        account: str,
        account_path: str,
        nonce: int,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

        account_info = [
            (TR.words__account, account, False),
            (TR.address_details__derivation_path, account_path, False),
        ]
        menu = Menu(
            children=[
                create_info_menu_leaf(TR.address_details__account_info, account_info),
                # TODO: switch to non-Cardano specific string
                create_info_menu_leaf(TR.cardano__nonce, str(nonce)),
                cancel_leaf(TR.buttons__cancel),
            ],
        )

        with trezorui_api.confirm_action(
            title=TR.ethereum__revoke_title,
            description=TR.words__know_what_your_doing,
            action=TR.ethereum__revoke_warn.format(account),
            verb=TR.buttons__continue,
            external_menu=True,
            cancel=False,
        ) as layout:
            await confirm_with_menu(
                layout, menu, "ethereum/revoke7702/intro", ButtonRequestType.SignTx
            )

        with trezorui_api.confirm_properties(
            title=TR.ethereum__revoke_title,
            items=[
                (TR.ethereum__approve_revoke_from, account, False),
                network_item,
            ],
            hold=True,
            external_menu=True,
        ) as layout:
            await confirm_with_menu(
                layout, menu, "ethereum/revoke7702/details", ButtonRequestType.SignTx
            )

    async def confirm_ethereum_staking_tx(
        title: str,
        intro_question: str,
        verb: str,
        total_amount: str,
        account: str | None,
        account_path: str | None,
        maximum_fee: str,
        address: str,
        address_title: str,
        info_items: Iterable[StrPropertyType],
        chunkify: bool = False,
        br_name: str = "confirm_ethereum_staking_tx",
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

        assert verb in (
            TR.ethereum__staking_claim,
            TR.ethereum__staking_stake,
            TR.ethereum__staking_unstake,
        )
        menu_items = [create_info_menu_leaf(address_title, address, None)]
        account_properties = _get_account_info_items(account, account_path)
        if account_properties:
            menu_items.append(
                create_info_menu_leaf(
                    TR.address_details__account_info,
                    account_properties,
                    title=TR.address_details__account_info,
                    subtitle=TR.send__send_from,
                )
            )
        menu_items.append(cancel_leaf(TR.buttons__cancel_sign))

        amount, amount_label = (
            total_amount,
            TR.words__amount if not verb == TR.ethereum__staking_claim else None,
        )

        async def _step1() -> trezorui_api.UiResult:
            with trezorui_api.confirm_value(
                title=verb,
                value=intro_question,
                is_data=False,
                description="",
                subtitle=None,
                chunkify=False,
                external_menu=True,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    br_name,
                    ButtonRequestType.SignTx,
                )

        async def _step2() -> trezorui_api.UiResult:
            with trezorui_api.confirm_summary(
                amount=amount,
                amount_label=amount_label,
                fee=maximum_fee,
                fee_label=TR.send__maximum_fee,
                extra_title=TR.confirm_total__title_fee,
                extra_items=list(info_items),
                title=title,
                back_button=True,
            ) as layout:
                return await interact(
                    layout,
                    "confirm_total",
                    br_code,
                )

        await confirm_linear_flow(_step1, _step2)

    def confirm_solana_recipient(
        recipient: str,
        title: str,
        items: Iterable[StrPropertyType] = (),
        br_name: str = "confirm_solana_recipient",
        br_code: ButtonRequestType = ButtonRequestType.ConfirmOutput,
        chunkify: bool = False,
    ) -> Awaitable[None]:
        return confirm_value(
            title=title,
            value=recipient,
            description="",
            br_name=br_name,
            br_code=br_code,
            verb=TR.buttons__continue,
            info_items=items,
            chunkify=chunkify,
        )

    def confirm_solana_tx(
        amount: str,
        fee: str,
        items: Iterable[StrPropertyType],
        amount_title: str | None = None,
        fee_title: str | None = None,
        br_name: str = "confirm_solana_tx",
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
    ) -> Awaitable[None]:
        amount_title = (
            amount_title if amount_title is not None else TR.words__amount
        )  # def_arg
        fee_title = fee_title or TR.words__fee  # def_arg
        return _confirm_summary(
            amount,
            amount_title,
            fee,
            fee_title,
            extra_items=list(items) if items else None,
            br_name=br_name,
            br_code=br_code,
        )

    async def confirm_solana_staking_tx(
        title: str,
        description: str,
        account: str,
        account_path: str,
        vote_account: str,
        stake_item: StrPropertyType | None,
        amount_item: StrPropertyType | None,
        fee_item: StrPropertyType,
        fee_details: Iterable[StrPropertyType],
        blockhash_item: StrPropertyType,
        chunkify: bool,
        br_name: str = "confirm_solana_staking_tx",
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, interact_with_menu

        menu_items = [
            create_info_menu_leaf(
                TR.address_details__account_info,
                _get_account_info_items(account, account_path),
                title=TR.address_details__account_info,
                subtitle=TR.send__send_from,
            )
        ]
        if stake_item:
            menu_items.append(
                create_info_menu_leaf(
                    stake_item[0] or "", [(None, stake_item[1], stake_item[2])], None
                )
            )

        summary_menu_items = [
            create_info_menu_leaf(blockhash_item[0] or "", [blockhash_item], None),
            create_info_menu_leaf(TR.confirm_total__title_fee, list(fee_details), None),
        ]

        menu_items.append(cancel_leaf(TR.buttons__cancel_sign))
        summary_menu_items.append(cancel_leaf(TR.buttons__cancel))

        extra = TR.words__provider if vote_account else ""

        async def _step1() -> trezorui_api.UiResult:
            ctx = (
                trezorui_api.confirm_value(
                    title=title,
                    value=vote_account,
                    extra=extra,
                    description=description,
                    is_data=False,
                    chunkify=chunkify,
                    external_menu=True,
                    verb=TR.buttons__continue,
                )
                if extra
                else trezorui_api.confirm_action(
                    title=title,
                    action=vote_account,
                    description=description,
                    verb=TR.buttons__continue,
                    cancel=False,
                    external_menu=True,
                )
            )
            with ctx as layout:
                return await interact_with_menu(
                    layout,
                    Menu(menu_items),
                    br_name,
                    br_code,
                )

        async def _step2() -> trezorui_api.UiResult:
            with trezorui_api.confirm_summary(
                amount=amount_item[1] if amount_item else None,
                amount_label=amount_item[0] if amount_item else None,
                fee=fee_item[1] or "",
                fee_label=fee_item[0] or "",
                title=title,
                back_button=True,
                external_menu=True,
            ) as layout:
                return await interact_with_menu(
                    layout,
                    Menu(summary_menu_items),
                    br_name,
                    br_code,
                )

        await confirm_linear_flow(_step1, _step2)

    def confirm_cardano_tx(
        amount: str,
        fee: str,
        items: Iterable[StrPropertyType],
    ) -> Awaitable[None]:
        amount_title = TR.send__total_amount
        fee_title = TR.send__incl_transaction_fee
        return _confirm_summary(
            amount,
            amount_title,
            fee,
            fee_title,
            extra_items=items,
            br_name="confirm_cardano_tx",
            br_code=ButtonRequestType.SignTx,
        )

    def confirm_stellar_tx(
        fee: str,
        account_name: str,
        account_path: str,
        is_sending_from_trezor_account: bool,
        extra_items: Iterable[StrPropertyType],
    ) -> Awaitable[None]:
        return _confirm_summary(
            None,
            None,
            fee,
            TR.send__maximum_fee,
            account_items=[
                (TR.words__account, account_name, None),
                (TR.address_details__derivation_path, account_path, None),
            ],
            account_title=(
                TR.send__send_from
                if is_sending_from_trezor_account
                else TR.stellar__sign_with
            ),
            extra_items=extra_items,
            br_name="confirm_stellar_tx",
            br_code=ButtonRequestType.SignTx,
        )

    async def confirm_stellar_address(
        title: str,
        subtitle: str,
        address: str,
        description: str,
        br_name: str,
    ) -> None:
        await confirm_address(
            title,
            address,
            subtitle=subtitle or None,
            description=description,
            verb=TR.buttons__continue,
            br_name=br_name,
        )

    async def confirm_stellar_valid_until(
        title: str,
        subtitle: str,
        live_until_ledger: int,
        br_name: str,
    ) -> None:
        await confirm_value(
            title,
            str(live_until_ledger),
            TR.stellar__valid_until_ledger,
            br_name,
            subtitle=subtitle or None,
            is_data=False,
            verb=TR.buttons__continue,
        )

    async def confirm_stellar_output_amount(
        title: str,
        subtitle: str,
        amount: str,
        token: StellarToken,
        description: str | None = None,
        token_contract: str | None = None,
    ) -> None:
        info_items = []
        if token.issuer is not None:
            info_items.append(
                (TR.stellar__issuer_template.format(token.symbol), token.issuer, None)
            )
        if token_contract:
            info_items.append((TR.stellar__token_contract, token_contract, None))

        await confirm_value(
            title,
            amount,
            description=description or "",
            subtitle=subtitle,
            br_name="confirm_output_amount",
            br_code=ButtonRequestType.ConfirmOutput,
            info_items=info_items,
            info_title=TR.stellar__token_info,
            is_data=False,
            chunkify=False,
            verb=TR.buttons__continue,
        )

    async def confirm_stellar_output(
        address: str,
        amount: str,
        output_index: int,
        token: StellarToken,
        address_description: str | None = None,
        amount_description: str | None = None,
        token_contract: str | None = None,
    ) -> None:

        subtitle = f"{TR.words__recipient} #{output_index + 1}"
        await confirm_address(
            TR.words__address,
            address,
            subtitle=subtitle,
            br_name="confirm_output_address",
            br_code=ButtonRequestType.ConfirmOutput,
            description=address_description,
            verb=TR.buttons__continue,
        )

        await confirm_stellar_output_amount(
            title=TR.words__send,
            subtitle=subtitle,
            amount=amount,
            token=token,
            description=amount_description or TR.words__amount,
            token_contract=token_contract,
        )

    async def confirm_tron_claim(
        title: str,
        intro_question: str,
        account: str | None,
        account_path: str | None,
        br_name: str = "tron/claim",
        br_code: ButtonRequestType = ButtonRequestType.SignTx,
    ) -> None:
        from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

        menu_items = []
        account_properties = _get_account_info_items(account, account_path)
        if account_properties:
            menu_items.append(
                create_info_menu_leaf(
                    TR.address_details__account_info,
                    account_properties,
                    title=TR.address_details__account_info,
                    subtitle=TR.send__send_from,
                )
            )
        menu_items.append(cancel_leaf(TR.buttons__cancel_sign))
        with trezorui_api.confirm_action(
            title=title,
            action=intro_question,
            description=None,
            hold=True,
            external_menu=True,
            cancel=False,
        ) as layout:
            await confirm_with_menu(
                layout,
                Menu(menu_items),
                br_name,
                br_code,
            )

    async def confirm_tron_summary(
        title: str | None,
        amount: str | None,
        fee: str | None,
        account_details: tuple[str | None, str] | None = None,
    ) -> None:
        account_items = (
            [
                (TR.words__account, account_details[0], False),
                (TR.address_details__derivation_path, account_details[1], False),
            ]
            if account_details
            else None
        )
        await _confirm_summary(
            title=title or TR.words__send,
            amount=amount or "",
            amount_label=TR.words__amount if amount else "",
            fee=fee or "",
            fee_label=TR.words__fee_limit if fee else "",
            account_items=account_items,
            account_title=TR.address_details__account_info,
            br_name="tron/summary",
            br_code=ButtonRequestType.SignTx,
        )

    async def confirm_tron_send(
        amount: str | None,
        fee: str | None,
        account_details: tuple[str | None, str],
        address: str,
        chunkify: bool = False,
    ) -> None:
        await confirm_address(
            title=TR.words__send,
            subtitle=TR.words__recipient,
            address=address,
            verb=TR.buttons__continue,
            footer=(TR.address__check_with_source, False),
            chunkify=chunkify,
            br_name="tron/send",
            info_items=[
                (TR.words__account, account_details[0], False),
                (TR.address_details__derivation_path, account_details[1], False),
            ],
            info_title=TR.address_details__account_info,
        )
        await confirm_tron_summary(
            TR.words__send,
            amount,
            fee,
            account_details,
        )

    async def confirm_tron_transfer(
        recipient_addr: str,
        amount_str: str,
        maximum_fee: str,
        native_amount_str: str | None = None,
        chunkify: bool = False,
    ) -> None:

        br_name = "tron/transfer"
        title = TR.words__send

        await confirm_value(
            title,
            recipient_addr,
            "",
            subtitle=TR.words__recipient,
            chunkify=chunkify,
            br_name=br_name,
            verb=TR.buttons__continue,
        )

        properties: Iterable[StrPropertyType] = (
            (
                TR.words__amount,
                amount_str,
                False,
            ),
            (TR.words__chain, "Tron", True),
        )

        await confirm_properties(
            br_name,
            title,
            properties,
            None,
            False,
            verb=TR.buttons__continue,
        )

        await _confirm_summary(
            amount=native_amount_str,
            amount_label=TR.words__amount if native_amount_str else None,
            fee=maximum_fee,
            fee_label=TR.words__fee_limit,
            title=title,
            br_name=br_name,
            br_code=ButtonRequestType.SignTx,
        )

    # TODO: #6359 Redo as ETH confirm_tx
    async def confirm_tron_approve(
        recipient_addr: str,
        amount_str: str,
        is_revoke: bool,
        maximum_fee: str,
        native_amount_str: str | None = None,
        chunkify: bool = False,
    ) -> None:

        br_name = "tron/approve"
        if is_revoke:
            title = TR.ethereum__approve_intro_title_revoke
            action_subtitle = TR.ethereum__approve_intro_revoke
            value_subtitle = TR.ethereum__approve_revoke_from
            summary_view = (TR.words__token, amount_str[2:], True)
        else:
            title = TR.ethereum__approve_intro_title
            action_subtitle = TR.ethereum__approve_intro
            value_subtitle = TR.ethereum__approve_to
            summary_view = (
                TR.ethereum__approve_amount_allowance,
                amount_str,
                False,
            )

        await confirm_action(
            br_name,
            title,
            action_subtitle,
            verb=TR.buttons__continue,
        )
        await confirm_value(
            title,
            recipient_addr,
            "",
            subtitle=value_subtitle,
            chunkify=chunkify,
            br_name=br_name,
            verb=TR.buttons__continue,
        )

        properties: list[StrPropertyType] = [
            summary_view,
            (TR.words__chain, "Tron", True),
        ]

        await confirm_properties(
            br_name,
            title,
            properties,
            None,
            False,
            verb=TR.buttons__continue,
        )

        await _confirm_summary(
            native_amount_str,
            TR.words__amount if native_amount_str else None,
            maximum_fee,
            TR.words__fee_limit,
            title,
            None,
        )

    async def confirm_tron_voting(voting_list: list[tuple[int, str]]) -> None:

        item_list: list[StrPropertyType] = []
        for vote_count, address in voting_list:
            item_list.append((TR.words__address, address, True))
            item_list.append((f"\n{TR.words__votes}", f"{vote_count}", False))

        with trezorui_api.confirm_properties(
            title=TR.words__review,
            subtitle=TR.words__voting,
            items=item_list,
            hold=True,
        ) as layout:
            await raise_if_not_confirmed(
                layout,
                br_name="tron/vote",
                br_code=ButtonRequestType.SignTx,
            )


def confirm_joint_total(spending_amount: str, total_amount: str) -> Awaitable[None]:
    return _confirm_summary(
        spending_amount,
        TR.send__you_are_contributing,
        total_amount,
        TR.send__to_the_total_amount,
        title=TR.send__title_joint_transaction,
        br_name="confirm_joint_total",
        br_code=ButtonRequestType.SignTx,
    )


def confirm_metadata(
    br_name: str,
    title: str,
    content: str,
    br_code: ButtonRequestType = ButtonRequestType.SignTx,
    hold: bool = False,
    verb: str | None = None,
) -> Awaitable[None]:
    verb = verb or TR.buttons__continue  # def_arg
    return confirm_action(
        br_name,
        title=title,
        action="",
        description=content,
        verb=verb,
        hold=hold,
        br_code=br_code,
    )


def confirm_replacement(title: str, txid: str) -> Awaitable[None]:
    return confirm_blob(
        "confirm_replacement",
        title,
        txid,
        subtitle=TR.send__transaction_id,
        verb=TR.buttons__continue,
        br_code=ButtonRequestType.SignTx,
    )


async def confirm_modify_output(
    address: str,
    sign: int,
    amount_change: str,
    amount_new: str,
) -> None:
    address_ctx = trezorui_api.confirm_value(
        title=TR.modify_amount__title,
        subtitle=TR.words__address,
        value=address,
        verb=TR.buttons__continue,
        cancel=True,
        is_data=True,
        description=None,
    )
    modify_ctx = trezorui_api.confirm_modify_output(
        sign=sign,
        amount_change=amount_change,
        amount_new=amount_new,
    )

    with address_ctx as address_layout, modify_ctx as modify_layout:
        send_button_request = True
        while True:
            await raise_if_not_confirmed(
                address_layout,
                "modify_output" if send_button_request else None,
                ButtonRequestType.ConfirmOutput,
            )
            result = await interact(
                modify_layout,
                "modify_output" if send_button_request else None,
                ButtonRequestType.ConfirmOutput,
                raise_on_cancel=None,
            )
            send_button_request = False

            if result is CONFIRMED:
                break


async def confirm_modify_fee(
    title: str,
    sign: int,
    user_fee_change: str,
    total_fee_new: str,
    fee_rate_amount: str | None = None,
) -> None:
    from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

    menu_items: list[MenuLeaf[None]] = []
    if fee_rate_amount:
        menu_items.append(
            create_info_menu_leaf(
                TR.confirm_total__title_fee,
                [(TR.bitcoin__new_fee_rate, fee_rate_amount, None)],
            )
        )
    menu_items.append(cancel_leaf(TR.buttons__cancel))

    with trezorui_api.confirm_modify_fee(
        title=title,
        sign=sign,
        user_fee_change=user_fee_change,
        total_fee_new=total_fee_new,
        fee_rate_amount=fee_rate_amount,
    ) as layout:
        await confirm_with_menu(
            layout, Menu(menu_items), "modify_fee", ButtonRequestType.SignTx
        )


async def confirm_coinjoin(
    max_rounds: int, max_fee_per_vbyte: str, max_coordinator_fee_pct: str
) -> None:
    with trezorui_api.confirm_coinjoin(
        max_rounds=str(max_rounds),
        max_feerate=max_fee_per_vbyte,
        max_coordinator_fee_pct=max_coordinator_fee_pct,
    ) as layout:
        return await raise_if_not_confirmed(layout, "coinjoin_final", BR_CODE_OTHER)


# TODO cleanup @ redesign
def confirm_sign_identity(
    proto: str, identity: str, challenge_visual: str | None
) -> Awaitable[None]:
    return confirm_blob(
        "sign_identity",
        f"{TR.words__sign} {proto}",
        identity,
        challenge_visual + "\n" if challenge_visual else "",
        br_code=BR_CODE_OTHER,
    )


LONG_MSG_PAGE_THRESHOLD = 5


async def confirm_signverify(
    message: str,
    address: str,
    verify: bool,
    path: str | None = None,
    account: str | None = None,
    chunkify: bool = False,
) -> None:
    from trezor.ui.layouts.menu import (
        Menu,
        cancel_leaf,
        confirm_with_menu,
    )

    if verify:
        address_title = TR.sign_message__verify_address
        br_name = "verify_message"
    else:
        address_title = TR.sign_message__confirm_address
        br_name = "sign_message"

    info_items: list[StrPropertyType] = []
    if account is not None:
        info_items.append((TR.words__account, account, False))
    if path is not None:
        info_items.append((TR.address_details__derivation_path, path, True))
    info_items.append(
        (
            TR.sign_message__message_size,
            TR.sign_message__bytes_template.format(len(message)),
            True,
        )
    )
    menu = Menu(
        [
            create_info_menu_leaf(TR.buttons__more_info, info_items),
            cancel_leaf(
                TR.buttons__cancel,
                confirm=lambda: trezorui_api.show_mismatch(title=address_title),
            ),
        ]
    )

    address_ctx = trezorui_api.confirm_value(
        title=address_title,
        value=address,
        description=None,
        is_data=True,
        verb=TR.buttons__continue,
        chunkify=chunkify,
        external_menu=True,
    )

    with address_ctx as address_layout:
        await confirm_with_menu(address_layout, menu, br_name, BR_CODE_OTHER)

    with trezorui_api.confirm_value(
        title=TR.sign_message__confirm_message,
        description=None,
        value=message,
        extra=None,
        prompt_screen=True,
        hold=not verify,
        info=False,
        external_menu=True,
    ) as message_layout:
        if message_layout.page_count() <= LONG_MSG_PAGE_THRESHOLD:
            await confirm_with_menu(message_layout, menu, br_name, BR_CODE_OTHER)
        else:
            await confirm_blob(
                br_name,
                TR.sign_message__confirm_message,
                message,
                br_code=BR_CODE_OTHER,
                hold=not verify,
                ask_pagination=True,
                verb_skip_pagination=TR.buttons__confirm,
            )


def error_popup(
    title: str,
    description: str,
    subtitle: str | None = None,
    description_param: str = "",
    *,
    button: str = "",
    timeout_ms: int = 0,
) -> ui.LayoutContext[ui.UiResult]:
    if not button and not timeout_ms:
        raise ValueError("Either button or timeout_ms must be set")

    if subtitle:
        title += f"\n{subtitle}"
    return trezorui_api.show_error(
        title=title,
        description=description.format(description_param),
        button=button,
        time_ms=timeout_ms,
        allow_cancel=False,
    )


async def request_passphrase_on_host() -> None:
    ctx = trezorui_api.show_simple(title=None, text=TR.passphrase__please_enter)
    await interact_simple(ctx)


async def request_passphrase_on_device(max_len: int) -> str:
    with trezorui_api.request_passphrase(
        prompt=TR.passphrase__title_enter,
        prompt_empty=TR.passphrase__continue_with_empty_passphrase,
        max_len=max_len,
    ) as layout:
        result = await interact(
            layout,
            "passphrase_device",
            ButtonRequestType.PassphraseEntry,
            raise_on_cancel=ActionCancelled("Passphrase entry cancelled"),
        )
    return result  # type: ignore ["UiResult" is not assignable to "str"]


async def request_pin_on_device(
    prompt: str,
    attempts_remaining: int | None,
    allow_cancel: bool,
    wrong_pin: bool = False,
) -> str:
    from trezor.wire import PinCancelled

    if attempts_remaining is None:
        attempts = ""
        last_attempt = False
    elif attempts_remaining == 1:
        attempts = TR.pin__last_attempt
        last_attempt = True
    else:
        attempts = f"{attempts_remaining}\n{TR.pin__tries_left}"
        last_attempt = False

    with trezorui_api.request_pin(
        prompt=prompt,
        attempts=attempts,
        allow_cancel=allow_cancel,
        wrong_pin=wrong_pin,
        last_attempt=last_attempt,
    ) as layout:
        result = await interact(
            layout,
            "pin_device",
            ButtonRequestType.PinEntry,
            raise_on_cancel=PinCancelled,
        )
    return result  # type: ignore ["UiResult" is not assignable to "str"]


async def confirm_reenter_pin(is_wipe_code: bool = False) -> None:
    """Not supported for Eckhart."""
    pass


async def pin_mismatch_popup(is_wipe_code: bool = False) -> None:
    description = TR.wipe_code__mismatch if is_wipe_code else TR.pin__mismatch
    button = TR.wipe_code__enter_new if is_wipe_code else TR.pin__reenter
    br_name = "wipe_code_mismatch" if is_wipe_code else "pin_mismatch"

    with error_popup(
        TR.words__important,
        description,
        button=button,
    ) as layout:
        # result is ignored
        await interact(layout, br_name, BR_CODE_OTHER)


async def wipe_code_same_as_pin_popup() -> None:
    with error_popup(
        TR.words__important,
        TR.wipe_code__diff_from_pin,
        button=TR.buttons__try_again,
    ) as layout:
        # result is ignored
        await interact(layout, "wipe_code_same_as_pin", BR_CODE_OTHER)


async def wipe_code_pin_not_set_popup(
    title: str, description: str, button: str
) -> NoReturn:
    await show_error_and_raise(
        "warning_pin_not_set",
        description,
        TR.words__important,
        button,
    )


async def pin_wipe_code_exists_popup(
    title: str, description: str, button: str
) -> NoReturn:
    await show_error_and_raise(
        "wipe_code_exists",
        description,
        TR.words__important,
        button,
    )


async def confirm_set_new_code(is_wipe_code: bool) -> None:
    with trezorui_api.flow_confirm_set_new_code(is_wipe_code=is_wipe_code) as layout:
        return await raise_if_not_confirmed(
            layout,
            "set_wipe_code" if is_wipe_code else "set_pin",
            BR_CODE_OTHER,
        )


def confirm_change_pin(
    br_name: str,
    title: str,
    description: str,
) -> Awaitable[None]:
    return confirm_action(
        br_name,
        title,
        description=description,
        verb=TR.buttons__continue,
    )


def confirm_remove_pin(
    br_name: str,
    title: str,
    description: str,
) -> Awaitable[None]:
    return confirm_action(
        br_name,
        title,
        description=description,
        verb=TR.buttons__continue,
    )


async def success_pin_change(curpin: str | None, newpin: str | None) -> None:
    if newpin:
        if curpin:
            msg_screen = TR.pin__changed
        else:
            msg_screen = TR.pin__setup_completed
    else:
        msg_screen = TR.pin__disabled

    await show_success("success_pin", msg_screen, button=TR.buttons__close)


async def confirm_firmware_update(description: str, fingerprint: str) -> None:
    from trezor.ui.layouts.menu import Menu, cancel_leaf, confirm_with_menu

    menu = Menu(
        [
            create_info_menu_leaf(
                TR.firmware_update__title_fingerprint,
                [(TR.firmware_update__title_fingerprint, fingerprint, False)],
            ),
            cancel_leaf(TR.buttons__cancel),
        ]
    )
    with trezorui_api.confirm_action(
        title=TR.firmware_update__title,
        action=None,
        description=description,
        subtitle=TR.firmware_update__restart,
        cancel=False,
        external_menu=True,
    ) as layout:
        await confirm_with_menu(layout, menu, "firmware_update", BR_CODE_OTHER)


async def set_brightness(current: int | None = None) -> None:
    with trezorui_api.set_brightness(current=current) as layout:
        return await raise_if_not_confirmed(layout, "set_brightness", BR_CODE_OTHER)


async def tutorial(br_code: ButtonRequestType = BR_CODE_OTHER) -> None:
    """Showing users how to interact with the device."""
    with trezorui_api.tutorial() as layout:
        return await raise_if_not_confirmed(layout, "tutorial", br_code)


def create_info_menu_leaf(
    name: str,
    value: Sequence[StrPropertyType] | str,
    title: str | None = None,
    subtitle: str | None = None,
) -> MenuLeaf[None]:
    from trezor.ui.layouts.menu import leaf_from_layout

    return leaf_from_layout(
        name,
        lambda: trezorui_api.show_properties(
            title=(title or name), subtitle=subtitle, value=value
        ),
    )
