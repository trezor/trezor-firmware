fn main() {
    let dir = std::env::var("CARGO_MANIFEST_DIR").unwrap();
    println!("cargo:rustc-link-arg=-T{dir}/link.x");
    println!("cargo:rerun-if-changed=link.x");
    // What the crate was built with (its build.rs: DEP_TREZOR_SLH_*).
    for name in [
        "slh_verify",
        "slh_redundant",
        "slh_shrincs",
        "slh_bonsai",
        "slh_leansphincs160",
        "slh_leansphincs128",
    ] {
        println!("cargo:rustc-check-cfg=cfg({name})");
        let var = format!("DEP_TREZOR_SLH_{}", name.to_uppercase());
        if std::env::var(var).is_ok_and(|v| v == "1") {
            println!("cargo:rustc-cfg={name}");
        }
    }
}
