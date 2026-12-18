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

import typing as t

import click

from .. import contacts
from . import with_session

if t.TYPE_CHECKING:
    from ..client import Session


def _parse_pubkey(value: str, name: str) -> bytes:
    try:
        pubkey = bytes.fromhex(value)
    except ValueError:
        raise click.ClickException(f"{name} must be hex")
    if len(pubkey) != 32:
        raise click.ClickException(f"{name} must be 32 bytes")
    return pubkey


# Hidden from the help and from docs/OPTIONS.rst as long as contacts are experimental.
@click.group(name="contacts", hidden=True)
def cli() -> None:
    """Contacts commands (experimental)."""


@cli.command()
@click.option("-d", "--show-display", is_flag=True, help="Show the contact ID")
@with_session
def get_identity(session: "Session", show_display: bool) -> str:
    """Return this wallet's contact identity pubkey, in hex."""
    return contacts.get_identity(session, show_display=show_display).hex()


@cli.command()
@click.argument("pubkey")
@click.argument("name")
@with_session
def authorize(session: "Session", pubkey: str, name: str) -> dict[str, str]:
    """Authorize a contact name for a contact identity.

    PUBKEY is the contact's identity pubkey in hex, as `get-identity` prints
    it. Returns the MAC that a transaction output to this contact carries.
    """
    pubkey_bytes = _parse_pubkey(pubkey, "PUBKEY")
    mac = contacts.authorize(session, pubkey_bytes, name)
    return {
        "contact_pubkey": pubkey_bytes.hex(),
        "contact_name": name,
        "contact_mac": mac.hex(),
    }


@cli.command()
@click.argument("messaging_pubkey")
@with_session
def attest_messaging_key(session: "Session", messaging_pubkey: str) -> dict[str, str]:
    """Let contacts send messages to a messaging key.

    MESSAGING_PUBKEY is the x-only public key, in hex, that the host keeps.
    """
    attestation = contacts.attest_messaging_key(
        session, _parse_pubkey(messaging_pubkey, "MESSAGING_PUBKEY")
    )
    return {
        "pubkey": attestation.pubkey.hex(),
        "signature": attestation.signature.hex(),
    }
