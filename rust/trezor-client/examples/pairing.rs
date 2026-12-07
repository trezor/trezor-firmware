//! Pair with a device that uses the Trezor Host Protocol and store the pairing credential, so that
//! the next run connects without pairing.
//!
//! Usage: `cargo run --example pairing [CREDENTIALS_FILE]`
//!
//! The credentials file contains the host's private keys, keep it secret.

use std::{
    fs,
    io::{self, Write},
    path::PathBuf,
};

use trezor_client::{Config, Error, PairingCredential, ProtocolVersion, ThpError};

/// Load the credentials, one per line: the Trezor's public key, the host's private key and the
/// credential, in hex. A missing file means no credentials.
fn load_credentials(path: &PathBuf) -> io::Result<Vec<PairingCredential>> {
    let contents = match fs::read_to_string(path) {
        Ok(contents) => contents,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(e),
    };
    contents
        .lines()
        .enumerate()
        .filter(|(_, line)| !line.trim().is_empty())
        .map(|(i, line)| {
            parse_credential(line).ok_or_else(|| {
                io::Error::new(io::ErrorKind::InvalidData, format!("invalid line {}", i + 1))
            })
        })
        .collect()
}

fn parse_credential(line: &str) -> Option<PairingCredential> {
    let mut parts = line.split_whitespace().map(|p| hex::decode(p).ok());
    Some(PairingCredential {
        trezor_static_pubkey: parts.next()??.try_into().ok()?,
        host_static_privkey: parts.next()??.try_into().ok()?,
        credential: parts.next()??,
    })
}

fn save_credentials(path: &PathBuf, credentials: &[PairingCredential]) -> io::Result<()> {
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
    let mut file = options.open(path)?;
    #[cfg(unix)]
    file.set_permissions(std::os::unix::fs::PermissionsExt::from_mode(0o600))?;
    file.write_all(contents.as_bytes())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt().with_max_level(tracing::Level::INFO).init();

    let path = PathBuf::from(std::env::args().nth(1).unwrap_or("thp-credentials.txt".to_owned()));
    // Don't overwrite a file that cannot be read after pairing.
    let credentials = load_credentials(&path)
        .map_err(|e| format!("cannot load credentials from {}: {e}", path.display()))?;
    let mut config = Config { credentials, ..Config::new("trezor-client example") };

    let device = trezor_client::find_devices(false).pop().expect("No device found");
    let mut trezor = device.connect(&config)?;
    if trezor.protocol_version() != ProtocolVersion::Thp {
        println!("The device does not use the Trezor Host Protocol, no pairing needed.");
        return Ok(());
    }

    if trezor.needs_pairing() {
        println!("Please confirm pairing on your Trezor.");
        let mut pairing = trezor.pair_code_entry()?;
        loop {
            println!("Enter the code shown on your Trezor:");
            let mut code = String::new();
            if io::stdin().read_line(&mut code)? == 0 {
                return Err("no code entered".into());
            }
            match pairing.send_code(&code) {
                Err(Error::Thp(ThpError::InvalidCode)) => println!("The code has 6 digits."),
                result => break result?,
            }
        }
        let credential = trezor.request_credential(false)?;
        // Replace the credential that the device no longer accepts.
        config.credentials.retain(|c| c.trezor_static_pubkey != credential.trezor_static_pubkey);
        config.credentials.push(credential);
        save_credentials(&path, &config.credentials).expect("Failed to save credentials");
        println!("Paired, credential stored in {}.", path.display());
    } else {
        println!("Already paired. You may need to confirm the connection on your Trezor.");
    }

    let features = trezor.features()?;
    println!("Connected to {} ({}).", features.model(), features.label());
    Ok(())
}
