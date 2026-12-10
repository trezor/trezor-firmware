//! Sign a Bitcoin testnet transaction given as a PSBT.
//!
//! The transaction spends a made-up previous transaction that pays to the first address of the
//! device's testnet account, so that the example works with any seed. The device does not know
//! whether the previous transaction exists, the signed transaction is valid only if it does.

use std::{io::Write, str::FromStr};

use bitcoin::{
    absolute::LockTime,
    bip32::{DerivationPath, Fingerprint},
    psbt,
    transaction::Version,
    Address, Amount, Network, OutPoint, ScriptBuf, Sequence, Transaction, TxIn, TxOut, Witness,
};
use trezor_client::{client::common::handle_interaction, Error, SignTxProgress};

mod common;

fn tx_progress(
    psbt: &mut psbt::Psbt,
    progress: SignTxProgress,
    raw_tx: &mut Vec<u8>,
) -> Result<(), Error> {
    if let Some(part) = progress.get_serialized_tx_part() {
        raw_tx.write_all(part).unwrap();
    }

    if !progress.finished() {
        let progress = handle_interaction(progress.ack_psbt(psbt, Network::Testnet)?)?;
        tx_progress(psbt, progress, raw_tx)
    } else {
        Ok(())
    }
}

fn input(previous_output: OutPoint) -> TxIn {
    TxIn {
        previous_output,
        script_sig: ScriptBuf::new(),
        sequence: Sequence::MAX,
        witness: Witness::new(),
    }
}

fn main() -> Result<(), Error> {
    tracing_subscriber::fmt().with_max_level(tracing::Level::TRACE).init();

    let mut trezor = common::connect()?;
    trezor.new_session(trezor_client::Passphrase::Auto)?;

    let path = DerivationPath::from_str("m/44h/1h/0h/0/0").unwrap();
    let pubkey = handle_interaction(trezor.get_public_key(&path, Network::Testnet, false)?)?;
    let addr = Address::p2pkh(pubkey.to_pub(), Network::Testnet);
    println!("address: {}", addr);

    let prev_tx = Transaction {
        version: Version::ONE,
        lock_time: LockTime::ZERO,
        input: vec![input(
            "c5bdb27907b78ce03f94e4bf2e94f7a39697b9074b79470019e3dbc76a10ecb6:0".parse().unwrap(),
        )],
        output: vec![TxOut {
            value: Amount::from_sat(100_000),
            script_pubkey: addr.script_pubkey(),
        }],
    };
    // Send the coins back to the same address, minus the fee.
    let unsigned_tx = Transaction {
        version: Version::TWO,
        lock_time: LockTime::ZERO,
        input: vec![input(OutPoint::new(prev_tx.compute_txid(), 0))],
        output: vec![TxOut {
            value: Amount::from_sat(99_000),
            script_pubkey: addr.script_pubkey(),
        }],
    };

    let mut psbt = psbt::Psbt::from_unsigned_tx(unsigned_tx).unwrap();
    psbt.inputs[0].non_witness_utxo = Some(prev_tx);
    // The device signs the input with the key at `path`. It does not need the fingerprint of the
    // master key.
    psbt.inputs[0].bip32_derivation.insert(pubkey.public_key, (Fingerprint::default(), path));

    println!("unsigned txid: {}", psbt.unsigned_tx.compute_txid());
    println!(
        "unsigned tx: {}",
        hex::encode(bitcoin::consensus::encode::serialize(&psbt.unsigned_tx))
    );

    let mut raw_tx = Vec::new();
    let progress = handle_interaction(trezor.sign_tx(&psbt, Network::Testnet)?)?;
    tx_progress(&mut psbt, progress, &mut raw_tx)?;

    println!("signed tx: {}", hex::encode(raw_tx));
    Ok(())
}
