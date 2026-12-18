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

"""Helpers for the contacts and pay-to-contact tests (experimental)."""

from __future__ import annotations

import hashlib
import typing as t

if t.TYPE_CHECKING:
    from trezorlib.debuglink import LayoutContent

NAME = "Alice"
# x-only key of the secp256k1 generator, a valid identity that is not ours
OTHER_IDENTITY = bytes.fromhex(
    "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
)


# BIP-340 verification, following the reference implementation in BIP-340.
Point = tuple[int, int] | None

_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_G: Point = (
    0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
    0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
)


def _tagged_hash(tag: bytes, msg: bytes) -> bytes:
    tag_hash = hashlib.sha256(tag).digest()
    return hashlib.sha256(tag_hash + tag_hash + msg).digest()


def _point_add(p1: Point, p2: Point) -> Point:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    if p1[0] == p2[0] and p1[1] != p2[1]:
        return None
    if p1 == p2:
        lam = 3 * p1[0] * p1[0] * pow(2 * p1[1], _P - 2, _P) % _P
    else:
        lam = (p2[1] - p1[1]) * pow(p2[0] - p1[0], _P - 2, _P) % _P
    x3 = (lam * lam - p1[0] - p2[0]) % _P
    return (x3, (lam * (p1[0] - x3) - p1[1]) % _P)


def _point_mul(p: Point, k: int) -> Point:
    r = None
    for i in range(256):
        if (k >> i) & 1:
            r = _point_add(r, p)
        p = _point_add(p, p)
    return r


def bip340_verify(pubkey: bytes, msg: bytes, sig: bytes) -> bool:
    x = int.from_bytes(pubkey, "big")
    if len(pubkey) != 32 or len(sig) != 64 or x >= _P:
        return False
    y_sq = (pow(x, 3, _P) + 7) % _P
    y = pow(y_sq, (_P + 1) // 4, _P)
    if pow(y, 2, _P) != y_sq:
        return False
    point = (x, y if y % 2 == 0 else _P - y)
    r = int.from_bytes(sig[:32], "big")
    s = int.from_bytes(sig[32:], "big")
    if r >= _P or s >= _N:
        return False
    e = int.from_bytes(_tagged_hash(b"BIP0340/challenge", sig[:32] + pubkey + msg)) % _N
    big_r = _point_add(_point_mul(_G, s), _point_mul(point, _N - e))
    return big_r is not None and big_r[1] % 2 == 0 and big_r[0] == r


def attestation_digest(slip44: int, address: str) -> bytes:
    return _tagged_hash(
        b"trezor/contact-address/v1", slip44.to_bytes(4, "big") + address.encode()
    )


def messaging_key_digest(messaging_pubkey: bytes) -> bytes:
    return _tagged_hash(b"trezor/contact-messaging-key/v1", messaging_pubkey)


def shows(reviewed: list[LayoutContent], text: str) -> bool:
    return any(text in layout.json_str for layout in reviewed)
