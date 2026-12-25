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

"""Pay-to-contact on bitcoin testnets (experimental).

The same wallet plays both sides: it attests one of its receive addresses with
its contact identity key, authorizes a name for that identity, and pays the
address as an external output. The contact authorization itself
(ContactAuthorize) is covered by the contacts tests.
"""

from __future__ import annotations

import typing as t

import pytest

from trezorlib import btc, contacts, messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent
from trezorlib.exceptions import TrezorFailure
from trezorlib.tools import parse_path

from ...contacts import NAME, attestation_digest, bip340_verify, shows
from ...tx_cache import TxCache

pytestmark = [pytest.mark.models("core")]

TX_API_TESTNET = TxCache("Testnet")
TXHASH_b36780 = bytes.fromhex(
    "b36780ceb86807ca6e7535a6fd418b1b788cb9b227d2c8a26a0de295e523219e"
)
TX_API_BITCOIN = TxCache("Bitcoin")
TXHASH_0dac36 = bytes.fromhex(
    "0dac366fd8a67b2a89fbb0d31086e7acded7a5bbf9ef9daa935bc873229ef5b5"
)

COIN = "Testnet"
SLIP44 = 1
CONTACT_PATH = parse_path("m/84h/1h/0h/0/3")
OTHER_PATH = parse_path("m/84h/1h/0h/0/4")
# as long as a contact name can be, in the widest letter
LONGEST_NAME = "W" * 32


def attest(
    session: Session,
    path: list[int],
    script_type: messages.InputScriptType = messages.InputScriptType.SPENDWITNESS,
    coin: str = COIN,
) -> messages.Address:
    return btc.get_authenticated_address(
        session, coin, path, script_type=script_type, contact_attestation=True
    )


def attested(address: messages.Address) -> messages.ContactInfo:
    assert address.contact is not None
    return address.contact


def pay(
    session: Session, out1: messages.TxOutputType
) -> tuple[bytes, list[LayoutContent]]:
    inp1 = messages.TxInputType(
        # tb1qajr3a3y5uz27lkxrmn7ck8lp22dgytvagr5nqy
        address_n=parse_path("m/84h/1h/0h/0/87"),
        amount=100_000,
        prev_hash=TXHASH_b36780,
        prev_index=0,
        script_type=messages.InputScriptType.SPENDWITNESS,
    )
    change = messages.TxOutputType(
        address_n=parse_path("m/84h/1h/0h/1/0"),
        amount=100_000 - 40_000 - 10_000,
        script_type=messages.OutputScriptType.PAYTOWITNESS,
    )
    reviewed: list[LayoutContent] = []
    with session.test_ctx as client:
        client.set_input_flow(client.ui.default_input_flow(on_page=reviewed.append))
        _, serialized_tx = btc.sign_tx(
            session, COIN, [inp1], [out1, change], prev_txes=TX_API_TESTNET
        )
    return serialized_tx, reviewed


def contact_output(
    target: messages.Address,
    name: str | None = None,
    mac: bytes | None = None,
    contact: dict[str, t.Any] | None = None,
    **kwargs: t.Any,
) -> messages.TxOutputType:
    """An output paying the attested `target` with its attestation, `name` and
    `mac`. `contact` overrides ContactInfo fields, `kwargs` TxOutputType fields."""
    attestation = attested(target)
    contact_fields: dict[str, t.Any] = dict(
        pubkey=attestation.pubkey,
        signature=attestation.signature,
        name=name,
        mac=mac,
    )
    contact_fields.update(contact or {})
    fields: dict[str, t.Any] = dict(
        address=target.address,
        amount=40_000,
        script_type=messages.OutputScriptType.PAYTOADDRESS,
        contact=messages.ContactInfo(**contact_fields),
    )
    fields.update(kwargs)
    return messages.TxOutputType(**fields)


@pytest.mark.experimental
def test_attestation_uses_identity_key(session: Session):
    identity = contacts.get_identity(session)
    address = attest(session, CONTACT_PATH)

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
    assert address.address == btc.get_address(
        session,
        COIN,
        CONTACT_PATH,
        script_type=messages.InputScriptType.SPENDWITNESS,
    )


@pytest.mark.experimental
def test_attestation_is_silent(session: Session):
    with session.test_ctx as client:
        client.set_expected_responses([messages.Address])
        address = attest(session, CONTACT_PATH)
    assert address.contact is not None


@pytest.mark.experimental
@pytest.mark.parametrize(
    "path, script_type",
    [
        # change
        ("m/84h/1h/0h/1/0", messages.InputScriptType.SPENDWITNESS),
        # index too high
        ("m/84h/1h/0h/0/1000", messages.InputScriptType.SPENDWITNESS),
        # script type does not match the path
        ("m/84h/1h/0h/0/0", messages.InputScriptType.SPENDADDRESS),
    ],
)
def test_no_attestation(
    session: Session, path: str, script_type: messages.InputScriptType
):
    address = attest(session, parse_path(path), script_type)
    assert address.contact is None


@pytest.mark.experimental
@pytest.mark.parametrize("coin", ["Testnet", "Regtest", "Signet"])
def test_attestation_on_bitcoin_testnets(session: Session, coin: str):
    address = attest(session, CONTACT_PATH, coin=coin)
    assert bip340_verify(
        attested(address).pubkey,
        attestation_digest(SLIP44, address.address),
        attested(address).signature,
    )


@pytest.mark.experimental
@pytest.mark.parametrize(
    "coin, path",
    [
        ("Bitcoin", "m/84h/0h/0h/0/3"),
        # a testnet, but not a bitcoin one
        pytest.param("Litecoin Testnet", "m/84h/1h/0h/0/3", marks=pytest.mark.altcoin),
    ],
)
def test_no_attestation_outside_bitcoin_testnets(
    session: Session, coin: str, path: str
):
    address = attest(session, parse_path(path), coin=coin)
    assert address.contact is None


@pytest.mark.experimental
def test_pay_contact_mainnet_rejected(session: Session):
    """A contact is refused on mainnet, even one that would verify."""
    address = attest(session, CONTACT_PATH)
    mac = contacts.authorize(session, attested(address).pubkey, NAME)

    inp1 = messages.TxInputType(
        address_n=parse_path("m/44h/0h/5h/0/9"),  # 1H2CRJBrDMhkvCGZMW7T4oQwYbL8eVuh7p
        amount=63_988,
        prev_hash=TXHASH_0dac36,
        prev_index=0,
    )
    out1 = contact_output(
        address,
        NAME,
        mac,
        address="13Hbso8zgV5Wmqn3uA7h3QVtmPzs47wcJ7",
        amount=50_248,
    )
    with pytest.raises(TrezorFailure, match="Contacts are not supported"):
        btc.sign_tx(session, "Bitcoin", [inp1], [out1], prev_txes=TX_API_BITCOIN)


def test_disabled_without_experimental_features(session: Session):
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        attest(session, CONTACT_PATH)
    fake = messages.Address(
        address="tb1qe48wz5ysk9mlzhkswcxct9tdjw6ejr2l9e6j8q",
        contact=messages.ContactInfo(pubkey=bytes(32), signature=bytes(64)),
    )
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        pay(session, contact_output(fake))


@pytest.mark.experimental
def test_pay_contact_shows_name(session: Session):
    address = attest(session, CONTACT_PATH)
    mac = contacts.authorize(session, attested(address).pubkey, NAME)

    serialized_tx, reviewed = pay(session, contact_output(address, NAME, mac))

    assert serialized_tx
    assert shows(reviewed, NAME)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "path, script_type",
    [
        ("m/44h/1h/0h/0/3", messages.InputScriptType.SPENDADDRESS),
        ("m/49h/1h/0h/0/3", messages.InputScriptType.SPENDP2SHWITNESS),
        ("m/86h/1h/0h/0/3", messages.InputScriptType.SPENDTAPROOT),
    ],
    ids=["legacy", "p2sh_segwit", "taproot"],
)
def test_pay_contact_address_types(
    session: Session, path: str, script_type: messages.InputScriptType
):
    address = attest(session, parse_path(path), script_type)
    mac = contacts.authorize(session, attested(address).pubkey, LONGEST_NAME)

    serialized_tx, reviewed = pay(session, contact_output(address, LONGEST_NAME, mac))

    assert serialized_tx
    # Safe 3 wraps the name above the address, the other models have it in the subtitle
    assert any(
        LONGEST_NAME in page.text_content() or LONGEST_NAME in page.subtitle()
        for page in reviewed
    )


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
    address = attest(session, CONTACT_PATH)
    contact = attested(address)
    mac = contacts.authorize(session, contact.pubkey, NAME)

    if case == "no_name":
        out1 = contact_output(address)
    elif case == "mac_of_other_name":
        other_mac = contacts.authorize(session, contact.pubkey, "Bob")
        out1 = contact_output(address, NAME, other_mac)
    elif case == "flipped_mac":
        out1 = contact_output(address, NAME, bytes([mac[0] ^ 1]) + mac[1:])
    elif case == "flipped_signature":
        signature = contact.signature
        out1 = contact_output(
            address,
            NAME,
            mac,
            contact={"signature": bytes([signature[0] ^ 1]) + signature[1:]},
        )
    elif case == "attestation_of_other_address":
        other = attest(session, OTHER_PATH)
        out1 = contact_output(other, NAME, mac, address=address.address)
    else:
        raise ValueError(case)

    serialized_tx, reviewed = pay(session, out1)

    assert serialized_tx
    assert not shows(reviewed, NAME)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "contact, fields",
    [
        ({"name": NAME}, {}),
        ({"mac": bytes(32)}, {}),
        ({"pubkey": bytes(33)}, {}),
        ({"signature": bytes(63)}, {}),
        ({"name": NAME, "mac": bytes(31)}, {}),
        ({}, {"payment_req_index": 0}),
    ],
    ids=[
        "name_without_mac",
        "mac_without_name",
        "pubkey_too_long",
        "signature_too_short",
        "mac_too_short",
        "payment_request",
    ],
)
def test_pay_contact_invalid_fields(session: Session, contact: dict, fields: dict):
    address = attest(session, CONTACT_PATH)
    out1 = contact_output(address, contact=contact, **fields)
    with pytest.raises(TrezorFailure, match="Invalid contact attestation"):
        pay(session, out1)


@pytest.mark.experimental
def test_contact_fields_on_change_output(session: Session):
    address = attest(session, CONTACT_PATH)
    out1 = messages.TxOutputType(
        address_n=CONTACT_PATH,
        amount=40_000,
        script_type=messages.OutputScriptType.PAYTOWITNESS,
        contact=attested(address),
    )
    with pytest.raises(TrezorFailure, match="Invalid contact attestation"):
        pay(session, out1)
