//! Code entry pairing method, host side (states HP2 to HP5 of the specification).
//!
//! 1. Send `ThpSelectMethod(CodeEntry)`, receive `ThpCodeEntryCommitment`.
//! 2. Create [`CodeEntry`] using the commitment, send [`CodeEntry::challenge`] in
//!    `ThpCodeEntryChallenge`.
//! 3. Receive `ThpCodeEntryCpaceTrezor`, pass its public key to
//!    [`CodeEntry::set_cpace_trezor_public_key`]. The Trezor now displays the code.
//! 4. Ask the user to rewrite the code, see [`parse_code`]. Compute fields of
//!    `ThpCodeEntryCpaceHostTag` using [`CodeEntry::cpace_host_tag`] and send it.
//! 5. Receive `ThpCodeEntrySecret` and check it using [`CodeEntry::verify_secret`]. If the check
//!    passes, the host is paired.
//!
//! The method uses CPace, a password-authenticated key exchange, see
//! <https://datatracker.ietf.org/doc/draft-irtf-cfrg-cpace/>. It requires a [`CodeEntryBackend`].

use core::marker::PhantomData;

#[cfg(feature = "pairing_code_elligator2")]
pub use super::elligator2::elligator2;
use crate::{
    Backend, Error,
    channel::{HANDSHAKE_HASH_LEN, Hash, PUBKEY_LEN},
    credential::generate_privkey,
    error::Result,
    util::{SHA256_LEN, hash, sha256, x25519},
};

/// Length of the challenge sent in `ThpCodeEntryChallenge`.
pub const CHALLENGE_LEN: usize = 16;
/// Number of digits of the code displayed by the Trezor.
pub const CODE_DIGITS: usize = 6;

const CODE_MODULUS: u32 = 1_000_000;
/// `ThpPairingMethod.CodeEntry`
const PAIRING_METHOD: u8 = 2;
/// Domain separation identifier of CPace255.
const CPACE_DSI: &[u8] = b"CPace255";
/// Length of SHA-512 digest.
const SHA512_LEN: usize = 64;
/// Block size of SHA-512.
const HASH_BLOCK_SIZE: usize = 128;

/// Cryptographic primitives needed by the code entry pairing method in addition to those of
/// [`Backend`].
pub trait CodeEntryBackend: Backend {
    /// Implementation of SHA-512.
    type Sha512: Hash;

    /// Map `input` to a point of Curve25519 and return its u-coordinate, used to compute the
    /// CPace generator.
    ///
    /// This is `map_to_curve_elligator2_curve25519` from RFC 9380, appendix G.2.1, where the
    /// input field element is decoded using the RFC 7748 rules (the most significant bit is
    /// ignored). With the `pairing_code_elligator2` feature, this module provides an
    /// implementation.
    fn elligator2(input: &[u8; 32]) -> [u8; 32];
}

/// Parse the code entered by the user. Returns `None` unless it consists of exactly 6 digits.
/// Whitespace is ignored, the Trezor shows the code as `123 456`.
pub fn parse_code(code: &str) -> Option<u32> {
    let mut digits = 0;
    let mut value = 0;
    for c in code.chars().filter(|c| !c.is_whitespace()) {
        if digits == CODE_DIGITS {
            return None;
        }
        value = value * 10 + c.to_digit(10)?;
        digits += 1;
    }
    (digits == CODE_DIGITS).then_some(value)
}

/// The code as ASCII digits, with leading zeros.
fn code_digits(code: u32) -> [u8; CODE_DIGITS] {
    let mut digits = [b'0'; CODE_DIGITS];
    let mut rest = code;
    for digit in digits.iter_mut().rev() {
        *digit += (rest % 10) as u8;
        rest /= 10;
    }
    digits
}

/// The code displayed by the Trezor.
fn expected_code<B: Backend>(handshake_hash: &[u8], secret: &[u8], challenge: &[u8]) -> u32 {
    let hash = sha256::<B>(&[&[PAIRING_METHOD], handshake_hash, secret, challenge]);
    let code = hash.iter().fold(0u64, |acc, &byte| {
        (acc * 256 + u64::from(byte)) % u64::from(CODE_MODULUS)
    });
    code as u32
}

/// Append `data` prefixed by its LEB128-encoded length.
fn prepend_len(out: &mut [u8], pos: &mut usize, data: &[u8]) {
    // Only single-byte lengths are needed for the inputs used here.
    assert!(data.len() < 0x80);
    out[*pos] = data.len() as u8;
    out[*pos + 1..*pos + 1 + data.len()].copy_from_slice(data);
    *pos += 1 + data.len();
}

/// Compute the CPace generator from the password-related string `prs`, channel identifier `ci`
/// and session identifier `sid`. Each of them must be shorter than 64 bytes.
fn generator<B: CodeEntryBackend>(prs: &[u8], ci: &[u8], sid: &[u8]) -> [u8; 32] {
    // Generator string as defined in the CPace specification:
    // Length-value concat of (DSI, PRS, zero_padding, CI, sid)
    const MAX_LEN: usize = 2 * HASH_BLOCK_SIZE;
    let len_zpad = HASH_BLOCK_SIZE.saturating_sub((1 + CPACE_DSI.len()) + (1 + prs.len()) + 1);
    let mut gen_str = [0u8; MAX_LEN];
    let mut pos = 0;
    prepend_len(&mut gen_str, &mut pos, CPACE_DSI);
    prepend_len(&mut gen_str, &mut pos, prs);
    prepend_len(&mut gen_str, &mut pos, &[0u8; HASH_BLOCK_SIZE][..len_zpad]);
    prepend_len(&mut gen_str, &mut pos, ci);
    prepend_len(&mut gen_str, &mut pos, sid);

    let digest = hash::<B::Sha512, SHA512_LEN>(&[&gen_str[..pos]]);
    let mut pregenerator = [0u8; 32];
    pregenerator.copy_from_slice(&digest[..32]);
    B::elligator2(&pregenerator)
}

/// Fields of `ThpCodeEntryCpaceHostTag`.
pub struct CpaceHostTag {
    pub cpace_host_public_key: [u8; PUBKEY_LEN],
    pub tag: [u8; SHA256_LEN],
}

/// State of the code entry pairing, see the [module documentation](self).
pub struct CodeEntry<B> {
    handshake_hash: [u8; HANDSHAKE_HASH_LEN],
    commitment: [u8; SHA256_LEN],
    challenge: [u8; CHALLENGE_LEN],
    cpace_trezor_public_key: Option<[u8; PUBKEY_LEN]>,
    code: Option<u32>,
    _backend: PhantomData<B>,
}

impl<B: CodeEntryBackend> CodeEntry<B> {
    /// Start code entry pairing after receiving `ThpCodeEntryCommitment`. Generates a random
    /// challenge.
    ///
    /// Returns [`Error::MalformedData`] if the commitment has invalid length.
    pub fn new(handshake_hash: &[u8; HANDSHAKE_HASH_LEN], commitment: &[u8]) -> Result<Self> {
        let mut challenge = [0u8; CHALLENGE_LEN];
        B::random_bytes(&mut challenge);
        Ok(Self {
            handshake_hash: *handshake_hash,
            commitment: commitment.try_into().map_err(|_| Error::malformed_data())?,
            challenge,
            cpace_trezor_public_key: None,
            code: None,
            _backend: PhantomData,
        })
    }

    /// The challenge to send in `ThpCodeEntryChallenge`.
    pub fn challenge(&self) -> &[u8; CHALLENGE_LEN] {
        &self.challenge
    }

    /// Set `cpace_trezor_public_key` received in `ThpCodeEntryCpaceTrezor`.
    ///
    /// Returns [`Error::MalformedData`] if the key has invalid length.
    pub fn set_cpace_trezor_public_key(&mut self, public_key: &[u8]) -> Result<()> {
        let public_key = public_key.try_into().map_err(|_| Error::malformed_data())?;
        self.cpace_trezor_public_key = Some(public_key);
        Ok(())
    }

    /// Compute `ThpCodeEntryCpaceHostTag` from the code entered by the user.
    ///
    /// Returns [`Error::UnexpectedInput`] if the code is out of range or the Trezor's public key
    /// was not set, and [`Error::CryptoError`] if the Trezor's public key is invalid.
    pub fn cpace_host_tag(&mut self, code: u32) -> Result<CpaceHostTag> {
        if code >= CODE_MODULUS {
            return Err(Error::unexpected_input());
        }
        let trezor_public_key = self
            .cpace_trezor_public_key
            .as_ref()
            .ok_or_else(Error::unexpected_input)?;
        let generator = generator::<B>(&code_digits(code), &self.handshake_hash, &[]);
        let privkey = generate_privkey::<B>();
        let cpace_host_public_key = x25519::<B>(&privkey, &generator)?;
        let shared_secret = x25519::<B>(&privkey, trezor_public_key)?;
        if shared_secret == [0u8; 32] {
            // The Trezor's public key is a low-order point.
            return Err(Error::crypto_error());
        }
        self.code = Some(code);
        Ok(CpaceHostTag {
            cpace_host_public_key,
            tag: sha256::<B>(&[&shared_secret]),
        })
    }

    /// Verify `secret` received in `ThpCodeEntrySecret`: check that the Trezor committed to it
    /// before seeing the challenge, and that the code entered by the user was derived from it.
    ///
    /// Returns [`Error::CryptoError`] if the verification fails, in which case the pairing must
    /// be aborted, and [`Error::UnexpectedInput`] if [`CodeEntry::cpace_host_tag`] was not
    /// called before.
    pub fn verify_secret(&self, secret: &[u8]) -> Result<()> {
        let code = self.code.ok_or_else(Error::unexpected_input)?;
        // The secret is revealed at this point, so the comparisons need not be constant-time.
        let committed = sha256::<B>(&[secret]) == self.commitment;
        if committed && expected_code::<B>(&self.handshake_hash, secret, &self.challenge) == code {
            Ok(())
        } else {
            Err(Error::crypto_error())
        }
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::{channel::test::RustCrypto, credential::public_key};

    impl CodeEntryBackend for RustCrypto {
        type Sha512 = trezor_noise_rust_crypto::Sha512;

        fn elligator2(input: &[u8; 32]) -> [u8; 32] {
            elligator2(input)
        }
    }

    #[test]
    fn test_parse_code() {
        assert_eq!(parse_code("123456"), Some(123456));
        assert_eq!(parse_code(" 012345\n"), Some(12345));
        assert_eq!(parse_code("123 456"), Some(123456));
        assert_eq!(parse_code(" 1 2\t3456 \r\n"), Some(123456));
        assert_eq!(parse_code(""), None);
        assert_eq!(parse_code("123 45"), None);
        assert_eq!(parse_code("123 4567"), None);
        assert_eq!(parse_code("123-456"), None);
        assert_eq!(parse_code("12345\u{0663}"), None);
        assert_eq!(parse_code("12345"), None);
        assert_eq!(parse_code("1234567"), None);
        assert_eq!(parse_code("12345a"), None);
        assert_eq!(parse_code("+12345"), None);
        assert_eq!(code_digits(12345), *b"012345");
        assert_eq!(code_digits(0), *b"000000");
    }

    #[test]
    fn test_expected_code() {
        // int.from_bytes(sha256(b"\x02" + b"\x00"*32 + b"\x01"*16 + b"\x02"*16).digest(), "big")
        //   % 1000000
        assert_eq!(
            expected_code::<RustCrypto>(&[0u8; 32], &[1u8; 16], &[2u8; 16]),
            292968
        );
    }

    // Vectors from python/tests/test_cpace.py.
    #[test]
    fn test_generator() {
        let prs = b"Password";
        let ci = b"oc\x0bB_responder\x0bA_initiator";
        let sid = hex::decode("7e4b4791d6a8ef019b936c79fb7f2c57").unwrap();
        assert_eq!(
            hex::encode(generator::<RustCrypto>(prs, ci, &sid)),
            "64e8099e3ea682cfdc5cb665c057ebb514d06bf23ebc9f743b51b82242327074"
        );
    }

    /// Trezor's side of the code entry pairing.
    struct Trezor {
        handshake_hash: [u8; 32],
        secret: [u8; 16],
        cpace_privkey: [u8; 32],
        code: u32,
    }

    impl Trezor {
        fn new(handshake_hash: [u8; 32]) -> Self {
            let mut secret = [0u8; 16];
            RustCrypto::random_bytes(&mut secret);
            Self {
                handshake_hash,
                secret,
                cpace_privkey: generate_privkey::<RustCrypto>(),
                code: 0,
            }
        }

        fn commitment(&self) -> [u8; 32] {
            sha256::<RustCrypto>(&[&self.secret])
        }

        fn cpace_trezor_public_key(&mut self, challenge: &[u8]) -> [u8; 32] {
            self.code = expected_code::<RustCrypto>(&self.handshake_hash, &self.secret, challenge);
            let generator =
                generator::<RustCrypto>(&code_digits(self.code), &self.handshake_hash, &[]);
            x25519::<RustCrypto>(&self.cpace_privkey, &generator).unwrap()
        }

        fn check_tag(&self, tag: &CpaceHostTag) -> bool {
            let shared =
                x25519::<RustCrypto>(&self.cpace_privkey, &tag.cpace_host_public_key).unwrap();
            sha256::<RustCrypto>(&[&shared]) == tag.tag
        }
    }

    fn start(trezor: &mut Trezor) -> CodeEntry<RustCrypto> {
        let mut host =
            CodeEntry::<RustCrypto>::new(&trezor.handshake_hash, &trezor.commitment()).unwrap();
        let cpace_trezor_public_key = trezor.cpace_trezor_public_key(host.challenge());
        host.set_cpace_trezor_public_key(&cpace_trezor_public_key)
            .unwrap();
        host
    }

    #[test]
    fn test_code_entry() {
        let mut trezor = Trezor::new([7u8; 32]);
        let mut host = start(&mut trezor);
        assert_eq!(
            host.verify_secret(&trezor.secret),
            Err(Error::UnexpectedInput)
        );
        let tag = host.cpace_host_tag(trezor.code).unwrap();
        assert!(trezor.check_tag(&tag));
        host.verify_secret(&trezor.secret).unwrap();

        // Secret not matching the commitment.
        assert_eq!(host.verify_secret(&[0u8; 16]), Err(Error::CryptoError));
    }

    #[test]
    fn test_code_entry_wrong_code() {
        let mut trezor = Trezor::new([7u8; 32]);
        let mut host = start(&mut trezor);
        let wrong_code = (trezor.code + 1) % CODE_MODULUS;
        let tag = host.cpace_host_tag(wrong_code).unwrap();
        assert!(!trezor.check_tag(&tag));
        // Even if the Trezor revealed the secret, the code does not match.
        assert_eq!(host.verify_secret(&trezor.secret), Err(Error::CryptoError));
    }

    #[test]
    fn test_code_entry_invalid_input() {
        let mut host = CodeEntry::<RustCrypto>::new(&[0u8; 32], &[0u8; 32]).unwrap();
        assert!(CodeEntry::<RustCrypto>::new(&[0u8; 32], &[0u8; 31]).is_err());
        // Trezor's key not set yet.
        assert_eq!(
            host.cpace_host_tag(123456).err(),
            Some(Error::UnexpectedInput)
        );
        assert_eq!(
            host.set_cpace_trezor_public_key(&[0u8; 31]),
            Err(Error::MalformedData)
        );
        host.set_cpace_trezor_public_key(&public_key::<RustCrypto>(&[1u8; 32]))
            .unwrap();
        assert_eq!(
            host.cpace_host_tag(1_000_000).err(),
            Some(Error::UnexpectedInput)
        );
        // Low-order point.
        host.set_cpace_trezor_public_key(&[0u8; 32]).unwrap();
        assert_eq!(host.cpace_host_tag(123456).err(), Some(Error::CryptoError));
    }
}
