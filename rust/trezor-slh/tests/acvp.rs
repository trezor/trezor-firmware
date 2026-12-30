//! NIST ACVP SLH-DSA-SHA2-128s and SLH-DSA-SHAKE-128s vectors, and with
//! `p128f` SLH-DSA-SHA2-128f's and SLH-DSA-SHAKE-128f's
//! (usnistgov/ACVP-Server, gen-val/json-files/SLH-DSA-*-FIPS205/
//! internalProjection.json): keyGen, sigGen and sigVer, the internal
//! interface and the external interface's pure mode (M' framed here). The
//! pre-hash groups need SHA-512 / SHA-3 and are skipped.
//!
//! SLH_VECTORS is the directory core/embed/sec/slh/tests/fetch_vectors.sh
//! fills; without it the tests skip.

mod common;
use common::{Json, parse_json, unhex};
use std::path::PathBuf;
use trezor_slh::{Backend, Key, PARAMS_128S, Params, Sha2, Shake};

/// The parameter sets tested: 128s, and 128f where built.
const SETS: usize = if cfg!(feature = "p128f") { 2 } else { 1 };

fn load(name: &str) -> Option<Json> {
    let Some(dir) = std::env::var_os("SLH_VECTORS") else {
        eprintln!("SLH_VECTORS not set: skipping ACVP {name} (fetch_vectors.sh <dir>)");
        return None;
    };
    let path = PathBuf::from(dir).join(format!("{name}.json"));
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{path:?}: {e}"));
    Some(parse_json(&text))
}

/// The groups of the sets built: (set, backend, group).
fn groups(j: &Json) -> Vec<(&'static Params, &'static dyn Backend, &Json)> {
    j.get("testGroups")
        .unwrap()
        .arr()
        .iter()
        .filter_map(|g| {
            let (p, b): (&'static Params, &'static dyn Backend) =
                match g.get("parameterSet").unwrap().str() {
                    "SLH-DSA-SHA2-128s" => (&PARAMS_128S, &Sha2),
                    "SLH-DSA-SHAKE-128s" => (&PARAMS_128S, &Shake),
                    #[cfg(feature = "p128f")]
                    "SLH-DSA-SHA2-128f" => (&trezor_slh::PARAMS_128F, &Sha2),
                    #[cfg(feature = "p128f")]
                    "SLH-DSA-SHAKE-128f" => (&trezor_slh::PARAMS_128F, &Shake),
                    _ => return None,
                };
            Some((p, b, g))
        })
        .collect()
}

/// M' as FIPS 205 frames it: the message itself on the internal interface,
/// 0 || |ctx| || ctx || M for pure external signing; None for pre-hash.
fn m_prime(g: &Json, t: &Json) -> Option<Vec<u8>> {
    let msg = unhex(t.get("message").unwrap().str());
    match g.get("signatureInterface").unwrap().str() {
        "internal" => Some(msg),
        _ if g.get("preHash").unwrap().str() == "pure" => {
            let ctx = unhex(t.get("context").map_or("", |c| c.str()));
            let mut m = vec![0, ctx.len() as u8];
            m.extend_from_slice(&ctx);
            m.extend_from_slice(&msg);
            Some(m)
        }
        _ => None,
    }
}

#[test]
fn acvp_keygen() {
    let Some(j) = load("keyGen") else { return };
    let mut count = 0;
    for (p, b, g) in groups(&j) {
        for t in g.get("tests").unwrap().arr() {
            let mut seed = unhex(t.get("skSeed").unwrap().str());
            seed.extend(unhex(t.get("skPrf").unwrap().str()));
            seed.extend(unhex(t.get("pkSeed").unwrap().str()));
            let pk = unhex(t.get("pk").unwrap().str());
            let key = trezor_slh::keygen(p, b, &seed, None).unwrap();
            assert_eq!(&key.pk_seed[..16], &pk[..16]);
            assert_eq!(
                &key.pk_root[..16],
                &pk[16..],
                "keyGen {} {}",
                p.name,
                b.name()
            );
            count += 1;
        }
    }
    // 10 per set and hash.
    assert_eq!(count, 20 * SETS);
    eprintln!("ACVP keyGen: {count} pass");
}

#[test]
fn acvp_siggen() {
    let Some(j) = load("sigGen") else { return };
    let (mut count, mut skipped) = (0, 0);
    let mut sig = vec![0u8; trezor_slh::MAX_SIG_BYTES];
    for (p, b, g) in groups(&j) {
        let det = g.get("deterministic").unwrap().bool();
        for t in g.get("tests").unwrap().arr() {
            let Some(m) = m_prime(g, t) else {
                skipped += 1;
                continue;
            };
            let key = Key::from_bytes(p, b, &unhex(t.get("sk").unwrap().str())).unwrap();
            let rnd = (!det).then(|| unhex(t.get("additionalRandomness").unwrap().str()));
            let want = unhex(t.get("signature").unwrap().str());
            let len = common::sign1(
                p,
                b,
                &mut common::Mock::new(),
                &key,
                &m,
                rnd.as_deref(),
                None,
                &mut sig,
            )
            .unwrap();
            assert_eq!(len, want.len());
            assert!(
                sig[..len] == want[..],
                "sigGen tcId {} {} with {}",
                t.get("tcId").unwrap().num(),
                p.name,
                b.name()
            );
            count += 1;
        }
    }
    // 7 per group: internal and pure, deterministic and randomized, two
    // hashes, per set.
    assert_eq!(count, 56 * SETS);
    eprintln!("ACVP sigGen: {count} pass, {skipped} pre-hash skipped");
}

#[test]
fn acvp_sigver() {
    let Some(j) = load("sigVer") else { return };
    let (mut count, mut skipped, mut rejected) = (0, 0, 0);
    for (p, b, g) in groups(&j) {
        for t in g.get("tests").unwrap().arr() {
            let Some(m) = m_prime(g, t) else {
                skipped += 1;
                continue;
            };
            let pk = unhex(t.get("pk").unwrap().str());
            let sig = unhex(t.get("signature").unwrap().str());
            let expect = t.get("testPassed").unwrap().bool();
            let ok = trezor_slh::verify(p, b, &pk[..16], &pk[16..], &m, &sig);
            assert_eq!(
                ok,
                expect,
                "sigVer tcId {} {} with {} ({})",
                t.get("tcId").unwrap().num(),
                p.name,
                b.name(),
                t.get("reason").map_or("", |r| r.str())
            );
            count += 1;
            rejected += usize::from(!expect);
        }
    }
    assert_eq!(count, 56 * SETS);
    eprintln!(
        "ACVP sigVer: {count} pass ({rejected} invalid rejected), {skipped} pre-hash skipped"
    );
}
