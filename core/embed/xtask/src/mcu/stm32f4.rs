//! STM32F4: what xtask knows about the family.

use super::{FamilyInfo, Part};

pub static INFO: FamilyInfo = FamilyInfo {
    target_triple: "thumbv7em-none-eabihf",
    openocd_target: "target/stm32f4x.cfg",
    idcode_address: 0xE004_2000,
    parts: &[
        // STM32F42x/43x share the DEV_ID
        Part {
            name: "stm32f427",
            dev_id: 0x419,
        },
        Part {
            name: "stm32f429",
            dev_id: 0x419,
        },
    ],
};
