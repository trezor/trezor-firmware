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

from __future__ import annotations

import json
import logging
import re
import textwrap
import time
import typing as t
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum, IntEnum, auto
from itertools import zip_longest
from pathlib import Path

from mnemonic import Mnemonic

from . import client, extapp, mapping, messages, models, protobuf, protocol_v1
from .exceptions import DeviceLockedError, TrezorFailure
from .log import DUMP_BYTES
from .messages import DebugTouchEventType, DebugWaitType
from .thp.channel import Channel
from .thp.client import TrezorClientThp
from .transport import Timeout

if t.TYPE_CHECKING:
    from typing_extensions import Protocol

    from .transport import Transport

    ExpectedMessage = t.Union[
        protobuf.MessageType, type[protobuf.MessageType], "MessageFilter"
    ]

    ExpectedResponse = t.Union[ExpectedMessage, tuple[bool, ExpectedMessage]]
    ExpectedResponses = t.Sequence[ExpectedResponse]

    AnyDict = dict[str, t.Any]
    Coords = tuple[int, int]

    class InputFunc(Protocol):
        def __call__(
            self,
            hold_ms: int | None = None,
            wait: bool | None = None,
        ) -> None: ...

    InputFlowType = t.Generator[None, messages.ButtonRequest, None]

T = t.TypeVar("T")
S = t.TypeVar("S", bound=client.Session)
MT = t.TypeVar("MT", bound=protobuf.MessageType)

EXPECTED_RESPONSES_CONTEXT_LINES = 3

LOG = logging.getLogger(__name__)


class LayoutType(Enum):
    T1 = auto()
    Bolt = auto()
    Caesar = auto()
    Delizia = auto()
    Eckhart = auto()

    @classmethod
    def from_model(cls, model: models.TrezorModel) -> LayoutType:
        # The model's UI layout is sourced from the single-source model registry
        # (trezorlib._modeldata); LayoutType member names match those layout
        # names, so a new model is handled without touching this function.
        layout = model.layout
        if layout:
            return cls[layout]
        internal_name = model.internal_name
        if internal_name:
            return cls.from_internal_name(internal_name)
        raise ValueError(f"Unknown model: {model}")

    @classmethod
    def from_internal_name(cls, internal_name: str) -> LayoutType:
        model = models.by_internal_name(internal_name)
        if model is not None and model.layout:
            return cls[model.layout]
        raise ValueError(f"Unknown internal name: {internal_name}")

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"LayoutType.{self.name}"


class ProtocolVersion(Enum):
    V1 = "v1"
    THP = "thp"


class UnstructuredJSONReader:
    """Contains data-parsing helpers for JSON data that have unknown structure."""

    def __init__(self, json_str: str) -> None:
        self.json_str = json_str
        # We may not receive valid JSON, e.g. from an old model in upgrade tests
        try:
            self.dict: AnyDict = json.loads(json_str)
        except json.JSONDecodeError:
            self.dict = {}

    def top_level_value(self, key: str) -> t.Any:
        return self.dict.get(key)

    def find_objects_with_key_and_value(self, key: str, value: t.Any) -> list[AnyDict]:
        def recursively_find(data: t.Any) -> t.Iterator[t.Any]:
            if isinstance(data, dict):
                if data.get(key) == value:
                    yield data
                for val in data.values():
                    yield from recursively_find(val)
            elif isinstance(data, list):
                for item in data:
                    yield from recursively_find(item)

        return list(recursively_find(self.dict))

    def find_unique_object_with_key_and_value(
        self, key: str, value: t.Any
    ) -> AnyDict | None:
        objects = self.find_objects_with_key_and_value(key, value)
        if not objects:
            return None
        assert len(objects) == 1
        return objects[0]

    def find_values_by_key(
        self, key: str, only_type: type | None = None
    ) -> list[t.Any]:
        def recursively_find(data: t.Any) -> t.Iterator[t.Any]:
            if isinstance(data, dict):
                if key in data:
                    yield data[key]
                for val in data.values():
                    yield from recursively_find(val)
            elif isinstance(data, list):
                for item in data:
                    yield from recursively_find(item)

        values = list(recursively_find(self.dict))

        if only_type is not None:
            values = [v for v in values if isinstance(v, only_type)]

        return values

    def find_unique_value_by_key(
        self, key: str, default: t.Any, only_type: type | None = None
    ) -> t.Any:
        values = self.find_values_by_key(key, only_type=only_type)
        if not values:
            return default
        assert len(values) == 1
        return values[0]


class LayoutContent(UnstructuredJSONReader):
    """Contains helper functions to extract specific parts of the layout."""

    def __init__(self, json_tokens: t.Sequence[str]) -> None:
        json_str = "".join(json_tokens)
        super().__init__(json_str)

    def main_component(self) -> str:
        """Getting the main component of the layout."""
        return self.top_level_value("component") or "no main component"

    def all_components(self) -> list[str]:
        """Getting all components of the layout."""
        return self.find_values_by_key("component", only_type=str)

    def visible_screen(self) -> str:
        """String representation of a current screen content.
        Example:
            SIGN TRANSACTION
            --------------------
            You are about to
            sign 3 actions.
            ********************
            ICON_CANCEL, -, CONFIRM
        """
        title_separator = f"\n{20 * '-'}\n"
        btn_separator = f"\n{20 * '*'}\n"

        visible = ""
        if self.title():
            visible += self.title()
            visible += title_separator
        visible += self.screen_content()
        visible_buttons = self.button_contents()
        if visible_buttons:
            visible += btn_separator
            visible += ", ".join(visible_buttons)

        return visible

    def _get_str_or_dict_text(self, key: str) -> str:
        value = self.find_unique_value_by_key(key, "")
        if isinstance(value, dict):
            return value["text"]
        return value

    def title(self) -> str:
        """Getting text that is displayed as a title and potentially subtitle."""
        # There could be possibly subtitle as well
        title_parts: list[str] = []

        title = self._get_str_or_dict_text("title")
        if title:
            title_parts.append(title)

        subtitle = self.subtitle()
        if subtitle:
            title_parts.append(subtitle)

        return "\n".join(title_parts)

    def subtitle(self) -> str:
        """Getting text that is displayed as a subtitle."""
        return self._get_str_or_dict_text("subtitle")

    def text_content(self) -> str:
        """What is on the screen, in one long string, so content can be
        asserted regardless of newlines. Also getting rid of possible ellipsis.
        """
        content = self.screen_content()

        # Fix line-broken hyphenated words: 'Back- ups' -> 'Backups'
        content = re.sub(r"-\s+", "", content)

        # Replace remaining newlines with space
        content = content.replace("\n", " ")
        if content.endswith("..."):
            content = content[:-3]
        if content.startswith("..."):
            content = content[3:]
        return content

    def screen_content(self) -> str:
        """Getting text that is displayed in the main part of the screen.
        Preserving the line breaks.
        """
        # Look for paragraphs first (will match most of the time for TT)
        paragraphs = self.raw_content_paragraphs()
        if paragraphs:
            main_text_blocks: list[str] = []
            for par in paragraphs:
                par_content = ""
                for line_or_newline in par:
                    par_content += line_or_newline
                par_content.replace("\n", " ")
                main_text_blocks.append(par_content)
            return "\n".join(main_text_blocks)

        # Formatted text
        formatted_text = self.find_unique_object_with_key_and_value(
            "component", "FormattedText"
        )
        if formatted_text:
            text_lines = formatted_text["text"]
            return "".join(text_lines)

        # Check the choice_page - mainly for TR
        choice_page = self.find_unique_object_with_key_and_value(
            "component", "ChoicePage"
        )
        if choice_page:
            left = choice_page.get("prev_choice", {}).get("content", "")
            middle = choice_page.get("current_choice", {}).get("content", "")
            right = choice_page.get("next_choice", {}).get("content", "")
            return " ".join(choice for choice in (left, middle, right) if choice)

        # Screen content - in TR share words
        screen_content = self.find_unique_value_by_key(
            "screen_content", default="", only_type=str
        )
        if screen_content:
            return screen_content

        # Flow page - for TR
        flow_page = self.find_unique_value_by_key(
            "flow_page", default={}, only_type=dict
        )
        if flow_page:
            text_lines = flow_page["text"]
            return "".join(text_lines)

        # Looking for any "text": "something" values
        text_values = self.find_values_by_key("text", only_type=str)
        if text_values:
            return "\n".join(text_values)

        # Default when not finding anything
        return self.main_component()

    def raw_content_paragraphs(self) -> list[list[str]] | None:
        """Getting raw paragraphs as sent from Rust."""
        return self.find_unique_value_by_key("paragraphs", default=None, only_type=list)

    def bolt_check_seed_button_contents(self) -> list[str]:
        """Getting list of button contents."""
        buttons: list[str] = []
        button_objects = self.find_objects_with_key_and_value("component", "Button")
        for button in button_objects:
            if button.get("icon"):
                buttons.append("ICON")
            elif "text" in button:
                buttons.append(button["text"])
        return buttons

    def bolt_fido_confirm_account(self) -> str | None:
        """Getting the current account name for FIDO on Bolt."""
        fido_confirm = self.find_unique_object_with_key_and_value(
            "component", "FidoConfirm"
        )
        if fido_confirm:
            return fido_confirm["account_name"]

    def button_contents(self) -> list[str]:
        """Getting list of button contents."""

        if self.action_bar() != "":
            # ActionBar is used in Eckhart layout
            buttons = self.find_unique_value_by_key(
                "ActionBar", default={}, only_type=dict
            )
            button_keys = ("left_button", "", "right_button")
        else:
            buttons = self.find_unique_value_by_key(
                "buttons", default={}, only_type=dict
            )
            button_keys = ("left_btn", "middle_btn", "right_btn")

        def get_button_content(btn_key: str) -> str:
            button_obj = buttons.get(btn_key, {})
            if button_obj.get("component") == "Button":
                if "icon" in button_obj:
                    return button_obj["icon"]
                elif "text" in button_obj:
                    return button_obj["text"]
            elif button_obj.get("component") == "HoldToConfirm":
                text = button_obj.get("loader", {}).get("text", "")
                duration = button_obj.get("loader", {}).get("duration", "")
                return f"{text} ({duration}ms)"

            # default value
            return "-"

        return [get_button_content(btn_key) for btn_key in button_keys]

    def vertical_menu_content(self) -> list[str]:
        """Get the content of the vertical menu."""

        vertical_menu = self.find_unique_object_with_key_and_value(
            "component", "VerticalMenu"
        )
        assert isinstance(vertical_menu, dict)

        return [btn_obj["text"] for btn_obj in vertical_menu["buttons"]]

    def seed_words(self) -> list[str]:
        """Get all the seed words on the screen in order.

        Example content: "1. ladybug\n2. acid\n3. academic\n4. afraid"
          -> ["ladybug", "acid", "academic", "afraid"]
        """
        words: list[str] = []
        for line in self.screen_content().split("\n"):
            # Dot after index is optional (present on TT, not on TR)
            match = re.match(r"^\s*\d+\.? (\w+)$", line)
            if match:
                words.append(match.group(1))
        return words

    def pin(self) -> str:
        """Get PIN from the layout."""
        assert "PinKeyboard" in self.all_components()
        return self.find_unique_value_by_key("pin", default="", only_type=str)

    def display_style(self) -> DisplayStyle:
        """Get PIN/passphrase display style from the layout."""
        assert (
            "PinKeyboard" in self.all_components()
            or "PassphraseKeyboard" in self.all_components()
            or "StringKeyboard" in self.all_components()
        )
        style_str = self.find_unique_value_by_key(
            "display_style", default="", only_type=str
        )
        try:
            return DisplayStyle[style_str]
        except KeyError:
            raise ValueError(f"Unknown display style: '{style_str}'")

    def passphrase(self) -> str:
        """Get passphrase from the layout."""
        if "StringKeyboard" in self.all_components():
            return self.find_unique_value_by_key("content", default="", only_type=str)
        elif "PassphraseKeyboard" in self.all_components():
            return self.find_unique_value_by_key(
                "passphrase", default="", only_type=str
            )
        else:
            raise ValueError("No passphrase component in layout")

    def label(self) -> str:
        """Get label from the layout."""
        assert "StringKeyboard" in self.all_components()
        return self.find_unique_value_by_key("content", default="", only_type=str)

    def page_count(self) -> int:
        """Get number of pages for the layout."""
        return (
            self.find_unique_value_by_key(
                "scrollbar_page_count", default=0, only_type=int
            )
            or self.find_unique_value_by_key("page_count", default=0, only_type=int)
            or 1
        )

    def active_page(self) -> int:
        """Get current page index of the layout."""
        return self.find_unique_value_by_key("active_page", default=0, only_type=int)

    def bolt_pin_digits_order(self) -> str:
        """In what order the PIN buttons are shown on the screen. Only for TT."""
        return self.top_level_value("digits_order") or "no digits order"

    def get_middle_choice(self) -> str:
        """What is the choice being selected right now."""
        return self.choice_items()[1]

    def choice_items(self) -> tuple[str, str, str]:
        """Getting actions for all three possible buttons."""
        choice_obj = self.find_unique_value_by_key(
            "choice_page", default={}, only_type=dict
        )
        if not choice_obj:
            raise RuntimeError("No choice_page object in trace")
        choice_keys = ("prev_choice", "current_choice", "next_choice")
        return tuple(
            choice_obj.get(choice, {}).get("content", "") for choice in choice_keys
        )

    def footer(self) -> str:
        footer = self.find_unique_object_with_key_and_value("component", "Footer")
        if not footer:
            return ""
        return footer.get("description", "") + " " + footer.get("instruction", "")

    def action_bar(self) -> str:
        action_bar = self.find_unique_object_with_key_and_value(
            "component", "ActionBar"
        )
        if not action_bar:
            return ""
        right_button = action_bar.get("right_button", "")
        left_button = action_bar.get("left_button", "")
        if isinstance(left_button, dict):
            left_button = left_button.get("text", "")
        if isinstance(right_button, dict):
            right_button = right_button.get("text", "")
        return left_button + " " + right_button

    def has_menu(self) -> bool:
        return bool(self.find_unique_value_by_key("has_menu", False, bool))

    def is_horizontal(self) -> bool:
        return bool(self.find_unique_value_by_key("horizontal", False, bool))

    def danger_menu_items(self) -> list[bool]:
        """Which menu items are dangerous, e.g. cancelling the flow (Caesar)."""
        return self.find_unique_value_by_key("danger_items", [], list)

    def has_flow_menu(self) -> bool:
        return bool(self.find_unique_value_by_key("has_flow_menu", False, bool))


def multipage_content(layouts: list[LayoutContent]) -> str:
    """Get overall content from multiple-page layout."""
    return "".join(layout.text_content() for layout in layouts)


def _make_input_func(
    button: messages.DebugButton | None = None,
    physical_button: messages.DebugPhysicalButton | None = None,
    swipe: messages.DebugSwipeDirection | None = None,
) -> InputFunc:
    decision = messages.DebugLinkDecision(
        button=button,
        physical_button=physical_button,
        swipe=swipe,
    )

    def input_func(
        self: DebugLink,
        hold_ms: int | None = None,
        wait: bool | None = None,
    ) -> None:
        __tracebackhide__ = True  # for pytest # pylint: disable=W0612
        decision.hold_ms = hold_ms
        self._decision(decision, wait)

    return input_func  # type: ignore [Parameter name mismatch]


@dataclass(frozen=True)
class GcInfo:
    """GC heap statistics reported by the firmware, in bytes."""

    free: int
    total: int
    max_free: int | None = None
    used: int | None = None
    # Since the previous fetch:
    count: int | None = None
    used_min: int | None = None
    used_max: int | None = None

    @classmethod
    def from_items(cls, items: t.Iterable[messages.DebugLinkGcInfoItem]) -> GcInfo:
        known = cls.__dataclass_fields__
        return cls(**{item.name: item.value for item in items if item.name in known})

    def __str__(self) -> str:
        if not self.total:
            # older firmware doesn't report GC stats
            return f"free={self.free}"
        parts = [f"free={100 * self.free / self.total:.2f}%"]
        if self.max_free is not None:
            parts.append(f"max_free={100 * self.max_free / self.total:.2f}%")
        parts.append(f"total={self.total}")
        for key in ("count", "used_min", "used_max"):
            if (value := getattr(self, key)) is not None:
                parts.append(f"{key}={value}")
        return " ".join(parts)


@dataclass(frozen=True)
class GcLeak:
    """Free GC heap memory decreased between two checks."""

    before: GcInfo
    after: GcInfo

    def __str__(self) -> str:
        return (
            f"GC leak found: free {self.before.free} -> {self.after.free} bytes "
            f"({self.before} -> {self.after})"
        )


class DebugLink:
    def __init__(self, transport: Transport, auto_interact: bool = True) -> None:
        transport.open(reopen=True)

        self.transport = transport
        self.allow_interactions = auto_interact
        self.mapping = mapping.DEFAULT_MAPPING

        # To be set by TrezorTestContext (is not known during creation time)
        self.model: models.TrezorModel | None = None
        self.version: tuple[int, int, int] = (0, 0, 0)

        # Where screenshots are being saved
        self.screenshot_recording_dir: str | None = None

        # For T1 screenshotting functionality in DebugUI
        self.t1_screenshot_directory: Path | None = None
        self.t1_screenshot_counter = 0
        self.t1_take_screenshots = False

        self.waiting_for_layout_change = False

        self.input_wait_type = DebugWaitType.IMMEDIATE

        # For detecting GC leaks / heap fragmentation
        self.prev_gc_info: GcInfo | None = None

    @property
    def legacy_ui(self) -> bool:
        """Differences between UI1 and UI2."""
        return self.version < (2, 6, 0)

    @property
    def legacy_debug(self) -> bool:
        """Differences in handling debug events and LayoutContent."""
        return self.version < (2, 6, 1)

    @property
    def has_global_layout(self) -> bool:
        """Differences in waiting for Global Layout objects."""
        return self.version >= (2, 8, 6)

    @property
    def has_gc_info(self) -> bool:
        """Supports DebugLinkGetGcInfo RPC."""
        return self.version >= (2, 8, 11)

    @property
    def responds_to_debuglink_in_usb_tiny(self) -> bool:
        """Whether a Trezor One can respond to DebugLinkGetState while waiting
        for a Button/Pin/Passphrase Ack."""
        return self.version >= (1, 11, 0)

    @property
    def has_wipe(self) -> bool:
        return self.version >= (2, 9, 1)

    @property
    def layout_type(self) -> LayoutType:
        assert self.model is not None
        return LayoutType.from_model(self.model)

    @property
    def screen_buttons(self) -> ScreenButtons:
        return ScreenButtons(self.layout_type)

    @property
    def button_actions(self) -> ButtonActions:
        return ButtonActions(self)

    def open(self) -> None:
        self.transport.open()

    def close(self) -> None:
        self.transport.close()

    def _write(self, msg: protobuf.MessageType) -> None:
        if self.waiting_for_layout_change:
            raise RuntimeError(
                "Debuglink is unavailable while waiting for layout change."
            )

        msg_type, msg_bytes = self.mapping.encode(msg)
        LOG.log(
            DUMP_BYTES,
            f"encoded as type {msg_type} ({len(msg_bytes)} bytes): {msg_bytes.hex()}",
        )
        protocol_v1.write(self.transport, msg_type, msg_bytes)

    def _read(self, timeout: float | None = None) -> protobuf.MessageType:
        msg_type, msg_bytes = protocol_v1.read(self.transport, timeout=timeout)
        msg = self.mapping.decode(msg_type, msg_bytes)

        # Collapse tokens to make log use less lines.
        if isinstance(msg, messages.DebugLinkState):
            msg.tokens = ["".join(msg.tokens)]

        return msg

    def _call(
        self,
        msg: protobuf.MessageType,
        timeout: float | None = None,
        expect: type[MT] = protobuf.MessageType,
    ) -> MT:
        self._write(msg)
        result = self._read(timeout=timeout)
        if isinstance(result, messages.Failure):
            raise TrezorFailure(result)
        return expect.ensure_isinstance(result)

    def state(self, wait_type: DebugWaitType | None = None) -> messages.DebugLinkState:
        if wait_type is None:
            wait_type = (
                DebugWaitType.CURRENT_LAYOUT
                if self.has_global_layout
                else DebugWaitType.IMMEDIATE
            )
        result = self._call(messages.DebugLinkGetState(wait_layout=wait_type))
        while not isinstance(result, messages.DebugLinkState):
            result = self._read()
        return result

    def pairing_info(
        self,
        thp_channel_id: bytes | None = None,
        handshake_hash: bytes | None = None,
        nfc_secret_host: bytes | None = None,
    ) -> messages.DebugLinkPairingInfo:
        result = self._call(
            messages.DebugLinkGetPairingInfo(
                channel_id=thp_channel_id,
                handshake_hash=handshake_hash,
                nfc_secret_host=nfc_secret_host,
            )
        )
        while not isinstance(result, messages.DebugLinkPairingInfo):
            result = self._read()
        return result

    def read_layout(self, wait: bool | None = None) -> LayoutContent:
        """
        Force waiting for the layout by setting `wait=True`. Force not waiting by
        setting `wait=False` -- useful when, e.g., you are causing the next layout to be
        deliberately delayed.
        """
        if wait is True:
            wait_type = DebugWaitType.CURRENT_LAYOUT
        elif wait is False:
            wait_type = DebugWaitType.IMMEDIATE
        else:
            wait_type = None
        return LayoutContent(self.state(wait_type=wait_type).tokens)

    def wait_layout(self) -> LayoutContent:
        # Next layout change will be caused by external event
        # (e.g. device being auto-locked or as a result of device_handler.run_with_session(xxx))
        # and not by our debug actions/decisions.

        obj = self._call(
            messages.DebugLinkGetState(wait_layout=DebugWaitType.NEXT_LAYOUT),
            expect=messages.DebugLinkState,
        )
        return LayoutContent(obj.tokens)

    @contextmanager
    def wait_for_layout_change(self) -> t.Iterator[None]:
        # make sure some current layout is up by issuing a dummy GetState
        self.state()

        # send GetState without waiting for reply
        self._write(messages.DebugLinkGetState(wait_layout=DebugWaitType.NEXT_LAYOUT))

        # allow the block to proceed
        self.waiting_for_layout_change = True
        try:
            yield
        finally:
            self.waiting_for_layout_change = False

        # wait for the reply
        messages.DebugLinkState.ensure_isinstance(self._read())

    @contextmanager
    def hold_touch(self, pos: tuple[int, int]) -> t.Iterator[None]:
        x, y = pos
        self._decision(
            messages.DebugLinkDecision(
                x=x,
                y=y,
                touch_event_type=DebugTouchEventType.TOUCH_START,
            ),
            wait=False,
        )
        try:
            yield
        finally:
            self._decision(
                messages.DebugLinkDecision(
                    x=x,
                    y=y,
                    touch_event_type=messages.DebugTouchEventType.TOUCH_END,
                ),
                wait=False,
            )

    @contextmanager
    def hold_button(self, button: messages.DebugPhysicalButton) -> t.Iterator[None]:
        """Hold a physical button while the block is executed."""
        self._decision(
            messages.DebugLinkDecision(
                physical_button=button,
                touch_event_type=DebugTouchEventType.TOUCH_START,
            ),
            wait=False,
        )
        try:
            yield
        finally:
            self._decision(
                messages.DebugLinkDecision(
                    physical_button=button,
                    touch_event_type=DebugTouchEventType.TOUCH_END,
                ),
                wait=False,
            )

    def press_right_with_shift(self, count: int = 1) -> None:
        """Press the right button `count` times while holding the left button as
        "Shift" (Caesar), which triggers its secondary function, e.g. scrolling up."""
        with self.hold_button(messages.DebugPhysicalButton.LEFT_BTN):
            # wait for "Shift" to engage (200 ms in the firmware)
            time.sleep(0.3)
            for _ in range(count):
                self.press_right()

    def synchronize_at(
        self, layout_text: str | list[str], timeout: float = 5
    ) -> LayoutContent:
        if not isinstance(layout_text, list):
            layout_text = [layout_text]
        now = time.monotonic()
        while True:
            layout = self.read_layout()
            if any(t in layout.json_str for t in layout_text):
                return layout
            if time.monotonic() - now > timeout:
                raise RuntimeError("Timeout waiting for layout")
            time.sleep(0.1)

    def encode_pin(self, pin: str, matrix: str | None = None) -> str:
        """Transform correct PIN according to the displayed matrix."""
        if matrix is None:
            matrix = self.state().matrix
            if matrix is None:
                # we are on trezor-core
                return pin

        return "".join([str(matrix.index(p) + 1) for p in pin])

    def read_recovery_word(self) -> tuple[str | None, int | None]:
        state = self.state()
        return (state.recovery_fake_word, state.recovery_word_pos)

    def read_reset_word(self) -> str:
        state = self.state()
        assert state.reset_word is not None
        return state.reset_word

    def _decision(
        self, decision: messages.DebugLinkDecision, wait: bool | None = None
    ) -> None:
        """Send a debuglink decision.

        If hold_ms is set, an additional 200ms is added to account for processing
        delays. (This is needed for hold-to-confirm to trigger reliably.)

        If `wait` is unset, the following wait mode is used:

        - `IMMEDIATE`, when in normal tests, which never deadlocks the device, but may
          return an empty layout in case the next one didn't come up immediately. (E.g.,
          in SignTx flow, the device is waiting for more TxRequest/TxAck exchanges
          before showing the next UI layout.)
        - `CURRENT_LAYOUT`, when in tests running through a `DeviceHandler`. This mode
          returns the current layout or waits for some layout to come up if there is
          none at the moment. The assumption is that wirelink is communicating on
          another thread and won't be blocked by waiting on debuglink.

        Force waiting for the layout by setting `wait=True`. Force not waiting by
        setting `wait=False` -- useful when, e.g., you are causing the next layout to be
        deliberately delayed.
        """
        if not self.allow_interactions:
            self.wait_layout()
            return

        if decision.hold_ms is not None:
            decision.hold_ms += 200

        self._write(decision)
        if self.model is models.T1B1:
            return

        if wait is True:
            wait_type = DebugWaitType.CURRENT_LAYOUT
        elif wait is False:
            wait_type = DebugWaitType.IMMEDIATE
        else:
            wait_type = self.input_wait_type

        # When the call below returns, we know that `decision` has been processed in Core.
        # XXX Due to a bug, the reply may get lost at the end of a workflow.
        # We assume that no single input event takes more than 5 seconds to process,
        # and give up waiting after that.
        try:
            msg = messages.DebugLinkGetState(
                wait_layout=wait_type,
                return_empty_state=True,
            )
            self._call(msg, timeout=5)
        except Timeout as e:
            LOG.warning("timeout waiting for DebugLinkState: %s", e)

    press_yes = _make_input_func(button=messages.DebugButton.YES)
    """Confirm current layout. See `_decision` for more details."""
    press_no = _make_input_func(button=messages.DebugButton.NO)
    """Reject current layout. See `_decision` for more details."""
    press_info = _make_input_func(button=messages.DebugButton.INFO)
    """Trigger the Info action. See `_decision` for more details."""
    swipe_up = _make_input_func(swipe=messages.DebugSwipeDirection.UP)
    """Swipe up. See `_decision` for more details."""
    swipe_down = _make_input_func(swipe=messages.DebugSwipeDirection.DOWN)
    """Swipe down. See `_decision` for more details."""
    swipe_right = _make_input_func(swipe=messages.DebugSwipeDirection.RIGHT)
    """Swipe right. See `_decision` for more details."""
    swipe_left = _make_input_func(swipe=messages.DebugSwipeDirection.LEFT)
    """Swipe left. See `_decision` for more details."""
    press_left = _make_input_func(physical_button=messages.DebugPhysicalButton.LEFT_BTN)
    """Press left button. See `_decision` for more details."""
    press_middle = _make_input_func(
        physical_button=messages.DebugPhysicalButton.MIDDLE_BTN
    )
    """Press middle button. See `_decision` for more details."""
    press_right = _make_input_func(
        physical_button=messages.DebugPhysicalButton.RIGHT_BTN
    )
    """Press right button. See `_decision` for more details."""

    def input(self, word: str) -> None:
        """Send text input to the device. See `_decision` for more details."""
        self._decision(messages.DebugLinkDecision(input=word))

    def click(
        self,
        click: tuple[int, int],
        hold_ms: int | None = None,
        wait: bool | None = None,
    ) -> None:
        """Send a click to the device. See `_decision` for more details."""
        x, y = click
        self._decision(messages.DebugLinkDecision(x=x, y=y, hold_ms=hold_ms), wait=wait)

    def reseed(self, value: int) -> None:
        self._call(messages.DebugLinkReseedRandom(value=value), expect=messages.Success)

    def start_recording(self, directory: str, refresh_index: int | None = None) -> None:
        self.screenshot_recording_dir = directory
        # Different recording logic between core and legacy
        if self.model is not models.T1B1:
            self._call(
                messages.DebugLinkRecordScreen(
                    target_directory=directory, refresh_index=refresh_index
                ),
                expect=messages.Success,
            )
        else:
            self.t1_screenshot_directory = Path(directory)
            self.t1_screenshot_counter = 0
            self.t1_take_screenshots = True

    def stop_recording(self) -> None:
        self.screenshot_recording_dir = None
        # Different recording logic between TT and T1
        if self.model is not models.T1B1:
            self._call(messages.DebugLinkRecordScreen(target_directory=None))
        else:
            self.t1_take_screenshots = False

    def erase_sd_card(self, format: bool = True) -> None:
        self._call(
            messages.DebugLinkEraseSdCard(format=format), expect=messages.Success
        )

    def set_battery_state(
        self,
        soc: int | None = None,
        usb_connected: bool | None = None,
        wireless_connected: bool | None = None,
        ntc_connected: bool | None = None,
        charging_limited: bool | None = None,
        temp_control_active: bool | None = None,
        battery_connected: bool | None = None,
    ) -> None:
        """Set emulated battery/power state. Only works on emulator.

        All parameters are optional — pass only what you want to change.
        Charging status and power status are derived from connection states.
        """
        self._call(
            messages.DebugLinkSetBatteryState(
                soc=soc,
                usb_connected=usb_connected,
                wireless_connected=wireless_connected,
                ntc_connected=ntc_connected,
                charging_limited=charging_limited,
                temp_control_active=temp_control_active,
                battery_connected=battery_connected,
            ),
            expect=messages.Success,
        )

    def snapshot_legacy(self) -> None:
        """Snapshot the current state of the device."""
        if self.model is not models.T1B1:
            return

        if not self.responds_to_debuglink_in_usb_tiny:
            return

        state = self.state()
        if state.layout is not None:
            self._save_screenshot_t1(state.layout)

    def _save_screenshot_t1(self, data: bytes) -> None:
        if self.t1_screenshot_directory is None or not self.t1_take_screenshots:
            return

        from PIL import Image

        assert len(data) == 128 * 64 // 8

        pixels: list[int] = []
        for byteline in range(64 // 8):
            offset = byteline * 128
            row = data[offset : offset + 128]
            for bit in range(8):
                pixels.extend(bool(px & (1 << bit)) for px in row)

        im = Image.new("1", (128, 64))
        im.putdata(pixels[::-1])

        img_location = (
            self.t1_screenshot_directory / f"{self.t1_screenshot_counter:04d}.png"
        )
        im.save(img_location)
        self.t1_screenshot_counter += 1

    def get_gc_info(self) -> GcInfo | None:
        """Fetch GC heap information, or None if the firmware does not support it.

        Note that the firmware resets the `count` and `used_{min,max}` statistics
        on every call.
        """
        if not self.has_gc_info:
            return None

        resp = self._call(
            messages.DebugLinkGetGcInfo(), expect=messages.DebugLinkGcInfo
        )
        info = GcInfo.from_items(resp.items)
        LOG.debug("GC info: %s", info)
        return info

    def check_gc_info(self) -> GcLeak | None:
        """Fetch GC heap information and compare it with the previous check.

        Returns the leak if free heap memory decreased since the previous check.
        What to do about it is up to the caller.
        """
        info = self.get_gc_info()
        if info is None:
            return None

        prev_info = self.prev_gc_info
        self.prev_gc_info = info

        # Free heap memory should not decrease
        if prev_info is not None and info.free < prev_info.free:
            return GcLeak(before=prev_info, after=info)
        return None


del _make_input_func


class NullDebugLink(DebugLink):
    def __init__(self) -> None:
        # Ignoring type error as self.transport will not be touched while using NullDebugLink
        super().__init__(None)  # type: ignore [Argument of type "None" cannot be assigned to parameter "transport"]

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def _write(self, msg: protobuf.MessageType) -> None:
        pass

    def _call(
        self,
        msg: protobuf.MessageType,
        timeout: float | None = None,
        expect: type[MT] = protobuf.MessageType,
    ) -> protobuf.MessageType:
        if isinstance(msg, messages.DebugLinkGetState):
            return messages.DebugLinkState()
        else:
            raise RuntimeError("unexpected call to a fake debuglink")


class UnexpectedMenuError(Exception):
    def __init__(self, layout_content: str) -> None:
        self.layout_content = layout_content

    def __str__(self) -> str:
        return f"Layout content: {self.layout_content}"


def _step(
    gen: t.Generator[None, t.Any, None] | None,
) -> t.Generator[None, t.Any, None] | None:
    if gen is not None:
        try:
            gen.send(None)
            return gen
        except StopIteration:
            pass
    return None


class DebugUI:
    INPUT_FLOW_DONE = object()

    def __init__(self, debuglink: DebugLink) -> None:
        self.debuglink = debuglink
        self.clear()

    def clear(self) -> None:
        self.pins: t.Iterator[str] | None = None
        self.passphrase = None
        self.reset_input_flow()

    def reset_input_flow(self) -> None:
        self.input_flow: InputFlowType | object = self.default_input_flow()
        next(self.input_flow)  # start default input flow generator

    def default_input_flow(
        self,
        on_page: t.Callable[[LayoutContent], None] | None = None,
        visit_menu: t.Callable[[LayoutContent], bool] | None = None,
    ) -> InputFlowType:
        while True:
            br = yield
            if br.code == messages.ButtonRequestType.PinEntry:
                self.debuglink.input(self.get_pin())
            else:
                self._paginate_and_confirm(
                    br.pages, on_page=on_page, visit_menu=visit_menu
                )

    def _visit_vertical_menu(
        self, menu_layout: LayoutContent, gen: t.Generator[None, t.Any, None] | None
    ) -> None:
        assert self.debuglink.layout_type in (LayoutType.Delizia, LayoutType.Eckhart)
        assert "VerticalMenu" in menu_layout.all_components()

        item_buttons = self.debuglink.screen_buttons.vertical_menu_items()
        close_button = self.debuglink.screen_buttons.menu()

        menu_buttons = menu_layout.find_unique_value_by_key(
            key="buttons", default=None, only_type=list
        )
        if gen:
            next(gen)
        for menu_button, item_button in zip(menu_buttons, item_buttons):
            if menu_button.get("skip_test_visit"):
                continue  # visit only idempotent entries (e.g. for showing more information)
            self.debuglink.click(item_button)
            gen = _step(gen)
            layout = self.debuglink.read_layout()
            for _ in range(layout.page_count() - 1):
                # Go through the info screen pages
                self.debuglink.click(self.debuglink.screen_buttons.actionbar_right())
            self.debuglink.click(close_button)
        assert gen is None

    def _visit_scrolled_vertical_menu(
        self, menu_layout: LayoutContent, gen: t.Generator[None, t.Any, None] | None
    ) -> None:
        assert self.debuglink.layout_type is LayoutType.Delizia
        assert "ScrolledVerticalMenu" in menu_layout.all_components()

        item_buttons = self.debuglink.screen_buttons.vertical_menu_items()
        close_button = self.debuglink.screen_buttons.menu()

        _prev, next_button = self.debuglink.screen_buttons.vertical_menu_prev_next()
        if gen:
            next(gen)
        while True:
            menu_items = menu_layout.find_unique_value_by_key(
                key="menu_items", default=None, only_type=dict
            )
            for menu_item, item_button in zip(menu_items["current"], item_buttons):
                if "cancel" in menu_item:
                    continue  # don't click cancel
                self.debuglink.click(item_button)
                gen = _step(gen)
                layout = self.debuglink.read_layout()
                for _ in range(layout.page_count() - 1):
                    # Go through the info screen pages
                    self.debuglink.click(
                        self.debuglink.screen_buttons.actionbar_right()
                    )
                self.debuglink.click(close_button)
            if not menu_items["has_next"]:
                break
            self.debuglink.click(next_button)
            menu_layout = self.debuglink.read_layout()
            assert "ScrolledVerticalMenu" in menu_layout.all_components()
        assert gen is None

    def _visit_bolt_info(
        self, layout: LayoutContent, gen: t.Generator[None, t.Any, None] | None
    ) -> LayoutContent:
        assert self.debuglink.layout_type is LayoutType.Bolt
        assert layout.has_menu()

        if gen:
            next(gen)

        # Open the info layout behind the corner info button.
        self.debuglink.click(self.debuglink.screen_buttons.menu())
        info_layout = self.debuglink.read_layout()
        assert (
            "SimplePage" in info_layout.all_components()
            or "ButtonPage" in info_layout.all_components()
        )

        gen = _step(gen)

        for _ in range(info_layout.page_count() - 1):
            # Go through the info screen pages
            if info_layout.is_horizontal():
                self.debuglink.swipe_left()
            else:
                self.debuglink.swipe_up()

        # Info layouts with a cancel button are closed with the corner button,
        # while property lists have a "Close" button at the bottom.
        if "SimplePage" in info_layout.all_components():
            self.debuglink.click(self.debuglink.screen_buttons.menu())
        else:
            self.debuglink.click(self.debuglink.screen_buttons.ok())

        assert gen is None
        restored_layout = self.debuglink.read_layout()
        assert restored_layout.all_components() == layout.all_components()

        # A manual INFO handler (e.g. `show_address`) rebuilds the main layout
        # after the detour, restarting it at page 0. Advance back to the page
        # the visit started from, so that pagination continues undisturbed.
        expected_page = layout.active_page()
        for _ in range(expected_page):
            if restored_layout.active_page() == expected_page:
                break
            self.debuglink.swipe_up()
            restored_layout = self.debuglink.read_layout()
        assert restored_layout.active_page() == expected_page

        return restored_layout

    def visit_menu_items(
        self,
        gen: t.Generator[None, t.Any, None] | None = None,
        visit_menu: t.Callable[[LayoutContent], bool] | None = None,
    ) -> LayoutContent:
        """Visit the menu items of the current layout, if it has a menu.

        `visit_menu`, when given, is called with a layout that has a menu and
        decides whether to visit it.
        """
        layout = self.debuglink.read_layout()
        if (
            not layout.has_menu()
            and not layout.has_flow_menu()
            or not self.debuglink.allow_interactions
        ):
            return layout
        if visit_menu is not None and not visit_menu(layout):
            return layout

        if self.debuglink.layout_type is LayoutType.Bolt:
            # On Bolt, `has_menu` marks the corner info button (Bolt has an info
            # page rather than a multi-item menu). The visit below returns to
            # this layout, so no confirmation happens here.
            return self._visit_bolt_info(layout, gen)

        # enter menu layout and click its items
        is_menu = False
        is_flow_menu = False
        if layout.has_menu():
            is_menu = True
            if self.debuglink.layout_type is LayoutType.Caesar:
                self.debuglink.press_left()
            else:
                self.debuglink.click(self.debuglink.screen_buttons.menu())

        elif layout.has_flow_menu():
            is_flow_menu = True
            self.debuglink.click(self.debuglink.screen_buttons.menu())

        if self.debuglink.layout_type is LayoutType.Eckhart:
            menu_layout = self.debuglink.read_layout()
            if "VerticalMenu" in menu_layout.all_components():
                self._visit_vertical_menu(menu_layout, gen)
            else:
                raise UnexpectedMenuError(menu_layout.json_str)
        elif self.debuglink.layout_type is LayoutType.Delizia:
            menu_layout = self.debuglink.read_layout()
            if "ScrolledVerticalMenu" in menu_layout.all_components():
                self._visit_scrolled_vertical_menu(menu_layout, gen)
            elif "VerticalMenu" in menu_layout.all_components():
                self._visit_vertical_menu(menu_layout, gen)
            else:
                raise UnexpectedMenuError(menu_layout.json_str)
        elif self.debuglink.layout_type is LayoutType.Caesar:
            assert gen is None, "Menu visiting callback not yet supported on Caesar"
            menu_layout = self.debuglink.read_layout()
            danger_items = menu_layout.danger_menu_items()
            for i in range(menu_layout.page_count()):
                if i >= len(danger_items) or not danger_items[i]:
                    self.debuglink.press_middle()
                    # paginate through all properties and confirm
                    self._paginate_and_confirm(None)
                # paginate to next menu item
                self.debuglink.press_right()

        if is_menu:
            # confirm info menu layout
            self.debuglink.press_yes()
        elif is_flow_menu:
            # close the menu
            self.debuglink.click(self.debuglink.screen_buttons.menu())
        return layout

    def _paginate_and_confirm(
        self,
        pages: int | None,
        on_page: t.Callable[[LayoutContent], None] | None = None,
        visit_menu: t.Callable[[LayoutContent], bool] | None = None,
    ) -> None:
        # TODO: we should check for `debuglink.layout` instead of `debuglink.model` but it fails emu sanity check of T3W1
        if pages is None:
            pages = self.debuglink.read_layout().page_count()

        # Paginating (going as further as possible)
        for _ in range(pages - 1):
            layout = self.visit_menu_items(visit_menu=visit_menu)
            if on_page is not None:
                on_page(layout)
            if self.debuglink.model in (models.T3T1, models.T3W1):
                self.debuglink.click(self.debuglink.screen_buttons.actionbar_right())
            else:
                self.debuglink.swipe_up()

        layout = self.visit_menu_items(visit_menu=visit_menu)

        if on_page is not None:
            on_page(layout)

        # Confirm current layout
        if self.debuglink.model is models.T3T1:
            if "PromptScreen" in layout.all_components():
                self.debuglink.press_yes()
            elif "SwipeContent" in layout.all_components():
                self.debuglink.swipe_up()
            else:
                self.debuglink.press_yes()
        elif self.debuglink.model is models.T3W1:
            if "TextScreen" in layout.all_components():
                self.debuglink.click(self.debuglink.screen_buttons.ok())
            else:
                self.debuglink.press_yes()
        else:
            self.debuglink.press_yes()

    def button_request(self, br: messages.ButtonRequest) -> None:
        self.debuglink.snapshot_legacy()

        if self.input_flow is self.INPUT_FLOW_DONE:
            raise AssertionError("input flow ended prematurely")
        else:
            try:
                assert isinstance(self.input_flow, t.Generator)
                self.input_flow.send(br)
            except StopIteration:
                self.input_flow = self.INPUT_FLOW_DONE

    def get_pin(self, _request: messages.PinMatrixRequest | None = None) -> str:
        self.debuglink.snapshot_legacy()

        if self.pins is None:
            raise RuntimeError("PIN requested but no sequence was configured")

        try:
            return self.debuglink.encode_pin(next(self.pins))
        except StopIteration:
            raise AssertionError("PIN sequence ended prematurely")


class MessageFilter:
    def __init__(
        self, message_type: type[protobuf.MessageType], **fields: t.Any
    ) -> None:
        self.message_type = message_type
        self.fields: dict[str, t.Any] = {}
        self.update_fields(**fields)

    def update_fields(self, **fields: t.Any) -> MessageFilter:
        for name, value in fields.items():
            try:
                self.fields[name] = self.from_message_or_type(value)
            except TypeError:
                self.fields[name] = value

        return self

    @classmethod
    def from_message_or_type(cls, message_or_type: ExpectedMessage) -> MessageFilter:
        if isinstance(message_or_type, cls):
            return message_or_type
        if isinstance(message_or_type, protobuf.MessageType):
            return cls.from_message(message_or_type)
        if isinstance(message_or_type, type) and issubclass(
            message_or_type, protobuf.MessageType
        ):
            return cls(message_or_type)
        raise TypeError("Invalid kind of expected response")

    @classmethod
    def from_message(cls, message: protobuf.MessageType) -> MessageFilter:
        fields = {}
        for field in message.FIELDS.values():
            value = getattr(message, field.name)
            if value in (None, [], protobuf.REQUIRED_FIELD_PLACEHOLDER):
                continue
            fields[field.name] = value
        return cls(type(message), **fields)

    def match(self, message: protobuf.MessageType) -> bool:
        if type(message) is not self.message_type:
            return False

        for field, expected_value in self.fields.items():
            actual_value = getattr(message, field, None)
            if isinstance(expected_value, MessageFilter):
                if actual_value is None or not expected_value.match(actual_value):
                    return False
            elif expected_value != actual_value:
                return False

        return True

    def to_string(self, maxwidth: int = 80) -> str:
        fields: list[tuple[str, str]] = []
        for field in self.message_type.FIELDS.values():
            if field.name not in self.fields:
                continue
            value = self.fields[field.name]
            if isinstance(value, IntEnum):
                field_str = value.name
            elif isinstance(value, MessageFilter):
                field_str = value.to_string(maxwidth - 4)
            elif isinstance(value, protobuf.MessageType):
                field_str = protobuf.format_message(value)
            else:
                field_str = repr(value)
            field_str = textwrap.indent(field_str, "    ").lstrip()
            fields.append((field.name, field_str))

        pairs = [f"{k}={v}" for k, v in fields]
        oneline_str = ", ".join(pairs)
        if len(oneline_str) < maxwidth:
            return f"{self.message_type.__name__}({oneline_str})"
        else:
            item: list[str] = []
            item.append(f"{self.message_type.__name__}(")
            for pair in pairs:
                item.append(f"    {pair}")
            item.append(")")
            return "\n".join(item)


class MessageFilterGenerator:
    def __getattr__(self, key: str) -> t.Callable[..., MessageFilter]:
        message_type = getattr(messages, key)
        return MessageFilter(message_type).update_fields


message_filters = MessageFilterGenerator()


if t.TYPE_CHECKING:

    class DebugSession(client.Session[client.TrezorClient, t.Any]):
        test_ctx: TrezorTestContext
        debug: DebugLink
        layout_type: LayoutType

else:
    DebugSession = "do not use this type at runtime"


class DebugLinkNotFound(Exception):
    pass


class TrezorTestContext:
    # This class implements automatic responses and other functionality for unit
    # tests for various callbacks, created in order to automatically pass unit
    # tests.

    def __init__(
        self,
        transport: Transport,
        *,
        auto_interact: bool = True,
        debug_transport: Transport | None = None,
        force_wipe: bool = False,
        host_name: str = "debughost",
    ) -> None:
        try:
            debug_transport = debug_transport or transport.find_debug()
            with debug_transport:
                if not debug_transport.is_ready():
                    raise DebugLinkNotFound(debug_transport.get_path())
            self.debug = DebugLink(debug_transport, auto_interact)

        except Exception:
            if not auto_interact:
                self.debug = NullDebugLink()
            else:
                raise

        self.transport = transport
        self.app = client.AppManifest(app_name="debuglink", host_name=host_name)

        if protocol_v1.probe(self.transport):
            self.protocol_version = ProtocolVersion.V1
        else:
            self.protocol_version = ProtocolVersion.THP

        try:
            self.reset_instance()
            # peek at features to maybe trigger the DeviceLockedError
            _ = self.client.features
        except DeviceLockedError:
            if force_wipe:
                self.debug._call(messages.WipeDevice(), expect=messages.Success)
                self.reset_instance()
            else:
                raise

        self.capabilities = self.client.features.capabilities
        self.sd_card_present = self.client.features.sd_card_present
        self.debug.version = self.version = self.client.version
        self.debug.model = self.model = self.client.model
        self.layout_type = self.debug.layout_type
        self.is_emulator = self.features.fw_vendor == "EMULATOR"
        # Optiga's presence is detected from the presence of its security counter.
        self.has_optiga = self.features.optiga_sec is not None

    def _get_client(self) -> client.TrezorClient:
        if self.protocol_version is ProtocolVersion.V1:
            cls = protocol_v1.TrezorClientV1
        else:
            cls = TrezorClientThp
        client = cls(self.app, self.transport, model=None, mapping=None)
        client._write = self._wrap_write(client._write)  # type: ignore [Missing keyword parameter;;"SessionV1" is not assignable to "ThpSession"]
        client._read = self._wrap_read(client._read)  # type: ignore [Missing keyword parameter;;"SessionV1" is not assignable to "ThpSession"]
        client._invalidate = self._wrap_invalidate(client._invalidate)
        return client

    def reset_instance(self) -> None:
        self.transport.open(reopen=True)

        # debug-specific initialization
        self.ui: t.Any = DebugUI(self.debug)
        self.app.pin_callback = self.ui.get_pin
        self.app.button_callback = self.ui.button_request
        self.reset_debug_features()

        self.client = self._get_client()

        if self.client.is_connected():
            self.client.pairing.skip()
        self.sync_responses()

    def reset_debug_features(self) -> None:
        """Prepare the debugging session for a new testcase.

        Clears all debugging state that might have been modified by a testcase.
        """
        self.debug.input_wait_type = DebugWaitType.IMMEDIATE
        self.ui.clear()
        self.in_with_statement = False
        self.expected_responses: list[MessageFilter] | None = None
        self.actual_responses: list[protobuf.MessageType] = []
        self.filters: dict[
            type[protobuf.MessageType],
            t.Callable[[protobuf.MessageType], protobuf.MessageType],
        ] = {}
        self.reset_resp_mappings()

    def reset_resp_mappings(self) -> None:
        self.resp_mappings: dict[
            type[protobuf.MessageType],
            t.Callable[[protobuf.MessageType], protobuf.MessageType],
        ] = {}

    # === required overrides for the base class ===

    def _wrap_write(
        self, write_fn: t.Callable[[S, protobuf.MessageType], None]
    ) -> t.Callable[[S, protobuf.MessageType], None]:
        def wrapped_write(session: S, msg: protobuf.MessageType) -> None:
            __tracebackhide__ = True  # for pytest # pylint: disable=W0612
            filtered_msg = self._filter_message(msg)
            write_fn(session, filtered_msg)

        return wrapped_write

    def _wrap_read(
        self, read_fn: t.Callable[[S, float | None], protobuf.MessageType]
    ) -> t.Callable[[S, float | None], protobuf.MessageType]:
        def wrapped_read(
            session: S, timeout: float | None = None
        ) -> protobuf.MessageType:
            __tracebackhide__ = True  # for pytest # pylint: disable=W0612
            inner_resp = read_fn(session, timeout)
            resp = self._filter_message(inner_resp)
            self.actual_responses.append(resp)
            return resp

        return wrapped_read

    def _wrap_invalidate(
        self, invalidate_fn: t.Callable[[], None]
    ) -> t.Callable[[], None]:
        def wrapped_invalidate() -> None:
            __tracebackhide__ = True  # for pytest # pylint: disable=W0612
            invalidate_fn()
            self.reset_instance()

        return wrapped_invalidate

    @property
    def features(self) -> messages.Features:
        return self.client.features

    def refresh_features(self) -> messages.Features:
        return self.client.refresh_features()

    @property
    def channel(self) -> Channel:
        if self.is_thp():
            assert isinstance(self.client, TrezorClientThp)
            return self.client.channel
        raise AttributeError("Channel is not available for this protocol")

    @channel.setter
    def channel(self, channel: Channel) -> None:
        if self.is_thp():
            assert isinstance(self.client, TrezorClientThp)
            self.client.channel = channel
            # destroy the old interactive context associated with the previous channel
            # tests in device_tests/thp/test_handshake.py don't work without it
            self.client._interact_ctx = self.client._interact()
            return
        raise AttributeError("Channel is not available for this protocol")

    def is_protocol_v1(self) -> bool:
        return self.protocol_version is ProtocolVersion.V1

    def is_thp(self) -> bool:
        return self.protocol_version is ProtocolVersion.THP

    def _wrap_session(self, session: client.Session) -> DebugSession:
        dbg_session = t.cast(DebugSession, session)
        dbg_session.debug = self.debug
        dbg_session.test_ctx = self
        dbg_session.layout_type = self.layout_type
        return dbg_session

    def get_session(
        self,
        passphrase: (
            str | client.PassphraseSetting | None
        ) = client.PassphraseSetting.STANDARD_WALLET,
        derive_cardano: bool = False,
    ) -> DebugSession:
        session = self.client.get_session(
            passphrase=passphrase, derive_cardano=derive_cardano
        )
        return self._wrap_session(session)

    def get_seedless_session(self) -> DebugSession:
        return self.get_session(passphrase=None)

    def lock(self) -> None:
        self.client.lock()

    def ping(self, message: str) -> str:
        return self.client.ping(message)

    def use_pin_sequence(self, pins: t.Iterable[str]) -> None:
        """Respond to PIN prompts from device with the provided PINs.
        The sequence must be at least as long as the expected number of PIN prompts.
        """
        self.ui.pins = iter(pins)

    def use_mnemonic(self, mnemonic: str) -> None:
        """Use the provided mnemonic to respond to device.
        Only applies to T1, where device prompts the host for mnemonic words."""
        self.mnemonic = Mnemonic.normalize_string(mnemonic).split(" ")

    def sync_responses(self) -> None:
        """Synchronize Trezor device receiving with caller.

        When a failed test does not read out the response, the next caller will write
        a request, but read the previous response -- while the device had already sent
        and placed into queue the new response.

        This function will call `Ping` and read responses until it locates a `Success`
        with the expected text. This means that we are reading up-to-date responses.
        """
        if self.is_protocol_v1():
            protocol_v1.sync_responses(self.transport)
        else:
            self.channel.sync_responses()

    def mnemonic_callback(self, _: t.Any) -> str:
        word, pos = self.debug.read_recovery_word()
        if word:
            return word
        if pos:
            return self.mnemonic[pos - 1]

        raise RuntimeError("Unexpected call")

    def set_expected_responses(self, expected: ExpectedResponses) -> None:
        """Set a sequence of expected responses to session calls.

        Within a given with-block, the list of received responses from device must
        match the list of expected responses, otherwise an ``AssertionError`` is raised.

        If an expected response is given a field value other than ``None``, that field value
        must exactly match the received field value. If a given field is ``None``
        (or unspecified) in the expected response, the received field value is not
        checked.

        Each expected response can also be a tuple ``(bool, message)``. In that case, the
        expected response is only evaluated if the first field is ``True``.
        This is useful for differentiating sequences between Trezor models:

        >>> trezor_one = session.features.model == "1"
        >>> client.set_expected_responses([
        >>>     messages.ButtonRequest(code=ConfirmOutput),
        >>>     (trezor_one, messages.ButtonRequest(code=ConfirmOutput)),
        >>>     messages.Success(),
        >>> ])
        """
        if not self.in_with_statement:
            raise RuntimeError("Must be called inside 'with' statement")

        # make sure all items are (bool, message) tuples
        expected_with_validity = (
            e if isinstance(e, tuple) else (True, e) for e in expected
        )

        # only apply those items that are (True, message)
        self.expected_responses = [
            MessageFilter.from_message_or_type(expected)
            for valid, expected in expected_with_validity
            if valid
        ]
        self.actual_responses = []

    def set_filter(
        self,
        message_type: type[protobuf.MessageType],
        callback: t.Callable[[protobuf.MessageType], protobuf.MessageType] | None,
    ) -> None:
        """Configure a filter function for a specified message type.

        The `callback` must be a function that accepts a protobuf message, and returns
        a (possibly modified) protobuf message of the same type. Whenever a message
        is sent or received that matches `message_type`, `callback` is invoked on the
        message and its result is substituted for the original.

        Useful for test scenarios with an active malicious actor on the wire.
        """
        if not self.in_with_statement:
            raise RuntimeError("Must be called inside 'with' statement")

        if callback is None:
            del self.filters[message_type]
        else:
            self.filters[message_type] = callback

    def set_resp_mapping(
        self,
        message_type: type[protobuf.MessageType],
        callback: t.Callable[[protobuf.MessageType], protobuf.MessageType] | None,
    ) -> None:
        """Map received messages of `message_type` before they are checked against
        `set_expected_responses` at the end of the `with` block.

        The `callback` accepts a message and returns the message to compare instead.
        It does not change what is sent or what `session.call` returns.

        Useful when a response wraps the message to check, e.g. an `ExtAppResponse`
        carrying an app's own message.
        """
        if not self.in_with_statement:
            raise RuntimeError("Must be called inside 'with' statement")

        if callback is None:
            del self.resp_mappings[message_type]
        else:
            self.resp_mappings[message_type] = callback

    def _filter_message(self, msg: protobuf.MessageType) -> protobuf.MessageType:
        message_type = msg.__class__
        callback = self.filters.get(message_type)
        if callable(callback):
            return callback(deepcopy(msg))
        else:
            return msg

    @staticmethod
    def _map_resp_message(
        msg: protobuf.MessageType,
        resp_mappings: dict[
            type[protobuf.MessageType],
            t.Callable[[protobuf.MessageType], protobuf.MessageType],
        ],
    ) -> protobuf.MessageType:
        message_type = msg.__class__
        callback = resp_mappings.get(message_type)
        if callable(callback):
            return callback(deepcopy(msg))
        else:
            return msg

    def __enter__(self) -> TrezorTestContext:
        # For usage in with/expected_responses
        if self.in_with_statement:
            raise RuntimeError("Do not nest!")
        self.in_with_statement = True
        return self

    def __exit__(self, exc_type: t.Any, value: t.Any, _traceback: t.Any) -> None:
        __tracebackhide__ = True  # for pytest # pylint: disable=W0612

        # copy expected/actual responses and mappings before clearing them
        expected_responses = self.expected_responses
        actual_responses = self.actual_responses
        resp_mappings = self.resp_mappings

        # grab a copy of the inputflow generator to raise an exception through it
        if isinstance(self.ui, DebugUI):
            input_flow = self.ui.input_flow
        else:
            input_flow = None

        self.reset_debug_features()

        if exc_type is None:
            # If no other exception was raised, evaluate missed responses
            # (raises AssertionError on mismatch)
            self._verify_responses(expected_responses, actual_responses, resp_mappings)
        elif isinstance(input_flow, t.Generator):
            # Propagate the exception through the input flow, so that we see in
            # traceback where it is stuck.
            input_flow.throw(value)
        self.actual_responses = []

    @classmethod
    def _verify_responses(
        cls,
        expected: list[MessageFilter] | None,
        actual: list[protobuf.MessageType],
        resp_mappings: dict[
            type[protobuf.MessageType],
            t.Callable[[protobuf.MessageType], protobuf.MessageType],
        ],
    ) -> None:
        __tracebackhide__ = True  # for pytest # pylint: disable=W0612

        if expected is None:
            return

        for i, (exp, act) in enumerate(zip_longest(expected, actual)):
            if exp is None:
                output = cls._expectation_lines(expected, i)
                output.append("No more messages were expected, but we got:")
                for resp in actual[i:]:
                    output.append(
                        textwrap.indent(protobuf.format_message(resp), "    ")
                    )
                raise AssertionError("\n".join(output))

            act_mapped = cls._map_resp_message(act, resp_mappings)
            if act_mapped is None:
                output = cls._expectation_lines(expected, i)
                output.append("This and the following message was not received.")
                raise AssertionError("\n".join(output))

            if not exp.match(act_mapped):
                output = cls._expectation_lines(expected, i)
                output.append("Actually received:")
                output.append(textwrap.indent(protobuf.format_message(act), "    "))
                raise AssertionError("\n".join(output))

    @staticmethod
    def _expectation_lines(expected: list[MessageFilter], current: int) -> list[str]:
        start_at = max(current - EXPECTED_RESPONSES_CONTEXT_LINES, 0)
        stop_at = min(current + EXPECTED_RESPONSES_CONTEXT_LINES + 1, len(expected))
        output: list[str] = []
        output.append("Expected responses:")
        if start_at > 0:
            output.append(f"    (...{start_at} previous responses omitted)")
        for i in range(start_at, stop_at):
            exp = expected[i]
            prefix = "    " if i != current else ">>> "
            output.append(textwrap.indent(exp.to_string(), prefix))
        if stop_at < len(expected):
            omitted = len(expected) - stop_at
            output.append(f"    (...{omitted} following responses omitted)")

        output.append("")
        return output

    def set_input_flow(
        self,
        input_flow: InputFlowType | t.Callable[[], InputFlowType],
    ) -> None:
        """Configure a sequence of input events for the current with-block.

        The `input_flow` must be a generator function. A `yield` statement in the
        input flow function waits for a ButtonRequest from the device, and returns
        its code.

        Example usage:

        >>> def input_flow():
        >>>     # wait for first button prompt
        >>>     code = yield
        >>>     assert code == ButtonRequestType.Other
        >>>     # press No
        >>>     client.debug.press_no()
        >>>
        >>>     # wait for second button prompt
        >>>     yield
        >>>     # press Yes
        >>>     client.debug.press_yes()
        >>>
        >>> with client:
        >>>     client.set_input_flow(input_flow)
        >>>     some_call(session)
        """
        if not self.in_with_statement:
            raise RuntimeError("Must be called inside 'with' statement")

        if callable(input_flow):
            input_flow = input_flow()
        if not hasattr(input_flow, "send"):
            raise RuntimeError("input_flow should be a generator function")
        self.ui.input_flow = input_flow

        next(input_flow)  # start the generator

    def wipe_device(self, reseed: bool = True) -> None:
        """Wipe device storage.

        Unless disabled via `reseed=False`, reseed the device before wiping,
        so that we get consistent storage contents (specifically device id)
        after the wipe.
        """
        if reseed and self.is_emulator:
            self.debug.reseed(0)
        if not self.debug.has_wipe:
            self.client._get_any_session().call(
                messages.WipeDevice(),
                expect=messages.Success,
            )
        else:
            self.debug._call(messages.WipeDevice(), expect=messages.Success)
        self.reset_instance()

    def restart_event_loop(self) -> None:
        assert self.model in models.CORE_MODELS
        if self.is_thp():
            # device should not be restarted while handling THP ACK from host
            self.sync_responses()

        self.debug._write(messages.DebugLinkStop())
        # wait until MicroPython event loop is available after a restart
        self.debug._call(messages.DebugLinkGetState(return_empty_state=True))


def load_device(
    session: client.Session,
    mnemonic: str | t.Iterable[str],
    pin: str | None,
    passphrase_protection: bool,
    label: str | None,
    skip_checksum: bool = False,
    needs_backup: bool = False,
    no_backup: bool = False,
    unfinished_backup: bool | None = None,
) -> None:
    if isinstance(mnemonic, str):
        mnemonic = [mnemonic]

    mnemonics = [Mnemonic.normalize_string(m) for m in mnemonic]

    if session.features.initialized:
        raise RuntimeError(
            "Device is initialized already. Call device.wipe() and try again."
        )

    session.call(
        messages.LoadDevice(
            mnemonics=mnemonics,
            pin=pin,
            passphrase_protection=passphrase_protection,
            label=label,
            skip_checksum=skip_checksum,
            needs_backup=needs_backup,
            no_backup=no_backup,
            unfinished_backup=unfinished_backup,
        ),
        expect=messages.Success,
    )
    session.refresh_features()


def load_extapp(session: client.Session, tapp_file: Path) -> int:
    # Tests always want the freshly built binary: without `match_fingerprint`, the
    # device keeps serving an already installed app with the same id/version.
    # With it, the installed app is reused only if its fingerprint matches.
    return extapp.load_tapp(session, tapp_file, match_fingerprint=True)


# keep the old name for compatibility
load_device_by_mnemonic = load_device


def prodtest_t1(session: client.Session) -> None:
    if session.features.bootloader_mode is not True:
        raise RuntimeError("Device must be in bootloader mode")

    session.call(
        messages.ProdTestT1(
            payload=b"\x00\xff\x55\xaa\x66\x99\x33\xccABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!\x00\xff\x55\xaa\x66\x99\x33\xcc"
        ),
        expect=messages.Success,
    )


def optiga_set_sec_max(debug: DebugLink) -> None:
    debug._call(messages.DebugLinkOptigaSetSecMax())


def set_log_filter(debug: DebugLink, filter: str) -> None:
    debug._call(messages.DebugLinkSetLogFilter(filter=filter))


class DisplayStyle(Enum):
    Hidden = "Hidden"
    Shown = "Shown"
    LastOnly = "LastOnly"
    LastWithMarker = "LastWithMarker"


class ScreenButtons:
    def __init__(self, layout_type: LayoutType) -> None:
        assert layout_type in (LayoutType.Bolt, LayoutType.Delizia, LayoutType.Eckhart)
        self.layout_type = layout_type

    def _width(self) -> int:
        if self.layout_type in (LayoutType.Bolt, LayoutType.Delizia):
            return 240
        elif self.layout_type is LayoutType.Eckhart:
            return 380
        else:
            raise ValueError("Wrong layout type")

    def _height(self) -> int:
        if self.layout_type in (LayoutType.Bolt, LayoutType.Delizia):
            return 240
        elif self.layout_type is LayoutType.Eckhart:
            return 520
        else:
            raise ValueError("Wrong layout type")

    def _grid(self, dim: int, grid_cells: int, cell: int) -> int:
        assert cell < grid_cells
        step = dim // grid_cells
        ofs = step // 2
        return cell * step + ofs

    # 3 columns, 4 rows, 1st row is input area
    def _grid35(self, x: int, y: int) -> Coords:
        assert x < 3, y < 5
        return self._grid(self._width(), 3, x), self._grid(self._height(), 5, y)

    def _grid55(self, x: int, y: int) -> Coords:
        assert x < 5, y < 5
        return self._grid(self._width(), 5, x), self._grid(self._height(), 5, y)

    # TODO: do not expose this
    # 3 columns, 3 rows, 1st row is input area
    def grid34(self, x: int, y: int) -> Coords:
        assert x < 3, y < 4
        return self._grid(self._width(), 3, x), self._grid(self._height(), 4, y)

    # 2 columns, 3 rows, first two are header and description
    def _grid25(self, x: int, y: int) -> Coords:
        assert x < 2, y < 5
        return self._grid(self._width(), 2, x), self._grid(self._height(), 5, y)

    # Horizontal coordinates
    def _left(self) -> int:
        return self._grid(self._width(), 3, 0)

    def _mid(self) -> int:
        return self._grid(self._width(), 3, 1)

    def _right(self) -> int:
        return self._grid(self._width(), 3, 2)

    # Vertical coordinates
    def _top(self) -> int:
        return self._grid(self._height(), 6, 0)

    def _bottom(self) -> int:
        return self._grid(self._height(), 6, 5)

    # Buttons

    # Right bottom
    def ok(self) -> Coords:
        return (self._right(), self._bottom())

    # Left bottom
    def cancel(self) -> Coords:
        return (self._left(), self._bottom())

    # Mid bottom
    def info(self) -> Coords:
        return (self._mid(), self._bottom())

    # Menu/close menu button
    def menu(self) -> Coords:
        return self._grid55(4, 0)

    # Header back button
    def back(self) -> Coords:
        if self.layout_type is LayoutType.Eckhart:
            return self._grid55(0, 0)
        else:
            raise ValueError("Wrong layout type")

    # Center of the screen
    def tap_to_confirm(self) -> Coords:
        assert self.layout_type is LayoutType.Delizia
        return (self._grid(self._width(), 1, 0), self._grid(self._width(), 1, 0))

    # Yes/No decision component
    def ui_yes(self) -> Coords:
        if self.layout_type is LayoutType.Delizia:
            return self.grid34(2, 2)
        elif self.layout_type is LayoutType.Eckhart:
            return self.ok()
        else:
            raise ValueError("Wrong layout type")

    def ui_no(self) -> Coords:
        if self.layout_type is LayoutType.Delizia:
            return self.grid34(0, 2)
        elif self.layout_type is LayoutType.Eckhart:
            return self.cancel()
        else:
            raise ValueError("Wrong layout type")

    # +/- buttons in number input component
    def number_input_minus(self) -> Coords:
        if self.layout_type is LayoutType.Bolt:
            return (self._left(), self._grid(self._height(), 5, 1))
        elif self.layout_type is LayoutType.Delizia:
            return (self._left(), self._grid(self._height(), 5, 3))
        elif self.layout_type is LayoutType.Eckhart:
            return self.grid34(0, 2)
        else:
            raise ValueError("Wrong layout type")

    def number_input_plus(self) -> Coords:
        if self.layout_type is LayoutType.Bolt:
            return (self._right(), self._grid(self._height(), 5, 1))
        elif self.layout_type is LayoutType.Delizia:
            return (self._right(), self._grid(self._height(), 5, 3))
        elif self.layout_type is LayoutType.Eckhart:
            return self.grid34(2, 2)
        else:
            raise ValueError("Wrong layout type")

    def word_count_all_word(self, word_count: int) -> Coords:
        assert word_count in (12, 18, 20, 24, 33)
        if self.layout_type is LayoutType.Bolt:
            coords_map = {
                12: self.grid34(0, 2),
                18: self.grid34(1, 2),
                20: self.grid34(2, 2),
                24: self.grid34(1, 3),
                33: self.grid34(2, 3),
            }
        elif self.layout_type is LayoutType.Delizia:
            coords_map = {
                12: self.grid34(0, 1),
                18: self.grid34(2, 1),
                20: self.grid34(0, 2),
                24: self.grid34(2, 2),
                33: self.grid34(2, 3),
            }
        elif self.layout_type is LayoutType.Eckhart:
            coords_map = {
                12: self._grid35(0, 2),
                18: self._grid35(2, 2),
                20: self._grid35(0, 3),
                24: self._grid35(2, 3),
                33: self._grid35(2, 4),
            }
        else:
            raise ValueError("Wrong layout type")

        return coords_map[word_count]

    def word_count_all_cancel(self) -> Coords:
        if self.layout_type is LayoutType.Bolt:
            return self.grid34(0, 3)
        elif self.layout_type is LayoutType.Delizia:
            return self.grid34(0, 3)
        elif self.layout_type is LayoutType.Eckhart:
            return self._grid35(0, 4)
        else:
            raise ValueError("Wrong layout type")

    def word_count_repeated_word(self, word_count: int) -> Coords:
        assert word_count in (20, 33)
        if self.layout_type is LayoutType.Bolt:
            coords_map = {
                20: self.grid34(1, 2),
                33: self.grid34(2, 2),
            }
        elif self.layout_type is LayoutType.Delizia:
            coords_map = {
                20: self.grid34(0, 1),
                33: self.grid34(2, 1),
            }
        elif self.layout_type is LayoutType.Eckhart:
            coords_map = {
                20: self._grid35(1, 2),
                33: self._grid35(1, 3),
            }
        else:
            raise ValueError("Wrong layout type")

        return coords_map[word_count]

    def word_count_repeated_cancel(self) -> Coords:
        if self.layout_type is LayoutType.Bolt:
            return self.grid34(0, 2)
        elif self.layout_type is LayoutType.Delizia:
            return self.grid34(0, 3)
        elif self.layout_type is LayoutType.Eckhart:
            return self._grid35(1, 4)
        else:
            raise ValueError("Wrong layout type")

    # select word component buttons
    def word_check_words(self) -> list[Coords]:
        if self.layout_type in (LayoutType.Bolt, LayoutType.Delizia):
            return [
                (self._mid(), self._grid(self._height(), 4, 1)),
                (self._mid(), self._grid(self._height(), 4, 2)),
                (self._mid(), self._grid(self._height(), 4, 3)),
            ]
        elif self.layout_type is LayoutType.Eckhart:
            return [
                (self._mid(), self._grid(self._height(), 5, 2)),
                (self._mid(), self._grid(self._height(), 5, 3)),
                (self._mid(), self._grid(self._height(), 5, 4)),
            ]
        else:
            raise ValueError("Wrong layout type")

    # vertical menu buttons
    def vertical_menu_items(self) -> list[Coords]:
        if self.layout_type is LayoutType.Delizia:
            return [
                (self._mid(), self._grid(self._height(), 4, 1)),
                (self._mid(), self._grid(self._height(), 4, 2)),
                (self._mid(), self._grid(self._height(), 4, 3)),
            ]
        elif self.layout_type is LayoutType.Eckhart:
            return [
                (self._mid(), self._grid(self._height(), 5, 1)),
                (self._mid(), self._grid(self._height(), 5, 2)),
                (self._mid(), self._grid(self._height(), 5, 3)),
            ]
        else:
            raise ValueError("Wrong layout type")

    # vertical menu buttons
    def vertical_menu_prev_next(self) -> list[Coords]:
        if self.layout_type is LayoutType.Delizia:
            return [
                (self._left(), self._grid(self._height(), 4, 3)),
                (self._right(), self._grid(self._height(), 4, 3)),
            ]
        else:
            raise ValueError("Wrong layout type")

    def actionbar_left(self) -> Coords:
        """Left button of the ActionBar."""
        if self.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            return (self._left(), self._bottom())
        else:
            raise ValueError("Wrong layout type")

    def actionbar_right(self) -> Coords:
        """Right button of the ActionBar."""
        if self.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            return (self._right(), self._bottom())
        else:
            raise ValueError("Wrong layout type")

    # Pin/passphrase keyboards
    def pin_passphrase_index(self, idx: int) -> Coords:
        assert idx < 10
        if idx == 9:
            idx = 10  # last digit is in the middle
        return self.pin_passphrase_grid(idx % 3, idx // 3)

    def pin_passphrase_grid(self, x: int, y: int) -> Coords:
        y += 1  # first line is empty
        return self._grid35(x, y)

    # PIN/passphrase input
    def pin_passphrase_input(self) -> Coords:
        return (self._mid(), self._top())

    def pin_passphrase_erase(self) -> Coords:
        return self.pin_passphrase_grid(0, 3)

    def passphrase_confirm(self) -> Coords:
        if self.layout_type in (LayoutType.Bolt, LayoutType.Eckhart):
            return self.pin_passphrase_grid(2, 3)
        elif self.layout_type is LayoutType.Delizia:
            return self._grid55(4, 0)
        else:
            raise ValueError("Wrong layout type")

    def pin_confirm(self) -> Coords:
        return self.pin_passphrase_grid(2, 3)

    # Mnemonic keyboard
    def mnemonic_from_index(self, idx: int) -> Coords:
        assert idx < 9
        return self.mnemonic_grid(idx)

    def mnemonic_grid(self, idx: int) -> Coords:
        grid_x = idx % 3
        grid_y = idx // 3 + 1  # first line is empty
        if self.layout_type in (LayoutType.Bolt, LayoutType.Delizia):
            return self.grid34(grid_x, grid_y)
        elif self.layout_type is LayoutType.Eckhart:
            return self._grid35(grid_x, grid_y)
        else:
            raise ValueError("Wrong layout type")

    def mnemonic_erase(self) -> Coords:
        if self.layout_type in (LayoutType.Bolt, LayoutType.Delizia):
            return (self._left(), self._top())
        elif self.layout_type is LayoutType.Eckhart:
            return self._grid35(0, 4)
        else:
            raise ValueError("Wrong layout type")

    def mnemonic_confirm(self) -> Coords:
        if self.layout_type in (LayoutType.Bolt, LayoutType.Delizia):
            return (self._mid(), self._top())
        elif self.layout_type is LayoutType.Eckhart:
            return self._grid35(2, 4)
        else:
            raise ValueError("Wrong layout type")


BUTTON_LETTERS_BIP39 = ("abc", "def", "ghi", "jkl", "mno", "pqr", "stu", "vwx", "yz")
BUTTON_LETTERS_SLIP39 = ("ab", "cd", "ef", "ghij", "klm", "nopq", "rs", "tuv", "wxyz")

# fmt: off
PASSPHRASE_LOWERCASE_BOLT = (" ", "abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz", "*#")
PASSPHRASE_LOWERCASE_DE = ("abc", "def", "ghi", "jkl", "mno", "pq", "rst", "uvw", "xyz", " *#")
PASSPHRASE_UPPERCASE_BOLT = (" ", "ABC", "DEF", "GHI", "JKL", "MNO", "PQRS", "TUV", "WXYZ", "*#")
PASSPHRASE_UPPERCASE_DE = ("ABC", "DEF", "GHI", "JKL", "MNO", "PQ", "RST", "UVW", "XYZ", " *#")
PASSPHRASE_DIGITS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")
PASSPHRASE_SPECIAL = ("_<>", ".:@", "/|\\", "!()", "+%&", "-[]", "?{}", ",'`", ";\"~", "$^=")
# fmt: on

LABEL_LOWERCASE_ECKHART = PASSPHRASE_LOWERCASE_DE
LABEL_UPPERCASE_ECKHART = PASSPHRASE_UPPERCASE_DE
LABEL_DIGITS = PASSPHRASE_DIGITS
LABEL_SPECIAL = PASSPHRASE_SPECIAL


class ButtonActions:
    def __init__(self, debuglink: DebugLink) -> None:
        self.debuglink = debuglink

    def _passphrase_choices(self, char: str) -> tuple[str, ...]:
        if char in " *#" or char.islower():
            if self.debuglink.layout_type is LayoutType.Bolt:
                return PASSPHRASE_LOWERCASE_BOLT
            elif self.debuglink.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
                return PASSPHRASE_LOWERCASE_DE
            else:
                raise ValueError("Wrong layout type")
        elif char.isupper():
            if self.debuglink.layout_type is LayoutType.Bolt:
                return PASSPHRASE_UPPERCASE_BOLT
            elif self.debuglink.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
                return PASSPHRASE_UPPERCASE_DE
            else:
                raise ValueError("Wrong layout type")
        elif char.isdigit():
            return PASSPHRASE_DIGITS
        else:
            return PASSPHRASE_SPECIAL

    def _label_choices(self, char: str) -> tuple[str, ...]:
        if char in " *#" or char.islower():
            if self.debuglink.layout_type is LayoutType.Eckhart:
                return LABEL_LOWERCASE_ECKHART
            else:
                raise ValueError("Wrong layout type")
        elif char.isupper():
            if self.debuglink.layout_type is LayoutType.Eckhart:
                return LABEL_UPPERCASE_ECKHART
            else:
                raise ValueError("Wrong layout type")
        elif char.isdigit():
            return PASSPHRASE_DIGITS
        else:
            return PASSPHRASE_SPECIAL

    def passphrase(self, char: str) -> tuple[Coords, int]:
        choices = self._passphrase_choices(char)
        idx = next(i for i, letters in enumerate(choices) if char in letters)
        click_amount = choices[idx].index(char) + 1
        return self.debuglink.screen_buttons.pin_passphrase_index(idx), click_amount

    def label(self, char: str) -> tuple[Coords, int]:
        choices = self._label_choices(char)
        idx = next(i for i, letters in enumerate(choices) if char in letters)
        click_amount = choices[idx].index(char) + 1
        return self.debuglink.screen_buttons.pin_passphrase_index(idx), click_amount

    def type_word(self, word: str, is_slip39: bool = False) -> t.Iterator[Coords]:
        if is_slip39:
            yield from self._type_word_slip39(word)
        else:
            yield from self._type_word_bip39(word)

    def _type_word_slip39(self, word: str) -> t.Iterator[Coords]:
        for letter in word:
            idx = next(
                i
                for i, letters in enumerate(BUTTON_LETTERS_SLIP39)
                if letter in letters
            )
            yield self.debuglink.screen_buttons.mnemonic_from_index(idx)

    def _type_word_bip39(self, word: str) -> t.Iterator[Coords]:
        coords_prev: Coords | None = None
        for letter in word:
            time.sleep(0.1)  # not being so quick to miss something
            coords, amount = self._letter_coords_and_amount(letter)
            # If the button is the same as for the previous letter,
            # waiting a second before pressing it again.
            if coords == coords_prev:
                time.sleep(1.1)
            coords_prev = coords
            for _ in range(amount):
                yield coords

    def _letter_coords_and_amount(self, letter: str) -> tuple[Coords, int]:
        idx = next(
            i for i, letters in enumerate(BUTTON_LETTERS_BIP39) if letter in letters
        )
        click_amount = BUTTON_LETTERS_BIP39[idx].index(letter) + 1
        return self.debuglink.screen_buttons.mnemonic_from_index(idx), click_amount

    def _navigate_to_caesar_menu_item(self, idx: int) -> str:
        """Move to the nth item of the menu carousel and select it."""
        layout = self.debuglink.synchronize_at("SimpleChoice")
        current = layout.active_page()
        for _ in range(idx - current):
            self.debuglink.press_right()
        for _ in range(current - idx):
            self.debuglink.press_left()
        layout = self.debuglink.read_layout()
        assert layout.active_page() == idx
        current_choice = layout.find_unique_value_by_key("current_choice", {}, dict)
        self.debuglink.press_middle()
        return current_choice.get("content", "")

    def close_menu(self) -> None:
        """Close the menu carousel (Caesar) by moving to its first item and
        pressing the cross."""
        assert self.debuglink.layout_type is LayoutType.Caesar
        layout = self.debuglink.synchronize_at("SimpleChoice")
        for _ in range(layout.active_page() + 1):
            self.debuglink.press_left()

    def navigate_to_menu_item(self, idx: int) -> str:
        """Navigate to the nth item in the vertical menu. Starts from 0. Returns the selected item text."""
        if self.debuglink.layout_type is LayoutType.Caesar:
            return self._navigate_to_caesar_menu_item(idx)
        item_buttons = self.debuglink.screen_buttons.vertical_menu_items()
        layout = self.debuglink.read_layout()
        if self.debuglink.layout_type is LayoutType.Delizia:
            # fido multi-screen menu with 2 items per screen
            if "PagedVerticalMenu" in layout.all_components():
                items_per_screen = 2
                # get to the correct screen
                for _ in range(idx // items_per_screen):
                    self.debuglink.swipe_up()
                    assert (
                        "PagedVerticalMenu"
                        in self.debuglink.read_layout().all_components()
                    )
                # click the correct item
                new_idx = idx % items_per_screen
                selected_item_text = (
                    self.debuglink.read_layout().vertical_menu_content()[new_idx]
                )
                self.debuglink.click(item_buttons[new_idx])
                return selected_item_text
            elif "ScrolledVerticalMenu" in layout.all_components():
                _prev, next = self.debuglink.screen_buttons.vertical_menu_prev_next()
                menu = layout.find_unique_value_by_key(
                    key="menu_items", default=None, only_type=dict
                )
                if menu["has_next"]:  # multi-screen variant
                    items_per_screen = 2
                    # get to the correct screen
                    for _ in range(idx // items_per_screen):
                        menu = self.debuglink.read_layout().find_unique_value_by_key(
                            key="menu_items", default=None, only_type=dict
                        )
                        assert menu["has_next"]
                        self.debuglink.click(next)
                    # click the correct item
                    assert (
                        "ScrolledVerticalMenu"
                        in self.debuglink.read_layout().all_components()
                    )
                    idx = idx % items_per_screen
                else:  # single-screen variant
                    assert len(item_buttons) > idx
                menu = self.debuglink.read_layout().find_unique_value_by_key(
                    key="menu_items", default=None, only_type=dict
                )
                selected_item = menu["current"][idx]
                selected_item_text = selected_item.get(
                    "item", selected_item.get("cancel")
                )
                self.debuglink.click(item_buttons[idx])
                return selected_item_text
            # single-screen static menu
            # FIXME: remove this when the ScrollableVerticalMenu is implemented everywhere
            else:
                assert len(item_buttons) > idx
                button_objects = (
                    self.debuglink.read_layout().find_objects_with_key_and_value(
                        "component", "Button"
                    )
                )
                selected_button = button_objects[idx]
                selected_item_text = selected_button.get("text", "")
                self.debuglink.click(item_buttons[idx])
                return selected_item_text
        elif self.debuglink.layout_type is LayoutType.Eckhart:
            assert "VerticalMenu" in layout.all_components()
            # swipe up until the idx item gets to the first position
            for _ in range(idx):
                self.debuglink.swipe_up()
            layout = self.debuglink.read_layout()
            assert "VerticalMenu" in layout.all_components()
            # click the first item
            selected_item_text = layout.vertical_menu_content()[idx]
            self.debuglink.click(item_buttons[0])
            return selected_item_text
        else:
            raise ValueError("Wrong layout type")
