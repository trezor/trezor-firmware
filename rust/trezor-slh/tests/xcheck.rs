//! Byte-exact cross-check against the C framework: tests/data/xcheck.txt
//! holds its public keys, top caches and signature hashes (written by
//! `make -C core/embed/sec/slh/tests rust_xcheck`, rust_xcheck.c; every C
//! signature passed slh_verify there). SLH_XCHECK overrides the file.
//!
//! With `p128f`, tests/data/xcheck_128f.txt: the same for SLH-DSA-*-128f
//! (`make rust_xcheck_128f`: the C built with the set, its SHA-2 keys and
//! signatures also those of the vendored sphincsplus).
//!
//! With `blake2s`, tests/data/xcheck_blake2s.txt: SLH-BLAKE2s-128s and (with
//! `p128f`) SLH-BLAKE2s-128f, Starknet L1's BLAKE2s instantiation (`make
//! rust_xcheck_blake2s`), where the C signer is the only other signer.

mod common;
use common::{hex, pattern};
use trezor_slh::hash::sha256::Sha256;
use trezor_slh::{Backend, Error, MAX_D, MsgMode, PARAMS_128S, Params, Sha2, Shake, WotsParams};

#[allow(clippy::too_many_arguments)]
const fn set(
    name: &'static str,
    n: u8,
    hl: &[(u8, u8)],
    len: u8,
    w: u8,
    bulk: bool,
    sum: u16,
    zero: u8,
    k: u8,
    a: u8,
    sk_len: u8,
    msg_mode: MsgMode,
) -> Params {
    let mut height = [0; MAX_D];
    let mut live = [0; MAX_D];
    let mut i = 0;
    while i < hl.len() {
        height[i] = hl[i].0;
        live[i] = hl[i].1;
        i += 1;
    }
    Params {
        name,
        n,
        d: hl.len() as u8,
        height,
        live,
        wots: WotsParams {
            len,
            w,
            bulk,
            start: 0,
            stride: 0,
        },
        wotsc_sum: sum,
        wotsc_zero: zero,
        k,
        a,
        sk_len,
        msg_mode,
    }
}

use MsgMode::Default as D;

/// rust_xcheck.c's `sets` and `checks`, in its order.
#[rustfmt::skip]
fn sets() -> Vec<Params> {
    vec![
        // sets
        set("tiny-w4", 16, &[(3, 3), (3, 3)], 68, 4, false, 0, 0, 4, 4, 0, D),
        set("tiny-wotsc-prune-bulk", 16, &[(3, 3), (4, 3), (5, 3)], 32, 16, true, 240, 0, 5, 4, 0, D),
        set("tiny-wotsc-zero-sk32", 16, &[(3, 3), (4, 4)], 31, 16, false, 232, 4, 3, 6, 32, D),
        set("tiny-n20", 20, &[(4, 4), (4, 4)], 43, 16, false, 0, 0, 4, 5, 0, D),
        set("tiny-n24-prune-top", 24, &[(3, 3), (6, 4)], 51, 16, false, 0, 0, 6, 3, 0, D),
        set("tiny-n32-wotsc8", 32, &[(2, 2), (3, 3)], 68, 8, false, 238, 0, 3, 3, 0, D),
        set("tiny-n32", 32, &[(2, 2), (3, 3)], 67, 16, false, 0, 0, 3, 3, 0, D),
        // checks
        set("ok-128-24", 16, &[(22, 22)], 68, 4, false, 0, 0, 6, 24, 0, D),
        set("n15", 15, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("n33", 33, &[(3, 3), (3, 3)], 69, 16, false, 0, 0, 4, 4, 0, D),
        Params { d: 0, ..set("d0", 16, &[(3, 3)], 35, 16, false, 0, 0, 4, 4, 0, D) },
        set("h0", 16, &[(3, 3), (0, 0)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("h25", 16, &[(3, 3), (25, 25)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("live0", 16, &[(3, 3), (3, 0)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("live-above", 16, &[(3, 3), (3, 4)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("tree-bits-65", 16, &[(9, 9), (22, 22), (22, 22), (21, 21)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("tree-bits-64", 16, &[(9, 9), (22, 22), (22, 22), (20, 20)], 35, 16, false, 0, 0, 4, 4, 0, D),
        set("w2", 16, &[(3, 3), (3, 3)], 35, 2, false, 0, 0, 4, 4, 0, D),
        set("len34", 16, &[(3, 3), (3, 3)], 34, 16, false, 0, 0, 4, 4, 0, D),
        set("len0", 16, &[(3, 3), (3, 3)], 0, 16, false, 0, 0, 4, 4, 0, D),
        set("w8-checksum-n16", 16, &[(3, 3), (3, 3)], 46, 8, false, 0, 0, 4, 4, 0, D),
        set("zero-with-checksum", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 1, 4, 4, 0, D),
        set("wotsc-too-long", 16, &[(3, 3), (3, 3)], 32, 16, false, 240, 1, 4, 4, 0, D),
        set("wotsc-sum-unreachable", 16, &[(3, 3), (3, 3)], 32, 16, false, 481, 0, 4, 4, 0, D),
        set("wotsc-sum-max", 16, &[(3, 3), (3, 3)], 32, 16, false, 480, 0, 4, 4, 0, D),
        set("k0", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 0, 4, 0, D),
        set("k25", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 25, 4, 0, D),
        set("a0", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 4, 0, 0, D),
        set("a25", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 4, 25, 0, D),
        set("sk15", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 4, 4, 15, D),
        set("sk33", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 4, 4, 33, D),
        set("sk32", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 4, 4, 32, D),
        set("mode-zip274", 20, &[(8, 7), (8, 7), (16, 9)], 53, 8, false, 232, 1, 18, 10, 0, MsgMode::Zip274),
        set("mode-leansphincs128", 16, &[(8, 8), (8, 8), (10, 10)], 64, 4, false, 128, 0, 24, 10, 32, MsgMode::LeanSphincs128),
        set("mode-leansphincs160", 20, &[(5, 5), (5, 5), (20, 10)], 40, 16, true, 375, 0, 17, 10, 32, MsgMode::LeanSphincs160),
        set("tiny-zip", 20, &[(4, 4), (6, 4)], 53, 8, false, 186, 1, 4, 5, 0, MsgMode::Zip274),
        set("tiny-8141", 20, &[(3, 3), (6, 4)], 40, 16, true, 300, 0, 4, 5, 32, MsgMode::LeanSphincs160),
        set("tiny-8504", 16, &[(3, 3), (4, 4)], 64, 4, false, 96, 0, 4, 5, 32, MsgMode::LeanSphincs128),
        PARAMS_128S,
        set("shrincs", 16, &[(9, 9); 5], 35, 16, false, 0, 0, 10, 13, 0, D),
        set("leansphincs160", 20, &[(5, 5), (5, 5), (20, 10)], 40, 16, true, 375, 0, 17, 10, 32, MsgMode::LeanSphincs160),
        // xcheck_128f.txt: the set, and rust_xcheck.c's `checks_128f`.
        #[cfg(feature = "p128f")]
        trezor_slh::PARAMS_128F,
        #[cfg(feature = "p128f")]
        set("d22", 16, &[(2, 2); 22], 35, 16, false, 0, 0, 4, 4, 0, D),
        #[cfg(feature = "p128f")]
        Params { d: 23, ..set("d23", 16, &[(2, 2); 22], 35, 16, false, 0, 0, 4, 4, 0, D) },
        #[cfg(feature = "p128f")]
        set("k33", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 33, 4, 0, D),
        #[cfg(feature = "p128f")]
        set("k34", 16, &[(3, 3), (3, 3)], 35, 16, false, 0, 0, 34, 4, 0, D),
    ]
}

/// The sets of xcheck.txt (the rest are xcheck_128f.txt's).
fn base_sets() -> usize {
    sets().len() - if cfg!(feature = "p128f") { 5 } else { 0 }
}

fn find(name: &str) -> Params {
    let p = *sets()
        .iter()
        .find(|p| p.name == name)
        .unwrap_or_else(|| panic!("no set {name}"));
    trezor_slh::test_admit(&p); // the test's own set (hardening.md H24)
    p
}

/// The backend of a C family, if this build has it.
fn backend(name: &str) -> Option<&'static dyn Backend> {
    match name {
        "sha2" => Some(&Sha2),
        "shake" => Some(&Shake),
        "shake128" => Some(&trezor_slh::Shake128),
        #[cfg(feature = "bonsai")]
        "blake2" => Some(&trezor_slh::Blake2),
        #[cfg(feature = "leansphincs128")]
        "keccak" => Some(&trezor_slh::Keccak),
        #[cfg(feature = "leansphincs160")]
        "keccak-c" => Some(&trezor_slh::KeccakC),
        #[cfg(slh_hash_blake2s)]
        "blake2s" => Some(&trezor_slh::SlhBlake2s),
        #[allow(unreachable_patterns)]
        "blake2" | "keccak" | "keccak-c" | "blake2s" => None,
        _ => panic!("backend {name}"),
    }
}

/// The HASH peripheral backend on its engine model.
#[cfg(slh_stm32_hash)]
fn hw_backend() -> &'static dyn Backend {
    use trezor_slh::hash::stm32_hash::{Stm32Hash, model::EngineModel};
    Box::leak(Box::new(Stm32Hash::new(EngineModel::new())))
}

fn seed_of(len: usize, s: usize) -> Vec<u8> {
    (0..len).map(|i| (i * 17 + s * 29 + 3) as u8).collect()
}

fn rand_of(len: usize, s: usize) -> Vec<u8> {
    (0..len).map(|i| (i * 5 + s * 11 + 9) as u8).collect()
}

fn data() -> String {
    match std::env::var_os("SLH_XCHECK") {
        Some(p) => std::fs::read_to_string(p).unwrap(),
        None => include_str!("data/xcheck.txt").to_string(),
    }
}

/// The lines of `kind`, split.
fn lines(text: &str, kind: &str) -> Vec<Vec<String>> {
    text.lines()
        .filter(|l| l.split(' ').next() == Some(kind))
        .map(|l| l.split(' ').skip(1).map(str::to_string).collect())
        .collect()
}

/// The VALID lines of `text`: params_valid and backend_fits as the C's.
fn valid_lines(text: &str, count: usize) {
    let v = lines(text, "VALID");
    assert_eq!(v.len(), count);
    for f in v {
        let p = find(&f[0]);
        // ZIP 274 sets are valid with its hashing only (`bonsai`, as the C
        // with SLH_HAVE_BONSAI).
        let zip_off = p.msg_mode == MsgMode::Zip274 && !cfg!(feature = "bonsai");
        assert_eq!(
            p.is_valid(),
            f[1] == "1" && !zip_off,
            "params_valid({})",
            p.name
        );
        assert_eq!(trezor_slh::params_valid(&p), p.is_valid());
        for (b, c) in [(&Sha2 as &dyn Backend, &f[2]), (&Shake, &f[3])] {
            let want = c == "1";
            assert_eq!(
                p.backend_fits(b),
                want,
                "backend_fits({}, {})",
                p.name,
                b.name()
            );
        }
    }
}

#[test]
fn params_valid_and_backend_fits() {
    // The file's verdicts are for the crate's own limits, without `p128f`
    // (which widens them: its verdicts are xcheck_128f.txt's).
    if !common::FULL_LIMITS || trezor_slh::MAX_D != 7 || trezor_slh::MAX_K != 24 {
        return;
    }
    valid_lines(&data(), base_sets());
}

/// SLH-DSA-*-128f and the limits it brings (22 layers, 33 FORS trees).
#[cfg(feature = "p128f")]
#[test]
fn p128f_params_valid() {
    assert_eq!((trezor_slh::MAX_D, trezor_slh::MAX_K), (22, 33));
    valid_lines(include_str!("data/xcheck_128f.txt"), 5);
}

/// The KEY and SIG lines of `text`: (keys, signatures, keys on backends this
/// build leaves out, keys on the HASH peripheral model).
fn keys_and_sigs(text: &str) -> (usize, usize, usize, usize) {
    let mut keys = 0;
    for f in lines(text, "KEYFAIL") {
        if !common::FULL_LIMITS {
            break;
        }
        let p = find(&f[0]);
        let seed = seed_of(2 * p.sk_bytes() + p.n as usize, f[2].parse().unwrap());
        let Some(b) = backend(&f[1]) else { continue };
        let r = trezor_slh::keygen(&p, b, &seed, None);
        let want = if p.is_valid() {
            Error::BackendMismatch
        } else {
            Error::InvalidParams
        };
        assert_eq!(r.err(), Some(want), "{} {}", p.name, f[1]);
    }
    let (mut sigs, mut skipped, mut hw) = (0, 0, 0);
    // Each key on its backend; the n = 16 SHA-2 ones also on the HASH
    // peripheral backend (its engine model), as the C checks sha2-hw-reseed.
    let mut jobs = vec![];
    for f in lines(text, "KEY") {
        let Some(b) = backend(&f[1]) else {
            skipped += 1;
            continue;
        };
        if !common::FULL_LIMITS && !find(&f[0]).is_valid() {
            continue; // beyond a firmware profile's limits
        }
        #[cfg(slh_stm32_hash)]
        if f[1] == "sha2" && find(&f[0]).n == 16 {
            jobs.push((f.clone(), hw_backend()));
            hw += 1;
        }
        jobs.push((f, b));
    }
    for (f, b) in jobs {
        let p = find(&f[0]);
        let s: usize = f[2].parse().unwrap();
        let n = p.n as usize;
        let seed = seed_of(2 * p.sk_bytes() + n, s);
        let mut cache = vec![0u8; trezor_slh::top_cache_bytes(&p)];
        let key = trezor_slh::keygen(&p, b, &seed, Some(&mut cache)).unwrap();
        assert_eq!(hex(&key.pk_seed[..n]), f[3], "{} {} pk_seed", p.name, f[1]);
        assert_eq!(
            hex(&key.pk_root[..n]),
            f[4],
            "{} {} {s} pk_root",
            p.name,
            f[1]
        );
        assert_eq!(
            hex(&Sha256::digest(&cache)),
            f[5],
            "{} {} cache",
            p.name,
            f[1]
        );
        // The same key without a cache.
        let k2 = trezor_slh::keygen(&p, b, &seed, None).unwrap();
        assert_eq!(k2.pk_root, key.pk_root);
        keys += 1;
        let mut sig = vec![0u8; trezor_slh::sig_bytes(&p)];
        for g in lines(text, "SIG")
            .into_iter()
            .filter(|g| g[0] == f[0] && g[1] == f[1] && g[2] == f[2])
        {
            let (len, salt): (usize, u8) = (g[3].parse().unwrap(), g[4].parse().unwrap());
            let msg = pattern(len, salt);
            let rnd = (g[5] == "1").then(|| rand_of(n, s + usize::from(salt)));
            let tc = (g[6] == "1").then_some(&cache[..]);
            let l = common::sign1(
                &p,
                b,
                &mut common::Mock::new(),
                &key,
                &msg,
                rnd.as_deref(),
                tc,
                &mut sig,
            )
            .unwrap();
            assert_eq!(l.to_string(), g[7]);
            assert_eq!(
                hex(&Sha256::digest(&sig[..l])),
                g[8],
                "{} {} seed {s} msg {len}",
                p.name,
                f[1]
            );
            assert!(trezor_slh::verify(
                &p,
                b,
                &key.pk_seed[..n],
                &key.pk_root[..n],
                &msg,
                &sig[..l]
            ));
            sigs += 1;
        }
    }
    eprintln!(
        "cross-check: {keys} keys ({hw} on the HASH peripheral model), {sigs} \
         signatures byte-exact with the C ({skipped} keys on backends this \
         build leaves out)"
    );
    (keys, sigs, skipped, hw)
}

#[test]
fn keys_and_signatures() {
    let (_, sigs, skipped, hw) = keys_and_sigs(&data());
    let _ = hw;
    if !common::FULL_LIMITS {
        assert!(sigs > 0);
        return;
    }
    #[cfg(slh_stm32_hash)]
    assert!(hw >= 3);
    assert!(sigs >= 250 || skipped > 0);
    assert!(sigs >= 170);
}

/// SLH-DSA-*-128f: three keys on SHA-2 and on SHAKE, four signatures each,
/// the C's (and for SHA-2 the vendored sphincsplus's) bytes; the SHA-2 ones
/// also on the HASH peripheral backend.
#[cfg(feature = "p128f")]
#[test]
fn p128f_keys_and_signatures() {
    let (keys, sigs, skipped, hw) = keys_and_sigs(include_str!("data/xcheck_128f.txt"));
    assert_eq!(skipped, 0);
    let _ = hw;
    #[cfg(slh_stm32_hash)]
    assert_eq!(hw, 3);
    assert_eq!((keys - hw, sigs - 4 * hw), (6, 24));
}

/// xcheck_blake2s.txt, the lines of the sets this build has.
#[cfg(slh_hash_blake2s)]
fn blake2s_data() -> String {
    include_str!("data/xcheck_blake2s.txt")
        .lines()
        .filter(|l| cfg!(feature = "p128f") || l.split(' ').nth(1) != Some("128f"))
        .map(|l| format!("{l}\n"))
        .collect()
}

/// SLH-BLAKE2s-128s (three keys) and SLH-BLAKE2s-128f (four), four
/// signatures each: the C's bytes.
#[cfg(slh_hash_blake2s)]
#[test]
fn blake2s_keys_and_signatures() {
    let text = blake2s_data();
    for f in lines(&text, "FITS") {
        assert_eq!(
            find(&f[0]).backend_fits(&trezor_slh::SlhBlake2s),
            f[1] == "1"
        );
    }
    let (keys, sigs, skipped, hw) = keys_and_sigs(&text);
    assert_eq!((skipped, hw), (0, 0));
    let want = if cfg!(feature = "p128f") { 7 } else { 3 };
    assert_eq!((keys, sigs), (want, 4 * want));
}

/// In steps: every 128f signature, and the 128s keys' first (as the other
/// 128s lines).
#[cfg(slh_hash_blake2s)]
#[test]
fn blake2s_stepped_signatures() {
    let sigs = stepped_sigs(&blake2s_data());
    assert_eq!(sigs, if cfg!(feature = "p128f") { 3 + 16 } else { 3 });
}

/// The SIG lines of `text` signed in steps (a step per FORS tree; redundant
/// where built): the signatures.
fn stepped_sigs(text: &str) -> usize {
    let mut sigs = 0;
    let mut jobs = vec![];
    for f in lines(text, "KEY") {
        let Some(b) = backend(&f[1]) else { continue };
        if !common::FULL_LIMITS && !find(&f[0]).is_valid() {
            continue; // beyond a firmware profile's limits
        }
        #[cfg(slh_stm32_hash)]
        if f[1] == "sha2" && find(&f[0]).n == 16 {
            jobs.push((f.clone(), hw_backend()));
        }
        jobs.push((f, b));
    }
    for (f, b) in jobs {
        let p = find(&f[0]);
        let s: usize = f[2].parse().unwrap();
        let n = p.n as usize;
        let seed = seed_of(2 * p.sk_bytes() + n, s);
        let mut cache = vec![0u8; trezor_slh::top_cache_bytes(&p)];
        let key = trezor_slh::keygen(&p, b, &seed, Some(&mut cache)).unwrap();
        let mut sig = vec![0u8; trezor_slh::sig_bytes(&p)];
        for g in lines(text, "SIG")
            .into_iter()
            .filter(|g| g[0] == f[0] && g[1] == f[1] && g[2] == f[2])
            .filter(|g| p.name.starts_with("tiny") || p.name == "128f" || g[3] == "0")
        {
            let (len, salt): (usize, u8) = (g[3].parse().unwrap(), g[4].parse().unwrap());
            let msg = pattern(len, salt);
            let rnd = (g[5] == "1").then(|| rand_of(n, s + usize::from(salt)));
            let tc = (g[6] == "1").then_some(&cache[..]);
            let mut mode = trezor_slh::Steps::FORS_TREES;
            if trezor_slh::config::HAVE_REDUNDANT {
                mode = mode | trezor_slh::Steps::REDUNDANT;
            }
            let mut plat = common::Mock::new();
            let r = common::stepped(
                &p,
                b,
                &mut plat,
                &key,
                &msg,
                rnd.as_deref(),
                tc,
                &mut sig,
                mode,
                |_, _, _| {},
            );
            assert_eq!(r.last, Ok(trezor_slh::Step::Done));
            assert_eq!(r.len.to_string(), g[7]);
            assert_eq!(
                hex(&Sha256::digest(&sig)),
                g[8],
                "{} {} stepped",
                p.name,
                f[1]
            );
            sigs += 1;
        }
    }
    eprintln!("stepped: {sigs} signatures byte-exact with the C");
    sigs
}

/// Stepped signing (a step per FORS tree; redundant where built) releases
/// the C's bytes: every small set's signature and 128s's first.
#[test]
fn stepped_signatures() {
    let sigs = stepped_sigs(&data());
    assert!(sigs >= if common::FULL_LIMITS { 160 } else { 1 });
}

/// SLH-DSA-*-128f in steps (110 with the redundant computation: 33 FORS
/// trees and 22 layers, twice): every signature of xcheck_128f.txt.
#[cfg(feature = "p128f")]
#[test]
fn p128f_stepped_signatures() {
    let sigs = stepped_sigs(include_str!("data/xcheck_128f.txt"));
    assert_eq!(sigs, if cfg!(slh_stm32_hash) { 36 } else { 24 });
}
