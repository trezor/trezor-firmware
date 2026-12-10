use std::io;

use trezor_client::{client::common::handle_interaction, PinMatrixRequestType};

/// Ask for the current or the new PIN, encoded using the matrix shown on the device.
fn read_pin(request_type: PinMatrixRequestType) -> Option<String> {
    println!("Enter PIN ({request_type:?})");
    let mut pin = String::new();
    if io::stdin().read_line(&mut pin).unwrap() != 5 {
        println!("must enter pin, received: {}", pin);
    }
    // trim newline
    Some(pin[..4].to_owned())
}

fn do_main() -> Result<(), trezor_client::Error> {
    // init with debugging
    let mut trezor =
        trezor_client::unique(true, &trezor_client::Config::new("trezor-client example"))?;
    trezor.set_pin_callback(read_pin);
    handle_interaction(trezor.change_pin(false)?)?;

    Ok(())
}

fn main() {
    do_main().unwrap()
}
