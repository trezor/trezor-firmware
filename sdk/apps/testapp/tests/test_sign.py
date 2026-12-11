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

import hashlib

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from trezorlib.debuglink import DebugSession as Session
from trezorlib.tools import Address, parse_path

from . import signing, testapp_ext
from .generated import messages as m
from .testapp_ext import DEFAULT_BIP32_PATH, SdkError, raises

ADDRESS_N = parse_path(DEFAULT_BIP32_PATH)
# All hardened, so it works on Ed25519 too.
ACCOUNT_N = parse_path("m/44h/1h/0h")

DIGESTS = [
    pytest.param(hashlib.sha256(b"message").digest(), id="sha256"),
    pytest.param(b"\xff" * 32, id="ones"),
    pytest.param(bytes(range(32)), id="pattern"),
]


ECDSA_CURVES = [
    pytest.param(m.EcdsaCurve.Secp256k1, id="secp256k1"),
    pytest.param(m.EcdsaCurve.Nist256p1, id="nist256p1"),
]

KEY_CURVES = {
    m.EcdsaCurve.Secp256k1: m.Curve.CurveSecp256k1,
    m.EcdsaCurve.Nist256p1: m.Curve.CurveNist256p1,
}


def public_key(
    session: Session,
    instance_id: int,
    curve: m.EcdsaCurve = m.EcdsaCurve.Secp256k1,
    address_n: Address = ADDRESS_N,
) -> bytes:
    """The signing key's public key, from the app."""
    node = testapp_ext.get_public_node(
        session, instance_id, address_n, KEY_CURVES[curve]
    )
    return node.public_key


def check_signature(
    signature: m.RecoverableSignature,
    pubkey: bytes,
    digest: bytes,
    curve: m.EcdsaCurve = m.EcdsaCurve.Secp256k1,
) -> None:
    """Checks `r || s` against `pubkey`, and the recovery id against the host's."""
    assert len(signature.signature) == 64
    assert signing.ecdsa_verify(pubkey, curve, signature.signature, digest)
    assert signature.recovery_id == signing.recovery_id(
        curve, pubkey, signature.signature, digest
    )


# ============================================================================
# ecdsa_sign_digest
# ============================================================================


@pytest.mark.parametrize("digest", DIGESTS)
@pytest.mark.parametrize("curve", ECDSA_CURVES)
def test_ecdsa_sign_digest(
    session: Session, instance_id: int, curve: m.EcdsaCurve, digest: bytes
):
    signature = testapp_ext.ecdsa_sign_digest(
        session, instance_id, ADDRESS_N, digest, curve=curve
    )
    check_signature(signature, public_key(session, instance_id, curve), digest, curve)


def test_ecdsa_sign_digest_deterministic(session: Session, instance_id: int):
    digest = hashlib.sha256(b"deterministic").digest()
    a = testapp_ext.ecdsa_sign_digest(session, instance_id, ADDRESS_N, digest)
    b = testapp_ext.ecdsa_sign_digest(session, instance_id, ADDRESS_N, digest)
    assert (a.signature, a.recovery_id) == (b.signature, b.recovery_id)


def test_ecdsa_sign_digest_other_address(session: Session, instance_id: int):
    """Another manifest path signs with another key."""
    digest = hashlib.sha256(b"message").digest()
    other = parse_path("m/44h/1h/1h/1/7")
    signature = testapp_ext.ecdsa_sign_digest(session, instance_id, other, digest)
    pubkey = public_key(session, instance_id, address_n=other)
    check_signature(signature, pubkey, digest)
    assert pubkey != public_key(session, instance_id)


@pytest.mark.parametrize(
    "curve, canonical",
    [
        pytest.param(m.EcdsaCurve.Secp256k1, m.CanonicalSig.Any, id="secp256k1"),
        pytest.param(m.EcdsaCurve.Nist256p1, m.CanonicalSig.Any, id="nist256p1"),
        pytest.param(m.EcdsaCurve.Secp256k1, m.CanonicalSig.Ethereum, id="ethereum"),
    ],
)
def test_ecdsa_sign_digest_zero_digest(
    session: Session,
    instance_id: int,
    curve: m.EcdsaCurve,
    canonical: m.CanonicalSig,
):
    """An all-zero digest is refused: its signature could be forged for any key."""
    with raises(SdkError.ServiceError):
        testapp_ext.ecdsa_sign_digest(
            session, instance_id, ADDRESS_N, b"\x00" * 32, canonical, curve
        )


def test_ecdsa_sign_digest_canonical_nist256p1(session: Session, instance_id: int):
    """Canonical signatures are secp256k1 only."""
    with raises(SdkError.ServiceError):
        testapp_ext.ecdsa_sign_digest(
            session,
            instance_id,
            ADDRESS_N,
            b"\x01" * 32,
            m.CanonicalSig.Ethereum,
            m.EcdsaCurve.Nist256p1,
        )


def test_ecdsa_sign_digest_canonical_ethereum(session: Session, instance_id: int):
    """A smoke test: the Ethereum rule only refuses recovery ids 2 and 3, which
    an ordinary signature practically never has, so this can't tell it apart
    from `CanonicalSig.Any`."""
    digest = hashlib.sha256(b"message").digest()
    signature = testapp_ext.ecdsa_sign_digest(
        session, instance_id, ADDRESS_N, digest, m.CanonicalSig.Ethereum
    )
    check_signature(signature, public_key(session, instance_id), digest)
    # Ethereum's v holds the recovery id in one bit
    assert signature.recovery_id in (0, 1)


# ============================================================================
# ed25519_sign
# ============================================================================


@pytest.mark.parametrize("message", [b"message", bytes(range(256))])
def test_ed25519_sign(session: Session, instance_id: int, message: bytes):
    signature = testapp_ext.ed25519_sign(session, instance_id, ACCOUNT_N, message)
    node = testapp_ext.get_public_node(
        session, instance_id, ACCOUNT_N, m.Curve.CurveEd25519
    )
    # drop SLIP-10's 0x00 prefix
    pubkey = node.public_key[1:]
    # raises on a bad signature
    Ed25519PublicKey.from_public_bytes(pubkey).verify(signature, message)


def test_ed25519_sign_empty(session: Session, instance_id: int):
    """trezor-crypto refuses to sign an empty message."""
    with raises(SdkError.ServiceError):
        testapp_ext.ed25519_sign(session, instance_id, ACCOUNT_N, b"")
