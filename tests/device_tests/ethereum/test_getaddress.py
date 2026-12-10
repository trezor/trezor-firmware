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

import pytest

from trezorlib import device, ethereum, messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import TrezorFailure
from trezorlib.tools import parse_path

from ...common import parametrize_using_common_fixtures
from ...input_flows import InputFlowShowAddressQRCode

pytestmark = [pytest.mark.altcoin, pytest.mark.ethereum]


@parametrize_using_common_fixtures("ethereum/getaddress.json")
def test_getaddress(session: Session, parameters, result):
    address_n = parse_path(parameters["path"])
    assert (
        ethereum.get_address(session, address_n, show_display=True) == result["address"]
    )


@pytest.mark.models("core", reason="No input flow for T1")
@parametrize_using_common_fixtures("ethereum/getaddress.json")
def test_getaddress_chunkify_details(session: Session, parameters, result):
    with session.test_ctx as client:
        IF = InputFlowShowAddressQRCode(session)
        client.set_input_flow(IF.get())
        address_n = parse_path(parameters["path"])
        assert (
            ethereum.get_address(session, address_n, show_display=True, chunkify=True)
            == result["address"]
        )


@pytest.mark.models("legacy", reason="Core is covered by unit tests")
@pytest.mark.parametrize(
    "request_type",
    (
        "get_address_show",
        "get_address",
        "sign_message",
        "sign_tx",
        "sign_tx_eip1559",
        "sign_typed_data_hash",
    ),
)
def test_slip25_locked_with_safety_checks_disabled(session: Session, request_type: str):
    # A SLIP-25 path is rejected at every safety check level.
    device.apply_settings(
        session, safety_checks=messages.SafetyCheckLevel.PromptTemporarily
    )

    address_n = parse_path("m/10025h/60h/0h/0/0")
    to = "0x1d1c328764a41bda0492b66baa30c4a339ff85ef"
    with (
        session.test_ctx as client,
        pytest.raises(TrezorFailure, match="Forbidden key path"),
    ):
        client.set_expected_responses([messages.Failure])
        if request_type == "sign_message":
            ethereum.sign_message(session, address_n, "message")
        elif request_type == "sign_tx":
            ethereum.sign_tx(
                session,
                address_n,
                nonce=0,
                gas_price=20,
                gas_limit=21000,
                to=to,
                value=10,
                chain_id=1,
            )
        elif request_type == "sign_tx_eip1559":
            ethereum.sign_tx_eip1559(
                session,
                address_n,
                nonce=0,
                gas_limit=21000,
                to=to,
                value=10,
                chain_id=1,
                max_gas_fee=20,
                max_priority_fee=1,
            )
        elif request_type == "sign_typed_data_hash":
            ethereum.sign_typed_data_hash(session, address_n, bytes(32), bytes(32))
        else:
            ethereum.get_address(
                session, address_n, show_display=request_type == "get_address_show"
            )
