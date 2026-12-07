//! Talking to the host through Core: receive, send, call and error. The
//! message encoding on top lives in [`crate::app_runtime::codec`].

use crate::app_runtime::get_wire_or_die;
use crate::traits::wire::{FailureKind, WireV1Dyn as _};
use crate::util::Timeout;
use crate::{IntoAppResult, Result, ResultExt, debug};

/// Waits for the next message from the host and returns its id and bytes.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Error, Result, wire_receive};
///
/// const MSG_PING: u16 = 1;
///
/// fn receive_ping() -> Result<Vec<u8>> {
///     let (id, data) = wire_receive()?;
///     if id != MSG_PING {
///         return Err(Error::InvalidMessage);
///     }
///     Ok(data.as_ref().to_vec())
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(matches!(receive_ping(), Err(Error::ServiceError)));
/// ```
pub fn wire_receive() -> Result<(u16, impl AsRef<[u8]>)> {
    debug!("Waiting for wire message");
    let message = get_wire_or_die()
        .wire_receive(Timeout::max().as_ms())
        .into_app_result()
        .c()?;
    debug!("Received wire message: id={}", message.id);

    Ok((message.id, message.data))
}

/// Sends a message to the host: the answer to its request. To ask the host
/// something mid-flow, use [`wire_call`].
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Result, wire_send};
///
/// const MSG_PONG: u16 = 2;
///
/// fn pong(data: &[u8]) -> Result<()> {
///     wire_send(MSG_PONG, data)
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(pong(b"hi").is_err());
/// ```
pub fn wire_send(id: u16, bytes: &[u8]) -> Result<()> {
    get_wire_or_die()
        .wire_send(id, bytes.into())
        .into_app_result()
        .c()
}

/// Sends a failure of `kind` with `message` to the host. For an
/// [`Error`](crate::Error), use [`Error::send_to_host`](crate::Error::send_to_host).
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{FailureKind, Result, wire_error};
///
/// fn reject_path() -> Result<()> {
///     wire_error(FailureKind::DataError, "forbidden key path")
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(reject_path().is_err());
/// ```
pub fn wire_error(kind: FailureKind, message: &str) -> Result<()> {
    get_wire_or_die()
        .wire_error(kind, message.into())
        .into_app_result()
        .c()
}

/// Sends a request to the host and returns its answer's id and bytes.
///
/// [`wire_request`](crate::wire_request) also encodes the request and decodes
/// the answer. Use `wire_call` when the answer can be one of several
/// messages, and dispatch on its id.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Error, Result, wire_call};
///
/// const MSG_TX_REQUEST: u16 = 10;
/// const MSG_TX_INPUT: u16 = 11;
/// const MSG_TX_OUTPUT: u16 = 12;
///
/// fn next_item(index: u32) -> Result<()> {
///     let (id, data) = wire_call(MSG_TX_REQUEST, &index.to_le_bytes())?;
///     match id {
///         MSG_TX_INPUT => { /* decode an input from `data` */ }
///         MSG_TX_OUTPUT => { /* decode an output */ }
///         _ => return Err(Error::InvalidMessage),
///     }
///     Ok(())
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(next_item(0).is_err());
/// ```
pub fn wire_call(id: u16, req_bytes: &[u8]) -> Result<(u16, impl AsRef<[u8]> + use<>)> {
    wire_send(id, req_bytes)?;
    wire_receive()
}
