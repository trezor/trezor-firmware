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
from .ward_trie import OP_COMMIT, OP_REVERT, Link

if TYPE_CHECKING:
    from . import protobuf
    from .client import Session


# (to_counter, to_root, limit) -> up to `limit` links ending at that state, NEWEST FIRST.
# A link is (from_counter, from_root, to_counter, to_root, auth_commit).
LinkSource = Callable[[int, Optional[bytes], int], list]


# Links with WM attestations are ~250 bytes each; 16 keep a page well inside the 8704-byte buffer.
_ACCEPTANCE_PAGE = 16


def _chain_walk(
    session: "Session",
    msg: "protobuf.MessageType",
    link_source: LinkSource,
    max_links_per_ack: int,
    expected: type,
    what: str,
    acceptance_source: "AcceptanceSource | None" = None,
) -> t.Any:
    """Send `msg`, answer the device's `WardChainRequest`s from `link_source`, and return the
    final response, which must be an `expected`. A request with `with_acceptance` gets each
    link's archived WM attestation from `acceptance_source`, in smaller pages."""
    res = session.call(msg)
    while isinstance(res, messages.WardChainRequest):
        receipts = bool(res.with_acceptance) and acceptance_source is not None
        limit = min(max_links_per_ack, _ACCEPTANCE_PAGE) if receipts else max_links_per_ack
        links = link_source(res.to_counter, res.to_root, limit)
        res = session.call(
            messages.WardChainLinkAck(
                links=[
                    messages.WardChainLink(
                        from_counter=fc,
                        from_root=fr,
                        to_counter=tc,
                        to_root=tr,
                        auth_commit=ac,
                        acceptance=(
                            acceptance_source(fc, fr, tc, tr)
                            if receipts and acceptance_source is not None
                            else None
                        ),
                    )
                    # the operation is host-side bookkeeping, never on the wire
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


def export_keys(session: "Session", app_id: str) -> bytes:
    """Release `app_id`'s content key, K_data(app), on a held confirmation (F5.3). The release is
    permanent: the holder opens that application's values without the device (`open_released`)."""
    return session.call(
        messages.WardExportKeys(app_id=app_id), expect=messages.WardExportKeysAck
    ).k_data


# The tree seal of a leaf's content (docs/ward/ward_leaf_encryption.md): AES-256-GCM,
# `0x01 || nonce(12) || tag(16) || ct`, AAD `0x05 || entry_key`.
SEAL_SCHEME = 0x01
DOMAIN_CONTENT = 0x05


class Released(NamedTuple):
    """A value opened with a released application key."""

    entry_type: str
    c_leaf: int
    """The counter of the transition that wrote it."""
    value: bytes


def open_released(k_data: bytes, entry_key: bytes, sealed_content: bytes) -> Released:
    """Open a leaf's `sealed_content` with a key `export_keys` released, as its holder does.

    Raises `ValueError` when the key cannot open it: another application's value, or a part moved
    from another `entry_key`. A host that walks the tree skips those. Opening says only that a
    holder of the key sealed it; whether it is CURRENT is what a proof against the device's root
    says, and only the device has that root."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(entry_key) != 32 or len(sealed_content) < 29 or sealed_content[0] != SEAL_SCHEME:
        raise ValueError("not a sealed leaf content")
    nonce, tag, ct = sealed_content[1:13], sealed_content[13:29], sealed_content[29:]
    try:
        pt = AESGCM(k_data).decrypt(nonce, ct + tag, bytes([DOMAIN_CONTENT]) + entry_key)
    except InvalidTag:
        raise ValueError("this key does not open the leaf") from None
    end = 1 + pt[0]
    return Released(
        pt[1:end].decode(), int.from_bytes(pt[end : end + 4], "big"), pt[end + 4 :]
    )
