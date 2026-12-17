use anyhow::Result;
use clap::Parser;
use xtask::args::{Cli, Cmd};
use xtask::{apptool, cargo, combine, flash, helpers, prepare, raconfig, upload};

fn main() -> Result<()> {
    let cli = Cli::parse();

    match cli.command {
        Cmd::Build(args) => cargo::build(args),
        Cmd::Clippy(args) => cargo::clippy(args),
        Cmd::Check(args) => cargo::check(args),
        Cmd::Test(args) => cargo::test(args),
        Cmd::Clean => cargo::clean(),
        Cmd::Fmt => cargo::fmt(),
        Cmd::Flash(args) if args.combined => flash::flash_combined(args),
        Cmd::Flash(args) => flash::flash_project(args),
        Cmd::FlashErase(args) => flash::flash_erase(args),
        Cmd::FlashPrepare(args) => prepare::flash_prepare(args),
        Cmd::Reset(args) => flash::reset(args),
        Cmd::Upload(args) => upload::upload(args),
        Cmd::Combine(args) => combine::combine(args),
        Cmd::PrintVersion(args) => helpers::print_version(args),
        Cmd::RaConfig(args) => raconfig::generate(args),
        Cmd::Apps(args) => apptool::run(args),
    }
}
