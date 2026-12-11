//! The Rust binding of the **wardd relay** -- for BHWI, async-hwi and any other Rust host that
//! talks to a Trezor.
//!
//! `wardd` is the local WARD service: it holds the wallet's replica (in Evolu), the WM client, and
//! the order of every sync, catch-up and flush. A binding carries messages between it and the
//! device on the session the host already holds, and nothing more -- the same contract the
//! Connect and Python bindings implement (`packages/ward-core/relay.md` in trezor-suite,
//! version 4.x, over wardd's unix socket, one JSON frame per line):
//!
//! ```text
//! client -> wardd   {id, method, params}
//! wardd  -> client  {id, deviceCall: {name, message}}    send this to the device
//! client -> wardd   {id, deviceReply: {name, message}}   what the device said, pulls included
//! wardd  -> client  {id, result} | {id, error: {code, message}}
//! ```
//!
//! Messages travel BY NAME with a JSON body, bytes as lowercase hex. A host implements
//! [`WardPipe`] on its own transport -- put this named message on the device, return what came
//! back -- and the conversation loop in [`WarddClient::call`] does the rest. The `codec` feature
//! supplies such a pipe for codec-v1 framing, encoding from the firmware's own `.proto` files.

#[cfg(feature = "codec")]
pub mod codec;

use hmac::{Hmac, Mac};
use serde_json::{json, Value};
use sha2::{Sha256, Sha512};
use std::path::{Path, PathBuf};
use tokio::io::{
    AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader, ReadHalf,
    WriteHalf,
};

/// 4.0: a unix domain socket (a named pipe on Windows), one JSON frame per line. The handshake
/// is 3.0's.
pub const RELAY_PROTOCOL_VERSION: &str = "4.0";

/// One frame per line; a longer line is refused rather than buffered without bound.
const MAX_LINE_BYTES: u64 = 16 * 1024 * 1024;

/// wardd's default socket: `~/.trezor-ward/wardd.sock`, or the user's named pipe on Windows.
pub fn default_socket() -> PathBuf {
    if cfg!(windows) {
        let user = std::env::var("USERNAME").unwrap_or_default();
        PathBuf::from(format!(r"\\.\pipe\trezor-wardd-{user}"))
    } else {
        let home = std::env::var_os("HOME").unwrap_or_default();
        PathBuf::from(home).join(".trezor-ward").join("wardd.sock")
    }
}

trait Io: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Io for T {}

#[cfg(unix)]
async fn open_socket(path: &Path) -> std::io::Result<Box<dyn Io>> {
    Ok(Box::new(tokio::net::UnixStream::connect(path).await?))
}

#[cfg(windows)]
async fn open_socket(path: &Path) -> std::io::Result<Box<dyn Io>> {
    Ok(Box::new(tokio::net::windows::named_pipe::ClientOptions::new().open(path)?))
}

/// The handshake's proofs: `HMAC-SHA256(utf8(token), tag || client nonce || wardd nonce)`. wardd
/// proves the token in `hello`, the client in `auth`; the token itself never crosses the socket.
const PROOF_WARDD: &[u8] = b"WARD RELAY v3 wardd";
const PROOF_CLIENT: &[u8] = b"WARD RELAY v3 client";

fn relay_proof(token: &str, tag: &[u8], client_nonce: &[u8], wardd_nonce: &[u8]) -> [u8; 32] {
    let mut mac =
        Hmac::<Sha256>::new_from_slice(token.as_bytes()).expect("HMAC accepts any key length");
    mac.update(tag);
    mac.update(client_nonce);
    mac.update(wardd_nonce);
    mac.finalize().into_bytes().into()
}

/// What wardd may put on the device during each relay method: the messages its conversation for
/// that method sends (`packages/wardd/src/host.ts`), the answers to the device's pulls
/// (`WardChainLinkAck`, `WardEntryAck`) included. Anything else -- another method's message,
/// GetPublicKey, a silent GetAddress -- is answered as a `Failure` without reaching the device,
/// so whatever answers on wardd's socket can neither drive the wallet nor make one method do
/// another's work. Every method that syncs lists `WardCatchUp`: a wardd without a WM (the MVP)
/// syncs through it. A REJOIN is further limited by its field: see [`check_device_call`].
///
/// Keep in step with the Python and Connect relays (`trezorlib.ward_relay.DEVICE_CALLS`,
/// `RELAY_DEVICE_CALLS`); each pins the table in a test.
pub const DEVICE_CALLS: &[(&str, &[&str])] = &[
    // without a wardId, the wallet is the device's own
    ("openStore", &["WardSync"]),
    (
        "sync",
        &["WardSync", "WardVerifyChain", "WardRollForward", "WardCatchUp", "WardChainLinkAck"],
    ),
    ("catchUp", &["WardCatchUp", "WardChainLinkAck"]),
    // a sync before and after every transition published
    (
        "flush",
        &[
            "WardSync",
            "WardVerifyChain",
            "WardRollForward",
            "WardCatchUp",
            "WardChainLinkAck",
            "WardFlushQueue",
            "WardEntryAck",
        ],
    ),
    // with `sync`: the sync that adopts the result published
    (
        "applyResult",
        &["WardSync", "WardVerifyChain", "WardRollForward", "WardCatchUp", "WardChainLinkAck"],
    ),
    // a revert needs the WM, so its closing sync never catches up
    (
        "revert",
        &["WardSync", "WardRollback", "WardChainLinkAck", "WardVerifyChain", "WardRollForward"],
    ),
    // a wardd started with --adversarial-tests only; nothing `catchUp` may not send
    ("adversarialCatchUpToOlderHead", &["WardCatchUp", "WardChainLinkAck"]),
];

/// Whether wardd may put `name` (with body `message`) on the device during `method`, called with
/// `params`; the refusal otherwise. Beyond [`DEVICE_CALLS`]: a `WardVerifyChain` with
/// `fork_counter` is a REJOIN, which discards the device's changes above the fork, and only a
/// `sync` the caller asked to rejoin (`rejoin: true`) may send one.
pub fn check_device_call(
    method: &str,
    params: &Value,
    name: &str,
    message: &Value,
) -> Result<(), String> {
    let listed = DEVICE_CALLS
        .iter()
        .find(|(m, _)| *m == method)
        .is_some_and(|(_, names)| names.contains(&name));
    if !listed {
        return Err(format!("wardd may not send {name} during {method}"));
    }
    let rejoin =
        name == "WardVerifyChain" && message.get("fork_counter").is_some_and(|v| !v.is_null());
    if rejoin && !(method == "sync" && params.get("rejoin") == Some(&Value::Bool(true))) {
        return Err(format!("wardd may not send a rejoin during {method} without rejoin: true"));
    }
    Ok(())
}

#[derive(Debug, thiserror::Error)]
pub enum RelayError {
    /// wardd's refusal; `code` is the contract's (`wm_conflict`, `needs_rejoin`, ...).
    #[error("{code}: {message}")]
    Wardd { code: String, message: String },
    #[error("wardd is not reachable at {socket}: {reason}")]
    Unreachable { socket: String, reason: String },
    #[error("wardd connection: {0}")]
    Connection(String),
    #[error("wardd protocol: {0}")]
    Protocol(String),
}

impl RelayError {
    /// The contract's error code, when wardd refused.
    pub fn code(&self) -> Option<&str> {
        match self {
            RelayError::Wardd { code, .. } => Some(code),
            _ => None,
        }
    }
}

/// Why a pipe could not produce the device's reply.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PipeError {
    /// The device answered `Failure`: part of the conversation, and reported to wardd as such.
    Failure { code: Option<String>, message: String },
    /// The pipe itself broke (transport, encoding). Still reported to wardd as a Failure, so the
    /// conversation ends and the wallet is released rather than waited on.
    Other(String),
}

/// The frame pipe: put one named message on the device and hand back what it said.
///
/// RETURN PULLS AS-IS. `WardEntryRequest` and `WardChainRequest` are wardd's conversation; a pipe
/// that answered them itself would be answering wardd's question behind its back. Handle only
/// what the user is part of -- button requests, PIN, passphrase -- the way the host always does.
#[allow(async_fn_in_trait)]
pub trait WardPipe {
    async fn call(&mut self, name: &str, message: Value) -> Result<(String, Value), PipeError>;
}

/// For calls that need no device (`status`, `serveEntry`, ...).
pub struct NoDevice;

impl WardPipe for NoDevice {
    async fn call(&mut self, name: &str, _: Value) -> Result<(String, Value), PipeError> {
        Err(PipeError::Other(format!("no device to answer {name}")))
    }
}

/// One authenticated socket to wardd. Calls are sequential, as a device session's calls are.
pub struct WarddClient {
    reader: BufReader<ReadHalf<Box<dyn Io>>>,
    writer: WriteHalf<Box<dyn Io>>,
    next_id: u64,
}

impl WarddClient {
    /// Open wardd's socket and run the handshake: wardd proves the pairing token first, and
    /// nothing else is sent to a wardd that cannot. The token itself never crosses the socket.
    pub async fn connect(socket: impl AsRef<Path>, token: &str) -> Result<Self, RelayError> {
        let socket = socket.as_ref();
        let stream = open_socket(socket).await.map_err(|e| RelayError::Unreachable {
            socket: socket.display().to_string(),
            reason: e.to_string(),
        })?;
        let (reader, writer) = tokio::io::split(stream);
        let mut client = WarddClient { reader: BufReader::new(reader), writer, next_id: 1 };
        if let Err(e) = client.handshake(token).await {
            client.close().await;
            return Err(e);
        }
        Ok(client)
    }

    async fn handshake(&mut self, token: &str) -> Result<(), RelayError> {
        let client_nonce: [u8; 32] = rand::random();
        let hello = self
            .call_without_device(
                "hello",
                json!({ "version": RELAY_PROTOCOL_VERSION, "nonce": hex::encode(client_nonce) }),
            )
            .await?;
        let field = |name: &str| {
            hello[name].as_str().and_then(|h| hex::decode(h).ok()).filter(|b| b.len() == 32)
        };
        let refused = || RelayError::Wardd {
            code: "unauthorised".into(),
            message: "wardd did not prove the pairing token".into(),
        };
        let (Some(wardd_nonce), Some(proof)) = (field("nonce"), field("proof")) else {
            return Err(refused());
        };
        let mut mac =
            Hmac::<Sha256>::new_from_slice(token.as_bytes()).expect("HMAC accepts any key length");
        mac.update(PROOF_WARDD);
        mac.update(&client_nonce);
        mac.update(&wardd_nonce);
        // constant-time comparison
        mac.verify_slice(&proof).map_err(|_| refused())?;
        let mine = relay_proof(token, PROOF_CLIENT, &client_nonce, &wardd_nonce);
        self.call_without_device("auth", json!({ "proof": hex::encode(mine) })).await?;
        Ok(())
    }

    /// One call; a CONVERSATION when wardd needs the device, answered through `pipe`.
    ///
    /// EVERY deviceCall GETS A deviceReply: a pipe error goes back as a `Failure`, so wardd ends
    /// the conversation -- and releases the wallet -- instead of waiting for a reply.
    pub async fn call<P: WardPipe>(
        &mut self,
        method: &str,
        params: Value,
        mut pipe: Option<&mut P>,
    ) -> Result<Value, RelayError> {
        let id = self.next_id;
        self.next_id += 1;
        self.send(json!({ "id": id, "method": method, "params": &params })).await?;
        loop {
            let frame = self.recv().await?;
            if frame.get("id").and_then(Value::as_u64) != Some(id) {
                continue;
            }
            if let Some(call) = frame.get("deviceCall") {
                let name = call.get("name").and_then(Value::as_str).unwrap_or_default().to_owned();
                let message = call.get("message").cloned().unwrap_or_else(|| json!({}));
                let outcome = match (
                    check_device_call(method, &params, &name, &message),
                    pipe.as_deref_mut(),
                ) {
                    (Err(refusal), _) => Err(PipeError::Other(refusal)),
                    (Ok(()), Some(p)) => p.call(&name, message).await,
                    (Ok(()), None) => Err(PipeError::Other(format!("no device to answer {name}"))),
                };
                let reply = match outcome {
                    Ok((name, message)) => json!({ "name": name, "message": message }),
                    Err(PipeError::Failure { code, message }) => {
                        json!({ "name": "Failure", "message": { "code": code, "message": message } })
                    }
                    Err(PipeError::Other(message)) => {
                        json!({ "name": "Failure", "message": { "message": message } })
                    }
                };
                self.send(json!({ "id": id, "deviceReply": reply })).await?;
                continue;
            }
            if let Some(error) = frame.get("error") {
                return Err(RelayError::Wardd {
                    code: error.get("code").and_then(Value::as_str).unwrap_or("internal").into(),
                    message: error
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or_default()
                        .into(),
                });
            }
            return frame.get("result").cloned().ok_or_else(|| {
                RelayError::Protocol("a frame with neither result nor error".into())
            });
        }
    }

    pub async fn call_without_device(
        &mut self,
        method: &str,
        params: Value,
    ) -> Result<Value, RelayError> {
        self.call::<NoDevice>(method, params, None).await
    }

    /// Select the wallet: by `ward_id`, or the device's own, which wardd asks the device for
    /// (`WardSync`) through `pipe`, as it does every other device request. `evolu_node` is the
    /// 64-byte node the device returns for `EvoluGetNode`. The client derives the replica's WARD
    /// child locally. A wardd started with `--memory` needs none.
    pub async fn open_store<P: WardPipe>(
        &mut self,
        pipe: &mut P,
        ward_id: Option<&[u8]>,
        evolu_node: Option<&[u8]>,
    ) -> Result<Value, RelayError> {
        let mut params = json!({});
        if let Some(id) = ward_id {
            params["wardId"] = json!(hex::encode(id));
        }
        if let Some(node) = evolu_node {
            if node.len() != 64 {
                return Err(RelayError::Protocol(
                    "evolu_node must be a 64-byte SLIP-21 node".into(),
                ));
            }
            let mut mac =
                Hmac::<Sha512>::new_from_slice(&node[..32]).expect("HMAC accepts any key length");
            mac.update(b"\x00WARD");
            params["wardOwnerSecret"] = json!(hex::encode(&mac.finalize().into_bytes()[32..]));
        }
        if ward_id.is_some() {
            self.call_without_device("openStore", params).await
        } else {
            self.call("openStore", params, Some(pipe)).await
        }
    }

    /// Bring the device to the WM's head. `rejoin` recovers a device on a fork, discarding its
    /// changes above it -- confirmed on the device; without it wardd answers `needs_rejoin`.
    pub async fn sync<P: WardPipe>(
        &mut self,
        pipe: &mut P,
        rejoin: bool,
    ) -> Result<Value, RelayError> {
        self.call("sync", json!({ "rejoin": rejoin }), Some(pipe)).await
    }

    /// Publish everything the device holds queued, syncing after each transition; `max_batch`
    /// folds up to that many changes into one. One session for the whole drain.
    pub async fn flush<P: WardPipe>(
        &mut self,
        pipe: &mut P,
        max_batch: u32,
    ) -> Result<Value, RelayError> {
        self.call("flush", json!({ "maxBatch": max_batch }), Some(pipe)).await
    }

    /// The replica's head and the WM's, for the store last opened.
    pub async fn status(&mut self) -> Result<Value, RelayError> {
        self.call_without_device("status", json!({})).await
    }

    /// Answer one pull from wardd's replica, for a host that drives a pulling call itself.
    /// `staged` is CUMULATIVE for a batched flush: every (entry_key, commit) folded so far.
    pub async fn serve_entry(
        &mut self,
        request: Value,
        staged: &[(Vec<u8>, Vec<u8>)],
    ) -> Result<Value, RelayError> {
        let staged: Vec<Value> =
            staged.iter().map(|(k, c)| json!([hex::encode(k), hex::encode(c)])).collect();
        self.call_without_device("serveEntry", json!({ "request": request, "staged": staged }))
            .await
    }

    /// Store and publish what a write or a flush handed back (a `WardLeafAck` body).
    pub async fn apply_result(&mut self, result: Value) -> Result<Value, RelayError> {
        self.call_without_device("applyResult", result).await
    }

    pub async fn close(mut self) {
        let _ = self.writer.shutdown().await;
    }

    async fn send(&mut self, frame: Value) -> Result<(), RelayError> {
        let mut line = frame.to_string();
        line.push('\n');
        let io = |e: std::io::Error| RelayError::Connection(e.to_string());
        self.writer.write_all(line.as_bytes()).await.map_err(io)?;
        self.writer.flush().await.map_err(io)
    }

    async fn recv(&mut self) -> Result<Value, RelayError> {
        loop {
            let mut line = String::new();
            let read = (&mut self.reader)
                .take(MAX_LINE_BYTES + 1)
                .read_line(&mut line)
                .await
                .map_err(|e| RelayError::Connection(e.to_string()))?;
            if read == 0 {
                return Err(RelayError::Connection("wardd closed the connection".into()));
            }
            if !line.ends_with('\n') {
                return Err(RelayError::Protocol(if read as u64 > MAX_LINE_BYTES {
                    "frame too long".into()
                } else {
                    "wardd closed the connection mid-frame".into()
                }));
            }
            if line.trim().is_empty() {
                continue;
            }
            return serde_json::from_str(&line).map_err(|e| RelayError::Protocol(e.to_string()));
        }
    }
}
