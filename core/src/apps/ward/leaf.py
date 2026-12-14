"""The WARD leaf: two independently sealed parts, and the digest the trie commits to
(docs/ward/ward_leaf_encryption.md).

    leaf_identity   = len8(device_id) || device_id || len8(app_id) || app_id
                      || len16(identifier) || identifier
    leaf_content    = len8(entry_type) || entry_type || C_leaf(4B BE) || value
    seal(K, d, ek, pt) = 0x01 || nonce(12B) || tag(16B)
                         || AES-256-GCM(K, nonce, aad = d || ek, pt)
    sealed_content  = seal(K_data,  0x05, entry_key, leaf_content)
    sealed_identity = seal(K_ident, 0x04, entry_key, leaf_identity)
    value_digest    = sha256(0x03 || sealed_content)
    leaf            = sha256(0x00 || entry_key || value_digest)

The entry_key in the AAD binds each part to its path: a part moved to another leaf fails its tag,
even where no trie proof is checked. Every domain and hash prefix byte is distinct. The trie's
tags follow rust/trezor-ward: 0x00 leaf, 0x01 branch, 0x02 empty tree, 0x03 value digest. The
seals take the next ones: 0x04 identity, 0x05 content.

Only `sealed_content` is in the trie. `sealed_identity` is stored beside the leaf: the path
already authenticates the identity, so the trie does not commit to it. An EMPTY
sealed_content is a delete; a sealed value, even b"", is never empty.

The parts are sealed under device-only keys, so the host can neither read nor forge them.
Sealing gives no freshness -- only a proof against an attested root does. The digest is
keyless, so a host with no keys can still serve proofs. Vectors in
`core/tests/test_apps.ward.py`.
"""

from micropython import const
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from buffer_types import AnyBytes

SCHEME_AESGCM = const(0x01)  # the first byte of a sealed part; the only scheme
DOMAIN_CONTENT = const(0x05)  # AAD of sealed_content; above the trie's tags 0x00-0x03
DOMAIN_IDENTITY = const(
    0x04
)  # AAD of sealed_identity; distinct from every other domain byte
_ENTRY_KEY_LEN = const(32)

_NONCE_LEN = const(12)
_TAG_LEN = const(16)
_SEALED_MIN = const(1 + _NONCE_LEN + _TAG_LEN)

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


def is_delete(sealed_content: "AnyBytes | None") -> bool:
    return not sealed_content


# --- the trie commitment: keyless, so a host can compute it ---


def value_digest(sealed_content: AnyBytes) -> bytes:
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


# --- sealing (AES-256-GCM, 12-byte random nonce, domain || entry_key as AAD) ---


def _aad(domain: int, entry_key: bytes) -> bytes:
    from trezor.wire import DataError

    if len(entry_key) != _ENTRY_KEY_LEN:
        raise DataError("WARD: a sealed part needs its 32-byte entry_key")
    return bytes([domain]) + entry_key


def seal(
    key: bytes, domain: int, entry_key: bytes, pt: bytes, nonce: "bytes | None" = None
) -> bytes:
    """0x01 || nonce || tag || ct, bound to `entry_key`. The nonce is fresh-random per seal --
    never derived from the leaf: in a lost race two devices seal the same entry at the same
    counter, and the host keeps both seals. `nonce` is for known-answer tests ONLY."""
    from trezor.crypto import aesgcm_encrypt, random

    aad = _aad(domain, entry_key)
    nonce = nonce or random.bytes(_NONCE_LEN)
    cipher = aesgcm_encrypt(key, nonce)
    cipher.auth(aad)
    ct = cipher.encrypt(pt)
    return bytes([SCHEME_AESGCM]) + nonce + cipher.finish() + ct


def open_sealed(key: bytes, domain: int, entry_key: bytes, sealed: AnyBytes) -> bytes:
    """A sealed part's plaintext. An unknown scheme, a short part, or a tag mismatch -- including
    a part sealed for another entry_key -- raises."""
    from trezor.crypto import AuthenticationError, aesgcm_decrypt
    from trezor.wire import DataError

    aad = _aad(domain, entry_key)
    check_sealed(sealed)
    nonce = sealed[1 : 1 + _NONCE_LEN]
    tag = sealed[1 + _NONCE_LEN : _SEALED_MIN]
    cipher = aesgcm_decrypt(key, nonce)
    cipher.auth(aad)
    pt = cipher.decrypt(sealed[_SEALED_MIN:])
    try:
        cipher.finish(tag)
    except AuthenticationError:
        raise DataError("WARD: leaf tag mismatch")
    return pt


def check_sealed(sealed: AnyBytes) -> None:
    """Refuse a part that is not a well-formed sealing, before it is hashed or opened."""
    from trezor.wire import DataError

    if len(sealed) < _SEALED_MIN or sealed[0] != SCHEME_AESGCM:
        raise DataError("WARD: malformed sealed leaf part")


# --- leaf_identity: the whole entry_key preimage ---


def _device_field(device_id: int) -> bytes:
    """Empty for an entry shared by all devices (device_id 0); else the one-byte slot 1 to 255."""
    return b"" if device_id == 0 else bytes([device_id])


def pack_identity(
    identifier: AnyBytes, app_id: "str | bytes", device_id: int = 0
) -> bytes:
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


def unpack_identity(pt: AnyBytes) -> "tuple[bytes, bytes, int]":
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


def seal_identity(
    k_ident: bytes,
    entry_key: bytes,
    identifier: AnyBytes,
    app_id: "str | bytes",
    device_id: int = 0,
    nonce: "bytes | None" = None,
) -> bytes:
    return seal(
        k_ident,
        DOMAIN_IDENTITY,
        entry_key,
        pack_identity(identifier, app_id, device_id),
        nonce,
    )


def open_identity(
    k_ident: bytes, entry_key: bytes, sealed_identity: bytes
) -> "tuple[bytes, bytes, int]":
    """Return (identifier, app_id, device_id) from the sealed_identity stored at `entry_key`."""
    return unpack_identity(
        open_sealed(k_ident, DOMAIN_IDENTITY, entry_key, sealed_identity)
    )


# --- leaf_content: entry_type, C_leaf and the value ---


def pack_content(entry_type: str, c_leaf: int, value: AnyBytes) -> bytes:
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


def seal_content(
    k_data: bytes,
    entry_key: bytes,
    entry_type: str,
    c_leaf: int,
    value: AnyBytes,
    nonce: "bytes | None" = None,
) -> bytes:
    """Seal a present value, including b'', for the leaf at `entry_key`. Deletion is EMPTY,
    chosen by the caller."""
    return seal(
        k_data,
        DOMAIN_CONTENT,
        entry_key,
        pack_content(entry_type, c_leaf, value),
        nonce,
    )


def open_content(
    k_data: bytes, entry_key: bytes, sealed_content: AnyBytes
) -> "tuple[str, int, bytes]":
    """Return (entry_type, c_leaf, value) from the sealed_content stored at `entry_key`."""
    return unpack_content(
        open_sealed(k_data, DOMAIN_CONTENT, entry_key, sealed_content)
    )
