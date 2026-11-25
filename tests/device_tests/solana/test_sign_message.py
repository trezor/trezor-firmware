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

from random import Random

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from trezorlib import device, exceptions, messages, solana
from trezorlib.debuglink import DebugSession as Session
from trezorlib.messages import SafetyCheckLevel
from trezorlib.tools import parse_path

from ...input_flows import InputFlowConfirmAllWarnings

pytestmark = [pytest.mark.altcoin, pytest.mark.solana, pytest.mark.models("core")]

ADDRESS_N = parse_path("m/44h/501h/0h/0h")
ED25519_PRIV_SIZE = 32
ED25519_PUB_SIZE = 32
ED25519_SIG_SIZE = 64


@pytest.mark.parametrize(
    ["n_cosigners", "message"],
    [
        pytest.param(0, "Hello, world!", id="ascii"),
        pytest.param(0, "Hello, 🌍! Spëcial châräctérs.", id="utf-8"),
        pytest.param(0, "Much " + "much " * 42 + "longer message.", id="long"),
        pytest.param(2, "Multi-party agreement.", id="multi"),
        pytest.param(64, "Large multi-party agreement.", id="large-multi"),
    ],
)
def test_sign_verify(session: Session, n_cosigners: int, message: str) -> None:
    signer_pub = Ed25519PublicKey.from_public_bytes(
        solana.get_public_key(session, ADDRESS_N, show_display=True)
    )

    rng = Random(0)
    cosigner_privs = [
        Ed25519PrivateKey.from_private_bytes(rng.randbytes(ED25519_PRIV_SIZE))
        for _ in range(n_cosigners)
    ]
    cosigner_pubs = [priv.public_key() for priv in cosigner_privs]

    pubs = cosigner_pubs + [signer_pub]

    offchain_message = solana.messages.SolanaOffchainMessageV1(
        signers=[pub.public_bytes_raw() for pub in pubs],
        message=message,
    )

    result = solana.sign_message(session, ADDRESS_N, offchain_message)
    assert result.signed_data is not None
    signatures = [priv.sign(result.signed_data) for priv in cosigner_privs]
    signatures.append(result.signature)

    for pub, sig in zip(pubs, signatures):
        pub.verify(sig, result.signed_data)

    assert solana.verify_message(session, offchain_message, signatures)


def test_missing_signer(session: Session) -> None:
    offchain_message = solana.messages.SolanaOffchainMessageV1(
        signers=[b"\x00" * ED25519_PUB_SIZE],
        message="Missing signer!",
    )

    with pytest.raises(
        exceptions.TrezorFailure, match="Requested key not among signers"
    ):
        solana.sign_message(session, ADDRESS_N, offchain_message)


@pytest.mark.parametrize(
    "signatures",
    [
        pytest.param([], id="missing"),
        pytest.param([b"\x00" * (ED25519_SIG_SIZE - 1)], id="malformed"),
        pytest.param([b"\x00" * ED25519_SIG_SIZE], id="invalid"),
        pytest.param([b"\x00" * ED25519_SIG_SIZE] * 2, id="extra"),
    ],
)
def test_invalid_signed(session: Session, signatures: list[bytes]) -> None:
    offchain_message = solana.messages.SolanaOffchainMessageV1(
        signers=[solana.get_public_key(session, ADDRESS_N, show_display=False)],
        message="Invalid signed message!",
    )

    # verify that the message itself is valid and can be signed
    solana.sign_message(session, ADDRESS_N, offchain_message)

    assert not solana.verify_message(session, offchain_message, signatures)


def test_unknown_path(session: Session) -> None:
    UNKNOWN_PATH = parse_path("m/44h/501h/1000h/0h")
    offchain_message = solana.messages.SolanaOffchainMessageV1(
        signers=[b"\x00" * ED25519_PUB_SIZE],
        message="Unknown path!",
    )
    with session.test_ctx as client:
        client.set_expected_responses([messages.Failure])

        with pytest.raises(exceptions.TrezorFailure, match="Forbidden key path"):
            # account number is too high
            solana.sign_message(session, UNKNOWN_PATH, offchain_message)

    # disable safety checks
    device.apply_settings(session, safety_checks=SafetyCheckLevel.PromptTemporarily)

    offchain_message.signers = [
        solana.get_public_key(session, UNKNOWN_PATH, show_display=False)
    ]
    with session.test_ctx as client:
        client.set_expected_responses(
            [
                messages.ButtonRequest(
                    code=messages.ButtonRequestType.UnknownDerivationPath
                ),
                messages.ButtonRequest(code=messages.ButtonRequestType.Other),
                messages.ButtonRequest(code=messages.ButtonRequestType.Other),
                messages.SolanaMessageSignature,
            ]
        )
        IF = InputFlowConfirmAllWarnings(session)
        client.set_input_flow(IF.get())
        # try again with a warning
        solana.sign_message(session, UNKNOWN_PATH, offchain_message)
