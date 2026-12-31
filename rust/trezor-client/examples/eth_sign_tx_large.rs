mod common;

use trezor_client::requests::h_;

fn main() {
    tracing_subscriber::fmt().with_max_level(tracing::Level::TRACE).init();

    let mut trezor = common::connect().unwrap();
    trezor.new_session(trezor_client::Passphrase::Auto).unwrap();

    let signature = trezor
        .ethereum_sign_tx(
            // default ETH path
            vec![h_(44), h_(60), h_(0), 0, 0],
            vec![],
            vec![],
            vec![],
            "".to_string(),
            vec![],
            // 10kB of empty data
            vec![0; 10 * 1024],
            Some(1u64),
        )
        .unwrap();
    println!("Signature: {:?}", signature);
}
