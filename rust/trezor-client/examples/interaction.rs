use bitcoin::{bip32, network::Network, Address};

mod common;

fn do_main() -> Result<(), trezor_client::Error> {
    let mut trezor = common::connect()?;
    // Tell the user when they need to confirm something on the device.
    trezor.set_button_callback(|request| println!("Confirm on the device ({:?})", request.code()));
    trezor.new_session(trezor_client::Passphrase::Auto)?;

    let xpub = trezor.get_public_key(
        &vec![
            bip32::ChildNumber::from_hardened_idx(0).unwrap(),
            bip32::ChildNumber::from_hardened_idx(0).unwrap(),
            bip32::ChildNumber::from_hardened_idx(0).unwrap(),
        ]
        .into(),
        Network::Testnet,
        true,
    )?;
    println!("{}", xpub);
    println!("{:?}", xpub);
    println!("{}", Address::p2pkh(xpub.to_pub(), Network::Testnet));

    Ok(())
}

fn main() {
    do_main().unwrap()
}
