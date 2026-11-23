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

from trezorlib.cardano import (
    create_address_parameters,
    get_address,
    get_authenticated_address,
    get_public_key,
    parse_optional_bytes,
)
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import TrezorFailure
from trezorlib.messages import CardanoAddressType, CardanoDerivationType
from trezorlib.tools import parse_path

from ...common import parametrize_using_common_fixtures
from ...input_flows import InputFlowShowXpubQRCode

pytestmark = [pytest.mark.altcoin, pytest.mark.cardano, pytest.mark.models("core")]


@parametrize_using_common_fixtures(
    "cardano/get_address_byron.json",
    "cardano/get_address_byron.slip39.json",
    "cardano/get_base_address.json",
    "cardano/get_base_address_with_staking_key_hash.json",
    "cardano/get_base_address_with_script_hashes.json",
    "cardano/get_enterprise_address.json",
    "cardano/get_pointer_address.json",
    "cardano/get_reward_address.json",
    "cardano/get_base_address.derivations.json",
)
@pytest.mark.parametrize("chunkify", (True, False))
def test_cardano_get_address(session: Session, chunkify: bool, parameters, result):
    # session.init_device(new_session=True, derive_cardano=True)

    derivation_type = CardanoDerivationType.__members__[
        parameters.get("derivation_type", "ICARUS_TREZOR")
    ]

    address = get_address(
        session,
        address_parameters=create_address_parameters(
            address_type=getattr(
                CardanoAddressType, parameters["address_type"].upper()
            ),
            address_n=(
                parse_path(parameters.get("path")) if "path" in parameters else None
            ),
            address_n_staking=(
                parse_path(parameters.get("staking_path"))
                if "staking_path" in parameters
                else None
            ),
            staking_key_hash=parse_optional_bytes(parameters.get("staking_key_hash")),
            block_index=parameters.get("block_index"),
            tx_index=parameters.get("tx_index"),
            certificate_index=parameters.get("certificate_index"),
            script_payment_hash=parse_optional_bytes(
                parameters.get("script_payment_hash")
            ),
            script_staking_hash=parse_optional_bytes(
                parameters.get("script_staking_hash")
            ),
        ),
        protocol_magic=parameters["protocol_magic"],
        network_id=parameters["network_id"],
        show_display=True,
        derivation_type=derivation_type,
        chunkify=chunkify,
    )
    assert address == result["expected_address"]


def test_cardano_get_address_network_id_overflow(session: Session):
    # Network id 0x11 would turn the base address (type 0) into a mainnet
    # address with a script payment part (type 1).
    with pytest.raises(TrezorFailure, match="Invalid network id"):
        get_address(
            session,
            address_parameters=create_address_parameters(
                address_type=CardanoAddressType.BASE,
                address_n=parse_path("m/1852h/1815h/0h/0/0"),
                address_n_staking=parse_path("m/1852h/1815h/0h/2/0"),
            ),
            network_id=0x11,
        )


def test_cardano_get_address_mac(session: Session):
    def get_mac(**kwargs) -> bytes | None:
        return get_authenticated_address(
            session, address_parameters=create_address_parameters(**kwargs)
        ).mac

    staking_path = parse_path("m/1852h/1815h/0h/2/0")

    assert get_mac(
        address_type=CardanoAddressType.BASE,
        address_n=parse_path("m/1852h/1815h/0h/0/0"),
        address_n_staking=staking_path,
    )

    # The wallet does not control the payment part.
    mac = get_mac(
        address_type=CardanoAddressType.BASE_SCRIPT_KEY,
        address_n=None,
        script_payment_hash=bytes(28),
        address_n_staking=staking_path,
    )
    assert mac is None


@parametrize_using_common_fixtures(
    "cardano/get_public_key.json",
    "cardano/get_public_key.slip39.json",
    "cardano/get_public_key.derivations.json",
)
def test_cardano_get_public_key(session: Session, parameters, result):
    with session.test_ctx as client:
        IF = InputFlowShowXpubQRCode(session, passphrase_request_expected=False)
        client.set_input_flow(IF.get())
        # session.init_device(new_session=True, derive_cardano=True)

        derivation_type = CardanoDerivationType.__members__[
            parameters.get("derivation_type", "ICARUS_TREZOR")
        ]
        key = get_public_key(
            session, parse_path(parameters["path"]), derivation_type, show_display=True
        )

        assert key.node.public_key.hex() == result["public_key"]
        assert key.node.chain_code.hex() == result["chain_code"]
        assert key.xpub == result["public_key"] + result["chain_code"]
