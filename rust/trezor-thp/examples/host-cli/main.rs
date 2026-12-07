mod client;
mod pb;

use std::{env, io, net::SocketAddr, str::FromStr};

use protobuf::Message;

use trezor_thp::{
    Backend, ChannelIO,
    channel::blocking,
    credential::RandomKeyStore,
    pairing::code_entry::{self, CodeEntry, CodeEntryBackend},
};

use client::{Client, UdpLink};
use pb::{
    messages::MessageType::*, messages_common::*, messages_management::*,
    messages_thp::ThpMessageType::*, messages_thp::*,
};

struct RustCrypto;

impl Backend for RustCrypto {
    type DH = trezor_noise_rust_crypto::X25519;
    type Cipher = trezor_noise_rust_crypto::Aes256Gcm;
    type Hash = trezor_noise_rust_crypto::Sha256;

    fn random_bytes(dest: &mut [u8]) {
        getrandom::fill(dest).unwrap();
    }
}

impl CodeEntryBackend for RustCrypto {
    type Sha512 = trezor_noise_rust_crypto::Sha512;

    fn elligator2(input: &[u8; 32]) -> [u8; 32] {
        code_entry::elligator2(input)
    }
}

/// Protocol version from `ThpDeviceProperties`, see `blocking::Config::protocol_version`.
fn protocol_version(device_properties: &[u8]) -> Option<(u8, u8)> {
    let device_properties = ThpDeviceProperties::parse_from_bytes(device_properties).ok()?;
    let major = device_properties.protocol_version_major().try_into().ok()?;
    let minor = device_properties.protocol_version_minor().try_into().ok()?;
    Some((major, minor))
}

/// Allocate a channel and perform the handshake.
fn open_channel(emu_addr: SocketAddr) -> (Client<RustCrypto>, ThpDeviceProperties) {
    let link = UdpLink::open(emu_addr).unwrap();
    let config = blocking::Config {
        try_to_unlock: false,
        protocol_version,
        ..Default::default()
    };
    let opening =
        blocking::allocate::<RustCrypto, _, _>(link, RandomKeyStore::<RustCrypto>::new(), config)
            .unwrap();
    let device_properties =
        ThpDeviceProperties::parse_from_bytes(opening.device_properties()).unwrap();
    log::debug!("Device properties: {:?}.", device_properties);
    let channel = opening.handshake().unwrap();
    println!("Opened channel {:04x}.", channel.channel().channel_id());
    (Client { channel }, device_properties)
}

fn do_pairing(
    client: &mut Client<RustCrypto>,
    device_properties: &ThpDeviceProperties,
    code_entry: bool,
) {
    let mut pairing_methods = Vec::new();
    for p in &device_properties.pairing_methods {
        if let Ok(method) = p.enum_value() {
            pairing_methods.push(method);
        }
    }

    if !code_entry && pairing_methods.contains(&ThpPairingMethod::SkipPairing) {
        do_pairing_skip(client)
    } else if pairing_methods.contains(&ThpPairingMethod::CodeEntry) {
        do_pairing_code_entry(client)
    } else if code_entry {
        panic!("Device does not support CodeEntry.");
    } else {
        panic!("Device does not support SkipPairing or CodeEntry.");
    }
    client.channel.channel_mut().end_pairing();
}

fn do_pairing_request(client: &mut Client<RustCrypto>) {
    let mut pairing_request = ThpPairingRequest::new();
    pairing_request.set_host_name("localhost".into());
    pairing_request.set_app_name("trezor-thp/examples".into());

    client.call_pb::<ThpPairingRequestApproved, _>(
        ThpMessageType_ThpPairingRequest,
        pairing_request,
        ThpMessageType_ThpPairingRequestApproved,
    );
}

fn do_pairing_skip(client: &mut Client<RustCrypto>) {
    do_pairing_request(client);

    let mut select_method = ThpSelectMethod::new();
    select_method.set_selected_pairing_method(ThpPairingMethod::SkipPairing);
    client.call_pb::<ThpEndResponse, _>(
        ThpMessageType_ThpSelectMethod,
        select_method,
        ThpMessageType_ThpEndResponse,
    );
}

fn do_pairing_code_entry(client: &mut Client<RustCrypto>) {
    do_pairing_request(client);

    let mut select_method = ThpSelectMethod::new();
    select_method.set_selected_pairing_method(ThpPairingMethod::CodeEntry);
    let commitment = client.call_pb::<ThpCodeEntryCommitment, _>(
        ThpMessageType_ThpSelectMethod,
        select_method,
        ThpMessageType_ThpCodeEntryCommitment,
    );

    let handshake_hash = *client.channel.channel().handshake_hash();
    let mut code_entry =
        CodeEntry::<RustCrypto>::new(&handshake_hash, commitment.commitment()).unwrap();
    let mut challenge = ThpCodeEntryChallenge::new();
    challenge.set_challenge(code_entry.challenge().to_vec());
    let cpace_trezor = client.call_pb::<ThpCodeEntryCpaceTrezor, _>(
        ThpMessageType_ThpCodeEntryChallenge,
        challenge,
        ThpMessageType_ThpCodeEntryCpaceTrezor,
    );
    code_entry
        .set_cpace_trezor_public_key(cpace_trezor.cpace_trezor_public_key())
        .unwrap();

    let code = loop {
        println!("ENTER THE CODE SHOWN ON YOUR TREZOR:");
        let mut line = String::new();
        if io::stdin().read_line(&mut line).unwrap() == 0 {
            panic!("No code entered.");
        }
        match code_entry::parse_code(&line) {
            Some(code) => break code,
            None => println!("The code has 6 digits."),
        }
    };
    let host_tag = code_entry.cpace_host_tag(code).unwrap();
    let mut cpace_host_tag = ThpCodeEntryCpaceHostTag::new();
    cpace_host_tag.set_cpace_host_public_key(host_tag.cpace_host_public_key.to_vec());
    cpace_host_tag.set_tag(host_tag.tag.to_vec());
    let secret = client.call_pb::<ThpCodeEntrySecret, _>(
        ThpMessageType_ThpCodeEntryCpaceHostTag,
        cpace_host_tag,
        ThpMessageType_ThpCodeEntrySecret,
    );
    code_entry
        .verify_secret(secret.secret())
        .expect("Pairing verification failed.");

    client.call_pb::<ThpEndResponse, _>(
        ThpMessageType_ThpEndRequest,
        ThpEndRequest::new(),
        ThpMessageType_ThpEndResponse,
    );
}

fn do_ping(client: &mut Client<RustCrypto>) {
    let mut ping = Ping::new();
    ping.set_message("trezor-thp/examples".into());
    ping.set_button_protection(true);
    let success = client.call_pb::<Success, _>(MessageType_Ping, ping, MessageType_Success);
    println!("{}({})", Success::NAME, success);
}

/// Usage: host-cli [PORT] [--code-entry]
fn parse_args() -> (SocketAddr, bool) {
    let mut port = 21324;
    let mut code_entry = false;
    for arg in env::args().skip(1) {
        if arg == "--code-entry" {
            code_entry = true;
        } else {
            port = u16::from_str(&arg).expect("UDP port number");
        }
    }
    (SocketAddr::from(([127, 0, 0, 1], port)), code_entry)
}

pub fn main() -> std::io::Result<()> {
    env_logger::init_from_env(env_logger::Env::default().filter_or("RUST_LOG", "info"));

    let (emu_addr, code_entry) = parse_args();
    let (mut client, device_properties) = open_channel(emu_addr);
    do_pairing(&mut client, &device_properties, code_entry);
    do_ping(&mut client);
    Ok(())
}
