fn main() -> anyhow::Result<()> {
    trezor_app_build::build_protobufs()?;
    trezor_app_build::build_translations()?;
    if cfg!(feature = "builtin") {
        trezor_app_build::build_descriptor()?;
    } else {
        trezor_app_build::link()?;
    }
    Ok(())
}
