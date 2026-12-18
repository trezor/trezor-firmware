from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from enum import Enum
import typing as t

import pytest

from trezorlib import exceptions, mapping, extapp
from trezorlib.messages import FailureType

from .generated import messages as m

EXTAPP_MAPPING = mapping.ProtobufMapping.from_module(m)
print(EXTAPP_MAPPING, type(EXTAPP_MAPPING))

if t.TYPE_CHECKING:
    from trezorlib.tools import Address

# Testnet BIP-44 path, the one the testapp's manifest allows.
DEFAULT_BIP32_PATH = "m/44h/1h/0h/0/0"

# Version bytes of a testnet ("tpub") and a mainnet ("xpub") extended key.
TPUB_MAGIC = 0x043587CF
XPUB_MAGIC = 0x0488B21E


class SdkError(Enum):
    """`trezor_app_sdk::Error` as the host sees it: its Failure code
    (`Error::kind()`) and, for variants without their own text, the message.
    A failed Core service call (e.g. a forbidden path) is a `ServiceError`."""

    ServiceError = (FailureType.ProcessError, "service error")
    DataError = (FailureType.DataError, None)
    Cancelled = (FailureType.ActionCancelled, "cancelled")
    InvalidMessage = (FailureType.DataError, "invalid message")
    InvalidArgument = (FailureType.DataError, "invalid argument")


# `DataError` messages: a `CryptoError` the SDK function returned.
INVALID_PUBLIC_KEY = "invalid public key"
INVALID_SIGNATURE = "invalid signature"
INVALID_ENCODING = "invalid encoding"


@contextmanager
def raises(error: SdkError, message: str | None = None) -> Iterator[None]:
    """Expect the call to fail with the app error `error` (and `message`)."""
    code, default_message = error.value
    with pytest.raises(exceptions.TrezorFailure) as e:
        yield
    assert e.value.code == code
    expected = message or default_message
    if expected is not None:
        assert e.value.message == expected


def assert_fails(
    what: str, call: Callable[[], object], error: SdkError, message: str | None = None
) -> None:
    """Like `raises`, for one call out of a batch: names the call that didn't
    fail as expected."""
    code, default_message = error.value
    try:
        call()
    except exceptions.TrezorFailure as e:
        assert e.code == code, what
        expected = message or default_message
        if expected is not None:
            assert e.message == expected, what
    else:
        pytest.fail(f"{what} didn't fail")


# ============================================================================
# Hashing
# ============================================================================


def hash(
    instance: extapp.AppSession,
    algorithm: m.HashAlgorithm,
    chunks: Sequence[bytes],
) -> bytes:
    res = instance.call(
        m.Hash(algorithm=algorithm, chunks=list(chunks)),
        expect=m.Digest,
    )
    return res.digest


def hmac(
    instance: extapp.AppSession,
    algorithm: m.HmacAlgorithm,
    key: bytes,
    chunks: Sequence[bytes],
) -> bytes:
    res = instance.call(
        m.Hmac(algorithm=algorithm, key=key, chunks=list(chunks)),
        expect=m.Digest,
    )
    return res.digest


# ============================================================================
# Keys and signatures (served by Core)
# ============================================================================


def get_public_node(
    instance: extapp.AppSession,
    address_n: "Address",
    curve: m.Curve = m.Curve.CurveSecp256k1,
    xpub_magic: int | None = None,
) -> m.PublicNode:
    return instance.call(
        m.GetPublicNode(curve=curve, address_n=list(address_n), xpub_magic=xpub_magic),
        expect=m.PublicNode,
    )


def get_xpub(
    instance: extapp.AppSession,
    address_n: "Address",
    xpub_magic: int,
    curve: m.Curve = m.Curve.CurveSecp256k1,
) -> str:
    node = get_public_node(instance, address_n, curve, xpub_magic)
    assert node.xpub is not None
    return node.xpub


def ecdsa_sign_digest(
    instance: extapp.AppSession,
    address_n: "Address",
    digest: bytes,
    canonical: m.CanonicalSig = m.CanonicalSig.Any,
    curve: m.EcdsaCurve = m.EcdsaCurve.Secp256k1,
) -> m.RecoverableSignature:
    return instance.call(
        m.EcdsaSignDigest(
            curve=curve,
            address_n=list(address_n),
            digest=digest,
            canonical=canonical,
        ),
        expect=m.RecoverableSignature,
    )


def ed25519_sign(
    instance: extapp.AppSession, address_n: "Address", message: bytes
) -> bytes:
    res = instance.call(
        m.Ed25519Sign(address_n=list(address_n), message=message),
        expect=m.Signature,
    )
    return res.signature


def get_address_mac(
    instance: extapp.AppSession,
    address_n: "Address",
    address: str,
    slip44: int,
) -> bytes:
    res = instance.call(
        m.GetAddressMac(address_n=list(address_n), address=address, slip44=slip44),
        expect=m.AddressMac,
    )
    return res.mac


def check_address_mac(
    instance: extapp.AppSession,
    address_n: "Address",
    mac: bytes,
    address: str,
    slip44: int,
) -> None:
    instance.call(
        m.CheckAddressMac(
            address_n=list(address_n), mac=mac, address=address, slip44=slip44
        ),
        expect=m.Success,
    )


# ============================================================================
# Signature verification and key recovery
# ============================================================================


def ecdsa_verify(
    instance: extapp.AppSession,
    curve: m.EcdsaCurve,
    public_key: bytes,
    signature: bytes,
    message: bytes,
) -> None:
    instance.call(
        m.EcdsaVerify(
            curve=curve, public_key=public_key, signature=signature, message=message
        ),
        expect=m.Success,
    )


def ecdsa_verify_digest(
    instance: extapp.AppSession,
    curve: m.EcdsaCurve,
    public_key: bytes,
    signature: bytes,
    digest: bytes,
) -> None:
    instance.call(
        m.EcdsaVerifyDigest(
            curve=curve, public_key=public_key, signature=signature, digest=digest
        ),
        expect=m.Success,
    )


def ecdsa_recover_pubkey(
    instance: extapp.AppSession,
    curve: m.EcdsaCurve,
    signature: bytes,
    digest: bytes,
) -> bytes:
    res = instance.call(
        m.EcdsaRecoverPubkey(curve=curve, signature=signature, digest=digest),
        expect=m.PublicKey,
    )
    return res.public_key


def ecdsa_uncompress_pubkey(
    instance: extapp.AppSession,
    public_key: bytes,
    curve: m.EcdsaCurve = m.EcdsaCurve.Secp256k1,
) -> bytes:
    res = instance.call(
        m.EcdsaUncompressPubkey(curve=curve, public_key=public_key),
        expect=m.PublicKey,
    )
    return res.public_key


def ed25519_verify(
    instance: extapp.AppSession,
    public_key: bytes,
    signature: bytes,
    message: bytes,
) -> None:
    instance.call(
        m.Ed25519Verify(public_key=public_key, signature=signature, message=message),
        expect=m.Success,
    )


# ============================================================================
# Base58
# ============================================================================


def base58_encode(instance: extapp.AppSession, data: bytes) -> str:
    res = instance.call(
        m.Base58Encode(data=data),
        expect=m.Base58,
    )
    return res.encoded


def base58_decode(instance: extapp.AppSession, encoded: str) -> bytes:
    res = instance.call(
        m.Base58Decode(encoded=encoded),
        expect=m.Data,
    )
    return res.data


def base58check_encode(instance: extapp.AppSession, data: bytes) -> str:
    res = instance.call(
        m.Base58CheckEncode(data=data),
        expect=m.Base58,
    )
    return res.encoded


def base58check_decode(instance: extapp.AppSession, encoded: str) -> bytes:
    res = instance.call(
        m.Base58CheckDecode(encoded=encoded),
        expect=m.Data,
    )
    return res.data


# ============================================================================
# High-trust (ring 0 and 1 only)
# ============================================================================


def get_private_node(
    instance: extapp.AppSession,
    address_n: "Address",
    curve: m.Curve = m.Curve.CurveSecp256k1,
) -> m.PrivateNode:
    return instance.call(
        m.GetPrivateNode(curve=curve, address_n=list(address_n)),
        expect=m.PrivateNode,
    )


def fill_random_buffer(instance: extapp.AppSession, length: int) -> bytes:
    res = instance.call(
        m.FillRandomBuffer(length=length),
        expect=m.Data,
    )
    return res.data


# ============================================================================
# Failures
# ============================================================================


def crash(instance: extapp.AppSession) -> None:
    """Make the app crash; it never responds."""
    instance.call(m.Crash(), expect=m.Data)
