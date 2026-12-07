mod client;
mod pb;

use std::{env, net::SocketAddr, str::FromStr};

use protobuf::Message;

use trezor_thp::{Backend, ChannelIO, channel::blocking, credential::RandomKeyStore};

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

fn do_pairing(client: &mut Client<RustCrypto>, device_properties: &ThpDeviceProperties) {
    let mut pairing_methods = Vec::new();
    for p in &device_properties.pairing_methods {
        if let Ok(method) = p.enum_value() {
            pairing_methods.push(method);
        }
    }

    if pairing_methods.contains(&ThpPairingMethod::SkipPairing) {
        do_pairing_skip(client)
    } else {
        log::error!("Device does not support SkipPairing.");
        panic!();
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

fn do_ping(client: &mut Client<RustCrypto>) {
    let mut ping = Ping::new();
    ping.set_message("trezor-thp/examples".into());
    ping.set_button_protection(true);
    let success = client.call_pb::<Success, _>(MessageType_Ping, ping, MessageType_Success);
    println!("{}({})", Success::NAME, success);
}

fn get_address() -> SocketAddr {
    let port_str = env::args().nth(1).unwrap_or("21324".to_string());
    let port = u16::from_str(&port_str).expect("UDP port number");
    SocketAddr::from(([127, 0, 0, 1], port))
}

pub fn main() -> std::io::Result<()> {
    env_logger::init_from_env(env_logger::Env::default().filter_or("RUST_LOG", "info"));

    let (mut client, device_properties) = open_channel(get_address());
    do_pairing(&mut client, &device_properties);
    do_ping(&mut client);
    Ok(())
}
