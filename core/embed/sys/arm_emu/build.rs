use xbuild::{CLibrary, Result};

pub fn def_module(lib: &mut CLibrary) -> Result<()> {
    lib.add_include("arm_emu/inc");

    if cfg!(not(feature = "emulator")) {
        // The ARM firmware behind the ARM emulator: only its struct layouts
        // (see io/build.rs)
        return Ok(());
    }

    lib.add_source("arm_emu/armguest.c");
    lib.import_external_lib("unicorn", false)?;

    if cfg!(feature = "test") {
        lib.add_source("arm_emu/armguest_test.c");
    }

    Ok(())
}
