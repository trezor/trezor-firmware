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

import json
import typing as t

import click

from .. import messages, nostr, tools
from . import with_session

if t.TYPE_CHECKING:
    from ..client import Session


PATH_TEMPLATE = "m/44h/1237h/{}h/0/0"


@click.group(name="nostr")
def cli() -> None:
    """Nostr commands."""


@cli.command()
@click.option("-a", "--account", default=0, help="Account index")
@click.option("-d", "--show-display", is_flag=True, help="Show the npub on the device")
@with_session
def get_pubkey(
    session: Session,
    account: int,
    show_display: bool,
) -> str:
    """Return the pubkey derived by the given path."""

    address_n = tools.parse_path(PATH_TEMPLATE.format(account))

    return nostr.get_pubkey(
        session,
        address_n,
        show_display=show_display,
    ).hex()


@cli.command()
@click.argument("pubkey")
@click.argument("name")
@with_session
def authorize_contact(
    session: Session,
    pubkey: str,
    name: str,
) -> dict[str, str]:
    """Authorize a contact name for a contact identity (experimental).

    PUBKEY is the contact's x-only identity pubkey in hex, as `get-pubkey` prints
    it. Returns the MAC that a transaction output to this contact carries.
    """

    try:
        pubkey_bytes = bytes.fromhex(pubkey)
    except ValueError:
        raise click.ClickException("PUBKEY must be hex")

    mac = nostr.authorize_contact(session, pubkey_bytes, name)

    return {
        "contact_pubkey": pubkey_bytes.hex(),
        "contact_name": name,
        "contact_mac": mac.hex(),
    }


@cli.command()
@click.option("-a", "--account", default=0, help="Account index")
@click.argument("event")
@with_session
def sign_event(
    session: Session,
    account: int,
    event: str,
) -> dict[str, str]:
    """Sign an event using the key derived by the given path."""

    event_json = json.loads(event)

    address_n = tools.parse_path(PATH_TEMPLATE.format(account))

    res = nostr.sign_event(
        session,
        messages.NostrSignEvent(
            address_n=address_n,
            created_at=event_json["created_at"],
            kind=event_json["kind"],
            tags=[
                messages.NostrTag(
                    key=t[0], value=t[1] if len(t) > 1 else None, extra=t[2:]
                )
                for t in event_json["tags"]
            ],
            content=event_json["content"],
        ),
    )

    event_json["id"] = res.id.hex()
    event_json["pubkey"] = res.pubkey.hex()
    event_json["sig"] = res.signature.hex()

    return {
        "signed_event": event_json,
    }
