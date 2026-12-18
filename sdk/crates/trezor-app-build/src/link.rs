// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

use crate::helpers::host_link_directives;
use anyhow::Result;

pub fn link() -> Result<()> {
    for directive in host_link_directives() {
        println!("{directive}");
    }
    Ok(())
}
