"""Adapt WARD wire fields to the authenticated trie in trezorward."""

from typing import TYPE_CHECKING

from trezor.wire import DataError
from trezorward import trie_lookup

from .leaf import value_digest

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from collections.abc import Sequence


def validate_proof_shape(proof: "Sequence[AnyBytes]") -> "Sequence[AnyBytes]":
    if len(proof) > 256:
        raise DataError("WARD: too many proof elements")
    previous = 256
    for step in proof:
        if len(step) != 33 or step[0] >= previous:
            raise DataError("WARD: invalid proof element")
        previous = step[0]
    return proof


def _proof(key: AnyBytes, digest: AnyBytes, steps: "Sequence[AnyBytes]") -> bytes:
    if len(key) != 32 or len(digest) != 32:
        raise DataError("WARD: proof operands must be 32 bytes")
    # No `*steps` in a list display: MicroPython has no unpacking there.
    return b"".join((key, digest)) + b"".join(validate_proof_shape(steps))


def verify_membership(
    entry_key: bytes,
    sealed_content: AnyBytes,
    proof: "Sequence[AnyBytes]",
    expected_root: bytes,
) -> bool:
    digest = value_digest(sealed_content)
    packed = _proof(entry_key, digest, proof)
    if expected_root is None:
        return False
    try:
        return trie_lookup(expected_root, entry_key, packed) == digest
    except ValueError:
        return False


def verify_nonmembership(
    entry_key: bytes,
    witness_entry_key: AnyBytes,
    witness_commit: AnyBytes,
    proof: "Sequence[AnyBytes]",
    expected_root: bytes,
) -> bool:
    if len(entry_key) != 32:
        raise DataError("WARD: entry key must be 32 bytes")
    packed = _proof(witness_entry_key, witness_commit, proof)
    if expected_root is None:
        return False
    try:
        return trie_lookup(expected_root, entry_key, packed) is None
    except ValueError:
        return False


def compute_new_root(
    entry_key: bytes,
    old_leaf: "bytes | None",
    new_leaf: "bytes | None",
    proof: "list[bytes]",
    stored_root: bytes,
    witness_entry_key: bytes | None = None,
    witness_commit: bytes | None = None,
) -> bytes:
    from trezorward import trie_remove, trie_set

    if stored_root is None:
        raise DataError("WARD: no trusted root")
    if len(entry_key) != 32:
        raise DataError("WARD: entry key must be 32 bytes")
    if old_leaf is not None:
        packed = _proof(entry_key, value_digest(old_leaf), proof)
    elif new_leaf is None:
        raise DataError("WARD: nothing to write")
    elif witness_entry_key is None and witness_commit is None and not proof:
        packed = b""
    elif witness_entry_key is not None and witness_commit is not None:
        packed = _proof(witness_entry_key, witness_commit, proof)
    else:
        raise DataError("WARD: incomplete absence proof")
    try:
        if new_leaf is None:
            return trie_remove(stored_root, entry_key, packed)
        return trie_set(
            stored_root, entry_key, packed, value_digest(new_leaf), old_leaf is not None
        )
    except ValueError:
        raise DataError("WARD: proof does not authorize the edit")
