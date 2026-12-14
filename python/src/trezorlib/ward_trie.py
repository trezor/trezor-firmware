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

"""The WARD Merkle trie, host side: build it, serve proofs, and check them.

Spec: `docs/ward/ward-trie.md`. Must stay byte-for-byte identical to the firmware's
`core/src/apps/ward/trie.py`; the conformance vectors in `python/tests/test_ward_trie.py` pin both.

    leaf     = sha256(0x00 || entry_key || commit)
    commit   = value_digest = sha256(0x03 || sealed_content)      -- docs/ward/ward_leaf_encryption.md
    internal = sha256(0x01 || u8(split_bit) || left || right)
    empty    = sha256(0x02)

A path-compressed binary trie keyed MSB-first by the 32-byte entry_key; children are positional and
a node's hash commits to its split bit, never its depth. A proof is a LEAF-TO-ROOT list of 33-byte
`u8(split_bit) || sibling` elements. Serving proofs needs no key.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from ._ward_prover import Prover
    from .ward import Leaf

__all__ = [
    "EMPTY_ROOT",
    "OP_COMMIT",
    "OP_REVERT",
    "PROOF_ELEM_LEN",
    "WardTrieError",
    "addr_bit",
    "value_digest",
    "leaf_hash",
    "internal_hash",
    "proof_elem",
    "parse_proof_elem",
    "check_shape",
    "fold",
    "verify_membership",
    "verify_nonmembership",
    "insert_root",
    "delete_root",
    "update_root",
    "Link",
    "TransitionLog",
    "WardTrie",
]

# --- primitives ---------------------------------------------------------------------------------

EMPTY_ROOT = hashlib.sha256(b"\x02").digest()
"""The root of the empty tree: a value no leaf or node can take (different domain byte)."""

PROOF_ELEM_LEN = 33
_KEY_BITS = 256

# What a transition DID, recorded because it cannot be recovered -- see `TransitionLog`.
OP_COMMIT = "commit"
OP_REVERT = "revert"


class WardTrieError(ValueError):
    """A malformed operand or proof, or a claim that does not hold. What the device raises too."""


def _sha256(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def _bit_pos(n: int) -> bytes:
    """A split bit in one byte: every position of a 256-bit key (`rust/trezor-ward`'s BitPos)."""
    return bytes([n])


def _lp(width: int, data: bytes) -> bytes:
    """`len(data)` in `width` big-endian bytes, then `data`."""
    if len(data) >> (8 * width):
        raise ValueError("bytes must be in range(0, 256)")
    return len(data).to_bytes(width, "big") + data


def _state(counter: int, root: bytes | None) -> tuple:
    """A `(counter, root)` state, the empty tree as None, so states compare as states."""
    return counter, root or None


def _require32(*values: bytes) -> None:
    # Load-bearing: preimages concatenate operands with no separator, so only a fixed width
    # makes every split unambiguous.
    for v in values:
        if v is None or len(v) != 32:
            raise WardTrieError("WARD trie operands must be 32 bytes")


def addr_bit(entry_key: bytes, bit: int) -> int:
    """Bit `bit` of the path, MSB-first: bit 0 is the top bit of byte 0."""
    return (entry_key[bit // 8] >> (7 - (bit % 8))) & 1


def value_digest(sealed_content: bytes) -> bytes:
    """The leaf commitment: sha256(0x03 || sealed_content), over sealed bytes only, so a host
    with no keys can compute it. The identity is not committed; entry_key authenticates it."""
    return _sha256(b"\x03" + sealed_content)


def leaf_hash(entry_key: bytes, commit: bytes) -> bytes:
    """leaf = sha256(0x00 || entry_key || commit), both exactly 32 bytes."""
    _require32(entry_key, commit)
    return _sha256(b"\x00" + entry_key + commit)


def internal_hash(split_bit: int, left: bytes, right: bytes) -> bytes:
    """internal = sha256(0x01 || u8(split_bit) || left || right). Children are positional."""
    return _sha256(b"\x01" + _bit_pos(split_bit) + left + right)


def _join(split_bit: int, side: int, node: bytes, sibling: bytes) -> bytes:
    """The parent of `node`, which sits on `side` (its key's bit) of `split_bit`."""
    if side == 0:
        return internal_hash(split_bit, node, sibling)
    return internal_hash(split_bit, sibling, node)


def proof_elem(split_bit: int, sibling: bytes) -> bytes:
    """One proof element: u8(split_bit) || sibling(32B)."""
    _require32(sibling)
    return _bit_pos(split_bit) + sibling


def parse_proof_elem(elem: bytes) -> tuple[int, bytes]:
    """(split_bit, sibling). Exactly 33 bytes, or a sibling of the wrong width would shift the
    next node's preimage."""
    if len(elem) != PROOF_ELEM_LEN:
        raise WardTrieError("invalid proof element length")
    return elem[0], bytes(elem[1:])


# --- verifier: the device's own rules ------------------------------------------------------------


def check_shape(proof: Sequence[bytes]) -> list[tuple[int, bytes]]:
    """Refuse a proof that is not a real root-to-leaf path; return its parsed steps.

    Root-first, split bits must strictly increase and stay below 256. Canonicity is not checkable
    from one path; the device keeps trees canonical by building them that way.
    """
    steps = []
    prev = -1
    for elem in reversed(proof):
        split_bit, sibling = parse_proof_elem(elem)
        if split_bit >= _KEY_BITS:
            raise WardTrieError("proof split_bit out of range")
        if split_bit <= prev:
            raise WardTrieError("proof split bits are not strictly increasing")
        steps.append((split_bit, sibling))
        prev = split_bit
    return steps


def fold(start: bytes, proof: Sequence[bytes], entry_key: bytes) -> bytes:
    """Hash `start` (a leaf or subtree hash) up the path of `entry_key` to a CANDIDATE root,
    which proves nothing until compared with a root the caller already trusts."""
    _require32(start, entry_key)
    node = start
    for split_bit, sibling in reversed(check_shape(proof)):
        node = _join(split_bit, addr_bit(entry_key, split_bit), node, sibling)
    return node


def verify_membership(
    entry_key: bytes, commit: bytes, proof: Sequence[bytes], root: bytes
) -> bool:
    """Is the leaf `(entry_key, commit)` in the tree with this root?"""
    return fold(leaf_hash(entry_key, commit), proof, entry_key) == root


def _absence_failure(
    entry_key: bytes,
    witness_key: bytes,
    witness_commit: bytes,
    proof: Sequence[bytes],
    root: bytes,
) -> str | None:
    # Widths RAISE; every other failure is a reason. The same split as the firmware.
    _require32(entry_key, witness_key, witness_commit)
    if witness_key == entry_key:
        return "witness must differ from entry_key"
    for split_bit, _sibling in check_shape(proof):
        if addr_bit(entry_key, split_bit) != addr_bit(witness_key, split_bit):
            return "witness does not occupy the target's path"
    if fold(leaf_hash(witness_key, witness_commit), proof, witness_key) != root:
        return "witness is not in the tree"
    return None


def verify_nonmembership(
    entry_key: bytes,
    witness_key: bytes,
    witness_commit: bytes,
    proof: Sequence[bytes],
    root: bytes,
) -> bool:
    """Is `entry_key` absent? Shown by the leaf that occupies its path. Raises on bad widths."""
    return _absence_failure(entry_key, witness_key, witness_commit, proof, root) is None


def _require_settled(stored_root: bytes | None) -> bytes:
    # None is "cannot verify", never "empty": read as empty it would authorise a witness-less
    # insert that replaces the tree.
    if stored_root is None:
        raise WardTrieError("no trusted root")
    return stored_root


def insert_root(
    entry_key: bytes,
    new_commit: bytes,
    proof: Sequence[bytes],
    stored_root: bytes,
    witness_key: bytes | None = None,
    witness_commit: bytes | None = None,
) -> bytes:
    """The root after inserting `(entry_key, new_commit)`, having proved `entry_key` absent."""
    stored_root = _require_settled(stored_root)
    _require32(entry_key)

    if stored_root == EMPTY_ROOT:
        if proof or witness_key is not None:
            raise WardTrieError("an empty tree takes no witness")
        return leaf_hash(entry_key, new_commit)
    if witness_key is None or witness_commit is None:
        raise WardTrieError("insert needs a non-membership witness")

    failure = _absence_failure(
        entry_key, witness_key, witness_commit, proof, stored_root
    )
    if failure is not None:
        raise WardTrieError(failure)

    # The splice point is derived, never taken from anyone: the first bit where the keys part.
    split_bit = next(
        b
        for b in range(_KEY_BITS)
        if addr_bit(entry_key, b) != addr_bit(witness_key, b)
    )
    idx = 0
    while idx < len(proof) and parse_proof_elem(proof[idx])[0] > split_bit:
        idx += 1
    if idx < len(proof) and parse_proof_elem(proof[idx])[0] == split_bit:
        raise WardTrieError("witness path already branches at the split bit")

    # Everything below the splice folds into one node, which moves up with its hash unchanged.
    subtree = fold(leaf_hash(witness_key, witness_commit), proof[:idx], witness_key)
    branch = _join(
        split_bit,
        addr_bit(entry_key, split_bit),
        leaf_hash(entry_key, new_commit),
        subtree,
    )
    # Above the splice both keys agree at every branch bit: either path folds the same.
    return fold(branch, proof[idx:], witness_key)


def _prove_present(
    entry_key: bytes, old_commit: bytes, proof: Sequence[bytes], stored_root: bytes
) -> None:
    stored_root = _require_settled(stored_root)
    if stored_root == EMPTY_ROOT:
        raise WardTrieError("the tree is empty; nothing to replace")
    if not verify_membership(entry_key, old_commit, proof, stored_root):
        raise WardTrieError("current entry does not match the trusted root")


def delete_root(
    entry_key: bytes, old_commit: bytes, proof: Sequence[bytes], stored_root: bytes
) -> bytes:
    """The root after deleting a present leaf: its sibling moves up unchanged. EMPTY_ROOT if last."""
    _prove_present(entry_key, old_commit, proof, stored_root)
    if not proof:
        return EMPTY_ROOT
    _split_bit, sibling = parse_proof_elem(proof[0])
    return fold(sibling, proof[1:], entry_key)


def update_root(
    entry_key: bytes,
    old_commit: bytes,
    new_commit: bytes,
    proof: Sequence[bytes],
    stored_root: bytes,
) -> bytes:
    """The root after replacing a present leaf's value: same path, same siblings, new leaf."""
    _prove_present(entry_key, old_commit, proof, stored_root)
    return fold(leaf_hash(entry_key, new_commit), proof, entry_key)


# --- store: the transition log ---------------------------------------------------------------


class Link(NamedTuple):
    """One transition as a host logs it. The first five fields are opaque to the host; a
    NamedTuple, so indexing and slicing the old tuple keeps working."""

    from_counter: int
    from_root: bytes | None
    to_counter: int
    to_root: bytes | None
    auth_commit: bytes
    operation: str


class TransitionLog:
    """What a host keeps so other devices can walk the steps they missed.

    The operation (COMMIT/REVERT) is RECORDED: deriving it needs K_auth, which the host never has.
    `wm_sigs` maps a counter to the `wm_sig` of the transition that reached it, for the WM.
    """

    def __init__(self) -> None:
        self.links: list = []
        self.wm_sigs: dict = {}

    def record(
        self,
        from_counter: int,
        from_root: bytes | None,
        to_counter: int,
        to_root: bytes | None,
        auth_commit: bytes,
        operation: str = OP_COMMIT,
        wm_sig: bytes | None = None,
    ) -> Link:
        """Append one transition (and its `wm_sig`, if the host holds one)."""
        if operation not in (OP_COMMIT, OP_REVERT):
            raise ValueError("unknown link operation: %r" % (operation,))
        link = Link(
            from_counter, from_root, to_counter, to_root, auth_commit, operation
        )
        self.links.append(link)
        if wm_sig is not None:
            self.wm_sigs[to_counter] = wm_sig
        return link

    def links_ending_at(
        self, to_counter: int, to_root: bytes | None, limit: int = 64
    ) -> list:
        """The predecessors of a state, walking back from it. The newest match wins: after a
        demotion a counter can be reached twice, and the later edge is the live history."""
        out: list = []
        state = _state(to_counter, to_root)
        while len(out) < limit:
            for link in reversed(self.links):
                if _state(link[2], link[3]) == state:
                    out.append(link)
                    state = _state(link[0], link[1])
                    break
            else:
                break
        return out

    def fork_point(self, a: tuple, b: tuple) -> int | None:
        """The last counter two `(counter, root)` states share, walking both back; None if never.
        What a host passes as `WardVerifyChain.fork_counter` (the device checks it)."""
        ends = [_state(a[0], a[1]), _state(b[0], b[1])]
        while ends[0] != ends[1]:
            later = 0 if ends[0][0] >= ends[1][0] else 1
            prev = self.links_ending_at(*ends[later], limit=1)
            if not prev:
                return None
            ends[later] = _state(prev[0][0], prev[0][1])
        return ends[0][0]


# --- store: the tree ---------------------------------------------------------------------------


class WardTrie(TransitionLog):
    """A replica of the sealed leaves and their transition history."""

    def __init__(self) -> None:
        super().__init__()
        self._commits: dict[bytes, bytes] = {}
        self.blobs: dict[bytes, Leaf] = {}
        self._prover = None
        self.counter = 0
        self.timestamp = 0

    def __getstate__(self) -> dict:
        state = vars(self).copy()
        state.pop("_prover", None)
        return state

    def __setstate__(self, state: dict) -> None:
        # Older replicas persisted the Python tree and leaf-hash cache.
        state.pop("_tree", None)
        state.pop("_leaves", None)
        vars(self).update(state)
        self._prover = None

    def _tree(self) -> "Prover":
        from ._ward_prover import Prover

        if self._prover is None:
            prover = Prover()
            for key, digest in self._commits.items():
                prover.set(key, digest)
            self._prover = prover
        return self._prover

    def set(self, entry_key: bytes, leaf: Leaf) -> None:
        if leaf.content is None:
            raise ValueError("a stored leaf has content; a deletion is `delete`")
        digest = value_digest(leaf.content)
        _require32(entry_key)
        if self._prover is not None:
            self._prover.set(entry_key, digest)
        self._commits[entry_key] = digest
        self.blobs[entry_key] = leaf

    def remove(self, entry_key: bytes) -> None:
        if entry_key in self._commits and self._prover is not None:
            self._prover.remove(entry_key)
        self._commits.pop(entry_key, None)
        self.blobs.pop(entry_key, None)

    def scratch(self, staged: Sequence[tuple] = ()) -> "WardTrie":
        """Build a batch view from committed digests, including already-staged edits."""
        copy = WardTrie()
        copy._commits = self._commits.copy()
        copy.blobs = self.blobs.copy()
        for entry_key, digest in staged:
            _require32(entry_key, digest)
            copy._commits[entry_key] = digest
        copy.counter = self.counter
        return copy

    def commit(self, entry_key: bytes) -> bytes:
        return self._commits[entry_key]

    def __contains__(self, entry_key: bytes) -> bool:
        return entry_key in self._commits

    def __len__(self) -> int:
        return len(self._commits)

    def root(self) -> bytes | None:
        return self._tree().root() if self._commits else None

    def root_or_empty(self) -> bytes:
        return self.root() or EMPTY_ROOT

    def rebuild_root(self) -> bytes | None:
        return self._tree().root(rebuild=True) if self._commits else None

    def membership_proof(self, entry_key: bytes) -> list:
        if entry_key not in self._commits:
            raise KeyError("entry_key is not in the tree")
        return self.nonmembership_proof(entry_key)[0]

    def nonmembership_proof(
        self, entry_key: bytes
    ) -> tuple[list, bytes | None, bytes | None]:
        if not self._commits:
            return [], None, None
        _require32(entry_key)
        proof = self._tree().proof(entry_key)
        steps = [
            proof[i : i + PROOF_ELEM_LEN] for i in range(64, len(proof), PROOF_ELEM_LEN)
        ]
        return steps, proof[:32], proof[32:64]
