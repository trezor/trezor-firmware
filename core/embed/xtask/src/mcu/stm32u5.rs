//! STM32U5: what xtask knows about the family, and its option bytes -- where
//! to read them, how to parse them, and the commands that program those xtask
//! needs. Nothing here talks to the device; the callers run what it describes.
//!
//! OpenOCD has no U5 flash driver: its U5 target config drives the flash with
//! the `stm32l4x` one, as the U5 flash controller descends from the L4's. The
//! option byte commands are therefore `stm32l4x ...`.

use anyhow::{Result, anyhow, ensure};

use super::{FamilyInfo, Part};

pub static INFO: FamilyInfo = FamilyInfo {
    target_triple: "thumbv8m.main-none-eabihf",
    openocd_target: "target/stm32u5x.cfg",
    idcode_address: 0xE004_4000,
    parts: &[
        // STM32U575/585
        Part {
            name: "stm32u58",
            dev_id: 0x482,
        },
        // STM32U59x/5Ax
        Part {
            name: "stm32u5a",
            dev_id: 0x481,
        },
        // STM32U5Fx/5Gx
        Part {
            name: "stm32u5g",
            dev_id: 0x476,
        },
    ],
};

/// Non-secure alias of the flash registers, readable with TrustZone either
/// enabled or not.
const FLASH_REGISTERS: u32 = 0x4002_2000;
/// Offset of `FLASH_OPTR`.
const OPTR: u32 = 0x40;
/// Offset of `FLASH_SECBOOTADD0R`, three registers after `FLASH_OPTR`.
const SECBOOTADD0R: u32 = 0x4C;

/// `TZEN` in `FLASH_OPTR`.
const OPTR_TZEN: u32 = 1 << 31;
/// `RDP` in `FLASH_OPTR`.
const OPTR_RDP: u32 = 0xFF;
/// The `RDP` value of level 0.
const RDP_LEVEL_0: u32 = 0xAA;

/// `SECBOOTADD0` in `FLASH_SECBOOTADD0R`: address bits 31:7.
const SECBOOTADD0: u32 = 0xFFFF_FF80;
/// `BOOT_LOCK` in `FLASH_SECBOOTADD0R`, which freezes the boot address.
const SECBOOTADD0R_BOOT_LOCK: u32 = 1 << 0;

/// Where the option bytes, `FLASH_OPTR` through `FLASH_SECBOOTADD0R`, are
/// read in one go: their address and size, for [`OptionBytes::parse`].
pub const OPTION_BYTES: (u32, u32) = (FLASH_REGISTERS + OPTR, SECBOOTADD0R - OPTR + 4);

/// OpenOCD commands setting `TZEN`, which enables TrustZone and is only
/// possible at RDP level 0. OpenOCD then reloads the option bytes, which
/// resets the device.
pub fn enable_trustzone_commands() -> Vec<String> {
    vec!["stm32l4x trustzone 0 enable".into()]
}

/// OpenOCD commands setting `SECBOOTADD0`, the address the MCU boots from with
/// TrustZone enabled, then reloading the option bytes, which resets the
/// device. Fails if `address` is not 128-byte aligned; `BOOT_LOCK` is left as
/// it is.
pub fn set_secure_boot_address_commands(address: u32) -> Result<Vec<String>> {
    ensure!(
        address & !SECBOOTADD0 == 0,
        "0x{address:08X} cannot be a boot address: it must be 128-byte aligned"
    );
    Ok(write_option_commands(SECBOOTADD0R, address, SECBOOTADD0))
}

/// Programs the bits of `mask` in the option byte register at `offset` (from
/// the flash registers' base) to those of `value`, then reloads the option
/// bytes.
fn write_option_commands(offset: u32, value: u32, mask: u32) -> Vec<String> {
    vec![
        format!("stm32l4x option_write 0 0x{offset:X} 0x{value:08X} 0x{mask:08X}"),
        "stm32l4x option_load 0".into(),
    ]
}

/// The option byte registers at [`OPTION_BYTES`].
#[derive(Debug, PartialEq, Eq)]
pub struct OptionBytes {
    optr: u32,
    secbootadd0r: u32,
}

impl OptionBytes {
    /// Parses a read of [`OPTION_BYTES`].
    pub fn parse(bytes: &[u8]) -> Result<Self> {
        let word = |offset: u32| -> Result<u32> {
            let start = (offset - OPTR) as usize;
            let word = bytes
                .get(start..start + 4)
                .ok_or_else(|| anyhow!("the option bytes read is {} bytes", bytes.len()))?;
            Ok(u32::from_le_bytes(word.try_into()?))
        };
        Ok(Self {
            optr: word(OPTR)?,
            secbootadd0r: word(SECBOOTADD0R)?,
        })
    }

    /// Whether TrustZone is enabled (`TZEN`).
    pub fn trustzone(&self) -> bool {
        self.optr & OPTR_TZEN != 0
    }

    /// The readout protection value (`RDP`).
    pub fn rdp(&self) -> u32 {
        self.optr & OPTR_RDP
    }

    /// Whether the readout protection is at level 0, i.e. off.
    pub fn rdp_level_0(&self) -> bool {
        self.rdp() == RDP_LEVEL_0
    }

    /// The secure boot address (`SECBOOTADD0`).
    pub fn boot_address(&self) -> u32 {
        self.secbootadd0r & SECBOOTADD0
    }

    /// Whether the boot address is locked (`BOOT_LOCK`), which only an RDP
    /// regression undoes.
    pub fn boot_locked(&self) -> bool {
        self.secbootadd0r & SECBOOTADD0R_BOOT_LOCK != 0
    }
}
