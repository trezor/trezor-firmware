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

"""Contacts (experimental): a wallet's contact identity, contact names and the
messaging key that other wallets send this wallet messages to."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import messages
from .tools import workflow

if TYPE_CHECKING:
    from .client import Session


@workflow()
def get_identity(session: "Session", show_display: bool = False) -> bytes:
    """Return the x-only public key of this wallet's contact identity."""
    return session.call(
        messages.ContactGetIdentity(show_display=show_display or None),
        expect=messages.ContactIdentity,
    ).pubkey


@workflow()
def authorize(session: "Session", pubkey: bytes, name: str) -> bytes:
    """Ask the user to authorize `name` for the contact identity `pubkey`.

    Returns the MAC to send as `ContactInfo.mac`, together with `ContactInfo.name`,
    in the `contact` of a transaction output that carries the contact's
    attestation of its address.
    """
    return session.call(
        messages.ContactAuthorize(pubkey=pubkey, name=name),
        expect=messages.ContactAuthorization,
    ).mac


@workflow()
def attest_messaging_key(
    session: "Session", messaging_pubkey: bytes
) -> messages.ContactMessagingKeyAttestation:
    """Ask the user to let contacts send messages to `messaging_pubkey`.

    Returns the identity pubkey and its BIP-340 signature of the messaging key.
    """
    return session.call(
        messages.ContactAttestMessagingKey(messaging_pubkey=messaging_pubkey),
        expect=messages.ContactMessagingKeyAttestation,
    )
