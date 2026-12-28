//! Prepares a blank MCU for flashing.
//!
//! What a blank MCU needs before it can run a boardloader depends on its
//! family:
//!
//! * An F4 boots from the start of flash, where its boardloader goes, so it
//!   needs nothing.
//! * A U5 leaves the factory with TrustZone disabled and booting from the start
//!   of flash. Trezor firmware needs TrustZone, and its boardloader sits after
//!   the secret sector, at `BOARDLOADER_START`. So two option bytes are
//!   programmed: `TZEN`, enabling TrustZone, and `SECBOOTADD0`, the address the
//!   MCU boots from. The rest of the option bytes is left to the boardloader,
//!   which programs its whole configuration on its first boot.
//!
//! Only the MCU is checked first: a blank device has no boardloader yet to
//! name its model.

use std::fs;

use anyhow::{Context, Result, ensure};

use crate::args::{FlashPrepareArgs, Model};
use crate::mcu::{McuFamily, stm32u5};
use crate::{device, helpers, openocd};

/// Prepares the blank `--model` MCU for its first flash -- see the module
/// documentation.
pub fn flash_prepare(args: FlashPrepareArgs) -> Result<()> {
    let model = args.model;
    let mcu = model.config()?.mcu;

    device::check_mcu_only(model, args.skip_device_check)?;

    match mcu.family() {
        McuFamily::Stm32f4 => {
            println!("Nothing to prepare: an {mcu} boots from the start of flash");
            Ok(())
        }
        McuFamily::Stm32u5 => prepare_stm32u5(model, boardloader_start(model)?),
    }
}

/// Enables TrustZone and makes the MCU boot from `boot_address`, skipping
/// what is already done.
fn prepare_stm32u5(model: Model, boot_address: u32) -> Result<()> {
    let options = read_option_bytes(model)?;
    let mut changed = false;

    if !options.trustzone() {
        ensure!(
            options.rdp_level_0(),
            "the MCU is read-protected (RDP 0x{:02X}), and TrustZone can only be \
             enabled at RDP level 0",
            options.rdp()
        );
        println!("Enabling TrustZone");
        openocd::run_commands(model, &stm32u5::enable_trustzone_commands())?;
        changed = true;
    }

    if options.boot_address() != boot_address {
        ensure!(
            !options.boot_locked(),
            "the secure boot address is locked at 0x{:08X}, not 0x{boot_address:08X} \
             -- only an RDP regression unlocks it",
            options.boot_address()
        );
        println!("Setting the secure boot address to 0x{boot_address:08X}");
        openocd::run_commands(
            model,
            &stm32u5::set_secure_boot_address_commands(boot_address)?,
        )?;
        changed = true;
    }

    if !changed {
        println!(
            "Already prepared: TrustZone is enabled and the MCU boots from 0x{boot_address:08X}"
        );
        return Ok(());
    }

    let options = read_option_bytes(model)?;
    ensure!(
        options.trustzone() && options.boot_address() == boot_address,
        "the option bytes did not take: TrustZone {}, booting from 0x{:08X}",
        if options.trustzone() {
            "enabled"
        } else {
            "disabled"
        },
        options.boot_address()
    );

    println!(
        "Prepared: TrustZone is enabled and the MCU boots from 0x{boot_address:08X}. \
         Flash the boardloader next, with --skip-device-check, as a blank device has \
         no board capabilities yet"
    );
    Ok(())
}

/// Reads a U5's option bytes in one session.
fn read_option_bytes(model: Model) -> Result<stm32u5::OptionBytes> {
    let (address, size) = stm32u5::OPTION_BYTES;
    let bytes =
        openocd::read_memory(model, address, size).context("Failed to read the option bytes")?;
    stm32u5::OptionBytes::parse(&bytes)
}

/// The model's `BOARDLOADER_START`, where its MCU must boot from.
fn boardloader_start(model: Model) -> Result<u32> {
    let memory_ld = model.model_memory_ld()?;
    let content = fs::read_to_string(&memory_ld)
        .with_context(|| format!("Failed to read `{}`", memory_ld.display()))?;
    helpers::read_symbol_from_content(&content, "BOARDLOADER_START")
}
