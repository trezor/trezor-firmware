"""The WARD leaf: an identity, a content, and the digest the trie commits to
(docs/ward/ward_leaf_encryption.md).

    leaf_identity   = len8(device_id) || device_id || len8(app_id) || app_id
                      || len16(identifier) || identifier
    leaf_content    = len8(entry_type) || entry_type || C_leaf(4B BE) || value
    value_digest    = sha256(0x03 || stored_content)
    leaf            = sha256(0x00 || entry_key || value_digest)

The trie's tags follow rust/trezor-ward: 0x00 leaf, 0x01 branch, 0x02 empty tree, 0x03 value
digest. Every domain and hash prefix byte is distinct.

Only the stored content is in the trie. The identity is stored beside the leaf: the path already
authenticates it, so the trie does not commit to it. An EMPTY stored content is a delete.

The digest is keyless, so a host with no keys can still serve proofs. Authentication gives no
freshness -- only a proof against an attested root does. Vectors in `core/tests/test_apps.ward.py`.
"""

# The delete marker: an empty sealed_content.
EMPTY = b""

# C_leaf: the counter a leaf was committed at (stamped by the committing device).
C_LEAF_UNUSED = 0


def _as_bytes(x: "str | bytes | None") -> bytes:
    if x is None:
        return b""
    if isinstance(x, str):
        return x.encode()
    return bytes(x)


def is_delete(sealed_content: "bytes | None") -> bool:
    return not sealed_content


# --- the trie commitment: keyless, so a host can compute it ---


def value_digest(sealed_content: bytes) -> bytes:
    """sha256(0x03 || sealed_content): the trie's value domain, over sealed bytes only."""
    from trezor.crypto.hashlib import sha256

    return sha256(b"\x03" + sealed_content).digest()


def leaf_hash_of(entry_key: bytes, digest: bytes) -> bytes:
    """leaf = sha256(0x00 || entry_key || value_digest), both operands exactly 32 bytes.

    THE WIDTHS ARE THE SECURITY: without them (K, D) and (K || D[0], D[1:]) hash alike, which
    let a host pass a membership proof off as non-membership.
    """
    from trezor.crypto.hashlib import sha256
    from trezor.wire import DataError

    if len(entry_key) != 32 or len(digest) != 32:
        raise DataError("WARD: leaf operands must be 32 bytes")
    return sha256(b"\x00" + entry_key + digest).digest()


def leaf_hash(entry_key: bytes, sealed_content: bytes) -> bytes:
    return leaf_hash_of(entry_key, value_digest(sealed_content))


# --- leaf_identity: the whole entry_key preimage ---


def _device_field(device_id: int) -> bytes:
    """Empty for an entry shared by all devices (device_id 0); else the one-byte slot 1 to 255."""
    return b"" if device_id == 0 else bytes([device_id])


def pack_identity(identifier: bytes, app_id: "str | bytes", device_id: int = 0) -> bytes:
    """len8(device_id) || device_id || len8(app_id) || app_id || len16(identifier) || identifier.

    device_id 0 is an entry shared by all devices and encodes as an empty field; 1 to 255 is one
    device's slot. The single source of canonicalization -- entry_key, sealed_identity and a
    pointer's value all go through it."""
    from trezor.wire import DataError

    app = _as_bytes(app_id)
    if len(app) > 255 or len(identifier) > 0xFFFF or not 0 <= device_id <= 255:
        raise DataError("WARD identity exceeds canonical encoding bounds")
    dev = _device_field(device_id)
    return (
        bytes([len(dev)])
        + dev
        + bytes([len(app)])
        + app
        + len(identifier).to_bytes(2, "big")
        + identifier
    )


def unpack_identity(pt: bytes) -> "tuple[bytes, bytes, int]":
    """Return (identifier, app_id, device_id). Refuses anything but the one canonical encoding:
    fields that overrun or leave trailing bytes, a device field longer than one byte, or a
    one-byte device field holding 0 (that entry is written with an empty field)."""
    from trezor.wire import DataError

    def malformed() -> DataError:
        return DataError("WARD: malformed leaf identity")

    off = 0
    if len(pt) < 1:
        raise malformed()
    dev_len = pt[0]
    off = 1
    if dev_len > 1 or len(pt) < off + dev_len + 1:
        raise malformed()
    device_id = pt[off] if dev_len else 0
    if dev_len and device_id == 0:
        raise malformed()
    off += dev_len
    app_len = pt[off]
    off += 1
    if len(pt) < off + app_len + 2:
        raise malformed()
    app_id = bytes(pt[off : off + app_len])
    off += app_len
    id_len = int.from_bytes(pt[off : off + 2], "big")
    off += 2
    if len(pt) != off + id_len:
        raise malformed()
    return bytes(pt[off:]), app_id, device_id


# --- leaf_content: entry_type, C_leaf and the value ---


def pack_content(entry_type: str, c_leaf: int, value: bytes) -> bytes:
    """len8(entry_type) || entry_type || C_leaf(4B BE) || value. The value runs to the end;
    there is no padding."""
    from trezor.wire import DataError

    et = entry_type.encode()
    if len(et) > 255:
        raise DataError("WARD entry_type too long")
    return bytes([len(et)]) + et + c_leaf.to_bytes(4, "big") + value


def unpack_content(pt: bytes) -> "tuple[str, int, bytes]":
    """Return (entry_type, c_leaf, value). A short buffer raises DataError."""
    from trezor.wire import DataError

    if len(pt) < 1 or len(pt) < 1 + pt[0] + 4:
        raise DataError("WARD: malformed leaf content")
    off = 1 + pt[0]
    entry_type = bytes(pt[1:off]).decode()
    c_leaf = int.from_bytes(pt[off : off + 4], "big")
    return entry_type, c_leaf, bytes(pt[off + 4 :])
