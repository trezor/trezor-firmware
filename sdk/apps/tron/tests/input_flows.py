"""
The input flows the Tron device tests drive.

Tron builds only for Eckhart (T3W1): the flows drive the screens of the app UI
library, `trezor_app_sdk::ui`.
"""

from __future__ import annotations

from collections.abc import Callable

from trezorlib.client import Session
from trezorlib.debuglink import DebugLink, DebugSession, LayoutType
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.testing import translations as TR
from trezorlib.testing.common import BRGeneratorType


class InputFlowBase:
    def __init__(self, client: Client | DebugSession):
        if isinstance(client, Session):
            client = client.test_ctx
        self.client = client
        self.debug: DebugLink = client.debug
        self.layout_type = client.layout_type

    def get(self) -> Callable[[], BRGeneratorType]:
        assert self.layout_type is LayoutType.Eckhart
        return self.input_flow

    def input_flow(self) -> BRGeneratorType:
        raise NotImplementedError


class InputFlowShowAddressQRCode(InputFlowBase):
    def input_flow(self) -> BRGeneratorType:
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


class InputFlowConfirmAllWarnings(InputFlowBase):
    def input_flow(self) -> BRGeneratorType:
        br = yield
        while True:
            # Paginating (going as further as possible) and pressing Yes
            if br.pages is not None:
                for _ in range(br.pages - 1):
                    self.client.ui.visit_menu_items()
                    self.debug.click(self.debug.screen_buttons.ok())

            layout = self.client.ui.visit_menu_items()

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
