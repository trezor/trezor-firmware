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

import binascii
import json

import pytest

from trezorlib import messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutType
from trezorlib.exceptions import Cancelled, TrezorFailure
from trezorlib.tools import Address, parse_path

from .common import COMMON_FIXTURES_DIR, parametrize_using_common_fixtures
from .generated import messages as app_messages
from .input_flows import InputFlowConfirmAllWarnings

pytestmark = [pytest.mark.altcoin, pytest.mark.tron, pytest.mark.models("core")]


def sign_tx(session: Session, address_n: Address, raw_data: bytes) -> bytes:
    """Sign a transaction given as a node encodes it, its `raw_data_hex`."""
    response = session.call(
        app_messages.TronSignTx(address_n=address_n, raw_data=raw_data),
        expect=messages.TronSignature,
    )
    return response.signature


@parametrize_using_common_fixtures("sign_tx.json")
def test_sign_tx(session: Session, parameters: dict, result: dict):
    address_n = parse_path(parameters["address_n"])
    raw_data = bytes.fromhex(parameters["raw_data_hex"])

    with session.test_ctx as client:
        if not session.debug.legacy_debug:
            client.set_input_flow(InputFlowConfirmAllWarnings(client).get())
        if "signature" in result:
            signature = sign_tx(session, address_n, raw_data)
            assert signature == binascii.unhexlify(result["signature"])
        elif "error_message" in result:
            with pytest.raises(TrezorFailure, match=result["error_message"]):
                sign_tx(session, address_n, raw_data)
        else:
            assert False, "Invalid expected result"


@pytest.mark.parametrize(
    "fixture",
    [
        "TransferContract",
        "Note_hello_world",
        "TriggerSmartContract_USDT_transfer",
        "Stake_for_Energy",
        "Claim_Voting_Rewards_different_owner",
        "Claim_Unfrozen_Balance_different_owner",
    ],
)
def test_cancel_sign_tx(session: Session, fixture: str):
    raw_data, address_n = build_from_fixture(fixture)

    def input_flow():
        yield
        session.cancel()

    with pytest.raises(Cancelled), session.test_ctx as client:
        client.set_input_flow(input_flow)
        sign_tx(session, address_n, raw_data)


@pytest.mark.parametrize(
    "fixture",
    [
        # "TransferContract",
        "Stake_for_Energy",
        "Stake_for_Bandwidth",
        "TriggerSmartContract_USDT_transfer",
    ],
)
def test_ui_cancel_flow(session: Session, fixture: str):
    raw_data, address_n = build_from_fixture(fixture)

    def ui_cancel_flow():
        yield
        if session.layout_type == LayoutType.Caesar:
            session.debug.press_right()
        else:
            session.debug.press_yes()
        yield
        session.debug.press_no()  # Wrong staking reason / wrong amount / wrong token

    with pytest.raises(Cancelled), session.test_ctx as client:
        client.set_input_flow(ui_cancel_flow)
        sign_tx(session, address_n, raw_data)


@pytest.mark.parametrize(
    "fixture",
    [
        "TriggerSmartContract_unknown_contract",
    ],
)
def test_ui_cancel_unknown_contract(session: Session, fixture: str):
    raw_data, address_n = build_from_fixture(fixture)

    def ui_cancel_flow():
        yield
        session.debug.press_yes()  # Accept warning
        yield
        session.debug.press_yes()  # Accept contract address
        yield
        session.debug.press_no()  # Data feels wrong

    with pytest.raises(Cancelled), session.test_ctx as client:
        client.set_input_flow(ui_cancel_flow)
        sign_tx(session, address_n, raw_data)


def build_from_fixture(name: str) -> tuple[bytes, Address]:
    fixtures = json.loads((COMMON_FIXTURES_DIR / "sign_tx.json").read_text())
    entry = next(t for t in fixtures["tests"] if t.get("name") == name)
    params = entry["parameters"]
    return bytes.fromhex(params["raw_data_hex"]), parse_path(params["address_n"])
