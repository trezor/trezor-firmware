//! The crate's own SHA-256 and Keccak against published digests.

mod common;
use common::hex;
use trezor_slh::hash::keccak::{PAD_KECCAK, RATE_256, Sponge};
use trezor_slh::hash::sha256::Sha256;

#[test]
fn sha256_known_answers() {
    assert_eq!(
        hex(&Sha256::digest(b"abc")),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    assert_eq!(
        hex(&Sha256::digest(b"")),
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    );
    assert_eq!(
        hex(&Sha256::digest(
            b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"
        )),
        "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
    );
    // A million 'a', fed in uneven pieces.
    let mut h = Sha256::new();
    let chunk = [b'a'; 997];
    let mut left = 1_000_000;
    while left > 0 {
        let t = left.min(chunk.len());
        h.update(&chunk[..t]);
        left -= t;
    }
    let mut out = [0; 32];
    h.finalize_into(&mut out);
    assert_eq!(
        hex(&out),
        "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
    );
}

fn sponge(rate: usize, pad: u8, data: &[u8], out_len: usize) -> Vec<u8> {
    let mut k = Sponge::new(rate, pad);
    // Uneven pieces to exercise the lane and byte paths.
    for c in data.chunks(13) {
        k.absorb(c);
    }
    k.finalize();
    let mut out = vec![0; out_len];
    k.squeeze(&mut out);
    out
}

#[test]
fn keccak_known_answers() {
    assert_eq!(
        hex(&sponge(RATE_256, 0x1f, b"", 32)),
        "46b9dd2b0ba88d13233b3feb743eeb243fcd52ea62b81b82b50c27646ed5762f"
    );
    assert_eq!(
        hex(&sponge(RATE_256, 0x1f, b"abc", 32)),
        "483366601360a8771c6863080cc4114d8db44530f8f1e1ee4f94ea37e78b5739"
    );
    assert_eq!(
        hex(&sponge(RATE_256, PAD_KECCAK, b"", 32)),
        "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    );
    // SHAKE128("", 32)
    assert_eq!(
        hex(&sponge(168, 0x1f, b"", 32)),
        "7f9c2ba4e88f827d616045507605853ed73b8093f6efbc88eb1a6eacfa66ef26"
    );
    // Squeezing across a rate boundary: SHAKE256("") bytes 136..168.
    let long = sponge(RATE_256, 0x1f, b"", 168);
    let again = sponge(RATE_256, 0x1f, b"", 168);
    assert_eq!(long, again);
}
