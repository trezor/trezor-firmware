# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

import typing as t

from trezorlib import messages
from trezorlib._internal.k1n1 import SEED_LEN, K1N1Tag, tap_over_debuglink
from trezorlib.debuglink import DebugLink, LayoutType
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.testing import translations as TR
from trezorlib.testing.common import BRGeneratorType, get_text_possible_pagination

B = messages.ButtonRequestType


def read_caesar_menu_item(debug: DebugLink, idx: int) -> str:
    """Open the context menu (Caesar), read all pages of its `idx`-th item,
    close the item and the menu."""
    debug.press_left()
    debug.button_actions.navigate_to_menu_item(idx)
    layout = debug.synchronize_at(["Paragraphs", "Qr"])
    contents = [layout.text_content()]
    for _ in range(layout.page_count() - 1):
        debug.press_right()
        contents.append(debug.read_layout().text_content())
    debug.press_left()
    debug.button_actions.close_menu()
    return " ".join(contents)


class PinFlow:
    def __init__(self, client: Client):
        self.client = client
        self.debug = self.client.debug

    def setup_new_pin(
        self,
        pin: str,
        second_different_pin: str | None = None,
        what: str = "pin",
    ) -> BRGeneratorType:
        assert (yield).name == "pin_device"  # Enter PIN
        assert "PinKeyboard" in self.debug.read_layout().all_components()
        self.debug.input(pin)
        if self.client.layout_type is LayoutType.Caesar:
            assert (yield).name == f"reenter_{what}"  # Reenter PIN
            assert (
                TR.translate(f"{what}__reenter_to_confirm")
                in self.debug.read_layout().text_content()
            )
            self.debug.press_yes()
        assert (yield).name == "pin_device"  # Enter PIN again
        assert "PinKeyboard" in self.debug.read_layout().all_components()
        if second_different_pin is not None:
            self.debug.input(second_different_pin)
        else:
            self.debug.input(pin)


class BackupFlow:
    def __init__(self, client: Client):
        self.client = client
        self.debug = self.client.debug

    def confirm_new_wallet(self) -> BRGeneratorType:
        yield
        assert TR.reset__by_continuing in self.debug.read_layout().text_content()
        if self.client.layout_type is LayoutType.Caesar:
            self.debug.press_right()
        self.debug.press_yes()


class RecoveryFlow:
    def __init__(self, client: Client):
        self.client = client
        self.debug = self.client.debug

    def _text_content(self) -> str:
        layout = self.debug.read_layout()
        return layout.title() + " " + layout.text_content()

    def confirm_recovery(self) -> BRGeneratorType:
        assert (yield).name == "recover_device"
        assert TR.reset__by_continuing in self._text_content()
        if self.client.layout_type is LayoutType.Caesar:
            self.debug.press_right()
        self.debug.press_yes()

    def confirm_dry_run(self) -> BRGeneratorType:
        assert (yield).name == "confirm_seedcheck"
        assert TR.recovery__check_dry_run in self._text_content()
        self.debug.press_yes()

    def setup_slip39_recovery(self, num_words: int) -> BRGeneratorType:
        if self.client.layout_type is LayoutType.Caesar:
            yield from self.recovery_homescreen_caesar()
        yield from self.input_number_of_words(num_words)
        yield from self.enter_any_share()

    def setup_repeated_backup_recovery(self, num_words: int) -> BRGeneratorType:
        if self.client.layout_type is LayoutType.Caesar:
            yield from self.recovery_homescreen_caesar()
        yield from self.input_number_of_words(num_words)
        yield from self.enter_your_backup()

    def setup_bip39_recovery(self, num_words: int) -> BRGeneratorType:
        if self.client.layout_type is LayoutType.Caesar:
            yield from self.recovery_homescreen_caesar()
        yield from self.input_number_of_words(num_words)
        yield from self.enter_your_backup()

    def recovery_homescreen_caesar(self) -> BRGeneratorType:
        yield
        assert TR.recovery__num_of_words in self._text_content()
        self.debug.press_yes()

    def enter_your_backup(self) -> BRGeneratorType:
        assert (yield).name == "recovery"
        if self.debug.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            assert TR.recovery__enter_each_word in self._text_content()
        else:
            assert TR.recovery__enter_backup in self._text_content()
        is_dry_run = (
            TR.recovery__title_dry_run.lower()
            in self.debug.read_layout().title().lower()
        )
        if self.client.layout_type is LayoutType.Caesar and not is_dry_run:
            # Normal recovery has extra info (not dry run)
            self.debug.press_right()
            self.debug.press_right()
        self.debug.press_yes()

    def enter_any_share(self) -> BRGeneratorType:
        assert (yield).name == "recovery"
        assert (
            TR.recovery__enter_any_share in self._text_content()
            or TR.recovery__enter_each_word in self._text_content()
        )
        is_dry_run = (
            TR.recovery__title_dry_run.lower()
            in self.debug.read_layout().title().lower()
        )
        if self.client.layout_type is LayoutType.Caesar and not is_dry_run:
            # Normal recovery has extra info (not dry run)
            self.debug.press_right()
            self.debug.press_right()
        self.debug.press_yes()

    def abort_recovery(self, confirm: bool) -> BRGeneratorType:
        yield
        if self.client.layout_type is LayoutType.Bolt:
            assert TR.recovery__enter_any_share in self._text_content()
            self.debug.press_no()
            yield
            assert TR.recovery__wanna_cancel_recovery in self._text_content()
            if confirm:
                self.debug.press_yes()
            else:
                self.debug.press_no()
        elif self.client.layout_type is LayoutType.Caesar:
            assert TR.recovery__num_of_words in self._text_content()
            self.debug.press_no()
            yield
            assert TR.recovery__wanna_cancel_recovery in self._text_content()
            self.debug.press_right()
            if confirm:
                self.debug.press_yes()
            else:
                self.debug.press_no()
        elif self.client.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            assert TR.recovery__enter_each_word in self._text_content()
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            if confirm:
                self.debug.button_actions.navigate_to_menu_item(0)
            else:
                self.debug.click(self.debug.screen_buttons.menu())
        else:
            raise ValueError("Unknown model!")

    def abort_recovery_between_shares(self) -> BRGeneratorType:
        yield
        if self.client.layout_type is LayoutType.Bolt:
            assert TR.regexp("recovery__x_of_y_entered_template").search(
                self._text_content()
            )
            self.debug.press_no()
            assert (yield).name == "abort_recovery"
            assert TR.recovery__wanna_cancel_recovery in self._text_content()
            self.debug.press_yes()
        elif self.client.layout_type is LayoutType.Caesar:
            assert TR.regexp("recovery__x_of_y_entered_template").search(
                self._text_content()
            )
            self.debug.press_no()
            assert (yield).name == "abort_recovery"
            assert TR.recovery__wanna_cancel_recovery in self._text_content()
            self.debug.press_right()
            self.debug.press_yes()
        elif self.client.layout_type is LayoutType.Delizia:
            assert TR.regexp("recovery__x_of_y_entered_template").search(
                self._text_content()
            )
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(0)
            assert (yield).name == "abort_recovery"
            self.debug.swipe_up()
            layout = self.debug.read_layout()
            assert layout.title() == TR.recovery__title_cancel_recovery
            self.debug.click(self.debug.screen_buttons.tap_to_confirm())
        elif self.client.layout_type is LayoutType.Eckhart:
            assert TR.regexp("recovery__x_of_y_entered_template").search(
                self._text_content()
            )
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(1)
            assert (yield).name == "abort_recovery"
            layout = self.debug.read_layout()
            assert layout.title() == TR.recovery__title
            self.debug.click(self.debug.screen_buttons.ok())
        else:
            raise ValueError("Unknown model!")

    def go_back_from_mnemonic_first_word(self) -> BRGeneratorType:
        yield
        if self.client.layout_type is LayoutType.Eckhart:
            # Go back from the first word input screen
            assert "MnemonicKeyboard" in self.debug.read_layout().all_components()
            self.debug.click(self.debug.screen_buttons.mnemonic_erase())
        else:
            raise ValueError("Unknown model!")

    def abort_recovery_select_number_of_words(self) -> BRGeneratorType:
        yield
        if self.client.layout_type is LayoutType.Eckhart:
            # Cancel the word count screen
            assert "SelectWordCountScreen" in self.debug.read_layout().all_components()
            self.debug.click(self.debug.screen_buttons.word_count_all_cancel())

        else:
            raise ValueError("Unknown model!")

    def share_info_between_shares(self) -> BRGeneratorType:
        yield
        if self.client.layout_type is LayoutType.Eckhart:
            assert TR.regexp("recovery__x_of_y_entered_template").search(
                self._text_content()
            )
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(0)
            assert (yield).name == "recovery_share"
            layout = self.debug.read_layout()
            assert layout.title() == TR.words__recovery_share
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.click(self.debug.screen_buttons.menu())
        else:
            raise ValueError("Unsupported model!")

    def input_number_of_words(self, num_words: int | None) -> BRGeneratorType:
        br = yield
        assert br.code == B.MnemonicWordCount
        assert br.name == "recovery_word_count"
        if self.client.layout_type is LayoutType.Caesar:
            assert TR.word_count__title in self.debug.read_layout().title()
        else:
            assert TR.recovery__num_of_words in self._text_content()

        if num_words is None:
            self.debug.press_no()
        else:
            self.debug.input(str(num_words))

    def warning_invalid_recovery_seed(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        assert TR.recovery__invalid_wallet_backup_entered in self._text_content()
        self.debug.press_yes()

    def warning_invalid_recovery_share(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        assert TR.recovery__invalid_share_entered in self._text_content()
        self.debug.press_yes()

    def warning_group_threshold_reached(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        assert TR.recovery__group_threshold_reached in self._text_content()
        self.debug.press_yes()

    def warning_share_already_entered(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        assert TR.recovery__share_already_entered in self._text_content()
        self.debug.press_yes()

    def warning_share_from_another_shamir(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        assert (
            TR.recovery__share_from_another_multi_share_backup in self._text_content()
        )
        self.debug.press_yes()

    def success_share_group_entered(self) -> BRGeneratorType:
        assert (yield).name == "share_success"
        if self.client.layout_type is LayoutType.Eckhart:
            assert TR.regexp("recovery__share_from_group_entered_template").search(
                self._text_content()
            )
        else:
            assert TR.recovery__you_have_entered in self._text_content()
        self.debug.press_yes()

    def success_wallet_recovered(
        self, method: messages.BackupMethod = messages.BackupMethod.Display
    ) -> BRGeneratorType:
        if method is messages.BackupMethod.K1N1:
            return  # "Done" closes by itself, without a ButtonRequest
        br = yield
        assert br.code == B.Success
        assert TR.recovery__wallet_recovered in self._text_content()
        self.debug.press_yes()

    def success_bip39_dry_run_valid(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Success
        text = get_text_possible_pagination(self.debug, br)
        # TODO: make sure the translations fit on one page
        if self.client.layout_type not in (LayoutType.Bolt, LayoutType.Delizia):
            assert TR.recovery__dry_run_bip39_valid_match in text
        self.debug.press_yes()

    def success_slip39_dryrun_valid(
        self, method: messages.BackupMethod = messages.BackupMethod.Display
    ) -> BRGeneratorType:
        if method is messages.BackupMethod.K1N1:
            return  # "Done" closes by itself, without a ButtonRequest
        br = yield
        assert br.code == B.Success
        text = get_text_possible_pagination(self.debug, br)
        # TODO: make sure the translations fit on one page
        if self.client.layout_type not in (LayoutType.Bolt, LayoutType.Delizia):
            assert TR.recovery__dry_run_slip39_valid_match in text
        self.debug.press_yes()

    def warning_slip39_dryrun_mismatch(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        text = get_text_possible_pagination(self.debug, br)
        # TODO: make sure the translations fit on one page on TT
        if self.client.layout_type not in (LayoutType.Bolt, LayoutType.Delizia):
            assert TR.recovery__dry_run_slip39_valid_mismatch in text
        self.debug.press_yes()

    def warning_bip39_dryrun_mismatch(self) -> BRGeneratorType:
        br = yield
        assert br.code == B.Warning
        text = get_text_possible_pagination(self.debug, br)
        # TODO: make sure the translations fit on one page
        if self.client.layout_type not in (LayoutType.Bolt, LayoutType.Delizia):
            assert TR.recovery__dry_run_bip39_valid_mismatch in text
        self.debug.press_yes()

    def success_more_shares_needed(
        self, count_needed: int | None = None, click_ok: bool = True
    ) -> BRGeneratorType:
        br = yield
        assert br.name == "recovery"
        text = get_text_possible_pagination(self.debug, br)
        if count_needed is not None:
            assert str(count_needed) in text
        if click_ok:
            self.debug.press_yes()

    def k1n1_more_cards_needed(self, dry_run: bool = False) -> BRGeneratorType:
        """Shown once, after the first K1N1: "Continue with checking?" in a backup
        check, the multiple cards information in a recovery."""
        br = yield
        if dry_run:
            assert br.name == "check_continue"
            text = self._text_content()
            assert TR.k1n1__card_ok in text
            assert TR.k1n1__continue_checking in text
        else:
            assert br.name == "recovery"
            assert TR.k1n1__backup_on_multiple in self._text_content()
        self.debug.press_yes()

    def input_mnemonic(
        self,
        mnemonic: list[str],
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ) -> BRGeneratorType:
        br = yield
        if method is messages.BackupMethod.Display:
            assert br.code == B.MnemonicInput
            assert br.name == "mnemonic"
            assert "MnemonicKeyboard" in self.debug.read_layout().all_components()
            for _, word in enumerate(mnemonic):
                self.debug.input(word)
        elif method is messages.BackupMethod.K1N1:
            assert br.code == B.Other
            assert br.name == "backup_read"
            k1n1_handle_read(self.debug, " ".join(mnemonic).encode())
        else:
            raise RuntimeError

    def input_all_slip39_shares(
        self,
        shares: t.Sequence[str],
        has_groups: bool = False,
        click_info: bool = False,
        method: messages.BackupMethod = messages.BackupMethod.Display,
        dry_run: bool = False,
    ) -> BRGeneratorType:
        for index, share in enumerate(shares):
            mnemonic = share.split(" ")
            yield from self.input_mnemonic(mnemonic, method)

            # Caesar does not have the info button
            if self.client.layout_type is LayoutType.Caesar:
                click_info = False

            if index < len(shares) - 1:
                if has_groups:
                    yield from self.success_share_group_entered()

                if method is messages.BackupMethod.K1N1:
                    if index == 0:
                        yield from self.k1n1_more_cards_needed(dry_run)
                    continue

                yield from self.success_more_shares_needed(click_ok=not click_info)
                if click_info:
                    if self.client.layout_type is LayoutType.Bolt:
                        yield from self.click_info_bolt()
                    elif self.client.layout_type in (
                        LayoutType.Delizia,
                        LayoutType.Eckhart,
                    ):
                        yield from self.click_info_delizia_eckhart()
                    yield from self.success_more_shares_needed()

    def click_info_bolt(self) -> t.Generator[t.Any, t.Any, None]:
        self.debug.press_info()
        br = yield
        assert br.name == "show_shares"
        for _ in range(br.pages):
            self.debug.swipe_up()
        self.debug.press_yes()

    def click_info_delizia_eckhart(self) -> BRGeneratorType:
        # Moving through the menu into the show_shares screen
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)
        br = yield
        assert br.name == "show_shares"
        assert br.code == B.Other
        # Scroll through remaining share pages
        assert br.pages is not None
        for _ in range(br.pages - 1):
            if self.client.layout_type is LayoutType.Delizia:
                self.debug.swipe_up()
                assert br == (yield)
            elif self.client.layout_type is LayoutType.Eckhart:
                self.debug.click(self.debug.screen_buttons.ok())

        # Getting back to the homepage
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.click(self.debug.screen_buttons.menu())


class EthereumFlow:
    def __init__(self, client: Client):
        self.client = client
        self.debug = self.client.debug

    def _confirm_tx_bolt(
        self, cancel: bool, info: bool, go_back_from_summary: bool
    ) -> BRGeneratorType:
        assert (yield).name == "confirm_ethereum_tx"
        assert self.debug.read_layout().title() == TR.words__address
        if cancel:
            self.debug.press_no()
            return
        if info:
            self.debug.press_info()
            assert TR.words__account in self.debug.read_layout().text_content()
            assert (
                TR.address_details__derivation_path
                in self.debug.read_layout().text_content()
            )
            self.debug.press_no()

        self.debug.press_yes()
        assert (yield).name == "confirm_ethereum_tx"
        assert self.debug.read_layout().title() == TR.words__title_summary
        assert TR.send__maximum_fee in self.debug.read_layout().text_content()
        if go_back_from_summary:
            self.debug.press_no()
            assert (yield).name == "confirm_ethereum_tx"
            self.debug.press_yes()
            assert (yield).name == "confirm_ethereum_tx"
        if info:
            self.debug.press_info()
            assert TR.ethereum__gas_limit in self.debug.read_layout().text_content()
            assert TR.ethereum__gas_price in self.debug.read_layout().text_content()
            self.debug.press_no()
        self.debug.press_yes()
        assert (yield).name == "confirm_ethereum_tx"

    def _confirm_tx_caesar(
        self, cancel: bool, info: bool, go_back_from_summary: bool
    ) -> BRGeneratorType:
        assert (yield).name == "confirm_ethereum_tx"
        assert (
            TR.ethereum__contract_address in self.debug.read_layout().title()
            or TR.words__recipient in self.debug.read_layout().title()
        )
        if cancel:
            self.debug.press_left()
            return
        self.debug.press_right()
        assert (yield).name == "confirm_ethereum_tx"
        assert TR.send__maximum_fee in self.debug.read_layout().text_content()
        if go_back_from_summary:
            # "Shift" + right goes back from the first page
            self.debug.press_right_with_shift()
            assert (yield).name == "confirm_ethereum_tx"
            self.debug.press_right()
            assert (yield).name == "confirm_ethereum_tx"
        if info:
            text = read_caesar_menu_item(self.debug, 0)
            assert TR.ethereum__gas_limit in text
            assert TR.ethereum__gas_price in text
        # hold to confirm
        self.debug.press_yes()
        assert (yield).name == "confirm_ethereum_tx"

    def _confirm_tx_delizia(
        self, cancel: bool, info: bool, go_back_from_summary: bool
    ) -> BRGeneratorType:
        assert (yield).name == "confirm_output"
        title = self.debug.read_layout().title()
        assert TR.words__address in title

        if cancel:
            self.debug.press_no()
            return

        self.debug.swipe_up()
        assert (yield).name == "confirm_total"
        layout = self.debug.read_layout()
        assert layout.title() == TR.words__title_summary
        assert TR.send__maximum_fee in layout.text_content()
        if go_back_from_summary:
            # Get back to the address screen
            self.debug.swipe_down()
            assert (yield).name == "confirm_output"
            title = self.debug.read_layout().title()
            assert TR.words__address in title
            # Get back to the summary screen
            self.debug.swipe_up()
            assert (yield).name == "confirm_total"
            layout = self.debug.read_layout()
            assert layout.title() == TR.words__title_summary
            assert TR.send__maximum_fee in layout.text_content()
        if info:
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(0)
            text = self.debug.read_layout().text_content()
            assert TR.ethereum__gas_limit in text
            assert TR.ethereum__gas_price in text
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.click(self.debug.screen_buttons.menu())
        self.debug.swipe_up()
        self.debug.read_layout()
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())
        assert (yield).name == "confirm_ethereum_tx"

    def _confirm_tx_eckhart(
        self, cancel: bool, info: bool, go_back_from_summary: bool
    ) -> BRGeneratorType:

        assert (yield).name == "confirm_output"
        title_exp = (
            TR.words__send
            if self.client.layout_type is LayoutType.Eckhart
            else TR.words__address
        )
        assert title_exp in self.debug.read_layout().title()
        if cancel:
            self.debug.press_no()
            return

        self.debug.click(self.debug.screen_buttons.ok())
        assert (yield).name == "confirm_total"
        layout = self.debug.read_layout()
        title_exp = (
            TR.words__send
            if self.client.layout_type is LayoutType.Eckhart
            else TR.words__title_summary
        )
        assert layout.title() == title_exp
        assert TR.send__maximum_fee in layout.text_content()
        if go_back_from_summary:
            # Get back to the address screen
            self.debug.click(self.debug.screen_buttons.cancel())
            assert (yield).name == "confirm_output"
            title = self.debug.read_layout().title()
            assert title_exp in title
            # Get back to the summary screen
            self.debug.click(self.debug.screen_buttons.ok())
            assert (yield).name == "confirm_total"
            layout = self.debug.read_layout()
            assert layout.title() == title_exp
            assert TR.send__maximum_fee in layout.text_content()
        if info:
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(0)
            text = self.debug.read_layout().text_content()
            assert TR.ethereum__gas_limit in text
            assert TR.ethereum__gas_price in text
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.click(self.debug.screen_buttons.menu())
        self.debug.click(self.debug.screen_buttons.ok())
        self.debug.read_layout()
        assert (yield).name == "confirm_ethereum_tx"

    def confirm_tx(
        self,
        cancel: bool = False,
        info: bool = False,
        go_back_from_summary: bool = False,
    ) -> BRGeneratorType:
        if self.client.layout_type is LayoutType.Bolt:
            yield from self._confirm_tx_bolt(cancel, info, go_back_from_summary)
        elif self.client.layout_type is LayoutType.Caesar:
            yield from self._confirm_tx_caesar(cancel, info, go_back_from_summary)
        elif self.client.layout_type is LayoutType.Delizia:
            yield from self._confirm_tx_delizia(cancel, info, go_back_from_summary)
        elif self.client.layout_type is LayoutType.Eckhart:
            yield from self._confirm_tx_eckhart(cancel, info, go_back_from_summary)
        else:
            raise ValueError("Unknown model!")

    def confirm_tx_staking(
        self,
        info: bool = False,
    ) -> BRGeneratorType:
        br = yield
        assert br.code == B.SignTx
        assert br.name == "confirm_ethereum_staking_tx"
        assert self.debug.read_layout().title() in (
            TR.ethereum__staking_stake,
            TR.ethereum__staking_unstake,
            TR.ethereum__staking_claim,
        )
        assert self.debug.read_layout().text_content() in (
            TR.ethereum__staking_stake_intro,
            TR.ethereum__staking_unstake_intro,
            TR.ethereum__staking_claim_intro,
        )
        if self.client.layout_type is LayoutType.Bolt:
            # confirm intro
            if info:
                self.debug.click(
                    self.debug.screen_buttons.menu(),
                )
                assert self.debug.read_layout().title() in (
                    TR.ethereum__staking_stake_address,
                    TR.ethereum__staking_claim_address,
                )
                self.debug.press_no()
            self.debug.press_yes()
            yield

            # confirm summary
            if info:
                self.debug.press_info()
                assert TR.ethereum__gas_limit in self.debug.read_layout().text_content()
                assert TR.ethereum__gas_price in self.debug.read_layout().text_content()
                self.debug.press_no()
            self.debug.press_yes()
            yield

            self.debug.press_yes()

        elif self.client.layout_type is LayoutType.Caesar:
            # confirm intro
            if info:
                self.debug.press_left()  # enter menu
                self.debug.button_actions.navigate_to_menu_item(0)
                assert self.debug.synchronize_at("Paragraphs").title() in (
                    TR.ethereum__staking_stake_address,
                    TR.ethereum__staking_claim_address,
                )
                self.debug.press_left()  # back to menu
                self.debug.button_actions.close_menu()
            self.debug.press_right()
            yield

            # confirm summary
            if info:
                text = read_caesar_menu_item(self.debug, 0)
                assert TR.ethereum__gas_limit in text
                assert TR.ethereum__gas_price in text
            self.debug.press_yes()  # hold to confirm
            yield

            self.debug.press_yes()

        elif self.client.layout_type is LayoutType.Delizia:
            # confirm intro
            if info:

                def check_address():
                    yield
                    assert self.debug.read_layout().title() in (
                        TR.ethereum__staking_stake_address,
                        TR.ethereum__staking_claim_address,
                    )

                self.client.ui.visit_menu_items(check_address())

            self.debug.swipe_up()
            br = yield
            assert br.code == B.SignTx
            assert br.name == "confirm_total"

            # confirm summary
            if info:
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.synchronize_at("VerticalMenu")
                self.debug.button_actions.navigate_to_menu_item(0)
                assert TR.ethereum__gas_limit in self.debug.read_layout().text_content()
                assert TR.ethereum__gas_price in self.debug.read_layout().text_content()
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.click(self.debug.screen_buttons.menu())
            self.debug.swipe_up()
            # br = yield  # FIXME: no BR on sign transaction

            self.debug.press_yes()

        elif self.client.layout_type is LayoutType.Eckhart:
            # confirm intro
            if info:
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.synchronize_at("VerticalMenu")
                self.debug.button_actions.navigate_to_menu_item(0)
                assert self.debug.read_layout().title() in (
                    TR.ethereum__staking_stake_address,
                    TR.ethereum__staking_claim_address,
                )
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.click(self.debug.screen_buttons.menu())

            self.debug.click(self.debug.screen_buttons.ok())
            br = yield
            assert br.code == B.SignTx
            assert br.name == "confirm_total"

            # confirm summary
            if info:
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.synchronize_at("VerticalMenu")
                self.debug.button_actions.navigate_to_menu_item(0)
                assert TR.ethereum__gas_limit in self.debug.read_layout().text_content()
                assert TR.ethereum__gas_price in self.debug.read_layout().text_content()
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.click(self.debug.screen_buttons.menu())

            self.debug.press_yes()

        else:
            raise ValueError("Unknown model!")


def k1n1_handle_write(debug: DebugLink) -> bytes:
    """Tap an empty card, return the share the device wrote to it."""
    card = K1N1Tag()
    tap_over_debuglink(debug, card)
    assert card.seed is not None, "Nothing written to the card"
    # the firmware pads the share with zeros
    return card.seed.rstrip(b"\x00")


def k1n1_handle_read(debug: DebugLink, value: bytes | None) -> None:
    """Tap a card holding the share `value`, or an empty card if it's None."""
    seed = value.ljust(SEED_LEN, b"\x00") if value is not None else None
    tap_over_debuglink(debug, K1N1Tag(seed=seed))


def k1n1_backup_intro(debug: DebugLink) -> BRGeneratorType:
    """Confirm the screen shown before the shares are written to K1N1s."""
    br = yield
    assert br.name == "backup_nfc_before"
    debug.press_yes()


def k1n1_write_share(
    debug: DebugLink, card_ready: bool = True
) -> t.Generator[None, messages.ButtonRequest, str]:
    """Write a share to an empty K1N1.

    `card_ready`: confirm the "card is ready" screen, shown after every card except
    the last one of a single-group backup.
    """
    br = yield
    assert br.name == "backup_write"
    share = k1n1_handle_write(debug).decode()
    if card_ready:
        br = yield
        assert br.name == "backup_nfc_success"
        debug.press_yes()
    return share


def k1n1_backup_done(debug: DebugLink, card_count: int) -> BRGeneratorType:
    """Finish a single-group K1N1 backup of `card_count` cards.

    Several cards end with "All cards ready" (Continue). The final "Done" screen
    closes by itself, without a ButtonRequest.
    """
    if card_count > 1:
        br = yield
        assert br.name == "success_backup"
        debug.press_yes()
