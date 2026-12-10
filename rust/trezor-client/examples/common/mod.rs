//! Connecting to a device, shared by the examples.
//!
//! A device that uses the Trezor Host Protocol requires pairing before it can be used. The
//! pairing credential is stored in [`CREDENTIALS_FILE`], so that the next run connects without
//! pairing. The file contains the host's private keys, keep it secret.

// Not every example uses all of the helpers.
#![allow(dead_code)]

use std::{
    fs,
    io::{self, Write},
};

use trezor_client::{
    AvailableDevice, Config, Error, PairingCredential, PinMatrixRequestType, ProtocolVersion,
    Result, ThpError, Trezor,
};

const CREDENTIALS_FILE: &str = "thp-credentials.txt";

/// Connect to the only connected device, see [`connect_device`].
pub fn connect() -> Result<Trezor> {
    setup(trezor_client::unique(false, &config())?)
}

/// Connect to `device` and pair with it if needed. If the device asks for the PIN on the host,
/// which only the Trezor One does, it is read from the standard input.
pub fn connect_device(device: AvailableDevice) -> Result<Trezor> {
    setup(device.connect(&config())?)
}

fn setup(mut trezor: Trezor) -> Result<Trezor> {
    trezor.set_pin_callback(read_pin);
    pair(&mut trezor)?;
    Ok(trezor)
}

fn config() -> Config {
    Config { credentials: load_credentials(), ..Config::new("trezor-client example") }
}

/// Pair using the code shown on the device and store the credential, unless the host is already
/// paired or the device does not use the Trezor Host Protocol.
fn pair(trezor: &mut Trezor) -> Result<()> {
    if !trezor.needs_pairing() {
        if trezor.protocol_version() == ProtocolVersion::Thp {
            println!("Already paired. You may need to confirm the connection on your Trezor.");
        }
        return Ok(());
    }

    println!("Please confirm pairing on your Trezor.");
    let mut pairing = trezor.pair_code_entry()?;
    loop {
        println!("Enter the code shown on your Trezor:");
        let mut code = String::new();
        io::stdin().read_line(&mut code).expect("stdin error");
        match pairing.send_code(&code) {
            Err(Error::Thp(ThpError::InvalidCode)) => println!("The code has 6 digits."),
            result => break result?,
        }
    }
    let credential = trezor.request_credential(false)?;

    let mut credentials = load_credentials();
    // Replace the credential that the device no longer accepts.
    credentials.retain(|c| c.trezor_static_pubkey != credential.trezor_static_pubkey);
    credentials.push(credential);
    save_credentials(&credentials).expect("Failed to save credentials");
    println!("Paired, credential stored in {CREDENTIALS_FILE}.");
    Ok(())
}

/// Ask for the PIN, encoded using the matrix shown on the device. An empty PIN cancels.
fn read_pin(request_type: PinMatrixRequestType) -> Option<String> {
    println!("Enter PIN ({request_type:?}) using the matrix shown on your Trezor:");
    let mut pin = String::new();
    io::stdin().read_line(&mut pin).expect("stdin error");
    let pin = pin.trim();
    (!pin.is_empty()).then(|| pin.to_owned())
}

fn load_credentials() -> Vec<PairingCredential> {
    let Ok(contents) = fs::read_to_string(CREDENTIALS_FILE) else {
        return Vec::new();
    };
    contents
        .lines()
        .filter_map(|line| {
            let mut parts = line.split_whitespace().map(|p| hex::decode(p).ok());
            Some(PairingCredential {
                trezor_static_pubkey: parts.next()??.try_into().ok()?,
                host_static_privkey: parts.next()??.try_into().ok()?,
                credential: parts.next()??,
            })
        })
        .collect()
}

fn save_credentials(credentials: &[PairingCredential]) -> io::Result<()> {
    let contents: String = credentials
        .iter()
        .map(|c| {
            format!(
                "{} {} {}\n",
                hex::encode(c.trezor_static_pubkey),
                hex::encode(c.host_static_privkey),
                hex::encode(&c.credential)
            )
        })
        .collect();
    let mut options = fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    // The file contains private keys, only the user may read it.
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let mut file = options.open(CREDENTIALS_FILE)?;
    #[cfg(unix)]
    file.set_permissions(std::os::unix::fs::PermissionsExt::from_mode(0o600))?;
    file.write_all(contents.as_bytes())
}
