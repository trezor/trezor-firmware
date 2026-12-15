//! ECDSA on secp256k1 and NIST P-256 with `trezor-crypto`'s conventions:
//! RFC 6979 nonces, always a low `s` when signing, and `s` of any size when
//! verifying.

use crate::traits::crypto::EcdsaCurve;

macro_rules! ecdsa {
    ($name:ident, $krate:ident) => {
        mod $name {
            use $krate::PublicKey;
            use $krate::ecdsa::signature::hazmat::PrehashVerifier;
            use $krate::ecdsa::{RecoveryId, Signature, SigningKey, VerifyingKey};
            use $krate::elliptic_curve::scalar::IsHigh;
            use $krate::elliptic_curve::sec1::ToSec1Point;

            pub fn sign(key: &[u8; 32], digest: &[u8; 32]) -> Option<([u8; 64], u8)> {
                let key = SigningKey::from_slice(key).ok()?;
                let (signature, recid) = key.sign_prehash_recoverable(digest);
                // k256 already returns a low `s`, p256 doesn't
                let high = bool::from(signature.s().is_high());
                let recid = RecoveryId::new(recid.is_y_odd() ^ high, recid.is_x_reduced());
                Some((signature.normalize_s().to_bytes().into(), recid.to_byte()))
            }

            pub fn verify(public_key: &[u8], signature: &[u8; 64], digest: &[u8; 32]) -> bool {
                let (Ok(key), Ok(signature)) = (
                    VerifyingKey::from_sec1_bytes(public_key),
                    Signature::from_slice(signature),
                ) else {
                    return false;
                };
                // k256 rejects a high `s`
                key.verify_prehash(digest, &signature.normalize_s()).is_ok()
            }

            pub fn recover(signature: &[u8; 64], recid: u8, digest: &[u8; 32]) -> Option<[u8; 65]> {
                let signature = Signature::from_slice(signature).ok()?;
                let recid = RecoveryId::from_byte(recid)?;
                let key = VerifyingKey::recover_from_prehash(digest, &signature, recid).ok()?;
                key.to_sec1_point(false).as_bytes().try_into().ok()
            }

            pub fn uncompress(public_key: &[u8; 33]) -> Option<[u8; 65]> {
                let key = PublicKey::from_sec1_bytes(public_key).ok()?;
                key.to_sec1_point(false).as_bytes().try_into().ok()
            }
        }
    };
}

ecdsa!(secp256k1, mock_k256);
ecdsa!(nist256p1, mock_p256);

/// Signs `digest` with `key`: `r || s` and the recovery id, or `None` for an
/// invalid key.
pub(super) fn sign(curve: EcdsaCurve, key: &[u8; 32], digest: &[u8; 32]) -> Option<([u8; 64], u8)> {
    match curve {
        EcdsaCurve::Secp256k1 => secp256k1::sign(key, digest),
        EcdsaCurve::Nist256p1 => nist256p1::sign(key, digest),
    }
}

/// Whether `signature` (`r || s`) of `digest` matches the SEC1 `public_key`.
pub(super) fn verify(
    curve: EcdsaCurve,
    public_key: &[u8],
    signature: &[u8; 64],
    digest: &[u8; 32],
) -> bool {
    match curve {
        EcdsaCurve::Secp256k1 => secp256k1::verify(public_key, signature, digest),
        EcdsaCurve::Nist256p1 => nist256p1::verify(public_key, signature, digest),
    }
}

/// The uncompressed public key that signed `digest`, from `r || s` and the
/// recovery id, or `None` if there is none.
pub(super) fn recover(
    curve: EcdsaCurve,
    signature: &[u8; 64],
    recid: u8,
    digest: &[u8; 32],
) -> Option<[u8; 65]> {
    match curve {
        EcdsaCurve::Secp256k1 => secp256k1::recover(signature, recid, digest),
        EcdsaCurve::Nist256p1 => nist256p1::recover(signature, recid, digest),
    }
}

/// `public_key` uncompressed, or `None` if it isn't a point on the curve.
pub(super) fn uncompress(curve: EcdsaCurve, public_key: &[u8; 33]) -> Option<[u8; 65]> {
    match curve {
        EcdsaCurve::Secp256k1 => secp256k1::uncompress(public_key),
        EcdsaCurve::Nist256p1 => nist256p1::uncompress(public_key),
    }
}
