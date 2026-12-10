use std::io;

use bitcoin::{bip32, network::Network, Address};
use trezor_client::{Error, PinMatrixRequestType, TrezorMessage, TrezorResponse};

fn handle_interaction<T, R: TrezorMessage>(resp: TrezorResponse<T, R>) -> Result<T, Error> {
    match resp {
        TrezorResponse::Ok(res) => Ok(res),
        TrezorResponse::Failure(_) => resp.ok(), // assering ok() returns the failure error
        TrezorResponse::ButtonRequest(req) => handle_interaction(req.ack()?),
    }
}

/// Ask for the PIN, encoded using the matrix shown on the device.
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
    trezor.new_session(trezor_client::Passphrase::Auto)?;

    let xpub = handle_interaction(
        trezor.get_public_key(
            &vec![
                bip32::ChildNumber::from_hardened_idx(0).unwrap(),
                bip32::ChildNumber::from_hardened_idx(0).unwrap(),
                bip32::ChildNumber::from_hardened_idx(0).unwrap(),
            ]
            .into(),
            Network::Testnet,
            true,
        )?,
    )?;
    println!("{}", xpub);
    println!("{:?}", xpub);
    println!("{}", Address::p2pkh(xpub.to_pub(), Network::Testnet));

    Ok(())
}

fn main() {
    do_main().unwrap()
}
