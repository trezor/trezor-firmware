//! Connecting to a device, shared by the examples.
//!
//! Like in trezorlib, the `TREZOR_PATH` environment variable selects the device, e.g.
//! `udp:127.0.0.1:21324` for the emulator.
//!
//! A device that uses the Trezor Host Protocol requires pairing before it can be used. The
//! pairing credential is stored in [`CREDENTIALS_FILE`], so that the next run connects without
//! pairing. The file contains the host's private keys, keep it secret.

// Not every example uses all of the helpers.
#![allow(dead_code)]

use std::{
    env, fs,
    io::{self, Write},
};

use trezor_client::{
    AvailableDevice, Config, Error, PairingCredential, PinMatrixRequestType, ProtocolVersion,
    Result, ThpError, Trezor,
};

const CREDENTIALS_FILE: &str = "thp-credentials.txt";

/// Devices selected by `TREZOR_PATH`, or all devices if it is not set.
pub fn find_devices() -> Vec<AvailableDevice> {
    trezor_client::find_devices_by_path(env::var("TREZOR_PATH").ok().as_deref())
}

/// Connect to the only device found by [`find_devices`], see [`connect_device`].
pub fn connect() -> Result<Trezor> {
    let mut devices = find_devices();
    match devices.len() {
        0 => Err(Error::NoDeviceFound),
        1 => connect_device(devices.remove(0)),
        _ => Err(Error::DeviceNotUnique),
    }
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
        if io::stdin().read_line(&mut code).expect("stdin error") == 0 {
            panic!("No code entered.");
        }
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

/// Load the credentials, one per line: the Trezor's public key, the host's private key and the
/// credential, in hex. A missing file means no credentials. Other errors panic, so that the file
/// is not overwritten after pairing.
fn load_credentials() -> Vec<PairingCredential> {
    let contents = match fs::read_to_string(CREDENTIALS_FILE) {
        Ok(contents) => contents,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Vec::new(),
        Err(e) => panic!("Cannot read {CREDENTIALS_FILE}: {e}"),
    };
    contents
        .lines()
        .enumerate()
        .filter(|(_, line)| !line.trim().is_empty())
        .map(|(i, line)| {
            parse_credential(line)
                .unwrap_or_else(|| panic!("Invalid line {} in {CREDENTIALS_FILE}", i + 1))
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
    let temp_file = format!("{CREDENTIALS_FILE}.tmp");
    // Remove a file left behind by a previous run. The new file is created exclusively, so that
    // an existing file or symlink, e.g. one created by another user, is never written to.
    match fs::remove_file(&temp_file) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
        _ => {}
    }
    let mut options = fs::OpenOptions::new();
    options.write(true).create_new(true);
    // The file contains private keys, only the user may read it.
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    let mut file = options.open(&temp_file)?;
    file.write_all(contents.as_bytes())?;
    file.sync_all()?;
    drop(file);
    fs::rename(&temp_file, CREDENTIALS_FILE)
}
