use std::path::PathBuf;

use xbuild::{CLibrary, Result};

fn main() -> Result<()> {
    xbuild::build_and_link("kernel", |lib| {
        lib.import_lib("io")?;

        lib.add_source("main.c");

        lib.add_sources_in_dir(
            "../../sys/syscall/stm32",
            [
                "syscall_context.c",
                "syscall_dispatch.c",
                "syscall_ipc.c",
                "syscall_probe.c",
                "syscall_verifiers.c",
            ],
        );

        lib.embed_binary(
            xbuild::vendor_header_path("../../models", "kernel")?,
            "vendorheader",
        )?;

        if cfg!(feature = "secmon_layout") {
            embed_secmon_binary(lib)?;
        }

        // An SLH benchmark kernel that runs the signer (slh_kernel_signer):
        // the signer's worst stack (7.4 KB, 10 KB in the small-sw build) on
        // top of the syscall and interrupt frames does not fit the default
        // 8K (kernel.ld). T3T1's kernel has 28 KB of RAM (T3B1's 32 KB):
        // 13K fits its every-scheme build and leaves 3 KB over small-sw.
        if cfg!(feature = "slh_kernel_signer") && cfg!(feature = "slh_bench") {
            let stack = match xbuild::current_model_id()?.as_str() {
                "T3T1" => 13 * 1024,
                _ => 16 * 1024,
            };
            xbuild::cargo_out::rustc_link_arg(format!("-Wl,--defsym=KERNEL_STACK_SIZE={stack}"));
        }

        Ok(())
    })
}

fn embed_secmon_binary(lib: &mut CLibrary) -> Result<()> {
    let model_id = xbuild::current_model_id()?;
    let dir = PathBuf::from(format!("../../models/{}/secmon", model_id));

    if cfg!(feature = "bootloader_devel") {
        if cfg!(feature = "unsafe_fw") {
            lib.add_object(dir.join("secmon_api_DEV.o"));
            lib.embed_binary(dir.join("secmon_DEV.bin"), "secmon")?;
        } else {
            // Take recently built secmon from Cargo's profile directory
            let dir = xbuild::cargo_profile_dir()?;
            lib.add_object(dir.join("secmon_api.o"));
            lib.embed_binary(dir.join("secmon.bin"), "secmon")?;
        }
    } else {
        // Take officially released secmon
        lib.add_object(dir.join("secmon_api.o"));
        lib.embed_binary(dir.join("secmon.bin"), "secmon")?;
    }

    Ok(())
}
