use xbuild::{Result, build_mods};

#[path = "backup_ram/build.rs"]
mod backup_ram;
#[path = "board_capabilities/build.rs"]
mod board_capabilities;
#[path = "consumption_mask/build.rs"]
mod consumption_mask;
#[path = "fwutils/build.rs"]
mod fwutils;
#[path = "hash_processor/build.rs"]
mod hash_processor;
#[path = "hw_revision/build.rs"]
mod hw_revision;
#[path = "image/build.rs"]
mod image;
#[path = "iwdg/build.rs"]
mod iwdg;
#[path = "mcu_attestation/build.rs"]
mod mcu_attestation;
#[path = "mldsa44/build.rs"]
mod mldsa44;
#[path = "monoctr/build.rs"]
mod monoctr;
#[path = "optiga/build.rs"]
mod optiga;
#[path = "option_bytes/build.rs"]
mod option_bytes;
#[path = "random_delays/build.rs"]
mod random_delays;
#[path = "rng/build.rs"]
mod rng;
#[path = "rsod/build.rs"]
mod rsod;
#[path = "secret/build.rs"]
mod secret;
#[path = "secret_keys/build.rs"]
mod secret_keys;
#[path = "secure_aes/build.rs"]
mod secure_aes;
#[path = "slh/build.rs"]
mod slh;
#[path = "storage/build.rs"]
mod storage;
#[path = "suspend/build.rs"]
mod suspend;
#[path = "tamper/build.rs"]
mod tamper;
#[path = "telemetry/build.rs"]
mod telemetry;
#[path = "time_estimate/build.rs"]
mod time_estimate;
#[path = "tropic/build.rs"]
mod tropic;
#[path = "trustzone/build.rs"]
mod trustzone;
#[path = "unit_properties/build.rs"]
mod unit_properties;

include!("src/slh_rust_cfg.rs");

fn main() -> Result<()> {
    // The Rust SLH signer's glue (sec/src/slh_rust.rs) compiles what
    // trezor-slh has (its build script's switches, from SLH_DEFINES_SECURE).
    // The HASH peripheral backend where the C one is (slh/build.rs).
    let hw = cfg!(feature = "secure_mode")
        && cfg!(feature = "kernel_mode")
        && cfg!(feature = "hash_processor")
        && cfg!(feature = "mcu_stm32u5")
        && cfg!(not(feature = "emulator"));
    slh_rust_cfgs(hw, false);
    // Every benchmark build has the feature; a world that does not run the
    // signer (a secmon or kernel-signer model's coreapp, a secmon model's
    // kernel) and the emulator build no glue, as with SLH_RUST=0.
    let rust_feature = std::env::var_os("CARGO_FEATURE_SLH_RUST").is_some();
    if rust_feature && !slh::rust_here() {
        println!("cargo::rustc-cfg=slh_rust_off");
    }
    if rust_feature && slh::rust_here() {
        slh_rust_generate(
            "src/slh_rust.rs",
            hw,
            false,
            std::env::var_os("CARGO_FEATURE_SLH_RUST_MULTI").is_some(),
            slh::rust_room(),
        );
    }
    xbuild::build(|lib| {
        lib.import_lib("sys")?;

        build_mods!(
            lib,
            [
                backup_ram if cfg!(feature = "backup_ram"),
                board_capabilities,
                consumption_mask if cfg!(feature = "consumption_mask"),
                fwutils,
                hash_processor if cfg!(feature = "hash_processor"),
                hw_revision if cfg!(feature = "hw_revision"),
                mcu_attestation if cfg!(feature = "mcu_attestation"),
                mldsa44 if cfg!(feature = "mldsa44"),
                monoctr,
                option_bytes,
                image,
                iwdg if cfg!(feature = "iwdg"),
                optiga if cfg!(feature = "optiga"),
                random_delays,
                rng,
                rsod,
                secret if cfg!(feature = "secret"),
                secret_keys,
                secure_aes if cfg!(feature = "secure_aes"),
                slh if cfg!(feature = "slh_bench"),
                storage if cfg!(feature = "storage"),
                suspend if cfg!(feature = "suspend"),
                tamper if cfg!(feature = "tamper"),
                telemetry if cfg!(feature = "telemetry"),
                time_estimate if cfg!(feature = "time_estimate"),
                tropic if cfg!(feature = "tropic"),
                trustzone if cfg!(feature = "trustzone"),
                unit_properties,
            ]
        );

        if cfg!(feature = "bootloader_devel") {
            lib.add_define("BOOTLOADER_DEVEL", Some("1"));
        }

        if cfg!(not(feature = "emulator")) && cfg!(not(feature = "secure_mode")) {
            // Linking sec layer in non-secure mode
            lib.add_source("../sys/smcall/stm32/smcall_stubs.c");
        }

        if cfg!(feature = "test") {
            lib.add_source("src/test_setup.c");
        }

        Ok(())
    })
}
