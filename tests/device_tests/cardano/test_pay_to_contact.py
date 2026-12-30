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


"""Pay-to-contact on Cardano (experimental).

The same wallet plays both sides: it attests one of its receive addresses with
its contact identity key, authorizes a name for that identity, and pays the
address as an external output.
"""

from __future__ import annotations

import typing as t

import pytest

from trezorlib import cardano, messages, misc, nostr
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.exceptions import Cancelled, TrezorFailure
from trezorlib.tools import parse_path

from ...contacts import (
    IDENTITY_PATH,
    NAME,
    OTHER_IDENTITY,
    attestation_digest,
    bip340_verify,
    shows,
)
from ..payment_req import make_payment_request

pytestmark = [pytest.mark.altcoin, pytest.mark.cardano, pytest.mark.models("core")]

SLIP44 = 1815
CONTACT_PATH = "m/1852h/1815h/4h/0/0"
CONTACT_STAKING_PATH = "m/1852h/1815h/4h/2/0"
OTHER_PATH = "m/1852h/1815h/4h/0/1"

BASE = messages.CardanoAddressType.BASE
ENTERPRISE = messages.CardanoAddressType.ENTERPRISE
BYRON = messages.CardanoAddressType.BYRON


def address_parameters(
    address_type: messages.CardanoAddressType = BASE,
    path: str = CONTACT_PATH,
    staking_path: str = CONTACT_STAKING_PATH,
    staking_key_hash: bytes | None = None,
) -> messages.CardanoAddressParametersType:
    return cardano.create_address_parameters(
        address_type,
        parse_path(path),
        parse_path(staking_path) if staking_path else None,
        staking_key_hash,
    )


def attest(
    session: Session,
    parameters: messages.CardanoAddressParametersType | None = None,
    testnet: bool = False,
) -> messages.CardanoAddress:
    network = "testnet_preview" if testnet else "mainnet"
    return cardano.get_authenticated_address(
        session,
        parameters or address_parameters(),
        protocol_magic=cardano.PROTOCOL_MAGICS[network],
        network_id=cardano.NETWORK_IDS["testnet" if testnet else "mainnet"],
        contact_attestation=True,
    )


def attested(address: messages.CardanoAddress) -> messages.ContactInfo:
    assert address.contact is not None
    return address.contact


def contact_json(
    attestation: messages.ContactInfo,
    name: str | None = None,
    mac: bytes | None = None,
    overrides: dict[str, t.Any] | None = None,
) -> dict[str, t.Any]:
    """The `contact` of an output in the JSON format of `cardano.parse_output`.
    `overrides` replace its fields."""
    fields: dict[str, t.Any] = {
        "pubkey": attestation.pubkey,
        "signature": attestation.signature,
        "name": name,
        "mac": mac,
    }
    fields.update(overrides or {})
    return {
        k: v.hex() if isinstance(v, bytes) else v
        for k, v in fields.items()
        if v is not None
    }


def contact_output(
    target: messages.CardanoAddress,
    name: str | None = None,
    mac: bytes | None = None,
    contact: dict[str, t.Any] | None = None,
    **kwargs: t.Any,
) -> dict[str, t.Any]:
    """An output in the JSON format of `cardano.parse_output` that pays the
    attested `target` with its attestation, `name` and `mac`. `contact`
    overrides ContactInfo fields, `kwargs` output fields."""
    fields: dict[str, t.Any] = {
        "address": target.address,
        "amount": "3003112",
        "contact": contact_json(attested(target), name, mac, contact),
    }
    fields.update(kwargs)
    return fields


UTXO = {
    "path": "m/1852'/1815'/0'/0/0",
    "prev_hash": "1af8fa0b754ff99253d983894e63a2b09cbb56c833ba18c3384210163f63dcfc",
    "prev_index": 0,
}
CHANGE = {
    "addressType": BASE,
    "path": "m/1852'/1815'/0'/0/0",
    "stakingPath": "m/1852'/1815'/0'/2/0",
    "amount": "1000000",
}


def pay(
    session: Session, output: dict[str, t.Any], **kwargs: t.Any
) -> tuple[dict[str, t.Any], list[LayoutContent]]:
    """Sign a transaction that pays `output` and returns change, and collect
    every screen. `kwargs` override the `cardano.sign_tx` arguments."""
    sign_kwargs: dict[str, t.Any] = {
        "signing_mode": messages.CardanoTxSigningMode.ORDINARY_TRANSACTION,
        "inputs": [cardano.parse_input(UTXO)],
        "outputs": [cardano.parse_output(output), cardano.parse_output(CHANGE)],
        "fee": 42,
        "ttl": 10,
        "validity_interval_start": None,
    }
    sign_kwargs.update(kwargs)
    reviewed: list[LayoutContent] = []
    with session.test_ctx as client:
        client.set_input_flow(client.ui.default_input_flow(on_page=reviewed.append))
        response = cardano.sign_tx(session=session, **sign_kwargs)
    return response, reviewed


@pytest.mark.experimental
def test_attestation_uses_identity_key(session: Session):
    identity = nostr.get_pubkey(session, IDENTITY_PATH)
    address = attest(session)

    assert address.address.startswith("addr1")
    contact = attested(address)
    assert contact.pubkey == identity
    assert contact.name is None and contact.mac is None
    assert bip340_verify(
        identity, attestation_digest(SLIP44, address.address), contact.signature
    )
    # bound to the coin
    assert not bip340_verify(
        identity, attestation_digest(0, address.address), contact.signature
    )
    # the plain address is the same as without attestation
    assert address.address == cardano.get_address(session, address_parameters())


@pytest.mark.experimental
def test_attestation_testnet(session: Session):
    address = attest(session, testnet=True)

    assert address.address.startswith("addr_test1")
    contact = attested(address)
    assert bip340_verify(
        contact.pubkey, attestation_digest(SLIP44, address.address), contact.signature
    )


@pytest.mark.experimental
def test_attestation_is_silent(session: Session):
    with session.test_ctx as client:
        client.set_expected_responses([messages.CardanoAddress])
        address = attest(session)
    assert address.contact is not None


@pytest.mark.experimental
@pytest.mark.parametrize(
    "parameters",
    [
        address_parameters(path="m/1852h/1815h/4h/1/0"),
        address_parameters(path="m/1852h/1815h/4h/0/1000"),
        address_parameters(staking_path="m/1852h/1815h/0h/2/0"),
        address_parameters(staking_path="m/1852h/1815h/4h/2/1"),
        address_parameters(staking_path="", staking_key_hash=bytes(28)),
        address_parameters(ENTERPRISE, staking_path=""),
        address_parameters(BYRON, path="m/44h/1815h/4h/0/0", staking_path=""),
    ],
    ids=[
        "change",
        "index_too_high",
        "staked_by_other_account",
        "other_staking_key",
        "staking_key_hash",
        "enterprise",
        "byron",
    ],
)
def test_no_attestation(
    session: Session, parameters: messages.CardanoAddressParametersType
):
    address = attest(session, parameters)
    assert address.contact is None


def test_disabled_without_experimental_features(session: Session):
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        attest(session)
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        nostr.get_pubkey(session, IDENTITY_PATH)
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        nostr.authorize_contact(session, bytes(32), NAME)
    fake = messages.CardanoAddress(
        address=cardano.get_address(session, address_parameters()),
        contact=messages.ContactInfo(pubkey=bytes(32), signature=bytes(64)),
    )
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        pay(session, contact_output(fake))


@pytest.mark.experimental
def test_show_npub(session: Session):
    reviewed: list[LayoutContent] = []
    with session.test_ctx as client:
        client.set_input_flow(client.ui.default_input_flow(on_page=reviewed.append))
        nostr.get_pubkey(session, IDENTITY_PATH, show_display=True)
    assert shows(reviewed, "npub1")


@pytest.mark.experimental
def test_authorize_contact(session: Session):
    identity = nostr.get_pubkey(session, IDENTITY_PATH)

    reviewed: list[LayoutContent] = []
    with session.test_ctx as client:
        client.set_input_flow(client.ui.default_input_flow(on_page=reviewed.append))
        mac = nostr.authorize_contact(session, identity, NAME)
    assert len(mac) == 32
    assert shows(reviewed, NAME)
    assert shows(reviewed, "npub1")

    # deterministic, and bound to the name and to the identity
    assert nostr.authorize_contact(session, identity, NAME) == mac
    assert nostr.authorize_contact(session, identity, "Bob") != mac
    assert nostr.authorize_contact(session, OTHER_IDENTITY, NAME) != mac


@pytest.mark.experimental
@pytest.mark.setup_client(passphrase=True)
def test_authorize_contact_per_wallet(client: Client):
    standard = client.get_session(passphrase="")
    hidden = client.get_session(passphrase="hidden")
    mac = nostr.authorize_contact(standard, OTHER_IDENTITY, NAME)
    assert nostr.authorize_contact(hidden, OTHER_IDENTITY, NAME) != mac
    # and each wallet has its own identity
    assert nostr.get_pubkey(standard, IDENTITY_PATH) != nostr.get_pubkey(
        hidden, IDENTITY_PATH
    )


@pytest.mark.experimental
def test_authorize_contact_cancel(session: Session):
    identity = nostr.get_pubkey(session, IDENTITY_PATH)

    def input_flow():
        yield
        session.debug.press_no()

    with session.test_ctx as client, pytest.raises(Cancelled):
        client.set_input_flow(input_flow)
        nostr.authorize_contact(session, identity, NAME)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "pubkey, name, message",
    [
        (None, " Alice", "Invalid contact name"),
        (None, "Alice ", "Invalid contact name"),
        (None, "", "Invalid contact name"),
        (None, "x" * 33, "Invalid contact name"),
        (None, "Al‮ice", "Invalid contact name"),
        (None, "Alicé", "Invalid contact name"),
        (b"\xff" * 32, NAME, "Invalid contact pubkey"),
        (b"\x02" * 31, NAME, "Invalid contact pubkey"),
    ],
    ids=[
        "leading_space",
        "trailing_space",
        "empty",
        "too_long",
        "bidi_override",
        "non_ascii",
        "pubkey_not_on_curve",
        "pubkey_too_short",
    ],
)
def test_authorize_contact_invalid(
    session: Session, pubkey: bytes | None, name: str, message: str
):
    if pubkey is None:
        pubkey = nostr.get_pubkey(session, IDENTITY_PATH)
    with pytest.raises(TrezorFailure, match=message):
        nostr.authorize_contact(session, pubkey, name)


@pytest.mark.experimental
def test_pay_contact_shows_name(session: Session):
    address = attest(session)
    mac = nostr.authorize_contact(session, attested(address).pubkey, NAME)

    response, reviewed = pay(session, contact_output(address, NAME, mac))

    assert response["witnesses"]
    assert shows(reviewed, NAME)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "case",
    [
        "no_name",
        "mac_of_other_name",
        "flipped_mac",
        "flipped_signature",
        "attestation_of_other_address",
    ],
)
def test_pay_contact_bare_address(session: Session, case: str):
    address = attest(session)
    contact = attested(address)
    mac = nostr.authorize_contact(session, contact.pubkey, NAME)

    if case == "no_name":
        output = contact_output(address)
    elif case == "mac_of_other_name":
        other_mac = nostr.authorize_contact(session, contact.pubkey, "Bob")
        output = contact_output(address, NAME, other_mac)
    elif case == "flipped_mac":
        output = contact_output(address, NAME, bytes([mac[0] ^ 1]) + mac[1:])
    elif case == "flipped_signature":
        signature = contact.signature
        output = contact_output(
            address,
            NAME,
            mac,
            contact={"signature": bytes([signature[0] ^ 1]) + signature[1:]},
        )
    elif case == "attestation_of_other_address":
        other = attest(session, address_parameters(path=OTHER_PATH))
        output = contact_output(other, NAME, mac, address=address.address)
    else:
        raise ValueError(case)

    response, reviewed = pay(session, output)

    assert response["witnesses"]
    assert not shows(reviewed, NAME)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "contact",
    [
        {"name": NAME},
        {"mac": bytes(32)},
        {"pubkey": bytes(33)},
        {"signature": bytes(63)},
        {"name": NAME, "mac": bytes(31)},
    ],
    ids=[
        "name_without_mac",
        "mac_without_name",
        "pubkey_too_long",
        "signature_too_short",
        "mac_too_short",
    ],
)
def test_pay_contact_invalid_fields(session: Session, contact: dict):
    address = attest(session)
    with pytest.raises(TrezorFailure, match="Invalid contact attestation"):
        pay(session, contact_output(address, contact=contact))


@pytest.mark.experimental
def test_contact_fields_on_change_output(session: Session):
    address = attest(session)
    change = dict(CHANGE, contact=contact_json(attested(address)))
    with pytest.raises(TrezorFailure, match="Invalid contact attestation"):
        pay(session, change)


@pytest.mark.experimental
def test_contact_fields_on_collateral_return(session: Session):
    address = attest(session)
    with pytest.raises(TrezorFailure, match="Invalid collateral return"):
        pay(
            session,
            contact_output(address),
            signing_mode=messages.CardanoTxSigningMode.PLUTUS_TRANSACTION,
            script_data_hash=bytes.fromhex(
                "d593fd793c377ac50a3169bb8378ffc257c944da31aa8f355dfa5a4f6ff89e02"
            ),
            collateral_inputs=[cardano.parse_collateral_input(UTXO)],
            collateral_return=cardano.parse_output(contact_output(address)),
        )


@pytest.mark.experimental
def test_contact_fields_with_payment_request(session: Session):
    address = attest(session)
    change_address = cardano.get_address(
        session, cardano.parse_output(CHANGE)[0].address_parameters
    )
    payment_req = make_payment_request(
        recipient_name="trezor.io",
        slip44=SLIP44,
        outputs=[(3003112, address.address)],
        change_addresses=[change_address],
        nonce=misc.get_nonce(session),
    )
    with pytest.raises(TrezorFailure, match="Invalid contact attestation"):
        pay(session, contact_output(address), payment_req=payment_req)
