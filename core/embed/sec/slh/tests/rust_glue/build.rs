// The glue's configuration as sec/build.rs derives it, the HASH
// peripheral backend on the engine model.
include!("../../../src/slh_rust_cfg.rs");

fn main() {
    slh_rust_cfgs(false, true);
    slh_rust_generate(
        "../../../src/slh_rust.rs",
        false,
        true,
        std::env::var_os("CARGO_FEATURE_MULTI").is_some(),
        false,
    );
}
