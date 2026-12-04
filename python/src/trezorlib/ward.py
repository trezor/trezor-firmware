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

"""WARD client: the device walks the wallet's chain back from a head and PULLS each link from the
host mid-workflow (`WardChainRequest`, answered like `btc.sign_tx`'s `TxRequest`).
"""

from __future__ import annotations

import typing as t
from typing import TYPE_CHECKING, Callable, Optional

from . import messages

if TYPE_CHECKING:
    from . import protobuf
    from .client import Session


# (to_counter, to_root, limit) -> up to `limit` links ending at that state, NEWEST FIRST.
# A link is (from_counter, from_root, to_counter, to_root, auth_commit).
LinkSource = Callable[[int, Optional[bytes], int], list]


def _chain_walk(
    session: "Session",
    msg: "protobuf.MessageType",
    link_source: LinkSource,
    max_links_per_ack: int,
    expected: type,
    what: str,
) -> t.Any:
    """Send `msg`, answer the device's `WardChainRequest`s from `link_source`, and return the
    final response, which must be an `expected`."""
    res = session.call(msg)
    while isinstance(res, messages.WardChainRequest):
        links = link_source(res.to_counter, res.to_root, max_links_per_ack)
        res = session.call(
            messages.WardChainLinkAck(
                links=[
                    messages.WardChainLink(
                        from_counter=fc,
                        from_root=fr,
                        to_counter=tc,
                        to_root=tr,
                        auth_commit=ac,
                    )
                    for (fc, fr, tc, tr, ac) in (lnk[:5] for lnk in links)
                ]
            )
        )
    if not isinstance(res, expected):
        raise RuntimeError(f"unexpected response to {what}: {res}")
    return res


def catch_up(
    session: "Session",
    to_counter: int,
    to_root: Optional[bytes],
    link_source: LinkSource,
    max_links_per_ack: int = 64,
) -> messages.WardCatchUpAck:
    """Follow the wallet's own chain to `(to_counter, to_root)` and keep it as the device's head.

    `link_source(to_counter, to_root, limit)` returns contiguous links ending at that state,
    newest first (`WardTrie.links_ending_at`). The device checks every link's auth_commit and must
    land exactly on its stored head; a head below it is refused."""
    return _chain_walk(
        session,
        messages.WardCatchUp(to_counter=to_counter, to_root=to_root),
        link_source,
        max_links_per_ack,
        messages.WardCatchUpAck,
        "the catch-up",
    )
