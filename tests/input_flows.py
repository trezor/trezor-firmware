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

"""
Central place for defining all input flows for the device tests.

Each model has potentially its own input flow, and in most cases
we need to distinguish between them. Doing it at one place
offers a better overview of the differences and makes it easier
to maintain. The whole `device_tests` folder can then focus
only on the actual tests and data-assertions, not on the lower-level
input flow details.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Generator, Sequence

import pytest

from trezorlib import messages
from trezorlib.client import Session
from trezorlib.debuglink import (
    DebugLink,
    DebugSession,
    LayoutContent,
    LayoutType,
    multipage_content,
)
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.exceptions import TrezorFailure
from trezorlib.testing import translations as TR
from trezorlib.testing.common import (
    BRGeneratorType,
    get_text_possible_pagination,
    swipe_if_necessary,
)

from .common import (
    check_pin_backoff_time,
    click_info_button_bolt,
    click_info_button_delizia_eckhart,
    click_through,
    read_and_confirm_mnemonic,
)
from .input_flows_helpers import (
    BackupFlow,
    EthereumFlow,
    PinFlow,
    RecoveryFlow,
    k1n1_backup_done,
    k1n1_backup_intro,
    k1n1_write_share,
    read_caesar_menu_item,
)

B = messages.ButtonRequestType

FlowAdapter = Callable[[Session, Callable[[], BRGeneratorType]], BRGeneratorType]


class InputFlowBase:
    def __init__(self, client: Client | DebugSession):
        if isinstance(client, Session):
            client = client.test_ctx
        self.client = client
        self.debug: DebugLink = client.debug
        self.PIN = PinFlow(self.client)
        self.REC = RecoveryFlow(self.client)
        self.BAK = BackupFlow(self.client)
        self.ETH = EthereumFlow(self.client)
        self.layout_type = client.layout_type

    def get(self) -> Callable[[], BRGeneratorType]:

        # There could be one common input flow for all models
        if hasattr(self, "input_flow_common"):
            return getattr(self, "input_flow_common")
        if self.layout_type is LayoutType.Bolt:
            return self.input_flow_bolt
        if self.layout_type is LayoutType.Caesar:
            return self.input_flow_caesar
        if self.layout_type is LayoutType.Delizia:
            return self.input_flow_delizia
        if self.layout_type is LayoutType.Eckhart:
            return self.input_flow_eckhart

        raise ValueError("Unknown model")

    def input_flow_bolt(self) -> BRGeneratorType:
        """Special for TT"""
        raise NotImplementedError

    def input_flow_caesar(self) -> BRGeneratorType:
        """Special for TR"""
        raise NotImplementedError

    def input_flow_delizia(self) -> BRGeneratorType:
        """Special for T3T1"""
        raise NotImplementedError

    def input_flow_eckhart(self) -> BRGeneratorType:
        """Special for T3W1"""
        raise NotImplementedError

    def text_content(self) -> str:
        return self.debug.read_layout().text_content()

    def main_component(self) -> str:
        return self.debug.read_layout().main_component()

    def all_components(self) -> list[str]:
        return self.debug.read_layout().all_components()

    def title(self) -> str:
        return self.debug.read_layout().title()


class InputFlowNewWipeCodeCancel(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        br = yield
        assert br.name == "set_wipe_code"
        self.debug.press_no()

    def input_flow_caesar(self) -> BRGeneratorType:
        br = yield
        assert br.name == "set_wipe_code"
        self.debug.press_no()

    def input_flow_delizia(self) -> BRGeneratorType:
        br = yield
        assert br.name == "set_wipe_code"

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)

        assert self.debug.read_layout().title() == TR.wipe_code__cancel_setup
        self.debug.swipe_up()
        self.debug.read_layout()
        self.debug.synchronize_at("PromptScreen")
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        br = yield
        assert br.name == "set_wipe_code"

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)

        assert TR.wipe_code__cancel_setup in self.debug.read_layout().text_content()
        self.debug.press_no()


class InputFlowNewCodeMismatch(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        first_code: str,
        second_code: str,
        what: str,
        pin: str | None = None,
    ):
        super().__init__(client)
        self.first_code = first_code
        self.second_code = second_code
        self.what = what
        self.pin = pin

    def input_flow_common(self) -> BRGeneratorType:
        assert (yield).name == f"set_{self.what}"
        self.debug.press_yes()

        if self.pin:
            assert (yield).name == "pin_device"
            assert "PinKeyboard" in self.debug.read_layout().all_components()
            self.debug.input(self.pin)

        if self.layout_type is LayoutType.Caesar:
            layout = self.debug.read_layout()
            if "PinKeyboard" not in layout.all_components():
                yield from swipe_if_necessary(self.debug)  # code info
                self.debug.press_yes()

        def input_two_different_pins() -> BRGeneratorType:
            yield from self.PIN.setup_new_pin(
                self.first_code, self.second_code, what=self.what
            )

        yield from input_two_different_pins()

        assert (yield).name == f"{self.what}_mismatch"  # PIN mismatch
        self.debug.press_yes()  # try again

        yield from input_two_different_pins()

        assert (yield).name == f"{self.what}_mismatch"  # PIN mismatch
        self.debug.press_yes()  # try again

        assert (yield).name == "pin_device"  # PIN entry again

        self.debug.press_no()  # cancel


class InputFlowCodeChangeFail(InputFlowBase):
    def __init__(
        self, session: DebugSession, current_pin: str, new_pin_1: str, new_pin_2: str
    ):
        super().__init__(session)
        self.current_pin = current_pin
        self.new_pin_1 = new_pin_1
        self.new_pin_2 = new_pin_2
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield  # do you want to change pin?
        self.debug.press_yes()
        yield  # enter current pin
        self.debug.input(self.current_pin)

        yield from self.PIN.setup_new_pin(self.new_pin_1, self.new_pin_2)

        yield  # PIN mismatch
        self.debug.press_yes()  # try again

        # failed retry
        yield  # enter current pin again
        self.session.cancel()


class InputFlowWrongPIN(InputFlowBase):
    def __init__(self, client: Client | DebugSession, wrong_pin: str):
        super().__init__(client)
        self.wrong_pin = wrong_pin

    def input_flow_common(self) -> BRGeneratorType:
        yield  # do you want to change pin?
        self.debug.press_yes()
        yield  # enter wrong current pin
        self.debug.input(self.wrong_pin)
        yield
        self.debug.press_no()


class InputFlowPINBackoff(InputFlowBase):
    def __init__(self, client: Client | DebugSession, wrong_pin: str, good_pin: str):
        super().__init__(client)
        self.wrong_pin = wrong_pin
        self.good_pin = good_pin

    def input_flow_common(self) -> BRGeneratorType:
        """Inputting some bad PINs and finally the correct one"""
        yield  # PIN entry
        for attempt in range(3):
            start = time.time()
            self.debug.input(self.wrong_pin)
            yield  # PIN entry
            check_pin_backoff_time(attempt, start)
        self.debug.input(self.good_pin)


class InputFlowSignMessagePagination(InputFlowBase):
    def __init__(self, client: Client | DebugSession):
        super().__init__(client)
        self.message_read = ""

    def input_flow_bolt(self) -> BRGeneratorType:
        # collect screen contents into `message_read`.
        # Using a helper debuglink function to assemble the final text.
        layouts: list[LayoutContent] = []

        br = yield  # confirm address
        self.debug.read_layout()
        self.debug.press_yes()

        br = yield
        assert br.pages is not None
        for i in range(br.pages):
            layout = self.debug.read_layout()
            layouts.append(layout)

            if i < br.pages - 1:
                self.debug.swipe_up()

        self.message_read = multipage_content(layouts)

        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        # confirm address
        yield
        self.debug.press_yes()

        # paginate through the whole message
        br = yield
        # TODO: try load the message_read the same way as in UI bolt (T)
        if br.pages is not None:
            for i in range(br.pages):
                if i < br.pages - 1:
                    self.debug.swipe_up()
        self.debug.press_yes()

        # confirm message
        yield
        self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        # collect screen contents into `message_read`.
        # Using a helper debuglink function to assemble the final text.
        layouts: list[LayoutContent] = []

        br = yield  # confirm address
        self.debug.read_layout()
        self.debug.press_yes()

        br = yield
        # assert br.pages is not None
        for i in range(br.pages or 1):
            layout = self.debug.read_layout()
            layouts.append(layout)

            if br.pages and i < br.pages - 1:
                self.debug.swipe_up()

        self.message_read = multipage_content(layouts)

        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        # collect screen contents into `message_read`.
        # Using a helper debuglink function to assemble the final text.
        layouts: list[LayoutContent] = []

        br = yield  # confirm address
        self.debug.read_layout()
        self.debug.press_yes()

        br = yield
        assert br.pages is not None
        for i in range(br.pages or 1):
            layout = self.debug.read_layout()
            layouts.append(layout)

            if br.pages and i < br.pages - 1:
                self.debug.click(self.debug.screen_buttons.ok())

        self.message_read = multipage_content(layouts)

        self.debug.press_yes()


class InputFlowSignVerifyMessageLong(InputFlowBase):
    def __init__(self, client: Client | DebugSession, verify=False):
        super().__init__(client)
        self.message_read = ""
        self.verify = verify

    def input_flow_bolt(self) -> BRGeneratorType:
        # collect screen contents into `message_read`.
        # Using a helper debuglink function to assemble the final text.
        layouts: list[LayoutContent] = []

        # confirm address
        yield
        self.debug.press_yes()

        br = yield
        self.debug.press_info()

        br = yield

        assert br.pages is not None
        for i in range(br.pages):
            layout = self.debug.read_layout()
            layouts.append(layout)

            if i < br.pages - 1:
                self.debug.swipe_up()

        self.message_read = multipage_content(layouts)

        self.debug.press_yes()

        if self.verify:
            # "The signature is valid!" screen
            self.debug.press_yes()
            br = yield

    def input_flow_caesar(self) -> BRGeneratorType:
        # confirm address
        yield
        self.debug.press_yes()

        # paginate through the whole message and confirm it
        br = yield
        layouts: list[LayoutContent] = []
        assert br.pages is not None
        for i in range(br.pages):
            layouts.append(self.debug.read_layout())
            if i < br.pages - 1:
                self.debug.swipe_up()
        self.message_read = multipage_content(layouts)
        self.debug.press_yes()

        if self.verify:
            # "The signature is valid!" screen
            br = yield
            self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        # collect screen contents into `message_read`.
        # Using a helper debuglink function to assemble the final text.
        layouts: list[LayoutContent] = []

        yield  # confirm address
        self.debug.read_layout()
        self.debug.press_yes()

        yield  # confirm message intro

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)

        # all the data, opened from the menu (sends no ButtonRequest)
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" not in layout.all_components()
        while "PromptScreen" not in layout.all_components():
            layouts.append(layout)
            self.debug.swipe_up()
            layout = self.debug.read_layout()
        self.debug.synchronize_at("PromptScreen")

        assert layouts
        self.message_read = multipage_content(layouts)

        self.debug.press_yes()
        yield

        if self.verify:
            # "The signature is valid!" screen
            self.debug.press_yes()
            yield

    def input_flow_eckhart(self) -> BRGeneratorType:
        # collect screen contents into `message_read`.
        # Using a helper debuglink function to assemble the final text.
        layouts: list[LayoutContent] = []

        yield  # confirm address
        self.debug.read_layout()
        self.debug.press_yes()

        yield  # confirm address intro

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)

        # all the data, opened from the menu (sends no ButtonRequest)
        layout = self.debug.read_layout()
        assert "VerticalMenu" not in layout.all_components()
        pages = layout.page_count()
        for i in range(pages):
            layout = self.debug.read_layout()
            layouts.append(layout)

            if i < pages - 1:
                self.debug.click(self.debug.screen_buttons.ok())

        self.message_read = multipage_content(layouts)

        self.debug.press_yes()

        if self.verify:
            # "The signature is valid!" screen
            self.debug.press_yes()
            yield


class InputFlowSignMessageInfo(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        yield
        # signing address/message info
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.click(self.debug.screen_buttons.menu())
        # signing address "x"
        self.debug.press_no()
        self.debug.synchronize_at("IconDialog")
        # address mismatch? yes!
        self.debug.press_yes()
        yield

    def input_flow_caesar(self) -> BRGeneratorType:
        yield
        # show address/message info (visits "More info", skips "Cancel")
        self.client.ui.visit_menu_items()
        # cancel signature
        self.debug.press_left()
        self.debug.button_actions.navigate_to_menu_item(1)
        # address mismatch? - "Quit" button aborts the flow
        self.debug.synchronize_at("Paragraphs")
        self.debug.press_right()
        yield

    def input_flow_delizia(self) -> BRGeneratorType:
        yield
        # show address/message info
        self.client.ui.visit_menu_items()
        # cancel signature
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.button_actions.navigate_to_menu_item(1)
        # address mismatch? yes!
        self.debug.swipe_up()
        yield

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield
        # show address/message info (visits "More info", skips "Cancel")
        self.client.ui.visit_menu_items()
        # cancel signature
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(1)
        # address mismatch? - "Quit" button aborts the flow
        self.debug.synchronize_at("TextScreen")
        self.debug.click(self.debug.screen_buttons.ok())
        yield


class InputFlowShowAddressQRCode(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("SimplePage")

        self.debug.swipe_left()
        self.debug.swipe_right()
        self.debug.swipe_left()
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.press_no()
        self.debug.press_no()
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield
        # menu
        self.debug.press_left()
        layout = self.debug.synchronize_at("SimpleChoice")
        assert layout.page_count() == 3
        # qr code
        self.debug.press_middle()
        self.debug.synchronize_at("Qr")
        self.debug.press_left()
        # account info
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_right()
        self.debug.press_middle()
        self.debug.synchronize_at("Paragraphs")
        self.debug.press_left()
        # close the menu
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_left()
        self.debug.press_left()
        # scroll through the address and confirm
        layout = self.debug.synchronize_at("ButtonPage")
        for _ in range(layout.page_count()):
            self.debug.press_right()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(1)
        # address details
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.swipe_up()
        # really cancel
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.click(self.debug.screen_buttons.menu())

        layout = self.debug.read_layout()
        while "PromptScreen" not in layout.all_components():
            self.debug.swipe_up()
            layout = self.debug.read_layout()
        self.debug.synchronize_at("PromptScreen")
        # tap to confirm
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(1)
        # address details
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.click(self.debug.screen_buttons.cancel())
        # address
        self.debug.synchronize_at("TextScreen")
        self.debug.click(self.debug.screen_buttons.ok())
        # continue to the app
        self.debug.press_yes()


class InputFlowShowAddressQRCodeCancel(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("SimplePage")

        self.debug.swipe_left()
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.press_no()
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield
        # menu
        self.debug.press_left()
        self.debug.synchronize_at("SimpleChoice")
        # qr code
        self.debug.press_middle()
        self.debug.synchronize_at("Qr")
        self.debug.press_left()
        # account info
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_right()
        self.debug.press_middle()
        self.debug.synchronize_at("Paragraphs")
        self.debug.press_left()
        # cancel
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_right()
        self.debug.press_middle()
        # address mismatch - quit
        # Clicking right twice, as some languages can have two pages
        self.debug.press_right()
        self.debug.press_right()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(1)
        # address details
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.swipe_up()
        self.debug.synchronize_at("PromptScreen")
        # really cancel
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(1)
        # address details
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.synchronize_at("TextScreen")
        self.debug.click(self.debug.screen_buttons.ok())


class InputFlowShowAddressAccount(InputFlowBase):
    """Confirm a path warning, then read the account name off address details."""

    def __init__(self, client: Client | DebugSession, account: str) -> None:
        super().__init__(client)
        self.account = account

    def _assert_account(self) -> None:
        # Narrow screens wrap this label, sometimes mid-word, and may cut the
        # rest of the screen off. Strip whitespace from both sides before
        # comparing, the way the address assertions do, and check only the
        # account name: a wrong screen would not carry it either.
        content = "".join(self.debug.read_layout().screen_content().split())
        assert "".join(self.account.split()) in content

    def input_flow_bolt(self) -> BRGeneratorType:
        yield  # path warning
        self.debug.press_yes()

        yield  # show address
        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("SimplePage")

        self.debug.swipe_left()
        # address details
        self._assert_account()

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield  # path warning
        self.debug.press_yes()

        yield  # show address
        # menu
        self.debug.press_left()
        self.debug.synchronize_at("SimpleChoice")
        # account info
        self.debug.press_right()
        self.debug.press_middle()
        self.debug.synchronize_at("Paragraphs")
        self._assert_account()
        self.debug.press_left()

        # close the menu
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_left()
        self.debug.press_left()
        # scroll through the address and confirm
        layout = self.debug.synchronize_at("ButtonPage")
        for _ in range(layout.page_count()):
            self.debug.press_right()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield  # path warning
        self.debug.press_yes()

        yield  # show address
        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(1)
        # address details
        self._assert_account()

        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.click(self.debug.screen_buttons.menu())

        layout = self.debug.read_layout()
        while "PromptScreen" not in layout.all_components():
            self.debug.swipe_up()
            layout = self.debug.read_layout()
        self.debug.synchronize_at("PromptScreen")
        # tap to confirm
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield  # path warning
        self.debug.press_yes()

        yield  # show address
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(1)
        # address details
        self._assert_account()

        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        self.debug.click(self.debug.screen_buttons.menu())
        # address
        self.debug.click(self.debug.screen_buttons.ok())
        # continue to the app
        self.debug.press_yes()


class InputFlowShowMultisigXPUBs(InputFlowBase):
    def __init__(
        self, client: Client | DebugSession, address: str, xpubs: list[str], index: int
    ):
        super().__init__(client)
        self.address = address
        self.xpubs = xpubs
        self.index = index

    def _assert_xpub_title(self, title: str, xpub_num: int) -> None:
        expected_title = TR.format(
            "address__title_multisig_xpub_template", xpub_num + 1
        )
        assert expected_title in title
        if self.index == xpub_num:
            assert TR.address__title_yours in title
        else:
            assert TR.address__title_cosigner in title

    def input_flow_bolt(self) -> BRGeneratorType:
        yield  # multisig address warning
        self.debug.press_yes()

        yield  # show address
        layout = self.debug.read_layout()
        assert TR.address__title_receive_address in layout.title()
        assert "(MULTISIG)" in layout.title()
        assert layout.text_content().replace(" ", "") == self.address

        self.debug.click(self.debug.screen_buttons.menu())
        assert "Qr" in self.all_components()

        self.debug.swipe_left()
        layout = self.debug.read_layout()
        # address details
        assert "Multisig 2 of 3" in layout.screen_content()
        assert TR.address_details__derivation_path in layout.screen_content()

        # Three xpub pages with the same testing logic
        for xpub_num in range(3):
            self.debug.swipe_left()
            layout = self.debug.read_layout()
            self._assert_xpub_title(layout.title(), xpub_num)
            content = layout.text_content().replace(" ", "")
            assert self.xpubs[xpub_num] in content

        self.debug.click(self.debug.screen_buttons.menu())
        # show address
        self.debug.press_no()
        # address mismatch
        self.debug.press_no()
        # show address
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield  # multisig address warning
        self.debug.press_middle()

        yield  # show address
        layout = self.debug.read_layout()
        assert TR.address__title_receive_address in layout.title()
        assert "(MULTISIG)" in layout.title()
        assert layout.text_content().replace(" ", "") == self.address

        # menu
        self.debug.press_left()
        self.debug.synchronize_at("SimpleChoice")
        # qr code
        self.debug.press_middle()
        self.debug.synchronize_at("Qr")
        self.debug.press_left()

        # account info
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_right()
        self.debug.press_middle()
        layout = self.debug.synchronize_at("Paragraphs")
        assert "Multisig 2 of 3" in layout.text_content()
        content = ""
        for page in range(layout.page_count()):
            if page > 0:
                self.debug.press_right()
            content += self.debug.read_layout().text_content()
        content = "".join(content.split())
        for xpub_num in range(3):
            xpub_title = TR.format(
                "address__title_multisig_xpub_template", xpub_num + 1
            ) + (
                TR.address__title_yours
                if self.index == xpub_num
                else TR.address__title_cosigner
            )
            assert "".join(xpub_title.split()) in content
            # Xpubs are split into lines and pages
            assert self.xpubs[xpub_num][:20] in content
        # hold left as "Shift" to scroll back up to the first page
        self.debug.press_right_with_shift(layout.page_count() - 1)
        assert self.debug.read_layout().active_page() == 0
        self.debug.press_left()

        # cancel
        self.debug.synchronize_at("SimpleChoice")
        self.debug.press_right()
        self.debug.press_middle()
        # address mismatch - go back to the menu
        self.debug.press_left()
        # close the menu
        self.debug.synchronize_at("SimpleChoice")
        for _ in range(3):
            self.debug.press_left()
        # show address
        self.debug.synchronize_at("ButtonPage")
        self.debug.press_right()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield  # multisig address warning
        self.debug.press_yes()

        yield  # show address
        layout = self.debug.read_layout()
        assert TR.address__title_receive_address in layout.title()
        assert layout.text_content().replace(" ", "") == self.address

        self.debug.click(self.debug.screen_buttons.menu())
        assert "VerticalMenu" in self.all_components()
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        assert "Qr" in self.all_components()
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        assert "VerticalMenu" in self.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)
        layout = self.debug.synchronize_at("AddressDetails")
        # address details
        assert "Multisig 2 of 3" in layout.screen_content()
        assert TR.address_details__derivation_path in layout.screen_content()

        # three xpub pages with the same testing logic
        for _xpub_num in range(3):
            self.debug.swipe_left()
            self.debug.swipe_left()

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.swipe_up()
        # really cancel
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.synchronize_at("Paragraphs")
        # address
        while "PromptScreen" not in layout.all_components():
            self.debug.swipe_up()
            layout = self.debug.read_layout()
        self.debug.synchronize_at("PromptScreen")
        # tap to confirm
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield  # multisig address warning
        self.debug.press_yes()

        yield  # show address
        layout = self.debug.read_layout()
        assert TR.regexp("address__coin_address_template").match(layout.subtitle())
        assert layout.text_content().replace(" ", "").strip() == self.address

        self.debug.click(self.debug.screen_buttons.menu())
        assert "VerticalMenu" in self.all_components()
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        assert "QrScreen" in self.all_components()
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        assert "VerticalMenu" in self.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)
        layout = self.debug.synchronize_at("TextScreen")
        # address details
        assert "Multisig 2 of 3" in layout.screen_content()
        assert TR.address_details__derivation_path in layout.screen_content()

        # three xpub pages with the same testing logic
        for _xpub_num in range(3):
            self.debug.click(self.client.debug.screen_buttons.ok())

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.click(self.debug.screen_buttons.cancel())
        # address
        layout = self.debug.synchronize_at("TextScreen")
        self.debug.press_yes()


class InputFlowShowXpubQRCode(InputFlowBase):
    def __init__(
        self, client: Client | DebugSession, passphrase_request_expected: bool = False
    ):
        super().__init__(client)
        self.passphrase_request_expected = passphrase_request_expected

    def input_flow_bolt(self) -> BRGeneratorType:
        if self.passphrase_request_expected:
            yield
            self.debug.press_yes()
            yield
            self.debug.press_yes()

        br = yield
        layout = self.debug.read_layout()
        if "coinjoin" in layout.title().lower() or br.code == B.UnknownDerivationPath:
            self.debug.press_yes()
            br = yield

        self.debug.click(self.debug.screen_buttons.menu())
        # synchronize; TODO get rid of this once we have single-global-layout
        self.debug.synchronize_at("SimplePage")

        self.debug.swipe_left()
        self.debug.swipe_right()
        self.debug.swipe_left()
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.press_no()
        self.debug.press_no()
        for _ in range((br.pages or 1) - 1):
            self.debug.swipe_up()
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        if self.passphrase_request_expected:
            yield
            self.debug.press_right()
            yield
            self.debug.press_right()

        br = yield
        layout = self.debug.read_layout()
        if "coinjoin" in layout.title().lower() or br.code == B.UnknownDerivationPath:
            self.debug.press_yes()
            br = yield

        # qr code
        self.debug.press_left()
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        self.debug.press_left()
        # account info
        self.debug.button_actions.navigate_to_menu_item(1)
        self.debug.synchronize_at("Paragraphs")
        self.debug.press_left()
        self.debug.button_actions.close_menu()

        # scroll down through the xpub, back up with "Shift" and down again
        layout = self.debug.synchronize_at("ButtonPage")
        pages = layout.page_count()
        for _ in range(pages - 1):
            self.debug.press_right()
        if pages > 1:
            self.debug.press_right_with_shift(pages - 1)
            assert self.debug.read_layout().active_page() == 0
            for _ in range(pages - 1):
                self.debug.press_right()
        # Confirm
        self.debug.press_right()

    def input_flow_delizia(self) -> BRGeneratorType:
        if self.passphrase_request_expected:
            yield
            self.debug.press_yes()
            yield
            self.debug.press_yes()

        br = yield
        layout = self.debug.read_layout()
        if "coinjoin" in layout.title().lower() or br.code == B.UnknownDerivationPath:
            self.debug.press_yes()
            br = yield
            layout = self.debug.read_layout()

        assert layout.title() in (TR.address__public_key, TR.address__xpub)

        self.debug.click(self.debug.screen_buttons.menu())
        assert "VerticalMenu" in self.all_components()
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        assert "Qr" in self.all_components()
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        assert "VerticalMenu" in self.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)
        layout = self.debug.synchronize_at("AddressDetails")
        # address details
        assert TR.address_details__derivation_path in layout.screen_content()

        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.swipe_up()
        # really cancel
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.synchronize_at("Paragraphs")
        # address
        while "PromptScreen" not in layout.all_components():
            self.debug.swipe_up()
            layout = self.debug.read_layout()
        self.debug.synchronize_at("PromptScreen")
        # tap to confirm
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        if self.passphrase_request_expected:
            yield
            self.debug.press_yes()
            yield
            self.debug.press_yes()

        br = yield
        layout = self.debug.read_layout()
        if "coinjoin" in layout.title().lower() or br.code == B.UnknownDerivationPath:
            self.debug.press_yes()
            br = yield
            layout = self.debug.read_layout()

        # In case of page overflow, paginate to the last page
        # The last page is the confirm page
        if br.pages and br.pages > 1:
            for _ in range(br.pages - 1):
                self.debug.click(self.debug.screen_buttons.ok())

        title = layout.title()
        assert any(
            needle in title for needle in (TR.address__xpub, TR.address__public_key)
        )

        self.debug.click(self.debug.screen_buttons.menu())
        assert "VerticalMenu" in self.all_components()
        # menu
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.synchronize_at("Qr")
        # qr code
        assert "QrScreen" in self.all_components()
        self.debug.click(self.debug.screen_buttons.menu())
        # menu
        assert "VerticalMenu" in self.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)
        layout = self.debug.synchronize_at("TextScreen")
        # address details
        assert TR.address_details__derivation_path in layout.screen_content()

        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.synchronize_at("VerticalMenu")
        # menu
        self.debug.button_actions.navigate_to_menu_item(2)
        # cancel
        self.debug.click(self.debug.screen_buttons.cancel())
        # address
        layout = self.debug.synchronize_at("TextScreen")
        self.debug.press_yes()


class InputFlowSignTxHighFee(InputFlowBase):
    def __init__(self, client: Client | DebugSession):
        super().__init__(client)
        self.finished = False

    def go_through_all_screens(self, screens: list[B]) -> BRGeneratorType:
        for expected in screens:
            br = yield
            assert br.code == expected
            self.debug.press_yes()

        self.finished = True

    def input_flow_bolt(self) -> BRGeneratorType:
        screens = [
            B.ConfirmOutput,
            B.ConfirmOutput,
            B.FeeOverThreshold,
            B.SignTx,
        ]
        yield from self.go_through_all_screens(screens)

    def input_flow_caesar(self) -> BRGeneratorType:
        screens = [
            B.ConfirmOutput,
            B.ConfirmOutput,
            B.FeeOverThreshold,
            B.SignTx,
        ]
        yield from self.go_through_all_screens(screens)

    def input_flow_delizia(self) -> BRGeneratorType:
        screens = [
            B.ConfirmOutput,
            B.ConfirmOutput,
            B.FeeOverThreshold,
            B.SignTx,
        ]
        for expected in screens:
            br = yield
            assert br.code == expected
            self.debug.swipe_up()
            if br.code == B.SignTx:
                self.debug.press_yes()

        self.finished = True

    def input_flow_eckhart(self) -> BRGeneratorType:
        screens = [
            B.ConfirmOutput,
            B.ConfirmOutput,
            B.FeeOverThreshold,
            B.SignTx,
        ]
        for expected in screens:
            br = yield
            assert br.code == expected
            self.debug.click(self.debug.screen_buttons.ok())

        self.finished = True


def sign_tx_go_to_info_bolt(
    client: Client,
) -> Generator[None, messages.ButtonRequest, str]:
    yield  # confirm output
    client.debug.read_layout()
    client.debug.press_yes()
    yield  # confirm output
    client.debug.read_layout()
    client.debug.press_yes()

    yield  # confirm transaction
    client.debug.read_layout()
    client.debug.press_info()

    layout = client.debug.read_layout()
    content = layout.text_content()

    client.debug.click(client.debug.screen_buttons.menu())

    return content


def sign_tx_go_to_info_delizia(
    client: Client, multi_account: bool = False
) -> Generator[None, messages.ButtonRequest, str]:
    yield  # confirm output
    client.debug.read_layout()
    client.ui.visit_menu_items()
    client.debug.swipe_up()
    yield  # confirm output
    client.debug.read_layout()
    client.debug.swipe_up()

    if multi_account:
        yield
        client.debug.read_layout()
        client.debug.press_yes()

    yield  # confirm transaction
    client.debug.read_layout()
    client.debug.click(client.debug.screen_buttons.menu())
    client.debug.synchronize_at("VerticalMenu")
    client.debug.button_actions.navigate_to_menu_item(0)

    layout = client.debug.read_layout()
    content = layout.text_content()

    client.debug.click(client.debug.screen_buttons.menu())
    client.debug.synchronize_at("VerticalMenu")
    client.debug.button_actions.navigate_to_menu_item(1)

    layout = client.debug.read_layout()
    content += " " + layout.text_content()

    client.debug.click(client.debug.screen_buttons.menu())
    client.debug.click(client.debug.screen_buttons.menu())

    return content


def sign_tx_go_to_info_eckhart(
    client: Client, multi_account: bool = False
) -> Generator[None, messages.ButtonRequest, str]:
    yield  # confirm output
    client.debug.read_layout()
    client.ui.visit_menu_items()
    client.debug.click(client.debug.screen_buttons.ok())

    yield  # confirm output
    client.debug.read_layout()
    client.ui.visit_menu_items()
    client.debug.click(client.debug.screen_buttons.ok())

    if multi_account:
        yield
        client.debug.read_layout()
        client.debug.press_yes()

    yield  # confirm transaction
    client.debug.read_layout()
    client.debug.click(client.debug.screen_buttons.menu())
    client.debug.synchronize_at("VerticalMenu")
    client.debug.button_actions.navigate_to_menu_item(0)

    layout = client.debug.read_layout()
    content = layout.text_content()

    client.debug.click(client.debug.screen_buttons.menu())
    client.debug.synchronize_at("VerticalMenu")
    client.debug.button_actions.navigate_to_menu_item(1)

    layout = client.debug.read_layout()
    content += " " + layout.text_content()

    client.debug.click(client.debug.screen_buttons.menu())
    client.debug.click(client.debug.screen_buttons.menu())

    return content


def sign_tx_go_to_info_caesar(
    client: Client,
) -> Generator[None, messages.ButtonRequest, str]:
    yield  # confirm address
    client.debug.read_layout()
    client.debug.press_yes()  # CONTINUE
    yield  # confirm amount
    client.debug.read_layout()
    client.debug.press_yes()  # CONFIRM

    screen_texts: list[str] = []

    yield  # confirm total
    layout = client.debug.read_layout()
    if "multiple accounts" in layout.text_content().lower():
        client.debug.press_middle()
        yield

    # fee info and account info in the menu
    for item in range(2):
        screen_texts.append(read_caesar_menu_item(client.debug, item))

    return "\n".join(screen_texts)


class InputFlowSignTxBackFromAmount(InputFlowBase):
    def input_flow_caesar(self) -> BRGeneratorType:
        yield
        layout = self.debug.read_layout()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.press_right()

        yield
        layout = self.debug.read_layout()
        assert TR.words__amount + " #1" in layout.title()
        # "Shift" + right button goes back
        self.debug.press_right_with_shift()

        yield
        layout = self.debug.read_layout()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.press_right()

        yield
        self.debug.read_layout()
        self.debug.press_right()

        yield
        self.debug.read_layout()
        self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield
        layout = self.debug.read_layout()
        assert TR.words__address in layout.title()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.swipe_up()

        yield
        layout = self.debug.read_layout()
        assert TR.words__amount in layout.title()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.swipe_down()

        yield
        layout = self.debug.read_layout()
        assert TR.words__address in layout.title()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.swipe_up()

        yield
        self.debug.read_layout()
        self.debug.swipe_up()

        yield
        self.debug.read_layout()
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield
        layout = self.debug.read_layout()
        assert TR.words__send in layout.title()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.click(self.debug.screen_buttons.ok())

        yield
        layout = self.debug.read_layout()
        assert TR.words__amount in layout.text_content()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.click(self.debug.screen_buttons.cancel())

        yield
        layout = self.debug.read_layout()
        assert TR.words__send in layout.title()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.click(self.debug.screen_buttons.ok())

        yield
        self.debug.read_layout()
        self.debug.click(self.debug.screen_buttons.ok())

        yield
        self.debug.read_layout()
        self.debug.press_yes()


class InputFlowSignTxCancelFromAmount(InputFlowBase):
    def input_flow_caesar(self) -> BRGeneratorType:
        yield  # confirm address
        self.debug.read_layout()
        self.debug.press_right()

        yield  # amount screen
        layout = self.debug.read_layout()
        assert TR.words__amount + " #1" in layout.title()
        # cancel is the last menu item
        self.debug.press_left()
        menu = self.debug.synchronize_at("SimpleChoice")
        self.debug.button_actions.navigate_to_menu_item(menu.page_count() - 1)

    def input_flow_delizia(self) -> BRGeneratorType:
        yield  # confirm address
        layout = self.debug.read_layout()
        assert TR.words__address in layout.title()
        assert TR.words__recipient + " #1" in layout.title()
        self.debug.swipe_up()

        yield  # amount screen
        layout = self.debug.read_layout()
        assert TR.words__amount in layout.title()
        assert TR.words__recipient + " #1" in layout.title()

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.button_actions.navigate_to_menu_item(0)  # click Cancel
        self.debug.synchronize_at("PromptScreen")
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield  # confirm address
        self.debug.read_layout()
        self.debug.click(self.debug.screen_buttons.ok())

        yield  # amount screen
        self.debug.read_layout()

        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.button_actions.navigate_to_menu_item(1)  # click Cancel
        self.debug.synchronize_at("TextScreen")
        self.debug.click(self.debug.screen_buttons.ok())


class InputFlowSignTxInformation(InputFlowBase):
    def assert_account_details(self, content: str) -> None:
        assert TR.words__account in content
        assert "Legacy #6" in content
        assert TR.confirm_total__fee_rate in content
        assert "71.56 sat" in content

    def input_flow_bolt(self) -> BRGeneratorType:
        content = yield from sign_tx_go_to_info_bolt(self.client)
        self.assert_account_details(content)
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        content = yield from sign_tx_go_to_info_caesar(self.client)
        print("content", content)
        self.assert_account_details(content)
        self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        content = yield from sign_tx_go_to_info_delizia(self.client)
        self.assert_account_details(content)
        self.debug.swipe_up()
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        content = yield from sign_tx_go_to_info_eckhart(self.client)
        self.assert_account_details(content)
        self.debug.press_yes()


class InputFlowSignTxInformationMixed(InputFlowBase):
    def assert_content(self, content: str) -> None:
        assert TR.words__account in content
        assert TR.bitcoin__multiple_accounts in content
        assert TR.confirm_total__fee_rate in content
        assert "18.33 sat" in content

    def input_flow_bolt(self) -> BRGeneratorType:
        # multiple accounts warning
        yield
        self.debug.press_yes()

        content = yield from sign_tx_go_to_info_bolt(self.client)
        self.assert_content(content)
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        # multiple accounts warning
        yield
        self.debug.press_yes()

        content = yield from sign_tx_go_to_info_caesar(self.client)
        self.assert_content(content)
        self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        content = yield from sign_tx_go_to_info_delizia(self.client, multi_account=True)
        self.assert_content(content)
        self.debug.swipe_up()
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        content = yield from sign_tx_go_to_info_eckhart(self.client, multi_account=True)
        self.assert_content(content)
        self.debug.press_yes()


class InputFlowSignTxInformationCancel(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        yield from sign_tx_go_to_info_bolt(self.client)
        self.debug.press_no()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield from sign_tx_go_to_info_caesar(self.client)
        # cancel from the menu
        self.debug.press_left()
        self.debug.button_actions.navigate_to_menu_item(2)

    def input_flow_delizia(self) -> BRGeneratorType:
        yield from sign_tx_go_to_info_delizia(self.client)
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.button_actions.navigate_to_menu_item(2)
        self.debug.synchronize_at("PromptScreen")
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield from sign_tx_go_to_info_eckhart(self.client)
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.button_actions.navigate_to_menu_item(2)
        self.debug.synchronize_at("TextScreen")
        self.debug.click(self.debug.screen_buttons.ok())


class InputFlowSignTxInformationReplacement(InputFlowBase):
    """Show the fee information on the modify fee screen, then sign or cancel."""

    def __init__(self, client: Client | DebugSession, cancel: bool = False):
        super().__init__(client)
        self.cancel = cancel

    def input_flow_bolt(self) -> BRGeneratorType:
        yield  # confirm txid
        self.debug.press_yes()
        yield  # confirm address
        self.debug.press_yes()
        # go back to address
        yield
        self.debug.press_no()
        # confirm address
        self.debug.press_yes()
        # confirm amount
        self.debug.press_yes()

        yield  # modify fee, show fee info
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.click(self.debug.screen_buttons.menu())
        if self.cancel:
            self.debug.press_no()
        else:
            self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield  # confirm txid
        self.debug.press_right()
        self.debug.press_right()
        yield  # modify amount - address
        self.debug.press_right()
        self.debug.press_right()
        yield  # modify amount - amount
        self.debug.press_right()
        yield  # modify fee
        if self.cancel:
            self.debug.press_left()
            self.debug.button_actions.navigate_to_menu_item(1)
        else:
            for _ in range(self.debug.read_layout().page_count()):
                self.debug.press_right()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield  # confirm txid
        self.debug.press_yes()
        yield  # confirm address
        self.debug.press_yes()
        # go back to address
        yield
        self.debug.press_no()
        # confirm address
        self.debug.press_yes()
        # confirm amount
        self.debug.press_yes()

        yield  # modify fee, show fee info (visits "Information", skips "Cancel")
        self.client.ui.visit_menu_items()
        if self.cancel:
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(1)
        else:
            self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield  # confirm txid
        self.debug.press_yes()
        yield  # confirm address
        self.debug.press_yes()
        # go back to address
        yield
        self.debug.press_no()
        # confirm address
        self.debug.click(self.debug.screen_buttons.ok())
        # confirm amount
        self.debug.click(self.debug.screen_buttons.ok())

        yield  # modify fee, show fee info (visits "Fee", skips "Cancel")
        self.client.ui.visit_menu_items()
        if self.cancel:
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.synchronize_at("VerticalMenu")
            self.debug.button_actions.navigate_to_menu_item(1)
        else:
            self.debug.press_yes()


def lock_time_input_flow_bolt(
    debug: DebugLink,
    layout_assert_func: Callable[[DebugLink, messages.ButtonRequest], None],
    double_confirm: bool = False,
) -> BRGeneratorType:
    yield  # confirm output
    debug.read_layout()
    debug.press_yes()
    yield  # confirm output
    debug.read_layout()
    debug.press_yes()

    br = yield  # confirm locktime
    layout_assert_func(debug, br)
    debug.press_yes()

    yield  # confirm transaction
    debug.press_yes()
    if double_confirm:
        yield  # confirm transaction
        debug.press_yes()


def lock_time_input_flow_caesar(
    debug: DebugLink,
    layout_assert_func: Callable[[DebugLink, messages.ButtonRequest], None],
) -> BRGeneratorType:
    yield  # confirm address
    debug.read_layout()
    debug.press_yes()
    yield  # confirm amount
    debug.read_layout()
    debug.press_yes()

    br = yield  # confirm locktime
    layout_assert_func(debug, br)
    debug.press_yes()

    yield  # confirm transaction
    debug.press_yes()


def lock_time_input_flow_delizia(
    debug: DebugLink,
    layout_assert_func: Callable[[DebugLink, messages.ButtonRequest], None],
    double_confirm: bool = False,
) -> BRGeneratorType:
    yield  # confirm output
    debug.read_layout()
    debug.swipe_up()
    yield  # confirm output
    debug.read_layout()
    debug.swipe_up()

    br = yield  # confirm locktime
    layout_assert_func(debug, br)
    debug.press_yes()

    yield  # confirm transaction
    debug.swipe_up()
    debug.press_yes()
    if double_confirm:
        yield  # confirm transaction
        debug.press_yes()


def lock_time_input_flow_eckhart(
    debug: DebugLink,
    layout_assert_func: Callable[[DebugLink, messages.ButtonRequest], None],
) -> BRGeneratorType:
    yield  # confirm output
    debug.read_layout()
    debug.click(debug.screen_buttons.ok())
    yield  # confirm output
    debug.read_layout()
    debug.click(debug.screen_buttons.ok())

    br = yield  # confirm locktime
    layout_assert_func(debug, br)
    debug.press_yes()

    yield  # confirm transaction
    debug.press_yes()


class InputFlowLockTimeBlockHeight(InputFlowBase):
    def __init__(self, client: Client | DebugSession, block_height: str):
        super().__init__(client)
        self.block_height = block_height

    def assert_func(self, debug: DebugLink, br: messages.ButtonRequest) -> None:
        layout_text = get_text_possible_pagination(debug, br)
        assert TR.bitcoin__locktime_set_to_blockheight in layout_text
        assert self.block_height in layout_text

    def input_flow_bolt(self) -> BRGeneratorType:
        yield from lock_time_input_flow_bolt(
            self.debug, self.assert_func, double_confirm=True
        )

    def input_flow_caesar(self) -> BRGeneratorType:
        yield from lock_time_input_flow_caesar(self.debug, self.assert_func)

    def input_flow_delizia(self) -> BRGeneratorType:
        yield from lock_time_input_flow_delizia(
            self.debug, self.assert_func, double_confirm=True
        )

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield from lock_time_input_flow_eckhart(self.debug, self.assert_func)


class InputFlowLockTimeDatetime(InputFlowBase):
    def __init__(self, client: Client | DebugSession, lock_time_str: str):
        super().__init__(client)
        self.lock_time_str = lock_time_str

    def assert_func(self, debug: DebugLink, br: messages.ButtonRequest) -> None:
        layout_text = get_text_possible_pagination(debug, br)
        assert TR.bitcoin__locktime_set_to in layout_text
        assert self.lock_time_str.replace(" ", "") in layout_text.replace(" ", "")

    def input_flow_bolt(self) -> BRGeneratorType:
        yield from lock_time_input_flow_bolt(self.debug, self.assert_func)

    def input_flow_caesar(self) -> BRGeneratorType:
        yield from lock_time_input_flow_caesar(self.debug, self.assert_func)

    def input_flow_delizia(self) -> BRGeneratorType:
        yield from lock_time_input_flow_delizia(self.debug, self.assert_func)

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield from lock_time_input_flow_eckhart(self.debug, self.assert_func)


class InputFlowEIP712ShowMore(InputFlowBase):
    SHOW_MORE = (143, 167)

    def __init__(self, client: Client | DebugSession):
        super().__init__(client)
        self.same_for_all_models = True

    def _confirm_show_more(self) -> None:
        """Model-specific, either clicks a screen or presses a button."""
        if self.layout_type is LayoutType.Bolt:
            self.debug.click(self.SHOW_MORE)
        elif self.layout_type is LayoutType.Caesar:
            self.debug.press_left()
            self.debug.button_actions.navigate_to_menu_item(0)
        elif self.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            self.debug.click(self.debug.screen_buttons.menu())
            self.debug.button_actions.navigate_to_menu_item(0)
        else:
            raise NotImplementedError

    def input_flow_common(self) -> BRGeneratorType:
        """Triggers show more wherever possible"""
        assert (yield).name == "confirm_address"  # confirm address
        self.debug.press_yes()

        # confirm EIP712 domain properties
        yield from swipe_if_necessary(
            self.debug, br_name="confirm_typed_value", br_code=B.Other
        )
        self.debug.press_yes()

        assert (yield).name == "should_show_struct"  # confirm message
        self._confirm_show_more()

        assert (yield).name == "should_show_struct"  # confirm message.from
        self._confirm_show_more()

        # confirm message.from properties
        for _ in range(2):
            yield from swipe_if_necessary(
                self.debug, br_name="confirm_typed_value", br_code=B.Other
            )
            self.debug.press_yes()

        assert (yield).name == "should_show_struct"  # confirm message.to
        self.debug.read_layout()
        self._confirm_show_more()

        # confirm message.to properties
        for _ in range(2):
            yield from swipe_if_necessary(
                self.debug, br_name="confirm_typed_value", br_code=B.Other
            )
            self.debug.press_yes()

        assert (yield).name == "confirm_typed_value"  # confirm message.contents
        self.debug.press_yes()

        assert (yield).name == "confirm_typed_data_final"  # confirm final hash
        self.debug.press_yes()


class InputFlowEIP712Cancel(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        """Clicks cancelling button"""
        yield  # confirm address
        self.debug.press_yes()

        yield  # confirm domain
        self.debug.press_no()


class InputFlowEthereumSignTxShowFeeInfo(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        yield from self.ETH.confirm_tx(info=True)


class InputFlowEthereumSignTxGoBackFromSummary(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        yield from self.ETH.confirm_tx(go_back_from_summary=True)


class InputFlowEthereumSignTxData(InputFlowBase):
    def __init__(self, client: Client | DebugSession, *, scroll: bool, cancel: bool):
        super().__init__(client)
        self.scroll = scroll
        self.cancel = cancel
        self.confirm_tx = self.ETH.confirm_tx()

    def input_flow_common(self) -> BRGeneratorType:
        confirm_tx = None  # will be used to confirm tx details

        # First blob confirmation layout has different semantic on those models:
        is_intro = self.client.layout_type in (LayoutType.Delizia, LayoutType.Eckhart)
        if is_intro:
            # make sure the translated string is not empty (i.e. blanked)
            assert TR.instructions__view_all_data

        while True:
            br = yield

            # first BRs are related to data confirmation
            if br.name == "confirm_data":
                assert br.pages == 1
                assert confirm_tx is None

                layout = self.debug.read_layout()
                assert layout.title().startswith(TR.ethereum__title_input_data)

                # Only intro layout contains "view all" functionality:
                if self.client.layout_type is LayoutType.Delizia:
                    # shown as the first paragraph
                    assert is_intro == (
                        TR.instructions__view_all_data in layout.text_content()
                    )
                elif self.client.layout_type is LayoutType.Eckhart:
                    # shown as a separate label
                    assert is_intro == bool(
                        layout.find_unique_object_with_key_and_value(
                            key="text", value=TR.instructions__view_all_data
                        )
                    )

                if self.scroll:
                    self._go_to_next_page(is_intro)
                    if self.cancel:
                        self.scroll = False  # stop pagination & cancel on next page
                else:
                    if self.cancel:
                        self._cancel_flow()
                    else:
                        self._confirm_all(is_intro)
                is_intro = False
                continue

            if br.name == "confirm_digest":
                content = self.debug.read_layout().text_content()
                # TODO: read and verify hash (needs keccak256)
                assert TR.ethereum__calldata_digest in content
                self.debug.press_yes()
                continue

            # data confirmation is over - confirm tx details
            if confirm_tx is None:
                confirm_tx = self.confirm_tx
                next(confirm_tx)

            confirm_tx.send(br)

    def _go_to_next_page(self, is_intro: bool):
        if self.client.layout_type is LayoutType.Caesar:
            self.debug.press_yes()  # pagination is the right button
        elif self.client.layout_type is LayoutType.Bolt or is_intro:
            self.debug.press_info()  # pagination is a special button
        elif self.client.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            self.debug.press_yes()  # pagination is a regular button
        else:
            raise RuntimeError

    def _cancel_flow(self):
        self.debug.press_no()

    def _confirm_all(self, is_intro: bool):
        if self.client.layout_type is LayoutType.Caesar:
            layout = self.debug.read_layout()
            if TR.buttons__confirm_all.lower() in layout.json_str.lower():
                self.debug.press_yes()  # confirmation is the right button
            else:
                # the right button scrolls, confirmation is in the menu
                self.debug.press_left()
                self.debug.button_actions.navigate_to_menu_item(0)
        elif self.client.layout_type is LayoutType.Bolt or is_intro:
            self.debug.press_yes()  # confirmation is a regular button
        elif self.client.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            self.debug.press_info()  # confirmation is available via menu
        else:
            raise RuntimeError


class InputFlowEthereumSignTxStaking(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        yield from self.ETH.confirm_tx_staking(info=True)


def get_mnemonic(debug: DebugLink) -> Generator[None, messages.ButtonRequest, str]:
    """Used for BIP39 or SLIP-39 1-of-1 backup."""
    # mnemonic phrases
    [mnemonic] = yield from load_N_shares(debug, n=1)
    return mnemonic


class InputFlowBip39Backup(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonic = None
        self.method = method

    def input_flow_common(self) -> BRGeneratorType:
        # mnemonic phrases and rest
        if self.method is messages.BackupMethod.Display:
            # 1. Backup intro
            # 2. Backup warning
            yield from click_through(self.debug, screens=2, code=B.ResetDevice)
            self.mnemonic = yield from get_mnemonic(self.debug)
        elif self.method is messages.BackupMethod.K1N1:
            yield from k1n1_backup_intro(self.debug)
            self.mnemonic = yield from k1n1_write_share(self.debug, card_ready=False)
            yield from k1n1_backup_done(self.debug, 1)
        else:
            raise RuntimeError


class InputFlowBip39ResetBackup(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonic = None
        self.method = method

    # NOTE: same as above, just two more YES
    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Backup your seed
        # 3. Backup intro
        # 4. Confirm warning
        yield from click_through(self.debug, screens=4, code=B.ResetDevice)

        # mnemonic phrases and rest
        self.mnemonic = yield from get_mnemonic(self.debug)

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Backup your seed
        # 3. Backup intro
        # 4. Confirm warning
        yield from click_through(self.debug, screens=4, code=B.ResetDevice)

        # mnemonic phrases and rest
        self.mnemonic = yield from get_mnemonic(self.debug)

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Wallet created
        # 3. Backup your seed
        # 4. Backup intro
        # 5. Confirm warning
        yield from click_through(self.debug, screens=5, code=B.ResetDevice)

        # mnemonic phrases and rest
        self.mnemonic = yield from get_mnemonic(self.debug)

    def input_flow_eckhart(self) -> BRGeneratorType:
        if self.method is messages.BackupMethod.Display:
            # 1. Confirm Reset
            # 2. Wallet created
            # 3. Backup your seed
            # 4. Backup intro
            # 5. Confirm warning
            yield from click_through(self.debug, screens=5, code=B.ResetDevice)

            # mnemonic phrases and rest
            self.mnemonic = yield from get_mnemonic(self.debug)
        elif self.method is messages.BackupMethod.K1N1:
            # 1. Confirm Reset
            # 2. Wallet created
            # 3. Backup your seed
            yield from click_through(self.debug, screens=3, code=B.ResetDevice)
            # 4. Backup using K1N1
            yield from k1n1_backup_intro(self.debug)
            self.mnemonic = yield from k1n1_write_share(self.debug, card_ready=False)
            yield from k1n1_backup_done(self.debug, 1)
        else:
            raise RuntimeError


class InputFlowBip39ResetPIN(InputFlowBase):
    def __init__(self, client: Client | DebugSession):
        super().__init__(client)
        self.mnemonic = None

    def input_flow_common(self) -> BRGeneratorType:
        br = yield  # Confirm Reset
        assert br.code == B.ResetDevice
        self.debug.press_yes()

        yield from self.PIN.setup_new_pin("654")

        if self.debug.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            br = yield  # Wallet created
            assert br.code == B.ResetDevice
            self.debug.press_yes()

        br = yield  # Backup your seed
        assert br.code == B.ResetDevice
        self.debug.press_yes()

        br = yield  # Confirm warning
        assert br.code == B.ResetDevice
        self.debug.press_yes()

        br = yield  # Backup intro
        assert br.code == B.ResetDevice
        self.debug.press_yes()

        # mnemonic phrases
        self.mnemonic = yield from read_and_confirm_mnemonic(self.debug)

        br = yield  # confirm recovery seed check
        assert br.code == B.Success
        self.debug.press_yes()

        br = yield  # confirm success
        assert br.code == B.Success
        self.debug.press_yes()


class InputFlowBip39ResetFailedCheck(InputFlowBase):
    def __init__(self, client: Client | DebugSession):
        super().__init__(client)
        self.mnemonic = None

    def input_flow_common(self) -> BRGeneratorType:
        screens = (
            5
            if self.debug.layout_type in (LayoutType.Delizia, LayoutType.Eckhart)
            else 4
        )
        # 1. Confirm Reset
        # 1a. (T3T1, T3W1) Walet Creation done
        # 2. Confirm backup prompt
        # 3. Backup your seed
        # 4. Confirm warning
        yield from click_through(self.debug, screens=screens, code=B.ResetDevice)

        # mnemonic phrases, wrong answer
        self.mnemonic = yield from read_and_confirm_mnemonic(
            self.debug, choose_wrong=True
        )

        br = yield  # warning screen
        assert br.code == B.ResetDevice
        self.debug.press_yes()

        # mnemonic phrases
        self.mnemonic = yield from read_and_confirm_mnemonic(self.debug)

        br = yield  # confirm recovery seed check
        assert br.code == B.Success
        self.debug.press_yes()

        br = yield  # confirm success
        assert br.code == B.Success
        self.debug.press_yes()


def load_N_shares(
    debug: DebugLink,
    n: int,
    method: messages.BackupMethod = messages.BackupMethod.Display,
) -> Generator[None, messages.ButtonRequest, list[str]]:
    mnemonics: list[str] = []

    for _ in range(n):
        if method is messages.BackupMethod.Display:
            # Phrase screen
            mnemonic = yield from read_and_confirm_mnemonic(debug)
            assert mnemonic is not None
            mnemonics.append(mnemonic)

            if n > 1 or debug.layout_type in (LayoutType.Bolt, LayoutType.Caesar):
                expected_br_name = "success_share_confirm"
                if debug.layout_type is LayoutType.Eckhart:
                    expected_br_name = "success_recovery"

                br = yield  # Confirm continue to next
                assert br.code == B.Success
                assert br.name == expected_br_name
                debug.press_yes()

        elif method is messages.BackupMethod.K1N1:
            if not mnemonics:
                yield from k1n1_backup_intro(debug)
            last = len(mnemonics) == n - 1
            mnemonics.append((yield from k1n1_write_share(debug, card_ready=not last)))
        else:
            raise RuntimeError

    if method is messages.BackupMethod.K1N1:
        yield from k1n1_backup_done(debug, n)
        return mnemonics

    yield from swipe_if_necessary(debug, B.Success, "success_backup")
    debug.press_yes()

    return mnemonics


def load_N_groups(
    debug: DebugLink,
    groups: Sequence[tuple[int, int]],
    method: messages.BackupMethod = messages.BackupMethod.Display,
) -> Generator[None, messages.ButtonRequest, list[list[str]]]:
    mnemonics: list[list[str]] = []
    expected_br_name = "success_share_confirm"
    if debug.layout_type is LayoutType.Eckhart:
        expected_br_name = "success_recovery"

    # a single group is backed up like a basic backup
    single_group = len(groups) == 1

    for _member_threshold, member_count in groups:
        group_mnemonics: list[str] = []
        for _share in range(member_count):
            if method is messages.BackupMethod.Display:
                # Phrase screen
                mnemonic = yield from read_and_confirm_mnemonic(debug)
                assert mnemonic is not None
                group_mnemonics.append(mnemonic)

                # Confirm continue to next
                yield from swipe_if_necessary(debug, B.Success, expected_br_name)
                debug.press_yes()

            elif method is messages.BackupMethod.K1N1:
                if not mnemonics and not group_mnemonics:
                    yield from k1n1_backup_intro(debug)
                last = single_group and len(group_mnemonics) == member_count - 1
                group_mnemonics.append(
                    (yield from k1n1_write_share(debug, card_ready=not last))
                )
            else:
                raise RuntimeError
        mnemonics.append(group_mnemonics)

    if method is messages.BackupMethod.K1N1 and single_group:
        yield from k1n1_backup_done(debug, groups[0][1])
        return mnemonics

    yield from swipe_if_necessary(debug, B.Success, "success_backup")
    debug.press_yes()

    return mnemonics


class InputFlowSlip39BasicBackup(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        click_info: bool,
        repeated: bool = False,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[str] = []
        self.click_info = click_info
        self.repeated = repeated
        self.method = method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        if self.repeated:
            assert (yield).name == "confirm_repeated_backup"
            self.debug.press_yes()

        assert (yield).name == "backup_intro"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_shares"
        if self.click_info:
            br = yield from click_info_button_bolt(self.debug)
            assert br.name == "slip39_shares"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_threshold"
        if self.click_info:
            br = yield from click_info_button_bolt(self.debug)
            assert br.name == "slip39_threshold"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "backup_warning"
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5)

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        if self.repeated:
            # intro confirmation screen
            yield
            self.debug.press_yes()

        yield  # 1. Backup intro
        self.debug.press_yes()
        yield  # 2. Checklist
        self.debug.press_yes()
        yield  # 2.5 Number of shares info
        self.debug.press_yes()
        yield  # 3. Number of shares (5)
        self.debug.input("5")
        yield  # 4. Checklist
        self.debug.press_yes()
        yield  # 4.5 Threshold info
        self.debug.press_yes()
        yield  # 5. Threshold (3)
        self.debug.input("3")
        yield  # 6. Checklist
        self.debug.press_yes()
        yield  # 7. Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5)

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        if self.repeated:
            # intro confirmation screen
            assert (yield).name == "confirm_repeated_backup"
            self.debug.press_yes()

        assert (yield).name == "backup_intro"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_shares"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_threshold"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "backup_warning"
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5)

    def input_flow_eckhart(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.repeated:
            # intro confirmation screen
            assert (yield).name == "confirm_repeated_backup"
            self.debug.press_yes()

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_shares"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_threshold"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5, self.method)


class InputFlowSlip39BasicResetRecovery(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[str] = []
        self.method = method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Backup your seed
        # 3. Backup intro
        # 4. Confirm warning
        # 5. shares info
        # 6. Set & Confirm number of shares
        # 7. threshold info
        # 8. Set & confirm threshold value
        # 9. Confirm show seeds
        yield from click_through(self.debug, screens=9, code=B.ResetDevice)

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5)

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        yield  # Confirm Reset
        self.debug.press_yes()
        yield  # Backup your seed
        self.debug.press_yes()
        yield  # Backup intro
        self.debug.press_yes()
        yield  # Checklist
        self.debug.press_yes()
        yield  # Number of shares info
        self.debug.press_yes()
        yield  # Number of shares (5)
        self.debug.input("5")
        yield  # Checklist
        self.debug.press_yes()
        yield  # Threshold info
        self.debug.press_yes()
        yield  # Threshold (3)
        self.debug.input("3")
        yield  # Checklist
        self.debug.press_yes()
        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5)

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Wallet Created
        # 3. Backup your seed
        # 4. Backup intro
        # 5. Set & Confirm number of shares
        # 6. threshold info
        # 7. Set & confirm threshold value
        # 8. Confirm show seeds
        # 9. Warning
        # 10. Instructions
        yield from click_through(self.debug, screens=10, code=B.ResetDevice)

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5)

    def input_flow_eckhart(self) -> BRGeneratorType:
        num_screens = {
            messages.BackupMethod.Display: 10,
            messages.BackupMethod.K1N1: 8,
        }[self.method]
        # 1. Confirm Reset
        # 2. Wallet Created
        # 3. Backup your seed
        # 4. Backup intro
        # 5. Set & Confirm number of shares
        # 6. threshold info
        # 7. Set & confirm threshold value
        # 8. Confirm show seeds
        # 9. Warning
        # 10. Instructions
        yield from click_through(self.debug, screens=num_screens, code=B.ResetDevice)

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 5, self.method)


class InputFlowSlip39CustomBackup(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        share_count: int,
        repeated: bool = False,
        backup_method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[str] = []
        self.share_count = share_count
        self.repeated = repeated
        self.backup_method = backup_method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.backup_method is messages.BackupMethod.Display
        if self.repeated:
            yield
            self.debug.press_yes()

        if self.share_count > 1:
            yield  # Checklist
            self.debug.press_yes()
        else:
            yield  # Backup intro
            self.debug.press_yes()

        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, self.share_count)

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.backup_method is messages.BackupMethod.Display
        if self.repeated:
            yield
            self.debug.press_yes()

        if self.share_count > 1:
            yield  # Checklist
            self.debug.press_yes()
        else:
            yield  # Backup intro
            self.debug.press_yes()

        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, self.share_count)

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.backup_method is messages.BackupMethod.Display
        if self.repeated:
            yield
            self.debug.press_yes()

        if self.share_count > 1:
            yield  # Checklist
            self.debug.press_yes()
        else:
            yield  # Backup intro
            self.debug.press_yes()

        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, self.share_count)

    def input_flow_eckhart(self) -> BRGeneratorType:
        if self.repeated:
            yield
            self.debug.press_yes()

        if self.backup_method is messages.BackupMethod.Display:
            if self.share_count > 1:
                yield  # Checklist
                self.debug.press_yes()
            else:
                yield  # Backup intro
                self.debug.press_yes()

            yield  # Confirm show seeds
            self.debug.press_yes()
        elif self.backup_method is not messages.BackupMethod.K1N1:
            # K1N1 skips the scheme confirmation, it was chosen in the app
            raise RuntimeError

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(
            self.debug, self.share_count, self.backup_method
        )


class InputFlowSlip39AdvancedCustomBackup(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        groups: Sequence[tuple[int, int]],
        backup_method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[list[str]] = []
        self.groups = groups
        self.backup_method = backup_method

    def input_flow_common(self) -> BRGeneratorType:
        # 1. Confirm multi-group backup parameters (K1N1 skips it for a single
        # group, the scheme was chosen in the app)
        if len(self.groups) > 1 or self.backup_method is messages.BackupMethod.Display:
            assert (yield).name in (
                "warning_shamir_backup",
                "warning_shamir_advanced_backup",
            )
            self.debug.press_yes()

        if len(self.groups) > 1:
            # 2. Confirm individual groups thresholds
            assert (yield).name == "shamir_advanced_backup_groups"
            layout = self.debug.read_layout()
            for _i in range(layout.page_count() - 1):
                self.debug.press_right()
            self.debug.press_yes()

        if self.backup_method is messages.BackupMethod.Display:
            # 3. Never make digital copies
            yield
            self.debug.press_yes()
        elif self.backup_method is not messages.BackupMethod.K1N1:
            raise RuntimeError

        # Mnemonic phrases
        self.mnemonics = yield from load_N_groups(
            self.debug, self.groups, self.backup_method
        )


def load_5_groups_5_shares(
    debug: DebugLink,
    backup_method: messages.BackupMethod = messages.BackupMethod.Display,
) -> Generator[None, messages.ButtonRequest, list[str]]:
    mnemonics: list[str] = []

    for _g in range(5):
        for _s in range(5):
            if backup_method is messages.BackupMethod.Display:
                # Phrase screen
                mnemonic = yield from read_and_confirm_mnemonic(debug)
                assert mnemonic is not None
            elif backup_method is messages.BackupMethod.K1N1:
                if not mnemonics:
                    yield from k1n1_backup_intro(debug)
                mnemonic = yield from k1n1_write_share(debug)
            else:
                raise RuntimeError
            mnemonics.append(mnemonic)
            if backup_method is messages.BackupMethod.Display:
                # Confirm continue to next
                yield from swipe_if_necessary(debug, B.Success)
                debug.press_yes()

    return mnemonics


class InputFlowSlip39AdvancedBackup(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        click_info: bool,
        backup_method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[str] = []
        self.click_info = click_info
        self.backup_method = backup_method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.backup_method is messages.BackupMethod.Display
        assert (yield).name == "backup_intro"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_groups"
        if self.click_info:
            br = yield from click_info_button_bolt(self.debug)
            assert br.name == "slip39_groups"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_group_threshold"
        if self.click_info:
            br = yield from click_info_button_bolt(self.debug)
            assert br.name == "slip39_group_threshold"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        for _ in range(5):  # for each of 5 groups
            assert (yield).name == "slip39_shares"
            if self.click_info:
                br = yield from click_info_button_bolt(self.debug)
                assert br.name == "slip39_shares"
            self.debug.press_yes()
            assert (yield).name == "slip39_threshold"
            if self.click_info:
                br = yield from click_info_button_bolt(self.debug)
                assert br.name == "slip39_threshold"
            self.debug.press_yes()
        assert (yield).name == "backup_warning"
        self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(self.debug)

        br = yield  # Confirm backup
        assert br.code == B.Success
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.backup_method is messages.BackupMethod.Display
        yield  # 1. Backup intro
        self.debug.press_yes()
        yield  # 2. Checklist
        self.debug.press_yes()
        yield  # 3. Set and confirm group count
        self.debug.input("5")
        yield  # 4. Checklist
        self.debug.press_yes()
        yield  # 5. Set and confirm group threshold
        self.debug.input("3")
        yield  # 6. Checklist
        self.debug.press_yes()
        for _ in range(5):  # for each of 5 groups
            yield  # Number of shares info
            self.debug.press_yes()
            yield  # Number of shares (5)
            self.debug.input("5")
            yield  # Threshold info
            self.debug.press_yes()
            yield  # Threshold (3)
            self.debug.input("3")
        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(
            self.debug, self.backup_method
        )

        br = yield  # Confirm backup
        assert br.code == B.Success
        self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.backup_method is messages.BackupMethod.Display
        assert (yield).name == "backup_intro"
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_groups"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_group_threshold"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        for _i in range(5):  # for each of 5 groups
            assert (yield).name == "slip39_shares"
            if self.click_info:
                click_info_button_delizia_eckhart(self.debug)
            self.debug.press_yes()
            assert (yield).name == "slip39_threshold"
            if self.click_info:
                click_info_button_delizia_eckhart(self.debug)
            self.debug.press_yes()
        assert (yield).name == "backup_warning"
        self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(self.debug)

        br = yield  # Confirm backup
        assert br.code == B.Success
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        if self.backup_method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_groups"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        assert (yield).name == "slip39_group_threshold"
        if self.click_info:
            click_info_button_delizia_eckhart(self.debug)
        self.debug.press_yes()
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()
        for _i in range(5):  # for each of 5 groups
            assert (yield).name == "slip39_shares"
            if self.click_info:
                click_info_button_delizia_eckhart(self.debug)
            self.debug.press_yes()
            assert (yield).name == "slip39_threshold"
            if self.click_info:
                click_info_button_delizia_eckhart(self.debug)
            self.debug.press_yes()
        if self.backup_method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(
            self.debug, self.backup_method
        )

        br = yield  # Confirm backup
        assert br.code == B.Success
        self.debug.press_yes()


class InputFlowSlip39BasicBackupBackNavigation(InputFlowBase):
    """Going back and forth in the SLIP39 basic backup creation, changing the
    number of shares and the threshold."""

    def __init__(
        self,
        client: Client | DebugSession,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[str] = []
        self.method = method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        # checklist: set number of shares (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of shares prompt: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set threshold -- go back via the up arrow
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.cancel())

        # number of shares prompt: the previously entered value is preselected
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set threshold
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # threshold prompt: increase the default 2 to 3
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: write down the shares -- go back via the up arrow
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.cancel())

        # threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: write down the shares
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 3, self.method)

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display

        yield  # Backup intro
        self.debug.press_yes()

        # checklist: set number of shares (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of shares info
        assert (yield).name == "slip39_shares"
        self.debug.press_yes()

        # number of shares carousel: navigate to the BACK item and select it
        assert (yield).name == "slip39_shares"
        for _ in range(5):  # initial value 5 -> 5 items to the left
            self.debug.press_left()
        self.debug.press_middle()

        # checklist: set number of shares
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of shares info
        assert (yield).name == "slip39_shares"
        self.debug.press_yes()

        # number of shares carousel: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        self.debug.press_left()
        self.debug.press_left()
        self.debug.press_middle()

        # checklist: set threshold
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # threshold info
        assert (yield).name == "slip39_prompt_threshold"
        self.debug.press_yes()

        # threshold carousel: change the default 2 to 3
        assert (yield).name == "slip39_threshold"
        self.debug.press_right()
        self.debug.press_middle()

        # checklist: write down the shares -- go back via the up arrow
        assert (yield).name == "slip39_checklist"
        self.debug.press_left()

        # threshold info
        assert (yield).name == "slip39_prompt_threshold"
        self.debug.press_yes()

        # threshold carousel: the previously entered 3 is preselected
        assert (yield).name == "slip39_threshold"
        self.debug.press_middle()

        # checklist: write down the shares
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 3, self.method)

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        # checklist: set number of shares (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        # number of shares prompt: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set threshold -- go back via the "Go back" menu item
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" in layout.all_components()
        self.debug.button_actions.navigate_to_menu_item(0)

        # number of shares prompt: the previously entered value is preselected
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set threshold
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        # threshold prompt: increase the default 2 to 3, then go back via the
        # "Go back" menu item
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" in layout.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)

        # checklist: set threshold
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        # threshold prompt: the default 2 is shown again, increase it to 3
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: write down the shares -- go back via the "Go back" menu
        # item
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" in layout.all_components()
        self.debug.button_actions.navigate_to_menu_item(0)

        # threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: write down the shares
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 3, self.method)

    def input_flow_eckhart(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        # checklist: set number of shares (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of shares prompt: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set threshold -- go back from here
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.cancel())

        # number of shares prompt: the previously entered value is preselected
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set threshold
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # threshold prompt: increase the default 2 to 3
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: write down the shares -- go back from here
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.cancel())

        # threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: write down the shares
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases
        self.mnemonics = yield from load_N_shares(self.debug, 3, self.method)


class InputFlowSlip39AdvancedBackupBackNavigation(InputFlowBase):
    """Going back and forth in the SLIP39 advanced backup creation, changing
    the group parameters. Only for Eckhart, which supports going back in this
    flow."""

    def __init__(
        self,
        client: Client | DebugSession,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonics: list[list[str]] = []
        self.method = method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        # checklist: set number of groups (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of groups prompt: change the default 5 to 2
        assert (yield).name == "slip39_groups"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set group threshold
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # group threshold prompt: keep the default 2
        assert (yield).name == "slip39_group_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set sizes and thresholds of the groups
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # group 1 shares prompt: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # group 1 threshold prompt: keep the default 2
        assert (yield).name == "slip39_threshold"
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 shares prompt: keep the default 5 -- go back via the up arrow
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.cancel())

        # group 1 threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 shares prompt: keep the default 5
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 threshold prompt: change the default 3 to 4 -- go back
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.cancel())

        # group 2 shares prompt: the previously entered value is preselected
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 threshold prompt: the default 3 is shown again -- keep it
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        # 2 groups: 2-of-3 and 3-of-5
        self.mnemonics = yield from load_N_groups(
            self.debug, [(2, 3), (3, 5)], self.method
        )

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display

        yield  # Backup intro
        self.debug.press_yes()

        # checklist: set number of groups (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of groups carousel: change the default 5 to 2
        assert (yield).name == "slip39_groups"
        for _ in range(3):  # 5 -> 2
            self.debug.press_left()
        self.debug.press_middle()

        # checklist: set group threshold
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # group threshold carousel: keep the default 2
        assert (yield).name == "slip39_group_threshold"
        self.debug.press_middle()

        # checklist: set sizes and thresholds of the groups
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # group 1 shares info
        assert (yield).name == "slip39_shares"
        self.debug.press_yes()

        # group 1 shares carousel: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        self.debug.press_left()
        self.debug.press_left()
        self.debug.press_middle()

        # group 1 threshold info
        assert (yield).name == "slip39_prompt_threshold"
        self.debug.press_yes()

        # group 1 threshold carousel: keep the default 2
        assert (yield).name == "slip39_threshold"
        self.debug.press_middle()

        # group 2 shares info
        assert (yield).name == "slip39_shares"
        self.debug.press_yes()

        # group 2 shares carousel: navigate to the BACK item and select it
        assert (yield).name == "slip39_shares"
        for _ in range(5):  # initial value 5 -> 5 items to the left
            self.debug.press_left()
        self.debug.press_middle()

        # group 1 threshold info (again, after going back)
        assert (yield).name == "slip39_prompt_threshold"
        self.debug.press_yes()

        # group 1 threshold carousel: the previously entered 2 is preselected
        assert (yield).name == "slip39_threshold"
        self.debug.press_middle()

        # group 2 shares info
        assert (yield).name == "slip39_shares"
        self.debug.press_yes()

        # group 2 shares carousel: keep the default 5
        assert (yield).name == "slip39_shares"
        self.debug.press_middle()

        # group 2 threshold info
        assert (yield).name == "slip39_prompt_threshold"
        self.debug.press_yes()

        # group 2 threshold carousel: change the default 3 to 4, then navigate
        # to the BACK item and select it
        assert (yield).name == "slip39_threshold"
        self.debug.press_right()  # 3 -> 4
        for _ in range(3):  # 4 is the third item -> 3 items to the left
            self.debug.press_left()
        self.debug.press_middle()

        # group 2 shares info
        assert (yield).name == "slip39_shares"
        self.debug.press_yes()

        # group 2 shares carousel: the previously entered 5 is preselected
        assert (yield).name == "slip39_shares"
        self.debug.press_middle()

        # group 2 threshold info
        assert (yield).name == "slip39_prompt_threshold"
        self.debug.press_yes()

        # group 2 threshold carousel: the default 3 is shown again -- keep it
        assert (yield).name == "slip39_threshold"
        self.debug.press_middle()

        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        # 2 groups: 2-of-3 and 3-of-5
        self.mnemonics = yield from load_N_groups(
            self.debug, [(2, 3), (3, 5)], self.method
        )

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        # checklist: set number of groups (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        # number of groups prompt: change the default 5 to 2
        assert (yield).name == "slip39_groups"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set group threshold
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        # group threshold prompt: keep the default 2
        assert (yield).name == "slip39_group_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set sizes and thresholds of the groups -- go back via the
        # "Go back" menu item
        assert (yield).name == "slip39_checklist"
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" in layout.all_components()
        self.debug.button_actions.navigate_to_menu_item(0)

        # group threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_group_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set sizes and thresholds of the groups
        assert (yield).name == "slip39_checklist"
        self.debug.swipe_up()

        # group 1 shares prompt: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # group 1 threshold prompt: keep the default 2
        assert (yield).name == "slip39_threshold"
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 shares prompt: keep the default 5 -- go back via the
        # "Go back" menu item
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" in layout.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)

        # group 1 threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 shares prompt: keep the default 5
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 threshold prompt: change the default 3 to 4, then go back
        # via the "Go back" menu item
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.menu())
        layout = self.debug.read_layout()
        assert "ScrolledVerticalMenu" in layout.all_components()
        self.debug.button_actions.navigate_to_menu_item(1)

        # group 2 shares prompt: the previously entered value is preselected
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 threshold prompt: the default 3 is shown again -- keep it
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        # 2 groups: 2-of-3 and 3-of-5
        self.mnemonics = yield from load_N_groups(
            self.debug, [(2, 3), (3, 5)], self.method
        )

    def input_flow_eckhart(self) -> BRGeneratorType:
        assert self.method in (
            messages.BackupMethod.Display,
            messages.BackupMethod.K1N1,
        )
        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_intro"
            self.debug.press_yes()

        # checklist: set number of groups (no going back from the first step)
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # number of groups prompt: change the default 5 to 2
        assert (yield).name == "slip39_groups"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set group threshold
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # group threshold prompt: keep the default 2
        assert (yield).name == "slip39_group_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # checklist: set sizes and thresholds of the groups
        assert (yield).name == "slip39_checklist"
        self.debug.press_yes()

        # group 1 shares prompt: change the default 5 to 3
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.number_input_minus())
        self.debug.click(self.debug.screen_buttons.ok())

        # group 1 threshold prompt: keep the default 2
        assert (yield).name == "slip39_threshold"
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 shares prompt: keep the default 5 -- go back from here
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.cancel())

        # group 1 threshold prompt: the previously entered value is preselected
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 2
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 shares prompt: keep the default 5
        assert (yield).name == "slip39_shares"
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 threshold prompt: change the default 3 to 4 -- go back
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.number_input_plus())
        self.debug.click(self.debug.screen_buttons.cancel())

        # group 2 shares prompt: the previously entered value is preselected
        assert (yield).name == "slip39_shares"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 5
        self.debug.click(self.debug.screen_buttons.ok())

        # group 2 threshold prompt: the default 3 is shown again -- keep it
        assert (yield).name == "slip39_threshold"
        layout = self.debug.read_layout()
        assert layout.find_unique_value_by_key("value", None, only_type=int) == 3
        self.debug.click(self.debug.screen_buttons.ok())

        if self.method is messages.BackupMethod.Display:
            assert (yield).name == "backup_warning"
            self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        # 2 groups: 2-of-3 and 3-of-5
        self.mnemonics = yield from load_N_groups(
            self.debug, [(2, 3), (3, 5)], self.method
        )


class InputFlowSlip39AdvancedResetRecovery(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        click_info: bool,
        method: messages.BackupMethod,
    ):
        super().__init__(client)
        self.mnemonics: list[str] = []
        self.click_info = click_info
        self.method = method

    def input_flow_bolt(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Backup your seed
        # 3. Backup intro
        # 4. Confirm warning
        # 5. shares info
        # 6. Set & Confirm number of groups
        # 7. threshold info
        # 8. Set & confirm group threshold value
        # 9-18: for each of 5 groups:
        #   1. Set & Confirm number of shares
        #   2. Set & confirm share threshold value
        # 19. Confirm show seeds
        yield from click_through(self.debug, screens=19, code=B.ResetDevice)

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(self.debug)

        br = yield  # safety warning
        assert br.code == B.Success
        self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        yield  # Wallet backup
        self.debug.press_yes()
        yield  # Wallet creation
        self.debug.press_yes()
        yield  # Backup intro
        self.debug.press_yes()
        yield  # Checklist
        self.debug.press_yes()
        yield  # Set and confirm group count
        self.debug.input("5")
        yield  # Checklist
        self.debug.press_yes()
        yield  # Set and confirm group threshold
        self.debug.input("3")
        yield  # Checklist
        self.debug.press_yes()
        for _ in range(5):  # for each of 5 groups
            yield  # Number of shares info
            self.debug.press_yes()
            yield  # Number of shares (5)
            self.debug.input("5")
            yield  # Threshold info
            self.debug.press_yes()
            yield  # Threshold (3)
            self.debug.input("3")
        yield  # Confirm show seeds
        self.debug.press_yes()

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(self.debug)

        br = yield  # safety warning
        assert br.code == B.Success
        self.debug.press_yes()

    def input_flow_delizia(self) -> BRGeneratorType:
        assert self.method is messages.BackupMethod.Display
        # 1. Confirm Reset
        # 2. Wallet Created
        # 3. Prompt Backup
        # 4. Backup intro
        # 5. Confirm warning
        # 6. shares info
        # 7. Set & Confirm number of groups
        # 8. threshold info
        # 9. Set & confirm group threshold value
        # 10-19: for each of 5 groups:
        #   1. Set & Confirm number of shares
        #   2. Set & confirm share threshold value
        # 20. Confirm show seeds
        yield from click_through(self.debug, screens=20, code=B.ResetDevice)

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(self.debug)

        br = yield  # safety warning
        assert br.code == B.Success
        self.debug.press_yes()

    def input_flow_eckhart(self) -> BRGeneratorType:
        # 1. Confirm Reset
        # 2. Wallet Created
        # 3. Prompt Backup
        # 4. Backup intro
        # 5. Confirm warning (only for BackupMethod.Display)
        # 6. shares info
        # 7. Set & Confirm number of groups
        # 8. threshold info
        # 9. Set & confirm group threshold value
        # 10-19: for each of 5 groups:
        #   1. Set & Confirm number of shares
        #   2. Set & confirm share threshold value
        # 20. Confirm show seeds (only for BackupMethod.Display)
        screens = {
            messages.BackupMethod.Display: 20,
            messages.BackupMethod.K1N1: 18,
        }[self.method]
        yield from click_through(self.debug, screens=screens, code=B.ResetDevice)

        # Mnemonic phrases - show & confirm shares for all groups
        self.mnemonics = yield from load_5_groups_5_shares(self.debug, self.method)

        br = yield  # safety warning
        assert br.code == B.Success
        self.debug.press_yes()


class InputFlowBip39RecoveryDryRun(InputFlowBase):
    def __init__(
        self, client: Client | DebugSession, mnemonic: list[str], mismatch: bool = False
    ):
        super().__init__(client)
        self.mnemonic = mnemonic
        self.mismatch = mismatch

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_dry_run()
        yield from self.REC.setup_bip39_recovery(len(self.mnemonic))
        yield from self.REC.input_mnemonic(self.mnemonic)
        if self.mismatch:
            yield from self.REC.warning_bip39_dryrun_mismatch()
        else:
            yield from self.REC.success_bip39_dry_run_valid()


class InputFlowBip39RecoveryDryRunInvalid(InputFlowBase):
    def __init__(self, session: DebugSession):
        super().__init__(session)
        self.invalid_mnemonic = ["stick"] * 12
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_dry_run()
        yield from self.REC.setup_bip39_recovery(len(self.invalid_mnemonic))
        yield from self.REC.input_mnemonic(self.invalid_mnemonic)
        yield from self.REC.warning_invalid_recovery_seed()

        yield
        self.session.cancel()


class InputFlowBip39Recovery(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        mnemonic: list[str],
        pin: str | None = None,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.mnemonic = mnemonic
        self.pin = pin
        self.method = method

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.pin is not None:
            yield from self.PIN.setup_new_pin(self.pin)
        if self.method is messages.BackupMethod.Display:
            yield from self.REC.setup_bip39_recovery(len(self.mnemonic))
        yield from self.REC.input_mnemonic(self.mnemonic, self.method)
        yield from self.REC.success_wallet_recovered(self.method)


class InputFlowSlip39AdvancedRecoveryDryRun(InputFlowBase):
    def __init__(
        self, client: Client | DebugSession, shares: list[str], mismatch: bool = False
    ):
        super().__init__(client)
        self.shares = shares
        self.mismatch = mismatch
        self.word_count = len(shares[0].split(" "))

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_dry_run()
        yield from self.REC.setup_slip39_recovery(self.word_count)
        yield from self.REC.input_all_slip39_shares(self.shares, has_groups=True)
        if self.mismatch:
            yield from self.REC.warning_slip39_dryrun_mismatch()
        else:
            yield from self.REC.success_slip39_dryrun_valid()


class InputFlowSlip39AdvancedRecovery(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        shares: list[str],
        click_info: bool,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.shares = shares
        self.click_info = click_info
        self.word_count = len(shares[0].split(" "))
        self.method = method

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.method is messages.BackupMethod.Display:
            yield from self.REC.setup_slip39_recovery(self.word_count)
        yield from self.REC.input_all_slip39_shares(
            self.shares, has_groups=True, click_info=self.click_info, method=self.method
        )
        yield from self.REC.success_wallet_recovered(self.method)


class InputFlowSlip39AdvancedRecoveryAbort(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(20)
        yield from self.REC.abort_recovery(True)


class InputFlowSlip39AdvancedRecoveryNoAbort(InputFlowBase):
    def __init__(self, client: Client | DebugSession, shares: list[str]):
        super().__init__(client)
        self.shares = shares
        self.word_count = len(shares[0].split(" "))

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(self.word_count)
            yield from self.REC.abort_recovery(False)
        else:
            yield from self.REC.abort_recovery(False)
            yield from self.REC.recovery_homescreen_caesar()
            yield from self.REC.input_number_of_words(self.word_count)
        yield from self.REC.enter_any_share()
        yield from self.REC.input_all_slip39_shares(self.shares, has_groups=True)
        yield from self.REC.success_wallet_recovered()


class InputFlowSlip39AdvancedRecoveryThresholdReached(InputFlowBase):
    def __init__(
        self,
        session: DebugSession,
        first_share: list[str],
        second_share: list[str],
    ):
        super().__init__(session)
        self.first_share = first_share
        self.second_share = second_share
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.setup_slip39_recovery(len(self.first_share))
        yield from self.REC.input_mnemonic(self.first_share)
        yield from self.REC.success_share_group_entered()
        yield from self.REC.success_more_shares_needed()
        yield from self.REC.input_mnemonic(self.second_share)
        yield from self.REC.warning_group_threshold_reached()

        yield
        self.session.cancel()


class InputFlowSlip39AdvancedRecoveryShareAlreadyEntered(InputFlowBase):
    def __init__(
        self,
        session: DebugSession,
        first_share: list[str],
        second_share: list[str],
    ):
        super().__init__(session)
        self.first_share = first_share
        self.second_share = second_share
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.setup_slip39_recovery(len(self.first_share))
        yield from self.REC.input_mnemonic(self.first_share)
        yield from self.REC.success_share_group_entered()
        yield from self.REC.success_more_shares_needed()
        yield from self.REC.input_mnemonic(self.second_share)
        yield from self.REC.warning_share_already_entered()

        yield
        self.session.cancel()


class InputFlowSlip39BasicRecoveryDryRun(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        shares: list[str],
        mismatch: bool = False,
        unlock_repeated_backup: bool = False,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.shares = shares
        self.mismatch = mismatch
        self.unlock_repeated_backup = unlock_repeated_backup
        self.method = method
        if method is messages.BackupMethod.Display:
            self.word_count = len(shares[0].split(" "))
        else:
            self.word_count = None

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_dry_run()
        if self.word_count is not None:
            if self.unlock_repeated_backup:
                yield from self.REC.setup_repeated_backup_recovery(self.word_count)
            else:
                yield from self.REC.setup_slip39_recovery(self.word_count)
        yield from self.REC.input_all_slip39_shares(
            self.shares, method=self.method, dry_run=not self.unlock_repeated_backup
        )
        if self.mismatch:
            yield from self.REC.warning_slip39_dryrun_mismatch()
        elif not self.unlock_repeated_backup:
            yield from self.REC.success_slip39_dryrun_valid(self.method)


class InputFlowSlip39BasicRecovery(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        shares: Sequence[str],
        pin: str | None = None,
        method: messages.BackupMethod = messages.BackupMethod.Display,
    ):
        super().__init__(client)
        self.shares = shares
        self.pin = pin
        self.method = method
        if self.method is messages.BackupMethod.Display:
            self.word_count = len(shares[0].split(" "))
        else:
            self.word_count = None

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.pin is not None:
            yield from self.PIN.setup_new_pin(self.pin)
        if self.word_count is not None:
            yield from self.REC.setup_slip39_recovery(self.word_count)

        yield from self.REC.input_all_slip39_shares(self.shares, method=self.method)
        yield from self.REC.success_wallet_recovered(self.method)


class InputFlowSlip39BasicRecoveryAbortOnNumberOfWords(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(None)


class InputFlowSlip39BasicRecoveryAbort(InputFlowBase):
    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(20)
        yield from self.REC.abort_recovery(True)


class InputFlowSlip39BasicRecoveryAbortBetweenShares(InputFlowBase):
    def __init__(self, client: Client | DebugSession, shares: list[str]):
        super().__init__(client)
        self.first_share = shares[0].split(" ")
        self.word_count = len(self.first_share)

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(20)
        else:
            yield from self.REC.recovery_homescreen_caesar()
            yield from self.REC.input_number_of_words(self.word_count)

        yield from self.REC.enter_any_share()
        yield from self.REC.input_mnemonic(self.first_share)
        yield from self.REC.abort_recovery_between_shares()


class InputFlowSlip39BasicRecoveryAbortOnMnemonic(InputFlowBase):
    def __init__(
        self, client: Client | DebugSession, shares: list[str], cancel_first: bool
    ):
        super().__init__(client)
        self.first_share = shares[0].split(" ")
        self.word_count = len(self.first_share)
        self.cancel_first = cancel_first

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.input_number_of_words(20)
        yield from self.REC.enter_any_share()
        if not self.cancel_first:
            yield from self.REC.input_mnemonic(self.first_share)
            yield from self.REC.success_more_shares_needed()
        yield from self.REC.go_back_from_mnemonic_first_word()

        if self.cancel_first:
            yield from self.REC.abort_recovery_select_number_of_words()
        else:
            yield from self.REC.abort_recovery_between_shares()


class InputFlowSlip39BasicRecoveryShareInfoBetweenShares(InputFlowBase):
    def __init__(self, session: DebugSession, shares: list[str]):
        super().__init__(session)
        self.first_share = shares[0].split(" ")
        self.word_count = len(self.first_share)
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(20)
        else:
            yield from self.REC.recovery_homescreen_caesar()
            yield from self.REC.input_number_of_words(self.word_count)

        yield from self.REC.enter_any_share()
        yield from self.REC.input_mnemonic(self.first_share)
        yield from self.REC.share_info_between_shares()

        yield
        self.session.cancel()


class InputFlowSlip39BasicRecoveryNoAbort(InputFlowBase):
    def __init__(self, client: Client | DebugSession, shares: list[str]):
        super().__init__(client)
        self.shares = shares
        self.word_count = len(shares[0].split(" "))

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()

        if self.layout_type in (
            LayoutType.Bolt,
            LayoutType.Delizia,
            LayoutType.Eckhart,
        ):
            yield from self.REC.input_number_of_words(self.word_count)
            yield from self.REC.abort_recovery(False)
        else:
            yield from self.REC.abort_recovery(False)
            yield from self.REC.recovery_homescreen_caesar()
            yield from self.REC.input_number_of_words(self.word_count)

        yield from self.REC.enter_any_share()
        yield from self.REC.input_all_slip39_shares(self.shares)
        yield from self.REC.success_wallet_recovered()


class InputFlowSlip39BasicRecoveryInvalidFirstShare(InputFlowBase):
    def __init__(self, session: DebugSession):
        super().__init__(session)
        self.first_invalid = ["slush"] * 20
        self.second_invalid = ["slush"] * 33
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.setup_slip39_recovery(len(self.first_invalid))
        yield from self.REC.input_mnemonic(self.first_invalid)
        yield from self.REC.warning_invalid_recovery_share()
        yield from self.REC.setup_slip39_recovery(len(self.second_invalid))
        yield from self.REC.input_mnemonic(self.second_invalid)
        yield from self.REC.warning_invalid_recovery_share()

        yield
        self.session.cancel()


class InputFlowSlip39BasicRecoveryInvalidSecondShare(InputFlowBase):
    def __init__(self, session: DebugSession, shares: list[str]):
        super().__init__(session)
        self.shares = shares
        self.first_share = shares[0].split(" ")
        self.invalid_share = self.first_share[:3] + ["slush"] * 17
        self.second_share = shares[1].split(" ")
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.setup_slip39_recovery(len(self.first_share))
        yield from self.REC.input_mnemonic(self.first_share)
        yield from self.REC.success_more_shares_needed(2)
        yield from self.REC.input_mnemonic(self.invalid_share)
        yield from self.REC.warning_invalid_recovery_share()
        yield from self.REC.input_mnemonic(self.second_share)
        yield from self.REC.success_more_shares_needed(1)

        yield
        self.session.cancel()


class InputFlowSlip39BasicRecoveryWrongNthWord(InputFlowBase):
    def __init__(self, session: DebugSession, share: list[str], nth_word: int):
        super().__init__(session)
        self.share = share
        self.nth_word = nth_word
        # Invalid share - just enough words to trigger the warning
        self.modified_share = share[:nth_word] + [self.share[-1]]
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.setup_slip39_recovery(len(self.share))
        yield from self.REC.input_mnemonic(self.share)
        yield from self.REC.success_more_shares_needed()
        yield from self.REC.input_mnemonic(self.modified_share)
        yield from self.REC.warning_share_from_another_shamir()

        yield
        self.session.cancel()


class InputFlowSlip39BasicRecoverySameShare(InputFlowBase):
    def __init__(self, session: DebugSession, share: list[str]):
        super().__init__(session)
        self.share = share
        # Second duplicate share - only 4 words are needed to verify it
        self.duplicate_share = self.share[:4]
        self.session = session

    def input_flow_common(self) -> BRGeneratorType:
        yield from self.REC.confirm_recovery()
        yield from self.REC.setup_slip39_recovery(len(self.share))
        yield from self.REC.input_mnemonic(self.share)
        yield from self.REC.success_more_shares_needed()
        yield from self.REC.input_mnemonic(self.duplicate_share)
        yield from self.REC.warning_share_already_entered()

        yield
        self.session.cancel()


class InputFlowResetSkipBackup(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        yield from self.BAK.confirm_new_wallet()
        yield  # Skip Backup
        assert TR.backup__new_wallet_successfully_created in self.text_content()
        self.debug.press_no()
        yield  # Confirm skip backup
        assert TR.backup__want_to_skip in self.text_content()
        self.debug.press_no()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield from self.BAK.confirm_new_wallet()
        yield  # Skip Backup
        assert TR.backup__new_wallet_created in self.text_content()
        assert self.debug.read_layout().title() == TR.words__title_success
        # second page and back with "Shift"
        self.debug.press_right()
        layout = self.debug.read_layout()
        assert layout.title() == TR.reset__recovery_wallet_backup_title
        assert TR.backup__recover_anytime in layout.text_content()
        self.debug.press_right_with_shift()
        layout = self.debug.read_layout()
        assert layout.title() == TR.words__title_success
        assert TR.backup__new_wallet_created in layout.text_content()
        # skip from the menu
        self.debug.press_left()
        self.debug.button_actions.navigate_to_menu_item(0)
        yield  # Confirm skip backup
        assert TR.backup__want_to_skip in self.text_content()
        self.debug.press_no()

    def input_flow_delizia(self) -> BRGeneratorType:
        yield from self.BAK.confirm_new_wallet()
        yield  # Skip Backup
        assert TR.backup__new_wallet_created in self.text_content()
        self.debug.swipe_up()
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.swipe_up()
        self.debug.synchronize_at("PromptScreen")
        self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        yield from self.BAK.confirm_new_wallet()
        yield  # Skip Backup
        assert TR.backup__new_wallet_created in self.text_content()
        self.debug.press_yes()
        yield
        self.debug.click(self.debug.screen_buttons.menu())
        self.debug.synchronize_at("VerticalMenu")
        self.debug.button_actions.navigate_to_menu_item(0)
        self.debug.press_no()


class InputFlowConfirmAllWarnings(InputFlowBase):
    def __init__(
        self,
        client: Client | DebugSession,
        on_page: Callable[[LayoutContent], None] | None = None,
        visit_menu: Callable[[LayoutContent], bool] | None = None,
    ) -> None:
        """`visit_menu` decides on which screens with a menu the menu is visited
        (default: all of them)."""
        super().__init__(client)
        self.on_page = on_page
        self.visit_menu = visit_menu

    def input_flow_bolt(self) -> BRGeneratorType:
        return self.client.ui.default_input_flow(
            on_page=self.on_page, visit_menu=self.visit_menu
        )

    def input_flow_caesar(self) -> BRGeneratorType:
        return self.client.ui.default_input_flow(
            on_page=self.on_page, visit_menu=self.visit_menu
        )

    def input_flow_delizia(self) -> BRGeneratorType:
        br = yield
        while True:
            # Paginating (going as further as possible) and pressing Yes
            if br.pages is not None:
                for _ in range(br.pages - 1):
                    layout = self.client.ui.visit_menu_items(visit_menu=self.visit_menu)
                    if self.on_page is not None:
                        self.on_page(layout)
                    self.debug.swipe_up()

            layout = self.client.ui.visit_menu_items(visit_menu=self.visit_menu)

            if self.on_page is not None:
                self.on_page(layout)

            text = layout.footer().lower()
            # hi priority warning
            hi_prio = (
                TR.buttons__cancel_and_exit,
                TR.buttons__cancel_sign,
            )
            if any(needle.lower() in text for needle in hi_prio):
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.synchronize_at("VerticalMenu")
                self.debug.button_actions.navigate_to_menu_item(1)
            elif "PromptScreen" in layout.all_components():
                self.debug.press_yes()
            elif "SwipeContent" in layout.all_components():
                self.debug.swipe_up()
            else:
                self.debug.press_yes()
            br = yield

    def input_flow_eckhart(self) -> BRGeneratorType:
        br = yield
        while True:
            # Paginating (going as further as possible) and pressing Yes
            if br.pages is not None:
                for _ in range(br.pages - 1):
                    layout = self.client.ui.visit_menu_items(visit_menu=self.visit_menu)
                    if self.on_page is not None:
                        self.on_page(layout)
                    self.debug.click(self.debug.screen_buttons.ok())

            layout = self.client.ui.visit_menu_items(visit_menu=self.visit_menu)

            if self.on_page is not None:
                self.on_page(layout)

            text = layout.action_bar().lower()
            # hi priority warning
            hi_prio = (
                TR.buttons__cancel_and_exit,
                TR.buttons__cancel_sign,
            )
            if any(needle.lower() in text for needle in hi_prio):
                self.debug.click(self.debug.screen_buttons.menu())
                self.debug.synchronize_at("VerticalMenu")
                self.debug.button_actions.navigate_to_menu_item(1)
            else:
                self.debug.click(self.debug.screen_buttons.ok())
            br = yield


class InputFlowFidoConfirm(InputFlowBase):
    def __init__(self, client: Client | DebugSession, cancel: bool = False):
        super().__init__(client)
        self.cancel = cancel

    def input_flow_bolt(self) -> BRGeneratorType:
        while True:
            yield
            self.debug.press_yes()

    def input_flow_caesar(self) -> BRGeneratorType:
        yield from self.input_flow_bolt()

    def input_flow_delizia(self) -> BRGeneratorType:
        while True:
            yield
            self.debug.swipe_up()
            self.debug.click(self.debug.screen_buttons.tap_to_confirm())

    def input_flow_eckhart(self) -> BRGeneratorType:
        while True:
            yield
            self.debug.press_yes()


class InputFlowSetBrightness(InputFlowBase):
    def input_flow_bolt(self):
        return self.client.ui.default_input_flow()

    def input_flow_delizia(self):
        return self.client.ui.default_input_flow()

    def input_flow_eckhart(self):
        yield
        self.debug.click(self.debug.screen_buttons.menu())


class InputFlowCancelBrightness(InputFlowBase):
    def input_flow_bolt(self) -> BRGeneratorType:
        yield
        self.debug.click(self.debug.screen_buttons.cancel())

    def input_flow_delizia(self):
        yield
        self.debug.click(self.debug.screen_buttons.menu())


# InputFlow adaptors


def normal(_session: Session, flow: Callable[[], BRGeneratorType]) -> BRGeneratorType:
    return flow()


def try_to_cancel(skip_cancel: set[str] | None = None) -> FlowAdapter:
    BACKUP_IN_PROGRESS = messages.Failure(
        code=messages.FailureType.InProgress,
        message="Backup in progress",
    )

    if skip_cancel is None:
        skip_cancel = set()

    def _try_to_cancel(
        session: Session, flow: Callable[[], BRGeneratorType]
    ) -> BRGeneratorType:
        gen = flow()
        next(gen)
        cancels = 0
        while True:
            br = yield

            # Don't cancel if the button request appears in `skip_cancel`
            if br.name not in skip_cancel:
                # Entering session's context will send an explicit THP ACK after `BACKUP_IN_PROGRESS` is received.
                with session.client._interact(force_flush=True):
                    # Try to cancel the backup flow on Core
                    with pytest.raises(TrezorFailure) as exc_info:
                        session.call(messages.Cancel(), expect=messages.Failure)
                    # Following #6483, backup is not cancellable
                    assert exc_info.value.failure == BACKUP_IN_PROGRESS
                    cancels += 1
            try:
                gen.send(br)
            except StopIteration:
                assert cancels > 0
                return

    return _try_to_cancel
