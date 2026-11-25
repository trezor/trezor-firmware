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

from trezorlib import device, messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import TrezorFailure
from trezorlib.messages import SafetyCheckLevel
from trezorlib.solana import get_public_key
from trezorlib.tools import parse_path

from ...common import parametrize_using_common_fixtures
from ...input_flows import InputFlowConfirmAllWarnings

pytestmark = [pytest.mark.altcoin, pytest.mark.solana, pytest.mark.models("core")]


@parametrize_using_common_fixtures(
    "solana/get_public_key.json",
)
def test_solana_get_public_key(session: Session, parameters, result):
    actual_result = get_public_key(
        session, address_n=parse_path(parameters["path"]), show_display=True
    )

    assert actual_result.hex() == result["expected_public_key"]


def test_unknown_path(session: Session):
    UNKNOWN_PATH = parse_path("m/44h/501h/1000h/0h")
    with session.test_ctx as client:
        client.set_expected_responses([messages.Failure])

        with pytest.raises(TrezorFailure, match="Forbidden key path"):
            # account number is too high
            get_public_key(session, UNKNOWN_PATH, show_display=True)

    # disable safety checks
    device.apply_settings(session, safety_checks=SafetyCheckLevel.PromptTemporarily)

    with session.test_ctx as client:
        client.set_expected_responses(
            [
                messages.ButtonRequest(
                    code=messages.ButtonRequestType.UnknownDerivationPath
                ),
                messages.ButtonRequest(code=messages.ButtonRequestType.PublicKey),
                messages.SolanaPublicKey,
            ]
        )
        IF = InputFlowConfirmAllWarnings(session)
        client.set_input_flow(IF.get())
        # try again with a warning
        get_public_key(session, UNKNOWN_PATH, show_display=True)

    with session.test_ctx as client:
        # no warning is displayed when the call is silent
        client.set_expected_responses([messages.SolanaPublicKey])
        get_public_key(session, UNKNOWN_PATH, show_display=False)
