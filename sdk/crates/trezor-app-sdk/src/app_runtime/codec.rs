// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

//! Serializer-agnostic message encoding on top of the [`crate::wire`]
//! transport: [`WireDecode`]/[`WireEncode`], [`wire_request`] and the
//! `wire_handler!`/`wire_request_type!` macros.
//!
//! This module has no dependency on any particular message encoding (e.g.
//! prost). Apps select their serializer by implementing [`WireDecode`] and
//! [`WireEncode`] for a codec marker type of their own, and declare each
//! request's response type and wire id once via the `wire_request_type!`
//! macro instead of repeating both at every call site.

use alloc::vec::Vec;

use crate::wire::wire_call;
use crate::{Error, Result};

/// Decodes a wire message body into `T` using the implementing codec.
pub trait WireDecode<T> {
    /// Decodes `data` into a `T`.
    fn decode(data: &[u8]) -> Result<T>;
}

/// Encodes `T` into a wire message body using the implementing codec.
pub trait WireEncode<T> {
    /// Encodes `val` into a message body.
    fn encode(val: &T) -> Vec<u8>;
}

/// Associates a request type with its response type and wire id.
///
/// Implemented once per request type via the `wire_request_type!` macro, so
/// [`wire_request`] call sites don't need to repeat the response type
/// annotation and the message id in lockstep — a common source of copy-paste
/// mismatches when they're passed as two independent arguments/annotations.
pub trait WireRequest {
    /// The type the host answers this request with.
    type Response;
    /// The wire message id of this request.
    const ID: u16;
    /// The wire message id the host answers with.
    const RESPONSE_ID: u16;
}

/// Sends `req` to the host using `Codec` and decodes the response.
///
/// `Req`'s response type and wire id come from its [`WireRequest`] impl
/// rather than being repeated at the call site.
pub fn wire_request<Codec, Req>(req: &Req) -> Result<Req::Response>
where
    Req: WireRequest,
    Codec: WireEncode<Req> + WireDecode<Req::Response>,
{
    let req_bytes = Codec::encode(req);
    let (id, resp_bytes) = wire_call(Req::ID, &req_bytes)?;
    decode_response::<Codec, Req>(id, resp_bytes.as_ref())
}

/// Decodes the host's answer to `Req`. Another message id is rejected before
/// decoding, since a lenient codec (e.g. protobuf) could accept its bytes.
fn decode_response<Codec, Req>(id: u16, data: &[u8]) -> Result<Req::Response>
where
    Req: WireRequest,
    Codec: WireDecode<Req::Response>,
{
    if id != Req::RESPONSE_ID {
        crate::warn!(
            "Unexpected response id {}, expected {}",
            id,
            Req::RESPONSE_ID
        );
        return Err(Error::InvalidMessage);
    }
    Codec::decode(data)
}

/// Macro to generate handler functions.
///
/// `$codec` selects the wire serializer: a type implementing
/// [`WireDecode<$request_type>`](crate::WireDecode) and `WireEncode` for
/// whatever the handler returns. Apps own this type, so the SDK itself has
/// no dependency on any particular serializer.
#[macro_export]
macro_rules! wire_handler {
    ($handler_name:ident, $codec:ty, $request_type:ty, $response_msg:expr, $handler_fn:path) => {
        #[inline(never)]
        fn $handler_name(request_data: &[u8]) -> $crate::Result<()> {
            // a malformed request is the host's error, the app keeps running
            let decoded = <$codec as $crate::WireDecode<$request_type>>::decode(request_data);
            let request = match $crate::ResultExt::c(decoded) {
                Ok(request) => request,
                Err(e) => return $crate::Error::send_to_host(&e),
            };

            match $handler_fn(request) {
                Ok(resp) => {
                    let response_bytes = <$codec as $crate::WireEncode<_>>::encode(&resp);
                    $crate::wire_send($response_msg as u16, &response_bytes)
                }
                // a stop never reaches the host, the app's entry point exits
                Err(e) if e.is_stopped() => Err(e),
                Err(e) => $crate::Error::send_to_host(&e),
            }
        }
    };
}

/// Declares `$req`'s response type, its wire id and the response's wire id
/// for [`$crate::wire_request`], so callers don't have to repeat them at every
/// call site.
#[macro_export]
macro_rules! wire_request_type {
    ($req:ty => $resp:ty, $id:expr, $response_id:expr) => {
        impl $crate::WireRequest for $req {
            type Response = $resp;
            const ID: u16 = $id as u16;
            const RESPONSE_ID: u16 = $response_id as u16;
        }
    };
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Ping;
    wire_request_type!(Ping => u8, 1, 2);

    /// Decodes the first byte, accepting any message.
    struct FirstByte;

    impl WireDecode<u8> for FirstByte {
        fn decode(data: &[u8]) -> Result<u8> {
            data.first().copied().ok_or(Error::InvalidMessage)
        }
    }

    impl WireEncode<u8> for FirstByte {
        fn encode(val: &u8) -> Vec<u8> {
            alloc::vec![*val]
        }
    }

    fn stop(_: u8) -> Result<u8> {
        Err(Error::Stopped)
    }

    wire_handler!(handle_stop, FirstByte, u8, 5u16, stop);

    fn fail(_: u8) -> Result<u8> {
        Err(Error::DataError("bad"))
    }

    wire_handler!(handle_fail, FirstByte, u8, 5u16, fail);

    #[test]
    fn wire_handler_sends_other_errors_to_host() {
        crate::mock::sdk_init();
        // reaching the mock's `wire_error`, which fails, shows as a service error
        assert!(handle_fail(&[1]).is_err_and(|e| e.error_type() == "ServiceError"));
    }

    #[test]
    fn wire_handler_returns_stop() {
        crate::mock::sdk_init();
        // not sent to the host (the mock's `wire_error` would fail)
        assert!(handle_stop(&[1]).is_err_and(|e| e.is_stopped()));
    }

    #[test]
    fn decode_response_checks_the_id() {
        crate::mock::sdk_init();
        assert!(matches!(decode_response::<FirstByte, Ping>(2, &[7]), Ok(7)));
        assert!(matches!(
            decode_response::<FirstByte, Ping>(3, &[7]),
            Err(Error::InvalidMessage)
        ));
    }
}
