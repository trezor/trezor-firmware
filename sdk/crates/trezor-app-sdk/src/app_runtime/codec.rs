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

/// Decodes a message body into `T`.
///
/// The app implements it on a codec type of its own, usually once for every
/// message of its serializer, such as
/// `impl<T: prost::Message + Default> WireDecode<T> for ProstCodec`.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Error, Result, WireDecode};
///
/// /// The app's codec; this one reads one-byte messages.
/// struct Codec;
///
/// struct GetAddress {
///     index: u8,
/// }
///
/// impl WireDecode<GetAddress> for Codec {
///     fn decode(data: &[u8]) -> Result<GetAddress> {
///         let index = *data.first().ok_or(Error::InvalidMessage)?;
///         Ok(GetAddress { index })
///     }
/// }
/// # assert_eq!(<Codec as WireDecode<GetAddress>>::decode(&[3])?.index, 3);
/// # Ok::<(), Error>(())
/// ```
pub trait WireDecode<T> {
    /// Decodes `data` into a `T`.
    fn decode(data: &[u8]) -> Result<T>;
}

/// Encodes `T` into a message body; the counterpart of [`WireDecode`].
///
/// # Example
///
/// ```
/// use trezor_app_sdk::WireEncode;
///
/// /// The app's codec; this one writes one-byte messages.
/// struct Codec;
///
/// struct Index(u8);
///
/// impl WireEncode<Index> for Codec {
///     fn encode(index: &Index) -> Vec<u8> {
///         vec![index.0]
///     }
/// }
/// # assert_eq!(<Codec as WireEncode<Index>>::encode(&Index(3)), [3]);
/// ```
pub trait WireEncode<T> {
    /// Encodes `val` into a message body.
    fn encode(val: &T) -> Vec<u8>;
}

/// A request to the host, with its id and the type and id of its answer, for
/// [`wire_request`]. Implement it with [`wire_request_type!`](crate::wire_request_type).
pub trait WireRequest {
    /// The type the host answers this request with.
    type Response;
    /// The wire message id of this request.
    const ID: u16;
    /// The wire message id the host answers with.
    const RESPONSE_ID: u16;
}

/// Sends `req` to the host with `Codec` and decodes the answer.
///
/// # Errors
///
/// [`Error::InvalidMessage`] if the host answers with another message.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Result, wire_request, wire_request_type};
/// # use trezor_app_sdk::{WireDecode, WireEncode};
/// # struct Codec;
/// # impl WireEncode<GetFee> for Codec {
/// #     fn encode(_: &GetFee) -> Vec<u8> { Vec::new() }
/// # }
/// # impl WireDecode<Fee> for Codec {
/// #     fn decode(data: &[u8]) -> Result<Fee> { Ok(Fee(data.len() as u64)) }
/// # }
///
/// struct GetFee;
/// struct Fee(u64);
///
/// // the host answers `GetFee` (id 10) with `Fee` (id 11)
/// wire_request_type!(GetFee => Fee, 10, 11);
///
/// fn fee() -> Result<u64> {
///     let Fee(fee) = wire_request::<Codec, _>(&GetFee)?;
///     Ok(fee)
/// }
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(fee().is_err());
/// ```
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

/// Defines `fn $handler_name(request: &[u8]) -> Result<()>`: decodes the
/// request as `$request_type` with `$codec`, calls `$handler_fn` and sends its
/// answer to the host as `$response_msg`.
///
/// A decoding or handler error goes to the host through
/// [`Error::send_to_host`](crate::Error::send_to_host), so the app can serve
/// the next request. The function returns only a stop and a failed send.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::{Result, wire_handler};
/// # use trezor_app_sdk::{Error, WireDecode, WireEncode};
/// # struct Codec;
/// # struct GetAddress { index: u8 }
/// # struct Address(String);
/// # impl WireDecode<GetAddress> for Codec {
/// #     fn decode(data: &[u8]) -> Result<GetAddress> {
/// #         Ok(GetAddress { index: *data.first().ok_or(Error::InvalidMessage)? })
/// #     }
/// # }
/// # impl WireEncode<Address> for Codec {
/// #     fn encode(address: &Address) -> Vec<u8> { address.0.as_bytes().to_vec() }
/// # }
///
/// const MSG_ADDRESS: u16 = 2;
///
/// fn get_address(request: GetAddress) -> Result<Address> {
///     Ok(Address(format!("address #{}", request.index)))
/// }
///
/// wire_handler!(handle_get_address, Codec, GetAddress, MSG_ADDRESS, get_address);
/// # trezor_app_sdk::mock::sdk_init();
/// # assert!(handle_get_address(&[1]).is_err());
/// ```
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

/// Implements [`WireRequest`](crate::WireRequest): `$req` is sent with id
/// `$id` and answered by `$resp` with id `$response_id`. See
/// [`wire_request`](crate::wire_request) for an example.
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
