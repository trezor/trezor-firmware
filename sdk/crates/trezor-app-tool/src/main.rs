// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

use anyhow::Result;
use args::{Cli, Cmd};
use clap::Parser;

mod apptree;
mod args;
mod artifacts;
mod cargo;
mod device_test;
mod fmt;
mod helpers;
mod image;
mod merkle;
mod prebuild;
mod pygen;
mod root_packet;

fn main() -> Result<()> {
    let cli = Cli::parse();
    match cli.command {
        Cmd::Build(args) => cargo::build(args),
        Cmd::Clippy(args) => cargo::clippy(args),
        Cmd::Check(args) => cargo::check(args),
        Cmd::Size(args) => cargo::size(args),
        Cmd::Test(args) => cargo::test(args),
        Cmd::DeviceTest(args) => device_test::test(args),
        Cmd::Fmt(args) => fmt::format(args),
        Cmd::GenPy(args) => pygen::generate_packages(args),
        Cmd::Clean => cargo::clean(),
    }?;

    Ok(())
}
