use super::{error::Error, AvailableDeviceTransport, BoxedLink, Link};
use crate::AvailableDevice;
use std::{fmt, io::ErrorKind, net::UdpSocket, result::Result, time::Duration};

/// Address of the emulator, unless configured otherwise.
const DEFAULT_HOST: &str = "127.0.0.1";
const DEFAULT_PORT: u16 = 21324;
const LOCAL_LISTENER: &str = "127.0.0.1:0";

/// How long to wait for the emulator to respond to a ping.
const PING_TIMEOUT: Duration = Duration::from_secs(1);

/// The chunk size for the serial protocol.
const CHUNK_SIZE: usize = 64;

const WRITE_TIMEOUT: Option<Duration> = Some(Duration::from_secs(1));

/// An available transport for connecting with a device.
#[derive(Clone, Debug)]
pub struct AvailableUdpTransport {
    pub host: String,
    pub port: u16,
}

/// The path of the device, e.g. `udp:127.0.0.1:21324`, see [`crate::AvailableDevice::path`].
impl fmt::Display for AvailableUdpTransport {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "udp:{}:{}", self.host, self.port)
    }
}

/// A link to the emulator over which chunks can be sent.
struct UdpLink {
    socket: UdpSocket,
}

impl Link for UdpLink {
    fn write_chunk(&mut self, chunk: Vec<u8>) -> Result<(), Error> {
        debug_assert_eq!(CHUNK_SIZE, chunk.len());
        self.socket.set_write_timeout(WRITE_TIMEOUT)?;
        if let Err(e) = self.socket.send(&chunk) {
            return Err(e.into());
        }
        Ok(())
    }

    fn read_chunk(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, Error> {
        let mut chunk = vec![0; CHUNK_SIZE];
        // Zero timeout is not allowed and would mean blocking indefinitely.
        self.socket.set_read_timeout(Some(timeout.max(Duration::from_millis(1))))?;

        match self.socket.recv(&mut chunk) {
            Ok(n) if n == CHUNK_SIZE => Ok(Some(chunk)),
            Ok(n) => Err(Error::UnexpectedChunkSizeFromDevice(n)),
            Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => Ok(None),
            Err(e) => Err(e.into()),
        }
    }
}

impl UdpLink {
    fn open(host: &str, port: u16) -> Result<UdpLink, Error> {
        let socket = UdpSocket::bind(LOCAL_LISTENER)?;
        socket.connect((host, port))?;
        Ok(Self { socket })
    }

    /// Check whether the emulator responds to a ping.
    fn ping(&self) -> Result<bool, Error> {
        let mut resp = [0; CHUNK_SIZE];
        self.socket.set_read_timeout(Some(PING_TIMEOUT))?;
        self.socket.send(b"PINGPING")?;
        match self.socket.recv(&mut resp) {
            Ok(size) => Ok(&resp[..size] == b"PONGPONG"),
            Err(e)
                if matches!(
                    e.kind(),
                    ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::ConnectionRefused
                ) =>
            {
                Ok(false)
            }
            Err(e) => Err(e.into()),
        }
    }
}

/// The path of the emulator at the default address, see [`crate::AvailableDevice::path`].
pub(crate) fn default_path() -> String {
    AvailableUdpTransport { host: DEFAULT_HOST.to_owned(), port: DEFAULT_PORT }.to_string()
}

/// Find the emulator listening at `address` (`host` or `host:port`), or at the default address if
/// `None`.
pub fn find_devices(address: Option<&str>) -> Result<Vec<AvailableDevice>, Error> {
    let (host, port) = parse_address(address)?;
    if !UdpLink::open(&host, port)?.ping()? {
        return Ok(Vec::new());
    }
    let transport = AvailableUdpTransport { host, port };
    Ok(vec![AvailableDevice { transport: AvailableDeviceTransport::Udp(transport) }])
}

fn parse_address(address: Option<&str>) -> Result<(String, u16), Error> {
    let Some(address) = address else {
        return Ok((DEFAULT_HOST.to_owned(), DEFAULT_PORT));
    };
    match address.split_once(':') {
        None => Ok((address.to_owned(), DEFAULT_PORT)),
        Some((host, port)) => {
            let port = port.parse().map_err(|_| Error::DeviceNotFound)?;
            Ok((host.to_owned(), port))
        }
    }
}

/// Open a link to the emulator.
pub(crate) fn open_link(transport: &AvailableUdpTransport) -> Result<BoxedLink, Error> {
    Ok(Box::new(UdpLink::open(&transport.host, transport.port)?))
}

/// Open a link to the DebugLink of the emulator, which listens on the next port.
pub(crate) fn open_debuglink(transport: &AvailableUdpTransport) -> Result<BoxedLink, Error> {
    let port = transport.port.checked_add(1).ok_or(Error::DeviceNotFound)?;
    Ok(Box::new(UdpLink::open(&transport.host, port)?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_address() {
        let address = |a| parse_address(a).ok();
        assert_eq!(address(None), Some(("127.0.0.1".to_owned(), 21324)));
        assert_eq!(address(Some("localhost")), Some(("localhost".to_owned(), 21324)));
        assert_eq!(address(Some("10.0.0.1:31024")), Some(("10.0.0.1".to_owned(), 31024)));
        assert_eq!(address(Some("10.0.0.1:x")), None);
    }
}
