# This file is part of the Trezor project.
#
# Copyright (C) 2012-2019 SatoshiLabs and contributors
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

"""WARD on a transport that has no identities: no app role, and no extra screen.

THE COUNTERPART TO `device_tests/thp/test_ward_app_role.py`, which tests the pin. There is no pin
here and cannot be: protocol v1 carries no host key, so the device cannot tell one connected
application from another. Each operation is controlled by its own confirmation and nothing else.

WHAT IS ACCEPTED. Any application connected over v1 may ask the device to display any entry; the
value appears on the device's own screen and never reaches the host. See `apps.ward.app_role`.
"""

import pytest

from trezorlib import messages as m
from trezorlib import ward
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import TrezorTestContext as Client

from ...input_flows import InputFlowConfirmAllWarnings

pytestmark = [
    pytest.mark.ward,
    pytest.mark.experimental,
    pytest.mark.protocol("v1"),
    pytest.mark.models("core"),
]

_APP = "TEST"
_IDENT = b"addr1"


def _offline_read(session: Session) -> m.WardQueueGetAck:
    """The cheapest host-facing WARD request there is: the device's own store, no backend."""
    return ward.queue_get_entry(session, app_id=_APP, identifier=_IDENT)


def _screens(ctx) -> list[str]:
    """The ButtonRequest names raised so far in this block."""
    return [r.name for r in ctx.actual_responses if type(r).__name__ == "ButtonRequest"]


def test_a_read_asks_only_its_own_screen(session: Session) -> None:
    """No screen ahead of the operation's own: nothing stands in for the THP role."""
    with session.test_ctx as ctx:
        ctx.actual_responses.clear()
        ctx.set_input_flow(InputFlowConfirmAllWarnings(session).get())
        _offline_read(session)
        assert _screens(ctx) == ["ward_queue_get_entry"]


def test_a_second_connection_is_not_refused(client: Client) -> None:
    """No pin means no lock-out, which is a consequence to state rather than a feature to claim.

    On THP a second application is refused outright. Here the device cannot tell there IS a second
    application, so a fresh session works exactly as the first did.
    """
    first = client.get_session()
    with first.test_ctx as ctx:
        ctx.set_input_flow(InputFlowConfirmAllWarnings(first).get())
        _offline_read(first)

    second = client.get_session()
    with second.test_ctx as ctx:
        ctx.actual_responses.clear()
        ctx.set_input_flow(InputFlowConfirmAllWarnings(second).get())
        _offline_read(second)
        assert _screens(ctx) == ["ward_queue_get_entry"]
