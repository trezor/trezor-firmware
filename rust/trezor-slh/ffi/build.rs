//! `host-c`: the image's primitives for the host tests, built with the
//! system C compiler (no build dependencies): slh_rust_prims.c with
//! trezor-crypto's SHA-256 and BLAKE2, and its Keccak-f[1600]
//! (SLH_PRIM_HOST: crypto/sha3.c's).
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo::rerun-if-changed=build.rs");
    if std::env::var_os("CARGO_FEATURE_HOST_C").is_none() {
        return;
    }
    let root = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap()).join("../../..");
    let crypto = root.join("crypto");
    let shim = root.join("core/embed/sec/slh/slh_rust_prims.c");
    println!("cargo::rerun-if-changed={}", shim.display());
    let out = PathBuf::from(std::env::var("OUT_DIR").unwrap());
    let cc = std::env::var("CC").unwrap_or_else(|_| "cc".into());
    let mut objs = vec![];
    for (i, src) in [
        shim,
        crypto.join("sha2.c"),
        crypto.join("blake2b.c"),
        crypto.join("blake2s.c"),
        crypto.join("sha3.c"),
        crypto.join("hmac.c"),
        crypto.join("memzero.c"),
    ]
    .iter()
    .enumerate()
    {
        let obj = out.join(format!("p{i}.o"));
        let st = Command::new(&cc)
            .args(["-O2", "-fPIC", "-std=gnu11", "-DSLH_PRIM_HOST", "-c"])
            .arg("-I")
            .arg(&crypto)
            .arg(src)
            .arg("-o")
            .arg(&obj)
            .status()
            .expect("cc");
        assert!(st.success(), "cc {}", src.display());
        objs.push(obj);
    }
    let lib = out.join("libslh_prims_host.a");
    let _ = std::fs::remove_file(&lib);
    let st = Command::new("ar")
        .arg("crs")
        .arg(&lib)
        .args(&objs)
        .status()
        .expect("ar");
    assert!(st.success());
    println!("cargo::rustc-link-search=native={}", out.display());
    println!("cargo::rustc-link-lib=static=slh_prims_host");
}
