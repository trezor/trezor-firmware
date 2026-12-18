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

"""Contacts (experimental): the contact identity, contact names and the
messaging key attestation."""

from __future__ import annotations

import pytest

from trezorlib import contacts, messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutContent
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.exceptions import Cancelled, TrezorFailure

from ...contacts import (
    NAME,
    OTHER_IDENTITY,
    attestation_digest,
    bip340_verify,
    messaging_key_digest,
    shows,
)

pytestmark = [pytest.mark.models("core")]

# m/"TREZOR"/"Contact identity key" of "all all ... all", computed with hashlib
IDENTITY = bytes.fromhex(
    "cf1df49cc1de7b29d6d0e21fe7304ad3997177fde53b942e9856724c63ad5024"
)
# x-only key of 2G, a valid messaging key
MESSAGING_KEY = bytes.fromhex(
    "c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5"
)


def review(session: Session, call) -> tuple[object, list[LayoutContent]]:
    """Run `call`, confirm every screen, and collect them."""
    reviewed: list[LayoutContent] = []
    with session.test_ctx as client:
        client.set_input_flow(client.ui.default_input_flow(on_page=reviewed.append))
        result = call()
    return result, reviewed


def test_disabled_without_experimental_features(session: Session):
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        contacts.get_identity(session)
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        contacts.authorize(session, OTHER_IDENTITY, NAME)
    with pytest.raises(TrezorFailure, match="Failed to decode message"):
        contacts.attest_messaging_key(session, MESSAGING_KEY)


@pytest.mark.experimental
def test_get_identity(session: Session):
    assert contacts.get_identity(session) == IDENTITY


@pytest.mark.experimental
def test_get_identity_show_display(session: Session):
    identity, reviewed = review(
        session, lambda: contacts.get_identity(session, show_display=True)
    )
    assert identity == IDENTITY
    assert shows(reviewed, "contact1")


@pytest.mark.experimental
@pytest.mark.setup_client(passphrase=True)
def test_identity_per_wallet(client: Client):
    standard = client.get_session(passphrase="")
    hidden = client.get_session(passphrase="hidden")
    assert contacts.get_identity(standard) != contacts.get_identity(hidden)
    mac = contacts.authorize(standard, OTHER_IDENTITY, NAME)
    assert contacts.authorize(hidden, OTHER_IDENTITY, NAME) != mac


@pytest.mark.experimental
def test_authorize(session: Session):
    mac, reviewed = review(
        session, lambda: contacts.authorize(session, OTHER_IDENTITY, NAME)
    )
    assert isinstance(mac, bytes) and len(mac) == 32
    assert shows(reviewed, NAME)
    assert shows(reviewed, "contact1")

    # deterministic, and bound to the name and to the identity
    assert contacts.authorize(session, OTHER_IDENTITY, NAME) == mac
    assert contacts.authorize(session, OTHER_IDENTITY, "Bob") != mac
    assert contacts.authorize(session, IDENTITY, NAME) != mac


@pytest.mark.experimental
def test_authorize_cancel(session: Session):
    def input_flow():
        yield
        session.debug.press_no()

    with session.test_ctx as client, pytest.raises(Cancelled):
        client.set_input_flow(input_flow)
        contacts.authorize(session, OTHER_IDENTITY, NAME)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "pubkey, name, message",
    [
        (OTHER_IDENTITY, " Alice", "Invalid contact name"),
        (OTHER_IDENTITY, "Alice ", "Invalid contact name"),
        (OTHER_IDENTITY, "", "Invalid contact name"),
        (OTHER_IDENTITY, "x" * 33, "Invalid contact name"),
        (OTHER_IDENTITY, "Al‮ice", "Invalid contact name"),
        (OTHER_IDENTITY, "Alicé", "Invalid contact name"),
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
def test_authorize_invalid(session: Session, pubkey: bytes, name: str, message: str):
    with pytest.raises(TrezorFailure, match=message):
        contacts.authorize(session, pubkey, name)


@pytest.mark.experimental
def test_attest_messaging_key(session: Session):
    attestation, reviewed = review(
        session, lambda: contacts.attest_messaging_key(session, MESSAGING_KEY)
    )
    assert isinstance(attestation, messages.ContactMessagingKeyAttestation)
    assert attestation.pubkey == IDENTITY
    assert bip340_verify(
        IDENTITY, messaging_key_digest(MESSAGING_KEY), attestation.signature
    )
    assert shows(reviewed, "contact1")
    # not an attestation of an address that spells the same bytes
    assert not bip340_verify(
        IDENTITY, attestation_digest(0, MESSAGING_KEY.hex()), attestation.signature
    )


@pytest.mark.experimental
def test_attest_messaging_key_cancel(session: Session):
    def input_flow():
        yield
        session.debug.press_no()

    with session.test_ctx as client, pytest.raises(Cancelled):
        client.set_input_flow(input_flow)
        contacts.attest_messaging_key(session, MESSAGING_KEY)


@pytest.mark.experimental
@pytest.mark.parametrize(
    "messaging_pubkey", [b"\xff" * 32, b"\x02" * 31], ids=["not_on_curve", "too_short"]
)
def test_attest_messaging_key_invalid(session: Session, messaging_pubkey: bytes):
    with pytest.raises(TrezorFailure, match="Invalid messaging pubkey"):
        contacts.attest_messaging_key(session, messaging_pubkey)
