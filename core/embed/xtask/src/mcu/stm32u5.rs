//! STM32U5: what xtask knows about the family.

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
