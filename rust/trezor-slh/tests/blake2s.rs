//! SLH-BLAKE2s-128s and SLH-BLAKE2s-128f (Starknet L1's BLAKE2s
//! instantiation, `blake2s`) against tests/data/blake2s_ref.txt, the
//! instantiation from hashlib's BLAKE2s (core/embed/sec/slh/tests/
//! slh_blake2s_ref.py; the C signer: test_blake2s.c on the same file).
//!
//! HASH lines: the address and F, H, T and PRF on the inputs of upstream's
//! slh_blake2s_test.rs (PRF_msg on a signature's R). SIG lines: key
//! generation, the signature (upstream's sign_internal: the message as
//! given, opt_rand as given) and verification; the 128f lines with `p128f`.

#![cfg(slh_hash_blake2s)]

mod common;
use common::{Mock, hex, sign1, unhex};
use trezor_slh::adrs::types;
use trezor_slh::hash::sha256::Sha256;
use trezor_slh::hash::{HashCtx, Stream};
use trezor_slh::{Adrs, Backend, PARAMS_128S, Params, Sha2, SlhBlake2s};

const REF: &str = include_str!("data/blake2s_ref.txt");

fn lines(kind: &str) -> Vec<Vec<&'static str>> {
    REF.lines()
        .filter(|l| l.split(' ').next() == Some(kind))
        .map(|l| l.split(' ').skip(1).collect())
        .collect()
}

/// Upstream's sample address under `kind`.
fn sample(kind: u32) -> Adrs {
    let mut a = Adrs::of(&SlhBlake2s);
    a.set_layer(3);
    a.set_tree(0x0012_3456_789a_bcde);
    a.set_type(kind);
    a.set_word(1, 0x1ff);
    a.set_word(2, 7);
    a.set_word(3, 0xdead_beef);
    a
}

#[test]
fn functions_as_upstream_spells_them() {
    let b = SlhBlake2s;
    let hc = HashCtx::new(&b, &[0x11; 16], &[0x55; 16]);
    let a = sample(types::TREE);
    let (left, right) = ([0x33u8; 16], [0x44u8; 16]);
    let mut count = 0;
    for f in lines("HASH") {
        let mut out = [0u8; 16];
        let got = match f[0] {
            "ADRS" => hex(a.bytes()),
            "F" => {
                b.thash(&hc, &mut out, &a, &[0x22; 16]);
                hex(&out)
            }
            "H" => {
                b.thash(&hc, &mut out, &a, &[left, right].concat());
                hex(&out)
            }
            "T" => {
                let mut st = Stream::default();
                b.t_begin(&mut st, &hc, &a);
                b.t_absorb(&mut st, &left[..5]);
                b.t_absorb(&mut st, &[&left[5..], &right[..], &left[..]].concat());
                b.t_finish(&mut st, &mut out);
                hex(&out)
            }
            "PRF_WOTS" | "PRF_FORS" => {
                let kind = if f[0] == "PRF_WOTS" {
                    types::WOTS_PRF
                } else {
                    types::FORS_PRF
                };
                b.thash(&hc, &mut out, &sample(kind), hc.sk_seed());
                hex(&out)
            }
            "PRF_MSG" => continue, // on a signature's R, below
            other => panic!("HASH {other}"),
        };
        assert_eq!(got, f[1], "{}", f[0]);
        count += 1;
    }
    assert_eq!(count, 6);
    assert_eq!(a.len(), 20);
}

fn set(name: &str) -> Option<&'static Params> {
    match name {
        "128s" => Some(&PARAMS_128S),
        #[cfg(feature = "p128f")]
        "128f" => Some(&trezor_slh::PARAMS_128F),
        _ => None,
    }
}

#[test]
fn keys_and_signatures_of_the_reference() {
    let b = SlhBlake2s;
    let prf_msg = lines("HASH")
        .into_iter()
        .find(|f| f[0] == "PRF_MSG")
        .expect("PRF_MSG")[1];
    let (mut sigs, mut skipped, mut r_checked) = (0, 0, 0);
    for f in lines("SIG") {
        let Some(p) = set(f[0]) else {
            skipped += 1;
            continue;
        };
        if !p.is_valid() {
            continue; // beyond a firmware profile's limits
        }
        assert!(p.backend_fits(&b));
        let field = |i: usize| if f[i] == "-" { vec![] } else { unhex(f[i]) };
        let seed = [field(1), field(2), field(3)].concat();
        let (opt, msg) = (field(4), field(5));
        let mut cache = vec![0u8; p.top_cache_bytes()];
        let key = trezor_slh::keygen(p, &b, &seed, Some(&mut cache)).unwrap();
        assert_eq!(hex(&key.pk_seed[..16]), f[3]);
        assert_eq!(hex(&key.pk_root[..16]), f[6], "{} PK.root", f[0]);
        let mut sig = vec![0u8; p.sig_bytes()];
        for tc in [None, Some(&cache[..])] {
            sig.fill(0);
            let len = sign1(
                p,
                &b,
                &mut Mock::new(),
                &key,
                &msg,
                Some(&opt),
                tc,
                &mut sig,
            );
            assert_eq!(len, Ok(p.sig_bytes()));
            assert_eq!(hex(&Sha256::digest(&sig)), f[7], "{} signature", f[0]);
        }
        // Upstream's PRF_msg test: SK.prf 0x66.., opt_rand 0x77.., "message".
        if seed[16] == 0x66 && opt[0] == 0x77 && msg == b"message" {
            assert_eq!(hex(&sig[..16]), prf_msg);
            r_checked += 1;
        }
        let (pk_seed, pk_root) = (&key.pk_seed[..16], &key.pk_root[..16]);
        assert!(trezor_slh::verify(p, &b, pk_seed, pk_root, &msg, &sig));
        // One bit changed in R, in FORS, in the bottom and in the top layer;
        // another message; a signature cut short; another backend.
        let fors = usize::from(p.k) * (1 + usize::from(p.a)) * 16;
        for at in [3, 16 + fors - 9, 16 + fors + 40, sig.len() - 1] {
            sig[at] ^= 0x20;
            assert!(!trezor_slh::verify(p, &b, pk_seed, pk_root, &msg, &sig));
            sig[at] ^= 0x20;
        }
        let other = [&msg[..], &[1]].concat();
        assert!(!trezor_slh::verify(p, &b, pk_seed, pk_root, &other, &sig));
        let short = &sig[..sig.len() - 16];
        assert!(!trezor_slh::verify(p, &b, pk_seed, pk_root, &msg, short));
        assert!(!trezor_slh::verify(p, &Sha2, pk_seed, pk_root, &msg, &sig));
        sigs += 1;
    }
    if common::FULL_LIMITS || cfg!(feature = "p128f") {
        assert_eq!(skipped, if cfg!(feature = "p128f") { 0 } else { 5 });
        assert_eq!(sigs, if cfg!(feature = "p128f") { 8 } else { 3 });
        assert!(r_checked >= 1);
    }
    assert!(sigs >= 2);
    eprintln!("SLH-BLAKE2s: {sigs} reference signatures, {skipped} of a set not built");
}

/// The backend on the sets it does not compute: n above 16, a scheme's own
/// message hashing.
#[test]
fn other_sets_refused() {
    for p in trezor_slh::PARAMS_ALL {
        if p.n > 16 || p.msg_mode != trezor_slh::MsgMode::Default {
            assert!(!p.backend_fits(&SlhBlake2s), "{}", p.name);
            let seed = vec![1u8; 2 * p.sk_bytes() + usize::from(p.n)];
            assert!(trezor_slh::keygen(p, &SlhBlake2s, &seed, None).is_err());
        }
    }
}
