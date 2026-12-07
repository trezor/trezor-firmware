use std::io::{self, ErrorKind};
use std::net::{SocketAddr, UdpSocket};
use std::time::Duration;

use trezor_thp::{
    Backend,
    channel::blocking::{self, BlockingChannel},
};

use protobuf::{Enum, Message};

const PACKET_LEN: usize = 64;

const MESSAGE_TYPE_BUTTONREQUEST: u16 = 26;
const MESSAGE_TYPE_BUTTONACK: u16 = 27;

/// UDP connection to the emulator.
pub struct UdpLink {
    socket: UdpSocket,
}

impl UdpLink {
    pub fn open(emu_addr: SocketAddr) -> io::Result<Self> {
        let socket = UdpSocket::bind("127.0.0.1:0")?;
        socket.connect(emu_addr)?;
        Ok(Self { socket })
    }
}

impl blocking::Link for UdpLink {
    type Error = io::Error;

    fn write_packet(&mut self, packet: &[u8]) -> io::Result<()> {
        log::trace!("> {}", hex::encode(packet));
        self.socket.send(packet).map(|_| ())
    }

    fn read_packet(&mut self, timeout: Duration) -> io::Result<Option<Vec<u8>>> {
        // Zero timeout is not allowed.
        self.socket
            .set_read_timeout(Some(timeout.max(Duration::from_millis(1))))?;
        let mut packet = vec![0u8; PACKET_LEN];
        match self.socket.recv(&mut packet) {
            Ok(len) => {
                packet.truncate(len);
                log::trace!("< {}", hex::encode(&packet));
                Ok(Some(packet))
            }
            Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => Ok(None),
            Err(e) => Err(e),
        }
    }
}

pub struct Client<B: Backend> {
    pub channel: BlockingChannel<UdpLink, B>,
}

impl<B: Backend> Client<B> {
    pub fn call(&mut self, message_type: u16, message: &[u8]) -> (u16, Vec<u8>) {
        let session_id = 0;
        log::debug!("write message_type={} len={}", message_type, message.len());
        self.channel
            .write(session_id, message_type, message)
            .unwrap();
        let (sid, message_type, message) = self.channel.read().unwrap();
        log::debug!("read  message_type={} len={}", message_type, message.len());
        assert_eq!(sid, session_id);
        (message_type, message)
    }

    pub fn call_pb<T: Message, E: Enum>(
        &mut self,
        message_type: E,
        message: impl Message,
        expected_reply_type: E,
    ) -> T {
        log::debug!("write {:?}", message_type);
        let message_type: u16 = message_type.value().try_into().unwrap();
        let (mut reply_type, mut reply) =
            self.call(message_type, &message.write_to_bytes().unwrap());
        while reply_type == MESSAGE_TYPE_BUTTONREQUEST {
            println!("PLEASE CONFIRM ON YOUR TREZOR");
            (reply_type, reply) = self.call(MESSAGE_TYPE_BUTTONACK, &[]);
        }
        let reply_type = E::from_i32(reply_type.into())
            .unwrap_or_else(|| panic!("Unexpected message type {reply_type}."));
        log::debug!("read  {:?}", reply_type);
        assert_eq!(reply_type, expected_reply_type);
        T::parse_from_bytes(&reply).unwrap()
    }
}
