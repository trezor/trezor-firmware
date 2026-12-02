"""Adapt WARD wire fields to the authenticated trie in trezorward."""

from trezor.wire import DataError
from trezorward import trie_lookup

from .leaf import value_digest


def validate_proof_shape(proof: "list[bytes]") -> "list[bytes]":
    if len(proof) > 256:
        raise DataError("WARD: too many proof elements")
    previous = 256
    for step in proof:
        if len(step) != 33 or step[0] >= previous:
            raise DataError("WARD: invalid proof element")
        previous = step[0]
    return proof


def _proof(key: bytes, digest: bytes, steps: "list[bytes]") -> bytes:
    if len(key) != 32 or len(digest) != 32:
        raise DataError("WARD: proof operands must be 32 bytes")
    return key + digest + b"".join(validate_proof_shape(steps))


def verify_membership(
    entry_key: bytes, sealed_content: bytes, proof: "list[bytes]", expected_root: bytes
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
    witness_entry_key: bytes,
    witness_commit: bytes,
    proof: "list[bytes]",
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
