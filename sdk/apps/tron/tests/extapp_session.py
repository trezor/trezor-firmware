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

"""A session that sends the app's messages to the loaded extapp.

A message goes to the app if the app has one of that name. `TronGetAddress`
and the responses have the same names and encoding as the firmware's, so
`trezorlib.tron.get_address` and the built-in app's address tests run
unchanged against the app. Signing takes the app's own `TronSignTx`.
"""

from __future__ import annotations

import io
import typing as t
from enum import IntEnum

from trezorlib import exceptions, messages, protobuf

if t.TYPE_CHECKING:
    from trezorlib.client import Session

MT = t.TypeVar("MT", bound=protobuf.MessageType)


class ExtAppSession:
    def __init__(
        self, session: Session, instance_id: int, app_ids: type[IntEnum]
    ) -> None:
        self._session = session
        self.instance_id = instance_id
        self.app_ids = app_ids

    def __getattr__(self, name: str) -> t.Any:
        # debug, test_ctx, layout_type, ...
        return getattr(self._session, name)

    def __enter__(self) -> ExtAppSession:
        self._session.__enter__()
        return self

    def __exit__(self, *args: t.Any) -> None:
        self._session.__exit__(*args)

    def call(
        self,
        msg: protobuf.MessageType,
        *,
        expect: type[MT] = protobuf.MessageType,
        timeout: float | None = None,
    ) -> MT:
        name = type(msg).__name__
        if name not in self.app_ids.__members__:
            # not an app message, e.g. `Initialize`
            return self._session.call(msg, expect=expect, timeout=timeout)

        buf = io.BytesIO()
        protobuf.dump_message(buf, msg)
        resp = self._session.call(
            messages.ExtAppMessage(
                instance_id=self.instance_id,
                message_id=self.app_ids[name],
                data=buf.getvalue(),
            ),
            expect=messages.ExtAppResponse,
            timeout=timeout,
        )
        cls = getattr(messages, self.app_ids(resp.message_id).name)
        result = protobuf.load_message(io.BytesIO(resp.data), cls)
        if isinstance(result, messages.Failure):
            # the app's own failure, e.g. for a message it doesn't handle
            raise exceptions.TrezorFailure(result)
        return expect.ensure_isinstance(result)
