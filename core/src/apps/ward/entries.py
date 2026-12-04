"""Insert, look up and delete entries: the shared steps of the three handlers.

ITS OWN HEAD. The device proves every leaf against the root it stored (`apps.ward.root`) and adopts
the root its own write produces. A wallet with no stored root is at genesis: the empty tree. Each
write is a TRANSITION `(counter, root) -> (counter + 1, new root)` the device authorises with
`auth_commit` under K_auth (F5.1): the host keeps it as the link into the new head, and another
device of the wallet follows those links to it (`catch_up`). Heads confirmed by the WARD Manager
(F6) build on this. The host is trusted to store each leaf the device returns: a host that drops
one leaves the device on a root the host cannot prove against, and reads fail until it is restored.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import WardLeafAck


def display_bytes(value: bytes) -> str:
    """UTF-8 when it decodes cleanly, otherwise hex."""
    try:
        return value.decode()
    except UnicodeError:
        return value.hex()


def entry_props(app_id: str, identifier: bytes) -> list:
    """The Domain and Key rows every entry screen opens with."""
    return [
        ("Domain", app_id, False),
        ("Key", display_bytes(identifier), True),
    ]


def require_key(app_id: str | None, identifier: bytes | None) -> "tuple[str, bytes]":
    """Validate (app_id, identifier) before anything is derived, pulled or shown."""
    from trezor.wire import DataError

    from apps.common.seed import raise_if_not_initialized

    raise_if_not_initialized()
    if not app_id or not identifier:
        raise DataError("app_id and identifier are required")
    if "\x00" in app_id:
        raise DataError("app_id must not contain NUL")
    return app_id, identifier


async def head() -> "tuple[bytes, int]":
    """The root and counter this device proves against: its stored head, or genesis (the empty
    tree at counter 0) for a wallet that never stored one."""
    from .attest import EMPTY_ROOT
    from .root import get_counter, get_root

    root = await get_root()
    counter = await get_counter()
    if root is None:
        if counter:
            from trezor.wire import DataError

            raise DataError("WARD: the stored head is missing its root")
        return EMPTY_ROOT, 0
    return root, counter


async def pull(entry_key: bytes, app_id: str, root: bytes) -> tuple:
    """Ask the host for its leaf at `entry_key` and prove it against `root`.

    Returns `(content, sealed, material)`: the opened `(entry_type, value)` and the sealed content,
    both None when the entry is absent, and the proof material a write derives the new root from.
    Nothing is opened before it is proved; an absence is proved too.
    """
    from trezor.messages import WardEntryAck, WardEntryRequest
    from trezor.wire import DataError, context

    from .attest import EMPTY_ROOT
    from .keys import derive_k_data
    from .leaf import check_sealed, is_delete, open_content
    from .trie import verify_membership, verify_nonmembership

    ack = await context.call(WardEntryRequest(entry_key=entry_key), WardEntryAck)
    sealed = ack.sealed_content
    present = not is_delete(sealed)
    if present:
        check_sealed(sealed)

    if root == EMPTY_ROOT:
        if present:
            raise DataError("WARD: the tree is empty; no entry can be in it")
    elif present:
        if not verify_membership(entry_key, sealed, ack.proof, root):
            raise DataError("WARD: entry does not match the trusted root")
    elif ack.witness_entry_key is None or ack.witness_commit is None:
        raise DataError("WARD: absence claimed without a witness")
    elif not verify_nonmembership(
        entry_key, ack.witness_entry_key, ack.witness_commit, ack.proof, root
    ):
        raise DataError("WARD: absence does not match the trusted root")

    material = (ack.proof, ack.witness_entry_key, ack.witness_commit)
    if not present:
        return None, None, material
    entry_type, _c_leaf, value = open_content(
        await derive_k_data(app_id), entry_key, sealed
    )
    return (entry_type, value), sealed, material


async def write(
    entry_key: bytes,
    app_id: str,
    identifier: bytes,
    value: "bytes | None",
    old_sealed: "bytes | None",
    material: tuple,
    root: bytes,
    counter: int,
) -> "WardLeafAck":
    """Build the leaf for `value` (None: delete it), derive the new root from the proof just
    verified, adopt it as this device's head, and return the leaf for the host to store."""
    from trezor.messages import WardLeafAck
    from trezor.wire import DataError

    from .keys import (
        ENTRY_TYPE_ADDRESS,
        derive_k_auth,
        derive_k_data,
        derive_k_ident,
        derive_ward_id,
    )
    from .leaf import seal_content, seal_identity
    from .root import set_root
    from .transition import auth_commit
    from .trie import compute_new_root

    new_counter = counter + 1
    sealed_identity = sealed_content = None
    if value is not None:
        sealed_identity = seal_identity(
            await derive_k_ident(), entry_key, identifier, app_id
        )
        sealed_content = seal_content(
            await derive_k_data(app_id),
            entry_key,
            ENTRY_TYPE_ADDRESS,
            new_counter,
            value,
        )
    proof, witness_entry_key, witness_commit = material
    new_root = compute_new_root(
        entry_key,
        old_sealed,
        sealed_content,
        proof,
        root,
        witness_entry_key=witness_entry_key,
        witness_commit=witness_commit,
    )
    # authorised before it is adopted: the link is what lets another device follow this head
    mac = auth_commit(
        await derive_k_auth(),
        await derive_ward_id(),
        counter,
        root,
        new_counter,
        new_root,
    )
    if not await set_root(new_root, new_counter):
        raise DataError("WARD: no slot left for this wallet's head")
    return WardLeafAck(
        entry_key=entry_key,
        sealed_identity=sealed_identity,
        sealed_content=sealed_content,
        counter=new_counter,
        auth_commit=mac,
    )
