//! The MCUs Trezor models are built on.
//!
//! Each family has its own module, which carries everything xtask knows about
//! it: its [`FamilyInfo`], including the parts Trezor models use, and what its
//! devices can be asked to do. This module only ties the families together. A
//! model names its MCU in `model.toml` (`mcu = "stm32u5g"`), which parses into
//! an [`Mcu`] -- one part of one family -- and fails for a part no family
//! lists.

pub mod stm32f4;
pub mod stm32u5;

use std::fmt;

use anyhow::{Error, anyhow};
use serde::Deserialize;

/// Declares [`McuFamily`], the list of all families, and the lookup of each
/// one's [`FamilyInfo`] from a single list of `Family => module` pairs, so a
/// new family cannot be missing from any of them.
macro_rules! families {
    ($($family:ident => $module:ident),+ $(,)?) => {
        /// The families, for code that differs between them.
        #[derive(Clone, Copy, Debug, PartialEq, Eq)]
        pub enum McuFamily {
            $($family),+
        }

        impl McuFamily {
            const ALL: &[Self] = &[$(Self::$family),+];

            fn info(self) -> &'static FamilyInfo {
                match self {
                    $(Self::$family => &$module::INFO),+
                }
            }
        }
    };
}

families! {
    Stm32f4 => stm32f4,
    Stm32u5 => stm32u5,
}

/// What xtask needs to know about a family.
pub struct FamilyInfo {
    /// The Rust target the firmware is built for.
    pub target_triple: &'static str,
    /// OpenOCD's target config.
    pub openocd_target: &'static str,
    /// The address of `DBGMCU_IDCODE`.
    pub idcode_address: u32,
    /// The parts of the family Trezor models use.
    pub parts: &'static [Part],
}

/// One part of a family.
#[derive(Debug, PartialEq, Eq)]
pub struct Part {
    /// The name `model.toml` uses, e.g. `stm32u5g`.
    pub name: &'static str,
    /// The `DEV_ID` the part reports in bits 11:0 of `DBGMCU_IDCODE`.
    pub dev_id: u16,
}

/// A model's MCU: one part of one family.
#[derive(Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(try_from = "String")]
pub struct Mcu {
    family: McuFamily,
    part: &'static Part,
}

impl Mcu {
    pub fn family(self) -> McuFamily {
        self.family
    }

    pub fn info(self) -> &'static FamilyInfo {
        self.family.info()
    }

    pub fn name(self) -> &'static str {
        self.part.name
    }

    pub fn dev_id(self) -> u16 {
        self.part.dev_id
    }
}

impl TryFrom<String> for Mcu {
    type Error = Error;

    fn try_from(name: String) -> Result<Self, Error> {
        McuFamily::ALL
            .iter()
            .copied()
            .find_map(|family| {
                let part = family.info().parts.iter().find(|part| part.name == name)?;
                Some(Self { family, part })
            })
            .ok_or_else(|| anyhow!("unknown MCU `{name}`"))
    }
}

impl fmt::Display for Mcu {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.name())
    }
}
