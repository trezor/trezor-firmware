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
import struct

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, mldsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from trezorlib import exceptions, messages, misc
from trezorlib.debuglink import DebugSession as Session

from ...common import MNEMONIC12


@pytest.mark.setup_client(mnemonic=MNEMONIC12)
def test_sign(session: Session):
    hidden = bytes.fromhex(
        "cd8552569d6e4509266ef137584d1e62c7579b5b8ed69bbafa4b864c6521e7c2"
    )
    visual = "2015-03-23 17:39:22"

    # URI  : https://satoshi@bitcoin.org/login
    # hash : d0e2389d4c8394a9f3e32de01104bf6e8db2d9e2bb0905d60fffa5a18fd696db
    # path : m/2147483661/2637750992/2845082444/3761103859/4005495825
    identity = messages.IdentityType(
        proto="https",
        user="satoshi",
        host="bitcoin.org",
        port="",
        path="/login",
        index=0,
    )
    sig = misc.sign_identity(session, identity, hidden, visual)
    assert sig.address == "17F17smBTX9VTZA9Mj8LM5QGYNZnmziCjL"
    assert (
        sig.public_key.hex()
        == "023a472219ad3327b07c18273717bb3a40b39b743756bf287fbd5fa9d263237f45"
    )
    assert (
        sig.signature.hex()
        == "20f2d1a42d08c3a362be49275c3ffeeaa415fc040971985548b9f910812237bb41770bf2c8d488428799fbb7e52c11f1a3404011375e4080e077e0e42ab7a5ba02"
    )

    # URI  : ftp://satoshi@bitcoin.org:2323/pub
    # hash : 79a6b53831c6ff224fb283587adc4ebae8fb0d734734a46c876838f52dff53f3
    # path : m/2147483661/3098912377/2734671409/3632509519/3125730426
    identity = messages.IdentityType(
        proto="ftp",
        user="satoshi",
        host="bitcoin.org",
        port="2323",
        path="/pub",
        index=3,
    )
    sig = misc.sign_identity(session, identity, hidden, visual)
    assert sig.address == "1KAr6r5qF2kADL8bAaRQBjGKYEGxn9WrbS"
    assert (
        sig.public_key.hex()
        == "0266cf12d2ba381c5fd797da0d64f59c07a6f1b034ad276cca6bf2729e92b20d9c"
    )
    assert (
        sig.signature.hex()
        == "20bbd12dc657d534fc0f7e40186e22c447e0866a016f654f380adffa9a84e9faf412a1bb0ae908296537838cf91145e77da08681c63d07b7dca40728b9e6cb17cf"
    )

    # URI  : ssh://satoshi@bitcoin.org
    # hash : 5fa612f558a1a3b1fb7f010b2ea0a25cb02520a0ffa202ce74a92fc6145da5f3
    # path : m/2147483661/4111640159/2980290904/2332131323/3701645358
    identity = messages.IdentityType(
        proto="ssh", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="nist256p1"
    )
    assert sig.address is None
    assert (
        sig.public_key.hex()
        == "0373f21a3da3d0e96fc2189f81dd826658c3d76b2d55bd1da349bc6c3573b13ae4"
    )
    assert (
        sig.signature.hex()
        == "005122cebabb852cdd32103b602662afa88e54c0c0c1b38d7099c64dcd49efe908288114e66ed2d8c82f23a70b769a4db723173ec53840c08aafb840d3f09a18d3"
    )

    # URI  : ssh://satoshi@bitcoin.org
    # hash : 5fa612f558a1a3b1fb7f010b2ea0a25cb02520a0ffa202ce74a92fc6145da5f3
    # path : m/2147483661/4111640159/2980290904/2332131323/3701645358
    identity = messages.IdentityType(
        proto="ssh", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="ed25519"
    )
    assert sig.address is None
    assert (
        sig.public_key.hex()
        == "000fac2a491e0f5b871dc48288a4cae551bac5cb0ed19df0764d6e721ec5fade18"
    )
    assert (
        sig.signature.hex()
        == "00f05e5085e666429de397c70a081932654369619c0bd2a6579ea6c1ef2af112ef79998d6c862a16b932d44b1ac1b83c8cbcd0fbda228274fde9e0d0ca6e9cb709"
    )

    # URI  : gpg://satoshi@bitcoin.org
    identity = messages.IdentityType(
        proto="gpg", user="satoshi", host="bitcoin.org", port="", path=""
    )
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="ed25519"
    )
    assert sig.address is None
    assert (
        sig.public_key.hex()
        == "00d18cdf4dbdbb50ef1fdba1ae0539451f3354a366d6a35313712ab82f16d4cd9e"
    )
    assert (
        sig.signature.hex()
        == "00f47f1a09a2875b971811ebbece19c3004c3ecbe84e65666dc8c36cc2fc002544af8a3f545375ebe53d73b41c700df2f9020256c31bb774a7eb03ed9819226407"
    )

    # URI  : signify://satoshi@bitcoin.org
    identity = messages.IdentityType(
        proto="signify", user="satoshi", host="bitcoin.org", port="", path=""
    )
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="ed25519"
    )
    assert sig.address is None
    assert (
        sig.public_key.hex()
        == "0038c0f42c0e47b233e837763098f029fd01009b74fdf4b0d60db114fb0f4f8b17"
    )
    assert (
        sig.signature.hex()
        == "009bb30a7a894e6cdd86e2b75803745e93bd5294b979f9e00ce9dc870642c7f6ad7322af4c54d401ea793494e8a5fdf2bf8b88c6e875094512bd67b94f9188000d"
    )


def _field(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def _login_request(session, identity, curve: str) -> bytes:
    exported = misc.sign_identity(
        session, identity, b"", "", ecdsa_curve_name=curve
    )
    assert not exported.signature
    key = bytes(exported.public_key)
    if curve == "mldsa87-p384":
        algorithm = b"ssh-mldsa87-p384"
    else:
        algorithm = b"ecdsa-sha2-" + curve.encode()
        key = _field(algorithm) + _field(curve.encode()) + _field(key)
    return (
        _field(bytes(range(32))) + b"\x32" + _field(identity.user.encode())
        + _field(b"ssh-connection") + _field(b"publickey") + b"\x01"
        + _field(algorithm) + _field(key)
    )


def _sshsig_payload(
    namespace: str,
    data: bytes,
    hash_name: str = "sha512",
    digest: bytes | None = None,
    reserved: bytes = b"",
) -> bytes:
    # RFC 9987 signed_data: "SSHSIG" || namespace || reserved || hash || digest.
    if digest is None:
        digest = (
            hashlib.sha512(data).digest()
            if hash_name == "sha512"
            else hashlib.sha256(data).digest()
        )
    return (
        b"SSHSIG"
        + _field(namespace.encode())
        + _field(reserved)
        + _field(hash_name.encode())
        + _field(digest)
    )


def _sshsig_label(namespace: str, data: bytes) -> str:
    # The device derives this from the first 8 digest bytes.
    prefix = "GIT" if namespace == "git" else "MSG"
    return f"{prefix} {hashlib.sha512(data).digest()[:8].hex()}"


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
def test_sign_nistp384_ssh(session: Session):
    # P-384 (ecdsa-sha2-nistp384) is legacy-only: 48-byte keys have no
    # BIP32 path, so the device derives them from the seed and the
    # identity hash. Signature must verify as ECDSA/SHA-384 on SECP384R1.
    visual = "2015-03-23 17:39:22"
    identity = messages.IdentityType(
        proto="ssh", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    hidden = _login_request(session, identity, "nistp384")
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="nistp384"
    )
    assert sig.address is None
    assert len(sig.public_key) == 97
    assert sig.public_key[0] == 0x04
    assert len(sig.signature) == 96

    curve = ec.SECP384R1()
    pub = ec.EllipticCurvePublicKey.from_encoded_point(curve, bytes(sig.public_key))
    r = int.from_bytes(sig.signature[:48], "big")
    s = int.from_bytes(sig.signature[48:], "big")
    assert 0 < r < curve.group_order
    assert 0 < s <= curve.group_order // 2  # low-s
    pub.verify(
        encode_dss_signature(r, s), hidden, ec.ECDSA(hashes.SHA384())
    )

    # Derivation and RFC 6979 signing are deterministic.
    again = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="nistp384"
    )
    assert again.public_key == sig.public_key
    assert again.signature == sig.signature


def _ssh_frame(data: bytes):
    (size,) = struct.unpack(">I", data[:4])
    return data[4 : 4 + size], data[4 + size :]


def _verify_mldsa87_p384(public_key: bytes, signature: bytes, hidden: bytes):
    # Blobs are frame(name) || frame(ML pk || frame(point)) and
    # frame(name) || frame(ML signature || mpint r || mpint s).
    name, rest = _ssh_frame(public_key)
    assert name == b"ssh-mldsa87-p384"
    inner, rest = _ssh_frame(rest)
    assert rest == b""
    ml_pk, point_frame = inner[:2592], inner[2592:]
    assert len(ml_pk) == 2592
    point, rest = _ssh_frame(point_frame)
    assert rest == b""
    assert len(point) == 97 and point[0] == 0x04

    name, rest = _ssh_frame(signature)
    assert name == b"ssh-mldsa87-p384"
    raw, rest = _ssh_frame(rest)
    assert rest == b""
    ml_sig, raw = raw[:4627], raw[4627:]
    r_bytes, raw = _ssh_frame(raw)
    s_bytes, raw = _ssh_frame(raw)
    assert raw == b""
    r = int.from_bytes(r_bytes, "big")
    s = int.from_bytes(s_bytes, "big")

    label = b"COMPSIG-MLDSA87-ECDSA-P384-SHA512"
    rep = b"CompositeAlgorithmSignatures2025" + label + b"\x00" + _sha512(hidden)
    mldsa.MLDSA87PublicKey.from_public_bytes(ml_pk).verify(ml_sig, rep, label)

    curve = ec.SECP384R1()
    assert 0 < r < curve.group_order
    assert 0 < s < curve.group_order
    pub = ec.EllipticCurvePublicKey.from_encoded_point(curve, point)
    pub.verify(encode_dss_signature(r, s), rep, ec.ECDSA(hashes.SHA384()))


def _sha512(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
def test_sign_mldsa87_p384_ssh(session: Session):
    # ML-DSA-87 + P-384 composite (ssh-mldsa87-p384) is legacy-only:
    # the device derives both components from the seed and the identity
    # hash. The public key and signature are complete SSH blobs.
    visual = "2015-03-23 17:39:22"
    identity = messages.IdentityType(
        proto="ssh", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    hidden = _login_request(session, identity, "mldsa87-p384")
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="mldsa87-p384"
    )
    assert sig.address is None
    assert len(sig.public_key) == 2717
    assert 0 < len(sig.signature) <= 4757
    _verify_mldsa87_p384(bytes(sig.public_key), bytes(sig.signature), hidden)

    # Signing is hedged (FIPS 204, rnd from the RNG): the public
    # key matches, the signature differs and still verifies.
    again = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="mldsa87-p384"
    )
    assert again.public_key == sig.public_key
    assert again.signature != sig.signature
    _verify_mldsa87_p384(bytes(again.public_key), bytes(again.signature), hidden)

    # Empty challenge exports the public key only.
    exported = misc.sign_identity(
        session, identity, b"", visual, ecdsa_curve_name="mldsa87-p384"
    )
    assert exported.public_key == sig.public_key
    assert len(exported.signature) == 0


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize("hidden", [b"x", b"hello world"])
def test_sign_mldsa87_p384_ssh_short_challenge(session: Session, hidden: bytes):
    # Arbitrary challenges are rejected for the new SSH keys.
    # Only SSH login, SSHSIG, and empty export sign.
    identity = messages.IdentityType(proto="ssh", user="kant", host="breza.k")
    with pytest.raises(exceptions.TrezorFailure, match="DataError"):
        misc.sign_identity(
            session, identity, hidden, "Login", ecdsa_curve_name="mldsa87-p384"
        )


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize("curve", ["nistp384", "mldsa87-p384"])
def test_login_binding(session: Session, curve: str):
    identity = messages.IdentityType(proto="ssh", user="kant", host="breza.k")
    req = _login_request(session, identity, curve)
    for invalid in (
        req[:-1], req + b"x", req.replace(b"kant", b"alex", 1),
        req[:-1] + bytes([req[-1] ^ 1]),
    ):
        with pytest.raises(exceptions.TrezorFailure, match="DataError"):
            misc.sign_identity(
                session, identity, invalid, "Login", ecdsa_curve_name=curve
            )


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
def test_sign_mldsa87_p384_ssh_large_challenge(session: Session):
    # The SSH agent signs the USERAUTH_REQUEST packet, which embeds the
    # 2717-byte public key blob, so the hidden challenge is ~2.9 KB.
    visual = "2015-03-23 17:39:22"
    identity = messages.IdentityType(
        proto="ssh", user="kant", host="breza.k", port="", path="", index=47
    )
    hidden = _login_request(session, identity, "mldsa87-p384")
    sig = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name="mldsa87-p384"
    )
    assert len(sig.public_key) == 2717
    assert 0 < len(sig.signature) <= 4757
    _verify_mldsa87_p384(bytes(sig.public_key), bytes(sig.signature), hidden)


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize(
    "curve_name,pub_len,sig_len",
    [("nistp384", 97, 96)],
)
def test_sign_nistp_empty_challenge_exports_pubkey_only(
    session: Session, curve_name: str, pub_len: int, sig_len: int
):
    # Empty challenge exports the public key only, with no signature.
    visual = "2015-03-23 17:39:22"
    identity = messages.IdentityType(
        proto="ssh", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    hidden = _login_request(session, identity, curve_name)
    signed = misc.sign_identity(
        session, identity, hidden, visual, ecdsa_curve_name=curve_name
    )
    assert len(signed.public_key) == pub_len
    assert len(signed.signature) == sig_len

    exported = misc.sign_identity(
        session, identity, b"", visual, ecdsa_curve_name=curve_name
    )
    assert exported.public_key == signed.public_key
    assert len(exported.signature) == 0


def _verify_nistp384(public_key: bytes, signature: bytes, hidden: bytes):
    assert len(public_key) == 97 and public_key[0] == 0x04
    assert len(signature) == 96
    curve = ec.SECP384R1()
    pub = ec.EllipticCurvePublicKey.from_encoded_point(curve, public_key)
    r = int.from_bytes(signature[:48], "big")
    s = int.from_bytes(signature[48:], "big")
    assert 0 < r < curve.group_order
    assert 0 < s <= curve.group_order // 2  # low-s
    pub.verify(encode_dss_signature(r, s), hidden, ec.ECDSA(hashes.SHA384()))


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize("curve", ["nistp384", "mldsa87-p384"])
@pytest.mark.parametrize(
    "namespace,data",
    [
        ("git", b"git commit fixture"),
        ("git", b"git tag fixture"),
        ("trezor-pq-message", b"hello world"),
    ],
)
def test_sign_sshsig(session: Session, curve: str, namespace: str, data: bytes):
    # SSHSIG payloads sign the SSHSIG bytes, not the original text.
    # Git commits and tags share the "git" namespace.
    identity = messages.IdentityType(
        proto="ssh", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    hidden = _sshsig_payload(namespace, data)
    sig = misc.sign_identity(
        session, identity, hidden, _sshsig_label(namespace, data),
        ecdsa_curve_name=curve,
    )
    assert sig.address is None
    if curve == "mldsa87-p384":
        assert len(sig.public_key) == 2717
        _verify_mldsa87_p384(bytes(sig.public_key), bytes(sig.signature), hidden)
    else:
        _verify_nistp384(bytes(sig.public_key), bytes(sig.signature), hidden)


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize("curve", ["nistp384", "mldsa87-p384"])
def test_sshsig_visual(session: Session, curve: str):
    # The device derives the label from the digest. A mismatched
    # host label rejects, an empty label passes.
    identity = messages.IdentityType(proto="ssh", user="kant", host="breza.k")
    hidden = _sshsig_payload("git", b"git commit fixture")
    good = _sshsig_label("git", b"git commit fixture")
    bad = good[:-1] + ("0" if good[-1] != "0" else "1")
    with pytest.raises(exceptions.TrezorFailure, match="DataError"):
        misc.sign_identity(session, identity, hidden, bad, ecdsa_curve_name=curve)
    for visual in (good, ""):
        sig = misc.sign_identity(
            session, identity, hidden, visual, ecdsa_curve_name=curve
        )
        assert sig.signature


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize("curve", ["nistp384", "mldsa87-p384"])
def test_sshsig_malformed(session: Session, curve: str):
    identity = messages.IdentityType(proto="ssh", user="kant", host="breza.k")
    base = _sshsig_payload("git", b"git test")
    for invalid in (
        base[:-1],
        base + b"x",
        b"SSHSIG",
        b"hello world",
        _sshsig_payload("file", b"git test"),
        _sshsig_payload("git", b"git test", hash_name="sha256"),
        _sshsig_payload("git", b"git test", digest=b"\x00" * 63),
        _sshsig_payload("git", b"git test", digest=b"\x00" * 65),
        _sshsig_payload("git", b"git test", reserved=b"x"),
    ):
        with pytest.raises(exceptions.TrezorFailure, match="DataError"):
            misc.sign_identity(
                session, identity, invalid, "", ecdsa_curve_name=curve
            )


@pytest.mark.models("legacy")
@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.parametrize(
    "curve_name", ["nistp384", "mldsa87-p384"]
)
def test_sign_new_curves_ssh_only(session: Session, curve_name: str):
    # New curves are SSH-only: other protocols are rejected.
    visual = "2015-03-23 17:39:22"
    identity = messages.IdentityType(
        proto="gpg", user="satoshi", host="bitcoin.org", port="", path="", index=47
    )
    with pytest.raises(exceptions.TrezorFailure, match="DataError"):
        misc.sign_identity(
            session,
            identity,
            b"challenge",
            visual,
            ecdsa_curve_name=curve_name,
        )
