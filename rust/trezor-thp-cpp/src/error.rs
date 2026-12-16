//! Errors thrown as `rust::Error`, the message is their [`Display`](fmt::Display).

use std::fmt;

use trezor_thp::channel::blocking;

/// Error of the C++ [`Link`](crate::ffi::Link).
#[derive(Debug)]
pub(crate) enum LinkError {
    /// Exception thrown by the link.
    Exception(cxx::Exception),
    /// `read_packet()` returned a length larger than the buffer.
    InvalidLength(usize),
}

impl fmt::Display for LinkError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Exception(e) => f.write_str(e.what()),
            Self::InvalidLength(len) => write!(f, "read_packet() returned invalid length {len}"),
        }
    }
}

impl std::error::Error for LinkError {}

#[derive(Debug)]
pub(crate) enum Error {
    /// Error of the channel.
    Channel(blocking::Error<LinkError>),
    /// Error of the code entry pairing.
    Thp(trezor_thp::Error),
    /// A null pointer was passed.
    NullPointer(&'static str),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Channel(e) => fmt::Display::fmt(e, f),
            Self::Thp(e) => write!(f, "THP error: {e}"),
            Self::NullPointer(name) => write!(f, "{name} is null"),
        }
    }
}

impl std::error::Error for Error {}

impl From<blocking::Error<LinkError>> for Error {
    fn from(error: blocking::Error<LinkError>) -> Self {
        Self::Channel(error)
    }
}

impl From<trezor_thp::Error> for Error {
    fn from(error: trezor_thp::Error) -> Self {
        Self::Thp(error)
    }
}
