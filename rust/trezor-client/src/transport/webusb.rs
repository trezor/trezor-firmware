use crate::{
    transport::{
        error::Error,
        protocol::{Link, Protocol, ProtocolV1},
        AvailableDeviceTransport, ProtoMessage, Transport,
    },
    AvailableDevice, Config,
};
use rusb::*;
use std::{fmt, result::Result, time::Duration};
use tracing::warn;

// A collection of constants related to the WebUsb protocol.
mod constants {
    /// USB vendor and product ID of devices running firmware.
    pub(crate) const DEV_TREZOR: (u16, u16) = (0x1209, 0x53C1);
    /// USB vendor and product ID of devices in bootloader mode.
    pub(crate) const DEV_TREZOR_BOOTLOADER: (u16, u16) = (0x1209, 0x53C0);

    pub(crate) const CONFIG_ID: u8 = 0;
    pub(crate) const INTERFACE_DESCRIPTOR: u8 = 0;
    pub(crate) const LIBUSB_CLASS_VENDOR_SPEC: u8 = 0xff;

    pub(crate) const INTERFACE: u8 = 0;
    pub(crate) const INTERFACE_DEBUG: u8 = 1;
    pub(crate) const ENDPOINT: u8 = 1;
    pub(crate) const ENDPOINT_DEBUG: u8 = 2;
    pub(crate) const READ_ENDPOINT_MASK: u8 = 0x80;
}

/// The chunk size for the serial protocol.
const CHUNK_SIZE: usize = 64;

const WRITE_TIMEOUT: Duration = Duration::from_millis(300);

/// An available transport for connecting with a device.
#[derive(Clone, Debug)]
pub struct AvailableWebUsbTransport {
    pub bus: u8,
    pub address: u8,
    /// The device is in bootloader mode.
    pub bootloader: bool,
}

/// USB vendor and product ID of a device.
fn usb_id(dev: &Device<GlobalContext>) -> Result<(u16, u16), Error> {
    let desc = dev.device_descriptor()?;
    Ok((desc.vendor_id(), desc.product_id()))
}

impl fmt::Display for AvailableWebUsbTransport {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "WebUSB ({}:{})", self.bus, self.address)
    }
}

/// An actual serial USB link to a device over which bytes can be sent.
pub struct WebUsbLink {
    handle: DeviceHandle<GlobalContext>,
    endpoint: u8,
}

impl Link for WebUsbLink {
    fn write_chunk(&mut self, chunk: Vec<u8>) -> Result<(), Error> {
        debug_assert_eq!(CHUNK_SIZE, chunk.len());
        loop {
            match self.handle.write_interrupt(self.endpoint, &chunk, WRITE_TIMEOUT) {
                Ok(_) => return Ok(()),
                Err(rusb::Error::Timeout) => {
                    warn!("Device did not accept the chunk within {WRITE_TIMEOUT:?}, retrying.")
                }
                Err(e) => return Err(e.into()),
            }
        }
    }

    fn read_chunk(&mut self, timeout: Duration) -> Result<Option<Vec<u8>>, Error> {
        let mut chunk = vec![0; CHUNK_SIZE];
        let endpoint = constants::READ_ENDPOINT_MASK | self.endpoint;

        // Zero timeout would mean blocking indefinitely.
        let timeout = timeout.max(Duration::from_millis(1));
        match self.handle.read_interrupt(endpoint, &mut chunk, timeout) {
            Ok(n) if n == CHUNK_SIZE => Ok(Some(chunk)),
            Ok(n) => Err(Error::UnexpectedChunkSizeFromDevice(n)),
            Err(rusb::Error::Timeout) => Ok(None),
            Err(e) => Err(e.into()),
        }
    }
}

/// An implementation of the Transport interface for WebUSB devices.
pub struct WebUsbTransport {
    protocol: ProtocolV1<WebUsbLink>,
}

impl WebUsbTransport {
    pub fn find_devices() -> Result<Vec<AvailableDevice>, Error> {
        let mut devices = Vec::new();

        for dev in rusb::devices().unwrap().iter() {
            let bootloader = match usb_id(&dev)? {
                constants::DEV_TREZOR => false,
                constants::DEV_TREZOR_BOOTLOADER => true,
                _ => continue,
            };

            // Check something with interface class code like python-trezor does.
            let class_code = dev
                .config_descriptor(constants::CONFIG_ID)?
                .interfaces()
                .find(|i| i.number() == constants::INTERFACE)
                .ok_or(rusb::Error::Other)?
                .descriptors()
                .find(|d| d.setting_number() == constants::INTERFACE_DESCRIPTOR)
                .ok_or(rusb::Error::Other)?
                .class_code();
            if class_code != constants::LIBUSB_CLASS_VENDOR_SPEC {
                continue;
            }

            devices.push(AvailableDevice {
                transport: AvailableDeviceTransport::WebUsb(AvailableWebUsbTransport {
                    bus: dev.bus_number(),
                    address: dev.address(),
                    bootloader,
                }),
            });
        }
        Ok(devices)
    }

    /// Connect to a device over the WebUSB transport, using the given configuration if the
    /// device uses the Trezor Host Protocol.
    pub fn connect(device: &AvailableDevice, config: &Config) -> Result<Box<dyn Transport>, Error> {
        let link = Self::open(device, constants::INTERFACE, constants::ENDPOINT)?;
        super::protocol_transport(link, config, |link| WebUsbTransport {
            protocol: ProtocolV1 { link },
        })
    }

    /// Connect to the DebugLink of a device with debug firmware.
    pub fn connect_debuglink(device: &AvailableDevice) -> Result<Box<dyn Transport>, Error> {
        let link = Self::open(device, constants::INTERFACE_DEBUG, constants::ENDPOINT_DEBUG)?;
        Ok(Box::new(WebUsbTransport { protocol: ProtocolV1 { link } }))
    }

    fn open(device: &AvailableDevice, interface: u8, endpoint: u8) -> Result<WebUsbLink, Error> {
        let transport = match &device.transport {
            AvailableDeviceTransport::WebUsb(t) => t,
            _ => panic!("passed wrong AvailableDevice to WebUsbTransport"),
        };

        // Go over the devices again to match the desired device.
        let dev = rusb::devices()?
            .iter()
            .find(|dev| dev.bus_number() == transport.bus && dev.address() == transport.address)
            .ok_or(Error::DeviceDisconnected)?;
        // Check if there is not another device connected on this bus.
        let expected = if transport.bootloader {
            constants::DEV_TREZOR_BOOTLOADER
        } else {
            constants::DEV_TREZOR
        };
        if usb_id(&dev)? != expected {
            return Err(Error::DeviceDisconnected);
        }
        let handle = dev.open()?;
        handle.claim_interface(interface)?;

        Ok(WebUsbLink { handle, endpoint })
    }
}

impl super::Transport for WebUsbTransport {
    fn session_begin(&mut self) -> Result<(), Error> {
        self.protocol.session_begin()
    }
    fn session_end(&mut self) -> Result<(), Error> {
        self.protocol.session_end()
    }

    fn write_message(&mut self, message: ProtoMessage) -> Result<(), Error> {
        self.protocol.write(message)
    }
    fn read_message(&mut self) -> Result<ProtoMessage, Error> {
        self.protocol.read()
    }
}
