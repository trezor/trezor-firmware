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

"""WARD client: the device stores no entries and PULLS each one from the host mid-workflow
(`WardEntryRequest`, answered like `btc.sign_tx`'s `TxRequest`), with a proof against the root it
trusts.

The store is keyed by the opaque `entry_key`, which only the device can derive, and holds the leaf
the DEVICE built, verbatim. Writes return that leaf; the caller applies it (`apply`).
"""

from __future__ import annotations

import typing as t
from typing import TYPE_CHECKING, Callable, NamedTuple, Optional

from . import messages
from .ward_trie import OP_COMMIT, OP_REVERT, Link

if TYPE_CHECKING:
    from . import protobuf
    from .client import Session
    from .ward_trie import WardTrie


class Leaf(NamedTuple):
    """A stored leaf, exactly as the device handed it over: `identity` is the sealed_identity
    (kept beside the leaf, not committed) and `content` the sealed_content. An empty content
    means deleted."""

    identity: Optional[bytes]
    content: Optional[bytes]


class Answer(NamedTuple):
    """The host's answer for one path: a leaf with its membership `proof`, or, for an absent
    path, the `witness_*` leaf that occupies it. All-empty means "the tree is empty"."""

    leaf: Optional[Leaf] = None
    proof: Optional[list] = None
    witness_entry_key: Optional[bytes] = None
    witness_commit: Optional[bytes] = None


# Answers a device pull, keyed by the opaque path.
EntryProvider = Callable[[bytes], Answer]


class WardResult(NamedTuple):
    """What a WARD call returns: the final response, the path it concerned, and for a write or
    delete the leaf to store, the device's counter after it and the transition's `auth_commit`."""

    response: protobuf.MessageType
    entry_key: bytes
    leaf: Optional[Leaf] = None
    counter: Optional[int] = None
    auth_commit: Optional[bytes] = None


def _call_answering_pulls(
    session: "Session", msg: "protobuf.MessageType", provider: EntryProvider
) -> WardResult:
    """Drive a WARD workflow, answering every `WardEntryRequest` from `provider`."""
    res = session.call(msg)
    entry_key = b""
    while isinstance(res, messages.WardEntryRequest):
        entry_key = res.entry_key or b""
        answer = provider(entry_key)
        leaf = answer.leaf or Leaf(None, None)
        res = session.call(
            messages.WardEntryAck(
                sealed_content=leaf.content or None,
                proof=answer.proof or [],
                witness_entry_key=answer.witness_entry_key,
                witness_commit=answer.witness_commit,
            )
        )
    if isinstance(res, messages.Success):
        return WardResult(res, entry_key)
    if not isinstance(res, messages.WardLeafAck):
        raise RuntimeError(
            f"unexpected response to {type(msg).__name__}: {type(res).__name__}"
        )
    return WardResult(
        res,
        res.entry_key or entry_key,
        Leaf(res.sealed_identity, res.sealed_content),
        res.counter,
        res.auth_commit,
    )


def get_entry(
    session: "Session", app_id: str, identifier: bytes, provider: EntryProvider
) -> WardResult:
    """Display the host-held entry for (app_id, identifier). Builds no leaf."""
    return _call_answering_pulls(
        session, messages.WardGetEntry(app_id=app_id, identifier=identifier), provider
    )


def set_entry(
    session: "Session",
    app_id: str,
    identifier: bytes,
    value: Optional[bytes],
    provider: EntryProvider,
) -> WardResult:
    """Create or replace an entry, on confirmation. The device does not store it: store the
    returned leaf with `apply`. Pass b"" for an empty value; None is refused."""
    return _call_answering_pulls(
        session,
        messages.WardSetEntry(app_id=app_id, identifier=identifier, value=value),
        provider,
    )


def delete_entry(
    session: "Session", app_id: str, identifier: bytes, provider: EntryProvider
) -> WardResult:
    """Delete an entry, on confirmation; remove it from the store with `apply`."""
    return _call_answering_pulls(
        session,
        messages.WardDeleteEntry(app_id=app_id, identifier=identifier),
        provider,
    )


# (to_counter, to_root, limit) -> up to `limit` links ending at that state, NEWEST FIRST.
# A link is (from_counter, from_root, to_counter, to_root, auth_commit).
LinkSource = Callable[[int, Optional[bytes], int], list]


def sync(session: "Session", wm_challenge: bytes | None = None) -> messages.WardSyncAck:
    """Open a sync round: the device mints the nonce the WM signs. The ack's `counter` also tells a
    caller that lost a write's response whether it landed."""
    return session.call(
        messages.WardSync(wm_challenge=wm_challenge), expect=messages.WardSyncAck
    )


def _fields(params: dict) -> dict:
    """A wrapper's own parameters, minus the session, as message fields of the same names."""
    return {k: v for k, v in params.items() if k != "session"}


def ingest_attestation(
    session: "Session",
    from_counter: int,
    from_root: Optional[bytes],
    to_counter: int,
    to_root: Optional[bytes],
    wm_signature: bytes,
    timestamp: int = 0,
) -> messages.WardIngestAttestationAck:
    """Deliver the WM's signed transition into its head for the open round. Genesis is
    `(0, empty) -> (0, empty)`."""
    msg = messages.WardIngestAttestation(**_fields(locals()))
    return session.call(msg, expect=messages.WardIngestAttestationAck)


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


def verify_chain(
    session: "Session",
    link_source: LinkSource,
    max_links_per_ack: int = 64,
) -> messages.WardVerifyChainAck:
    """Adopt the attested head by walking back from it to the device's own head.

    `link_source(to_counter, to_root, limit)` returns contiguous links ending at that state,
    newest first; returning none ends the walk with a failure.
    """
    return _chain_walk(
        session,
        messages.WardVerifyChain(),
        link_source,
        max_links_per_ack,
        messages.WardVerifyChainAck,
        "the chain walk",
    )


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


def leaf_is_delete(leaf: Optional[Leaf]) -> bool:
    """An empty sealed_content is a deletion."""
    return leaf is None or not leaf.content


def store_provider(store: "WardTrie") -> EntryProvider:
    """An `EntryProvider` backed by anything with the `WardTrie` shape. Needs no key."""

    def provider(entry_key: bytes) -> Answer:
        if entry_key in store:
            return Answer(
                leaf=store.blobs[entry_key],  # type: ignore[arg-type]
                proof=store.membership_proof(entry_key),
            )
        proof, witness_key, witness_commit = store.nonmembership_proof(entry_key)
        return Answer(
            proof=proof, witness_entry_key=witness_key, witness_commit=witness_commit
        )

    return provider


def apply(store: "WardTrie", result: WardResult) -> None:
    """Store a confirmed write or delete exactly as the device built it, and record its transition
    -- the link another device of the wallet walks back along to reach this head."""
    if result.leaf is None or result.counter is None or result.auth_commit is None:
        raise ValueError("this result carries no transition; nothing to apply")
    if result.counter != store.counter + 1:
        raise ValueError(
            "this write moves the wallet to #%d but the store is at #%d"
            % (result.counter, store.counter)
        )
    before_root = store.root()
    if leaf_is_delete(result.leaf):
        store.remove(result.entry_key)
    else:
        store.set(result.entry_key, result.leaf)
    store.record(
        store.counter, before_root, result.counter, store.root(), result.auth_commit
    )
    store.counter = result.counter
