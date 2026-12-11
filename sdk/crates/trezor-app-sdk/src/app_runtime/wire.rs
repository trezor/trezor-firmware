// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

//! Talking to the host through Core: receive, send, call and error. The
//! message encoding on top lives in [`crate::app_runtime::codec`].

use crate::app_runtime::get_wire_or_die;
use crate::traits::wire::{FailureKind, WireV1Dyn as _};
use crate::util::Timeout;
use crate::{IntoAppResult, Result, ResultExt, debug};

/// Waits for the next message from the host and returns its id and raw bytes.
pub fn wire_receive() -> Result<(u16, impl AsRef<[u8]>)> {
    debug!("Waiting for wire message");
    let message = get_wire_or_die()
        .wire_receive(Timeout::max().as_ms())
        .into_app_result()
        .c()?;
    debug!("Received wire message: id={}", message.id);

    Ok((message.id, message.data))
}

/// Sends a message to the host. On its own this is how a flow ends; mid-flow
/// use [`wire_call`].
pub fn wire_send(id: u16, bytes: &[u8]) -> Result<()> {
    get_wire_or_die()
        .wire_send(id, bytes.into())
        .into_app_result()
        .c()
}

/// Sends a failure of `kind` with `message` to the host; for an SDK
/// [`Error`](crate::Error) use [`Error::send_to_host`](crate::Error::send_to_host).
pub fn wire_error(kind: FailureKind, message: &str) -> Result<()> {
    get_wire_or_die()
        .wire_error(kind, message.into())
        .into_app_result()
        .c()
}

/// Sends a request to the host and returns the response's message id and raw
/// bytes.
///
/// Encoding/decoding of `req`/the response is left to the caller, so this
/// primitive has no serializer dependency. Returning the id alongside the
/// bytes (rather than assuming a single fixed response type) lets a request
/// with more than one possible response dispatch on it — see e.g. Tron's
/// `request_contract`, which can get back any one of several contract
/// message types. Prefer [`wire_request`](crate::wire_request) for the common single-response
/// case; use this directly only when you need that dispatch, or need to
/// bypass [`WireRequest`](crate::WireRequest)/[`WireEncode`](crate::WireEncode)/
/// [`WireDecode`](crate::WireDecode) entirely.
pub fn wire_call(id: u16, req_bytes: &[u8]) -> Result<(u16, impl AsRef<[u8]> + use<>)> {
    wire_send(id, req_bytes)?;
    wire_receive()
}
