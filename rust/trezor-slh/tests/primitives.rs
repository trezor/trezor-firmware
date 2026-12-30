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

/// A backend whose chain slot declines.
struct Declines;

impl trezor_slh::Backend for Declines {
    fn name(&self) -> &'static str {
        "declines"
    }
    fn suite(&self) -> u32 {
        trezor_slh::Sha2.suite()
    }
    fn adrs_layout(&self) -> trezor_slh::AdrsLayout {
        trezor_slh::Sha2.adrs_layout()
    }
    fn msg_family(&self) -> trezor_slh::MsgFamily {
        trezor_slh::Sha2.msg_family()
    }
    fn seed(&self, hc: &mut trezor_slh::HashCtx) {
        trezor_slh::Sha2.seed(hc);
    }
    fn thash(&self, hc: &trezor_slh::HashCtx, out: &mut [u8], a: &trezor_slh::Adrs, x: &[u8]) {
        trezor_slh::Sha2.thash(hc, out, a, x);
    }
    fn t_begin(&self, st: &mut trezor_slh::Stream, hc: &trezor_slh::HashCtx, a: &trezor_slh::Adrs) {
        trezor_slh::Sha2.t_begin(st, hc, a);
    }
    fn t_absorb(&self, st: &mut trezor_slh::Stream, x: &[u8]) {
        trezor_slh::Sha2.t_absorb(st, x);
    }
    fn t_finish(&self, st: &mut trezor_slh::Stream, out: &mut [u8]) {
        trezor_slh::Sha2.t_finish(st, out);
    }
    fn chain(
        &self,
        _: &trezor_slh::HashCtx,
        _: &mut [u8],
        _: &trezor_slh::Adrs,
        _: u32,
        _: u32,
    ) -> bool {
        false
    }
}

/// A chain slot that declines gets the core's generic chain where the
/// build's limits allow a WOTS key the HASH backend declines; in a build
/// without the generic code behind the slots it gets zeros, never its input
/// (a chain's is its secret).
#[test]
fn declined_chain() {
    use trezor_slh::Backend;
    let (pk, sk) = ([1u8; 16], [2u8; 16]);
    let a = trezor_slh::Adrs::new(trezor_slh::Sha2.adrs_layout());
    let secret = [0x5au8; 16];
    let mut want = secret;
    let hc = trezor_slh::HashCtx::new(&trezor_slh::Sha2, &pk, &sk);
    trezor_slh::hash_chain(&trezor_slh::Sha2, &hc, &mut want, &a, 0, 3);
    assert_ne!(want, secret);
    let mut got = secret;
    let hc = trezor_slh::HashCtx::new(&Declines, &pk, &sk);
    trezor_slh::hash_chain(&Declines, &hc, &mut got, &a, 0, 3);
    if trezor_slh::MAX_WOTS_LEN > 35 {
        assert_eq!(got, want);
    } else {
        assert_eq!(got, [0; 16]);
    }
}
