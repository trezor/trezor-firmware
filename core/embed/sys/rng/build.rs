use xbuild::{CLibrary, Result, bail_unsupported};

pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    lib.add_include("rng/inc");

    if cfg!(feature = "emulator") {
        lib.add_define("USE_INSECURE_PRNG", Some("1"));

        lib.add_sources([
            "rng/unix/rng.c",
            "rng/unix/rng_use_flags.c",
            "rng/unix/rng_mock.c",
        ]);
    } else if cfg!(feature = "mcu_stm32") {
        lib.add_sources(["rng/stm32/rng.c", "rng/stm32/rng_use_flags.c"]);

        if cfg!(feature = "mcu_stm32f4") {
            lib.add_source("rng/stm32/rng_stm32f4.c");
        } else if cfg!(feature = "mcu_stm32u5") {
            lib.add_source("rng/stm32/rng_stm32u5.c");
        } else {
            bail_unsupported!();
        }
    } else {
        bail_unsupported!();
    }

    Ok(())
}
