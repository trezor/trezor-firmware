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

from hashlib import sha256
from unittest.mock import Mock

import pytest

from trezorlib import ethereum, messages, models
from trezorlib.debuglink import DebugSession as Session
from trezorlib.definitions import Source
from trezorlib.exceptions import TrezorFailure
from trezorlib.messages import DefinitionType
from trezorlib.tools import parse_path

from ...definitions import (
    make_eth_display_format,
    make_eth_network,
    make_eth_token,
    make_payload,
    sign_payload,
)
from ...input_flows import InputFlowConfirmAllWarnings
from .test_definitions import (
    DEFAULT_ERC20_PARAMS,
    ERC20_FAKE_ADDRESS,
    get_clear_signing_sign_tx_params,
)

pytestmark = [pytest.mark.altcoin, pytest.mark.ethereum]


def _fails_network(session: Session, network: bytes, match: str) -> None:
    with pytest.raises(TrezorFailure, match=match):
        ethereum.get_address(
            session,
            parse_path("m/44h/666666h/0h"),
            show_display=False,
            encoded_network=network,
        )


def _fails_token(session: Session, token: bytes, match: str) -> None:
    with pytest.raises(TrezorFailure, match=match):
        params = DEFAULT_ERC20_PARAMS.copy()
        params.update(to=ERC20_FAKE_ADDRESS)
        ethereum.sign_tx(
            session,
            **params,
            definitions=messages.EthereumDefinitions(encoded_token=token),
        )


# An invalid display format is treated as a missing one: the transaction is
# blind signed instead of rejected, so no failure is expected (`match` is `None`).


def _blind_signs_display_format(
    session: Session, display_format: bytes, match: str | None
) -> None:
    assert match is None
    with session.test_ctx as client:
        client.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ethereum.sign_tx(
            session,
            **get_clear_signing_sign_tx_params(),
            definitions=messages.EthereumDefinitions(
                encoded_display_format=display_format,
            ),
        )


def _blind_signs_display_format_via_request(
    session: Session, display_format: bytes, match: str | None
) -> None:
    assert match is None
    # A spying `Source` serving the invalid display format under test. The explicit
    # `return_value`s matter: an unconfigured `Mock` returns a `Mock`, which would be
    # put in `EthereumDefinitions` and only fail later, while encoding the reply.
    source = Mock(
        spec_set=Source,
        get_eth_network=Mock(return_value=None),
        get_eth_token=Mock(return_value=None),
        get_eth_display_format=Mock(return_value=display_format),
    )

    with session.test_ctx as client:
        client.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        ethereum.sign_tx(
            session,
            **get_clear_signing_sign_tx_params(supports_definition_request=True),
            definition_source=source,
        )

    # Firmware requests the display format once, then falls back to blind signing.
    # No token requests follow.
    source.get_eth_display_format.assert_called_once()
    source.get_eth_token.assert_not_called()


def _make_token_payload(
    timestamp: int = 0xFFFF_FFFF,
    message: messages.EthereumTokenInfo | bytes = make_eth_token(),
) -> bytes:
    return make_payload(
        data_type=DefinitionType.ETHEREUM_TOKEN,
        message=message,
        timestamp=timestamp,
    )


def _make_display_format_payload(
    timestamp: int = 0xFFFF_FFFF,
    message: messages.EthereumDisplayFormatInfo | bytes | None = None,
) -> bytes:
    if message is None:
        message = make_eth_display_format()
    return make_payload(
        data_type=DefinitionType.ETHEREUM_DISPLAY_FORMAT,
        message=message,
        timestamp=timestamp,
    )


def downgrade_to_v1(payload: bytes) -> bytes:
    """Downgrade a v2 payload to v1 by swapping the version byte.

    Formats 1 and 2 differ only in the version byte, so this is equivalent to
    building the payload with format_version=b"1". Must be done before
    signing, since the version byte is covered by the signature.
    """
    return b"trzd1" + payload[5:]


def _cases(session: Session, match: str) -> list[tuple]:
    cases: list[tuple] = [
        (make_payload, _fails_network, match),
        (_make_token_payload, _fails_token, match),
    ]
    if session.model in models.CORE_MODELS:
        cases.append((_make_display_format_payload, _blind_signs_display_format, None))
        cases.append(
            (
                _make_display_format_payload,
                _blind_signs_display_format_via_request,
                None,
            )
        )
    return cases


def test_short_message(session: Session) -> None:
    for _, check, match in _cases(session, "Invalid definition"):
        check(session, b"\x00", match)


def test_mangled_signature(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition signature"):
        payload = make()
        proof, signature = sign_payload(payload, [])
        bad_signature = signature[:-1] + b"\xff"
        check(session, payload + proof + bad_signature, match)


@pytest.mark.models("core")
def test_not_enough_signatures(session: Session) -> None:
    # version 1 requires two signatures, one is not enough
    for make, check, match in _cases(session, "Invalid definition signature"):
        payload = downgrade_to_v1(make())
        proof, signature = sign_payload(payload, [], threshold=1)
        check(session, payload + proof + signature, match)


@pytest.mark.models("legacy")
def test_v1_format_version_rejected(session: Session) -> None:
    # legacy firmware accepts only format version 2
    for make, check, match in _cases(session, "Invalid definition"):
        payload = downgrade_to_v1(make())
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature, match)


def test_missing_signature(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition"):
        payload = make()
        proof, _ = sign_payload(payload, [])
        check(session, payload + proof, match)


def test_mangled_payload(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition signature"):
        payload = make()
        proof, signature = sign_payload(payload, [])
        bad_payload = payload[:-1] + b"\xff"
        check(session, bad_payload + proof + signature, match)


def test_proof_length_mismatch(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition"):
        payload = make()
        _, signature = sign_payload(payload, [])
        bad_proof = b"\x01"
        check(session, payload + bad_proof + signature, match)


def test_bad_proof(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition signature"):
        payload = make()
        proof, signature = sign_payload(payload, [sha256(b"x").digest()])
        bad_proof = proof[:-1] + b"\xff"
        check(session, payload + bad_proof + signature, match)


def test_trimmed_proof(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition"):
        payload = make()
        proof, signature = sign_payload(payload, [])
        bad_proof = proof[:-1]
        check(session, payload + bad_proof + signature, match)


def test_bad_prefix(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition"):
        payload = make()
        # mangle the magic, keep a valid version byte
        payload = b"trze" + payload[4:]
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature, match)


def test_bad_type(session: Session) -> None:
    match = "Definition type mismatch"
    cases = [
        (DefinitionType.ETHEREUM_TOKEN, make_eth_token(), _fails_network, match),
        (DefinitionType.ETHEREUM_NETWORK, make_eth_network(), _fails_token, match),
    ]
    if session.model in models.CORE_MODELS:
        cases += [
            (
                DefinitionType.ETHEREUM_DISPLAY_FORMAT,
                make_eth_display_format(),
                _fails_network,
                match,
            ),
            (
                DefinitionType.ETHEREUM_DISPLAY_FORMAT,
                make_eth_display_format(),
                _fails_token,
                match,
            ),
            (
                DefinitionType.ETHEREUM_TOKEN,
                make_eth_token(),
                _blind_signs_display_format,
                None,
            ),
            (
                DefinitionType.ETHEREUM_NETWORK,
                make_eth_network(),
                _blind_signs_display_format,
                None,
            ),
            (
                DefinitionType.ETHEREUM_TOKEN,
                make_eth_token(),
                _blind_signs_display_format_via_request,
                None,
            ),
            (
                DefinitionType.ETHEREUM_NETWORK,
                make_eth_network(),
                _blind_signs_display_format_via_request,
                None,
            ),
        ]
    for data_type, message, check, expected in cases:
        payload = make_payload(data_type=data_type, message=message)
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature, expected)


def test_outdated(session: Session) -> None:
    for make, check, match in _cases(session, "Definition is outdated"):
        payload = make(timestamp=0)
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature, match)


def test_malformed_protobuf(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition"):
        payload = make(message=b"\x00")
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature, match)


def test_protobuf_mismatch(session: Session) -> None:
    match = "Invalid definition"
    cases = [
        (DefinitionType.ETHEREUM_NETWORK, make_eth_token(), _fails_network, match),
        (DefinitionType.ETHEREUM_TOKEN, make_eth_network(), _fails_token, match),
    ]
    if session.model in models.CORE_MODELS:
        cases += [
            (
                DefinitionType.ETHEREUM_NETWORK,
                make_eth_display_format(),
                _fails_network,
                match,
            ),
            (
                DefinitionType.ETHEREUM_TOKEN,
                make_eth_display_format(),
                _fails_token,
                match,
            ),
            (
                DefinitionType.ETHEREUM_DISPLAY_FORMAT,
                make_eth_token(),
                _blind_signs_display_format,
                None,
            ),
            (
                DefinitionType.ETHEREUM_DISPLAY_FORMAT,
                make_eth_network(),
                _blind_signs_display_format,
                None,
            ),
            (
                DefinitionType.ETHEREUM_DISPLAY_FORMAT,
                make_eth_token(),
                _blind_signs_display_format_via_request,
                None,
            ),
            (
                DefinitionType.ETHEREUM_DISPLAY_FORMAT,
                make_eth_network(),
                _blind_signs_display_format_via_request,
                None,
            ),
        ]
    for data_type, message, check, expected in cases:
        payload = make_payload(data_type=data_type, message=message)
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature, expected)


def test_trailing_garbage(session: Session) -> None:
    for make, check, match in _cases(session, "Invalid definition"):
        payload = make()
        proof, signature = sign_payload(payload, [])
        check(session, payload + proof + signature + b"\x00", match)
