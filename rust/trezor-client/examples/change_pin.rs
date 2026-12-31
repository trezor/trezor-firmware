use trezor_client::client::common::handle_interaction;

mod common;

fn do_main() -> Result<(), trezor_client::Error> {
    // The Trezor One asks for the current and the new PIN on the host.
    let mut trezor = common::connect()?;
    handle_interaction(trezor.change_pin(false)?)?;

    Ok(())
}

fn main() {
    do_main().unwrap()
}
