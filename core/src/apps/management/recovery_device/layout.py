from typing import TYPE_CHECKING

import storage.recovery as storage_recovery
import storage.recovery_shares as storage_recovery_shares
from trezor import TR, utils
from trezor.ui.layouts.recovery import (  # noqa: F401
    request_word_count,
    show_already_added,
    show_dry_run_result,
    show_group_share_success,
    show_group_threshold,
    show_identifier_mismatch,
    show_recovery_warning,
)

from apps.common import backup_types

from .recover import RecoveryAborted, load_slip39_state

if TYPE_CHECKING:
    from collections.abc import Awaitable
    from typing import Protocol

    from trezor.enums import BackupMethod, BackupType, RecoveryType
    from trezor.ui.layouts.menu import Menu

    # RemainingSharesInfo represents the data structure for remaining shares in SLIP-39 recovery:
    # - Set of tuples, each containing 2 or 3 words identifying a group
    # - List of remaining share counts for each group
    # - Group threshold (minimum number of groups required)
    RemainingSharesInfo = tuple[set[tuple[str, ...]], list[int], int]

    class RecoveryHandler(Protocol):
        """One handler per recovery run, see `choose_handler`."""

        # (Re)load the recovery state from storage, before each share.
        async def load(self) -> None: ...
        async def show_state(self, is_retry: bool) -> None: ...
        async def request_mnemonic(self) -> str | None: ...

        # The result, shown after the recovery state is cleared. A check is
        # `partial` if the handler raised `PartialCheck`.
        async def show_check_result(
            self, result: bool, is_slip39: bool, partial: bool = False
        ) -> None: ...
        async def show_recovered(self) -> None: ...


class PartialCheck(Exception):
    """The backup check was stopped before enough shares were entered."""

    def __init__(self, backup_type: BackupType) -> None:
        self.backup_type = backup_type


async def request_mnemonic(
    word_count: int, backup_type: BackupType | None
) -> str | None:
    """
    Loops until a mnemonic is entered.

    Returns a space-separated mnemonic on success, None on cancellation.
    Raises `WordValidityResult` on share-related error.
    """
    from trezor.ui.layouts.recovery import request_word

    from . import word_validity

    send_button_request = True

    # Pre-allocate the list to enable going back and overwriting words.
    words: list[str] = [""] * word_count
    i = 0

    def all_words_entered() -> bool:
        return i >= word_count

    while not all_words_entered():
        # Prefilling the previously inputted word in case of going back
        word = await request_word(
            i,
            word_count,
            is_slip39=backup_types.is_slip39_word_count(word_count),
            send_button_request=send_button_request,
            prefill_word=words[i],
        )
        send_button_request = False

        if not word:
            # User has decided to go back
            if i == 0:
                # Already at the first word; treat as cancel.
                return None

            words[i] = ""
            i -= 1
            continue

        words[i] = word

        i += 1

        non_empty_words = [word for word in words if word]
        # Raises `WordValidityResult` on error.
        word_validity.check(backup_type, non_empty_words)

    return " ".join(words)


def enter_share(
    word_count: int | None = None,
    entered_remaining: tuple[int, int] | None = None,
    remaining_shares_info: RemainingSharesInfo | None = None,
) -> Awaitable[None]:
    from trezor import strings

    show_instructions = False

    if word_count is not None:
        # First-time entry. Show instructions and word count.
        text = TR.recovery__enter_any_share
        subtext = TR.recovery__word_count_template.format(word_count)
        show_instructions = True

    elif entered_remaining is not None:
        # Basic Shamir. There is only one group, we report entered/remaining count.
        entered, remaining = entered_remaining
        total = entered + remaining
        text = TR.recovery__x_of_y_entered_template.format(entered, total)
        subtext = strings.format_plural(
            TR.recovery__x_more_shares_needed_template_plural,
            remaining,
            TR.plurals__x_shares_needed,
        )

    else:
        # SuperShamir. We cannot easily show entered/remaining across groups,
        # the caller provided an info_func that has the details.
        text = TR.recovery__more_shares_needed
        subtext = None

    return homescreen_dialog(
        TR.buttons__enter_share,
        text,
        subtext,
        show_instructions,
        remaining_shares_info,
    )


async def homescreen_dialog(
    button_label: str,
    text: str,
    subtext: str | None = None,
    show_instructions: bool = False,
    remaining_shares_info: "RemainingSharesInfo | None" = None,
) -> None:
    import storage.recovery as storage_recovery
    from trezor.ui.layouts.recovery import continue_recovery

    recovery_type = storage_recovery.get_type()
    if not await continue_recovery(
        button_label,
        text,
        subtext,
        recovery_type,
        show_instructions,
        remaining_shares_info,
    ):
        raise RecoveryAborted


async def _request_share_first_screen(
    word_count: int, recovery_type: RecoveryType
) -> None:
    from trezor.enums import RecoveryType

    if backup_types.is_slip39_word_count(word_count):
        remaining = storage_recovery.fetch_slip39_remaining_shares()
        if remaining:
            group_count = storage_recovery.get_slip39_group_count()
            if group_count > 1:
                await enter_share(
                    remaining_shares_info=_get_remaining_groups_and_shares()
                )
            else:
                entered = len(storage_recovery_shares.fetch_group(0))
                await enter_share(entered_remaining=(entered, remaining[0]))
        else:
            if recovery_type == RecoveryType.UnlockRepeatedBackup:
                text = TR.recovery__enter_backup
                button_label = TR.buttons__continue
            else:
                text = TR.recovery__enter_any_share
                button_label = TR.buttons__enter_share
            await homescreen_dialog(
                button_label,
                text,
                TR.recovery__word_count_template.format(word_count),
                show_instructions=True,
            )
    else:  # BIP-39
        await homescreen_dialog(
            TR.buttons__continue,
            TR.recovery__enter_backup,
            TR.recovery__word_count_template.format(word_count),
            show_instructions=True,
        )


def _get_remaining_groups_and_shares() -> "RemainingSharesInfo":
    """
    Prepare data for Slip39 Advanced - what shares are to be entered.
    """
    from trezor.crypto import slip39

    shares_remaining = storage_recovery.fetch_slip39_remaining_shares()
    assert shares_remaining  # should be stored at this point

    groups = set()
    first_entered_index = -1
    for i, group_count in enumerate(shares_remaining):
        if group_count < slip39.MAX_SHARE_COUNT:
            first_entered_index = i
            break

    share = None
    for index, remaining in enumerate(shares_remaining):
        if 0 <= remaining < slip39.MAX_SHARE_COUNT:
            m = storage_recovery_shares.fetch_group(index)[0]
            if not share:
                share = slip39.decode_mnemonic(m)
            identifier = tuple(m.split(" ")[0:3])
            groups.add(identifier)
        elif remaining == slip39.MAX_SHARE_COUNT:  # no shares yet
            identifier = tuple(
                storage_recovery_shares.fetch_group(first_entered_index)[0].split(" ")[
                    0:2
                ]
            )
            groups.add(identifier)

    assert share  # share needs to be set
    return groups, shares_remaining, share.group_threshold


class _DisplayHandler:
    def __init__(self, recovery_type: RecoveryType) -> None:
        self.recovery_type = recovery_type
        self.word_count = 0
        self.backup_type: BackupType | None = None

    async def load(self) -> None:
        from trezor.wire import ActionCancelled

        # `slip39_state is None` indicates that we are (re)starting the first recovery step,
        # which includes word count selection.
        if (slip39_state := load_slip39_state()) is None:
            # If we are starting recovery, ask for word count first...
            try:
                self.word_count = await request_word_count(self.recovery_type)
            except ActionCancelled:
                raise RecoveryAborted
            # ...and only then show the starting screen with word count.
            # Backup type will be deduced from the first share.
            self.backup_type = None
        else:
            # SLIP-39 recovery is ongoing (at least one share was entered).
            self.word_count, self.backup_type = slip39_state

    async def show_state(self, is_retry: bool) -> None:
        if is_retry and self.backup_type is not None:
            # skip showing recovery state on retries (if first share was entered)
            return
        await _request_share_first_screen(self.word_count, self.recovery_type)

    async def request_mnemonic(self) -> str | None:
        """Return the mnemonic or `None` on cancellation/validation error."""
        from .word_validity import WordValidityResult

        try:
            # returns `None` on cancellation
            return await request_mnemonic(self.word_count, self.backup_type)
        except WordValidityResult as exc:
            # if they were invalid or some checks failed we continue and request them again
            await exc.show_error()
            return None

    async def show_check_result(
        self, result: bool, is_slip39: bool, partial: bool = False
    ) -> None:
        await show_dry_run_result(result, is_slip39)

    async def show_recovered(self) -> None:
        from trezor.ui.layouts import show_success

        await show_success("success_recovery", TR.recovery__wallet_recovered)


if not utils.USE_K1N1:

    async def choose_handler(
        recovery_type: RecoveryType, method: BackupMethod | None
    ) -> RecoveryHandler:

        if __debug__:
            from trezor.enums import BackupMethod

            if method not in (None, BackupMethod.Display):
                from trezor import log

                log.warning(__name__, "Unsupported backup method: %s", method)

        return _DisplayHandler(recovery_type)

else:
    import apps.management.k1n1.context as k1n1

    if TYPE_CHECKING:
        from .recover import Slip39State

    def _is_check() -> bool:
        from trezor.enums import RecoveryType

        return storage_recovery.get_type() == RecoveryType.DryRun

    def _title() -> str:
        return (
            TR.reset__check_wallet_backup_title if _is_check() else TR.recovery__title
        )

    async def choose_handler(
        recovery_type: RecoveryType, method: BackupMethod | None
    ) -> RecoveryHandler:
        from trezor.enums import BackupMethod

        if method is None:
            from trezor.ui.layouts.recovery import choose_method

            method = await choose_method(_title(), TR.backup__type_have)

        if method is BackupMethod.K1N1:
            return _K1N1Handler()

        if method not in (None, BackupMethod.Display):
            from trezor import log

            if __debug__:
                log.warning(__name__, "Unsupported backup method: %s", method)

        return _DisplayHandler(recovery_type)

    class RetryRead(Exception):
        """A card problem that needs a screen before the next card is read."""

        def __init__(self, msg: str, danger: bool = False) -> None:
            self.msg = msg
            self.danger = danger

    def _card_menu() -> "Menu":
        from trezor.ui.layouts.menu import Menu, cancel_leaf

        cancel_title = (
            TR.k1n1__cancel_check if _is_check() else TR.recovery__title_cancel_recovery
        )
        return Menu(
            [
                cancel_leaf(cancel_title, exc=RecoveryAborted),
            ]
        )

    async def _read_share(
        ctx: k1n1.K1N1Context,
        description: str,
        slipped: bool,
        title: str | None = None,
        highlight: bool = False,
    ) -> str:
        if slipped:
            title = TR.k1n1__card_slipped_title
            description = TR.k1n1__card_slipped
            highlight = False
        await ctx.confirm_connect(
            title=title or _title(),
            description=description,
            br_name="backup_read",
            warning=slipped,
            highlight=highlight,
            menu=_card_menu(),
        )
        # continue K1N1 communication (the tag is connected)

        try:
            with ctx.show_progress(title=TR.k1n1__reading):
                share = await ctx.read_share()
            if share is None:
                raise RetryRead(TR.k1n1__err_empty)
        except ValueError:
            # MicroPython exceptions take no keyword arguments
            raise RetryRead(TR.k1n1__err_damaged, True)

        return share

    async def _show_card_problem(msg: str, danger: bool) -> None:
        import trezorui_api
        from trezor.ui.layouts.common import raise_if_not_confirmed

        if danger:
            screen = trezorui_api.show_error(
                title=TR.words__important,
                button=TR.buttons__continue,
                description=msg,
                allow_cancel=False,
                hint=TR.k1n1__troubleshooting_recovery,
            )
        else:
            screen = trezorui_api.show_warning(
                title=TR.words__important,
                button=TR.buttons__continue,
                description=msg,
                allow_cancel=False,
            )
        with screen as layout:
            await raise_if_not_confirmed(layout, br_name="recovery_retry")

    def _scheme_text(threshold: int | None) -> str:
        if threshold:
            return TR.k1n1__backup_on_multiple_scheme_template.format(threshold)
        return TR.k1n1__backup_on_multiple

    async def _confirm_continue_check(threshold: int | None, card_read: bool) -> bool:
        import trezorui_api
        from trezor.ui.layouts.common import interact

        description = TR.k1n1__continue_checking
        if card_read:
            description = f"{TR.k1n1__card_ok}\n\n{description}"

        with trezorui_api.show_info(
            title=_title(),
            description=description,
            cancel=True,
            hint=_scheme_text(threshold),
        ) as layout:
            result = await interact(layout, "check_continue", raise_on_cancel=None)
        return result is trezorui_api.CONFIRMED

    def _show_partial_check(threshold: int | None, cards: int) -> None:
        from trezor import strings
        from trezor.ui.layouts import show_continue_in_app

        show_continue_in_app(
            strings.format_plural(
                TR.k1n1__only_x_cards_checked_template_plural,
                cards,
                TR.plurals__x_cards_checked,
            ),
            subtext=_scheme_text(threshold),
            muted=True,
            time_ms=k1n1.CONTINUE_IN_APP_MS,
        )

    class _K1N1Handler:
        def __init__(self) -> None:
            # `slip39_state is None` indicates that we are (re)starting the first recovery step.
            self.slip39_state: Slip39State | None = None
            # The "multiple cards" information is shown once, after the first card.
            self.info_shown = False
            # A card was read in this run (not only before a reboot).
            self.card_read = False
            # Cards accepted so far, including those read before a reboot. Kept for
            # the result, which is shown after the recovery state is cleared.
            self.cards = 0
            # Cards needed, if known, kept for the partial check result.
            self.threshold: int | None = None

        async def load(self) -> None:
            self.slip39_state = load_slip39_state()
            self.cards = sum(
                len(storage_recovery_shares.fetch_group(i))
                for i in range(storage_recovery.get_slip39_group_count())
            )

        async def show_state(self, is_retry: bool) -> None:
            import trezorui_api
            from trezor.enums import ButtonRequestType
            from trezor.ui.layouts.common import raise_if_not_confirmed

            if is_retry or self.slip39_state is None:
                # don't show recovery state on retries and before the first share is entered
                return

            if self.info_shown:
                return
            self.info_shown = True

            if not self.threshold:
                group_count = storage_recovery.get_slip39_group_count()
                if group_count == 1:
                    remaining = storage_recovery.fetch_slip39_remaining_shares()
                    assert remaining  # stored together with the first share
                    entered = len(storage_recovery_shares.fetch_group(0))
                    self.threshold = entered + remaining[0]

            hint = None
            if self.threshold:
                hint = TR.k1n1__recovery_requires_x_template.format(self.threshold)

            if _is_check():
                if not await _confirm_continue_check(self.threshold, self.card_read):
                    raise PartialCheck(self.slip39_state[1])
                return

            with trezorui_api.show_info(
                title=TR.words__title_information,
                description=TR.k1n1__backup_on_multiple,
                button=(TR.buttons__continue, True),
                hint=hint,
            ) as layout:
                # Same ButtonRequest as the recovery homepage of the Display method
                # (sent by its Rust layout), which tests rely on. Keep it when this
                # screen gets replaced.
                await raise_if_not_confirmed(
                    layout, "recovery", ButtonRequestType.RecoveryHomepage
                )

        async def request_mnemonic(self) -> str | None:
            """Return the mnemonic or `None` on cancellation/validation error."""
            from trezor import strings

            title = None
            highlight = False
            remaining_shares = storage_recovery.fetch_slip39_remaining_shares()
            if not remaining_shares:
                description = TR.k1n1__recovery_start
            elif _is_check():
                description = TR.k1n1__check_next
            else:
                description = TR.k1n1__recovery_next
                if len(remaining_shares) == 1:
                    title = strings.format_plural(
                        TR.k1n1__x_cards_remaining_template_plural,
                        remaining_shares[0],
                        TR.plurals__x_cards_remaining,
                    )
                    highlight = True

            slipped = False
            while True:
                try:
                    with k1n1.ctx as ctx:
                        share = await _read_share(
                            ctx,
                            description,
                            slipped,
                            title=title,
                            highlight=highlight,
                        )
                    break
                except k1n1.CardSlipped:
                    slipped = True
                    continue
                except RetryRead as exc:
                    slipped = False
                    await _show_card_problem(exc.msg, exc.danger)
                    # wait for a new K1N1 tag
                    continue

            self.card_read = True
            if not await self._check_words(share):
                return None
            # There is no `load` after the card that completes the backup. If this
            # one is rejected or more are needed, `load` counts again.
            self.cards += 1
            return share

        async def _check_words(self, share: str) -> bool:
            from . import word_validity

            # Can be `None` when checking the first share.
            backup_type = self.slip39_state and self.slip39_state[1]
            share_words = share.split(" ")

            try:
                word_validity.check(backup_type, share_words, partial=False)
            except word_validity.WordValidityResult as exc:
                # if they were invalid or some checks failed we continue and request them again
                if isinstance(exc, word_validity.AlreadyAdded):
                    await _show_card_problem(TR.k1n1__err_already_used, danger=False)
                else:
                    await exc.show_error()
                return False
            return True

        async def show_check_result(
            self, result: bool, is_slip39: bool, partial: bool = False
        ) -> None:
            if not result:
                await show_dry_run_result(result, is_slip39)
                return
            if partial:
                _show_partial_check(self.threshold, self.cards)
                return

            from trezor.ui.layouts import show_continue_in_app

            detail = TR.k1n1__all_cards_ok if self.cards > 1 else TR.k1n1__card_ok
            show_continue_in_app(
                f"{TR.k1n1__check_complete}\n\n{detail}",
                time_ms=k1n1.CONTINUE_IN_APP_MS,
            )

        async def show_recovered(self) -> None:
            from trezor.ui.layouts import show_continue_in_app

            show_continue_in_app(
                TR.recovery__wallet_recovered, time_ms=k1n1.CONTINUE_IN_APP_MS
            )
