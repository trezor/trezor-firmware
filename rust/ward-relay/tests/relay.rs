//! The relay client against a scripted wardd: the handshake, conversations (every deviceCall
//! answered once, in order), pipe errors carried back as Failures, wardd's codes kept.
#![cfg(unix)]

use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    net::{
        unix::{OwnedReadHalf, OwnedWriteHalf},
        UnixListener, UnixStream,
    },
};
use ward_relay::{check_device_call, PipeError, RelayError, WardPipe, WarddClient, DEVICE_CALLS};

type Log = Arc<Mutex<Vec<Value>>>;

/// One connection of the stub: JSON frames, one per line.
struct Conn {
    reader: BufReader<OwnedReadHalf>,
    writer: OwnedWriteHalf,
}

impl Conn {
    fn new(stream: UnixStream) -> Self {
        let (reader, writer) = stream.into_split();
        Conn { reader: BufReader::new(reader), writer }
    }

    async fn send(&mut self, frame: Value) -> std::io::Result<()> {
        let mut line = frame.to_string();
        line.push('\n');
        self.writer.write_all(line.as_bytes()).await
    }

    /// An empty line, which a client must skip.
    async fn blank(&mut self) {
        self.writer.write_all(b"\n").await.unwrap();
    }

    async fn recv(&mut self, seen: &Log) -> Option<Value> {
        let mut line = String::new();
        if self.reader.read_line(&mut line).await.ok()? == 0 {
            return None;
        }
        let frame: Value = serde_json::from_str(&line).unwrap();
        seen.lock().unwrap().push(frame.clone());
        Some(frame)
    }
}

/// A socket path in a fresh directory only this user can enter.
fn socket_path(name: &str) -> std::path::PathBuf {
    use std::os::unix::fs::PermissionsExt;
    let dir = std::env::temp_dir().join(format!(
        "ward-relay-{}-{name}-{}",
        std::process::id(),
        rand::random::<u32>()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    dir.join("wardd.sock")
}

/// The stub holds the token "good".
fn proof(tag: &[u8], cn: &[u8], sn: &[u8]) -> Vec<u8> {
    use hmac::{Hmac, Mac};
    let mut mac = Hmac::<sha2::Sha256>::new_from_slice(b"good").unwrap();
    mac.update(tag);
    mac.update(cn);
    mac.update(sn);
    mac.finalize().into_bytes().to_vec()
}

/// One wardd per test; `sync` runs WardSync then WardVerifyChain, echoing both replies back.
async fn start_wardd() -> (String, Log) {
    start_wardd_with(false).await
}

/// `impostor`: answer `hello` with a proof made without the token.
async fn start_wardd_with(impostor: bool) -> (String, Log) {
    let path = socket_path("stub");
    let listener = UnixListener::bind(&path).unwrap();
    let url = path.to_str().unwrap().to_owned();
    let log: Log = Arc::default();
    let seen = log.clone();
    tokio::spawn(async move {
        while let Ok((stream, _)) = listener.accept().await {
            let seen = seen.clone();
            tokio::spawn(async move {
                let mut ws = Conn::new(stream);
                let mut expected = String::new();
                while let Some(frame) = ws.recv(&seen).await {
                    let id = frame["id"].clone();
                    let send = |v: Value| v;
                    match frame["method"].as_str() {
                        // any method: put `deviceCalls` on the device in turn, return the replies
                        _ if frame["params"].get("deviceCalls").is_some() => {
                            let mut replies = vec![];
                            for call in frame["params"]["deviceCalls"].as_array().unwrap() {
                                ws.send(send(json!({"id": id, "deviceCall": call}))).await.unwrap();
                                replies.push(ws.recv(&seen).await.unwrap()["deviceReply"].clone());
                            }
                            ws.send(send(json!({"id": id, "result": {"replies": replies}}))).await.unwrap();
                        }
                        Some("hello") => {
                            let cn = hex::decode(frame["params"]["nonce"].as_str().unwrap()).unwrap();
                            let sn: [u8; 32] = rand::random();
                            expected = hex::encode(proof(b"WARD RELAY v3 client", &cn, &sn));
                            let mine = if impostor {
                                rand::random::<[u8; 32]>().to_vec()
                            } else {
                                proof(b"WARD RELAY v3 wardd", &cn, &sn)
                            };
                            let result = json!({"version": "4.0", "nonce": hex::encode(sn), "proof": hex::encode(mine)});
                            ws.send(send(json!({"id": id, "result": result}))).await.unwrap()
                        }
                        Some("auth") if frame["params"]["proof"] == expected.as_str() => {
                            ws.send(send(json!({"id": id, "result": {}}))).await.unwrap()
                        }
                        Some("auth") => ws
                            .send(send(json!({"id": id, "error": {"code": "unauthorised", "message": "no"}})))
                            .await
                            .unwrap(),
                        Some("sync") => {
                            ws.blank().await;
                            ws.send(send(json!({"id": id, "deviceCall": {"name": "WardSync", "message": {}}})))
                                .await
                                .unwrap();
                            let first = ws.recv(&seen).await.unwrap()["deviceReply"].clone();
                            ws.send(send(
                                json!({"id": id, "deviceCall": {"name": "WardVerifyChain", "message": {"x": 1}}}),
                            ))
                            .await
                            .unwrap();
                            let second = ws.recv(&seen).await.unwrap()["deviceReply"].clone();
                            ws.send(send(json!({"id": id, "result": {"replies": [first, second]}})))
                                .await
                                .unwrap();
                        }
                        // no wardId: wardd asks the device for its wallet, as the real one does
                        Some("openStore") if frame["params"].get("wardId").is_none() => {
                            ws.send(send(json!({"id": id, "deviceCall": {"name": "WardSync", "message": {}}})))
                                .await
                                .unwrap();
                            let reply = ws.recv(&seen).await.unwrap()["deviceReply"].clone();
                            let result = json!({"params": frame["params"], "reply": reply});
                            ws.send(send(json!({"id": id, "result": result}))).await.unwrap();
                        }
                        Some("refused") => ws
                            .send(send(json!({"id": id, "error": {"code": "needs_rejoin", "message": "fork"}})))
                            .await
                            .unwrap(),
                        Some("forbidden") => {
                            ws.send(send(json!({"id": id, "deviceCall": {"name": "GetPublicKey", "message": {}}})))
                                .await
                                .unwrap();
                            let reply = ws.recv(&seen).await.unwrap()["deviceReply"].clone();
                            ws.send(send(json!({"id": id, "result": reply}))).await.unwrap();
                        }
                        Some("hangup") => return,
                        _ => ws.send(send(json!({"id": id, "result": frame["params"]}))).await.unwrap(),
                    }
                }
            });
        }
    });
    (url, log)
}

struct Scripted(Vec<String>, Option<PipeError>);

impl WardPipe for Scripted {
    async fn call(&mut self, name: &str, message: Value) -> Result<(String, Value), PipeError> {
        self.0.push(name.to_owned());
        if let Some(e) = self.1.clone() {
            return Err(e);
        }
        let reply =
            if name == "WardVerifyChain" { "WardAdoptAck".into() } else { format!("{name}Ack") };
        Ok((reply, json!({ "n": self.0.len(), "got": message })))
    }
}

fn methods(log: &std::sync::Mutex<Vec<Value>>) -> Vec<String> {
    log.lock().unwrap().iter().filter_map(|f| f["method"].as_str().map(String::from)).collect()
}

#[tokio::test]
async fn the_handshake_never_sends_the_token_and_a_wrong_one_is_refused() {
    let (url, log) = start_wardd().await;
    WarddClient::connect(&url, "good").await.unwrap().close().await;
    assert_eq!(methods(&log), ["hello", "auth"]);
    assert_eq!(log.lock().unwrap()[0]["params"]["version"], "4.0");
    assert!(!serde_json::to_string(&*log.lock().unwrap()).unwrap().contains("good"));
    let err = WarddClient::connect(&url, "bad").await.err().unwrap();
    assert_eq!(err.code(), Some("unauthorised"));
}

#[tokio::test]
async fn nothing_follows_hello_to_a_wardd_that_cannot_prove_the_token() {
    let (url, log) = start_wardd_with(true).await;
    let err = WarddClient::connect(&url, "good").await.err().unwrap();
    assert_eq!(err.code(), Some("unauthorised"));
    assert_eq!(methods(&log), ["hello"]);
}

#[tokio::test]
async fn wardd_not_running_is_said_plainly() {
    let err = WarddClient::connect(socket_path("none"), "good").await.err().unwrap();
    assert!(matches!(err, RelayError::Unreachable { .. }), "{err}");
}

#[tokio::test]
async fn a_conversation_answers_each_device_call_in_order() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let mut pipe = Scripted(vec![], None);
    let out = client.sync(&mut pipe, false).await.unwrap();
    assert_eq!(pipe.0, ["WardSync", "WardVerifyChain"]);
    assert_eq!(
        out,
        json!({"replies": [
            {"name": "WardSyncAck", "message": {"n": 1, "got": {}}},
            {"name": "WardAdoptAck", "message": {"n": 2, "got": {"x": 1}}},
        ]})
    );
}

#[tokio::test]
async fn a_device_failure_and_a_broken_pipe_both_go_back_as_failures() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let failure =
        PipeError::Failure { code: Some("Failure_DataError".into()), message: "no".into() };
    let out = client.sync(&mut Scripted(vec![], Some(failure)), false).await.unwrap();
    assert_eq!(
        out["replies"][0],
        json!({"name": "Failure", "message": {"code": "Failure_DataError", "message": "no"}})
    );
    let out = client
        .sync(&mut Scripted(vec![], Some(PipeError::Other("gone".into()))), false)
        .await
        .unwrap();
    assert_eq!(out["replies"][1], json!({"name": "Failure", "message": {"message": "gone"}}));
}

#[tokio::test]
async fn a_message_outside_the_sync_conversation_never_reaches_the_device() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let mut pipe = Scripted(vec![], None);
    let out = client.call("forbidden", json!({}), Some(&mut pipe)).await.unwrap();
    assert!(pipe.0.is_empty());
    assert_eq!(
        out,
        json!({
            "name": "Failure",
            "message": {"message": "wardd may not send GetPublicKey during forbidden"}
        })
    );
}

/// The table every relay holds: the Python relay's test and Connect's assert the same rows.
const PINNED: &[(&str, &[&str])] = &[
    ("openStore", &["WardSync"]),
    (
        "sync",
        &["WardSync", "WardVerifyChain", "WardRollForward", "WardCatchUp", "WardChainLinkAck"],
    ),
    ("catchUp", &["WardCatchUp", "WardChainLinkAck"]),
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
    (
        "applyResult",
        &["WardSync", "WardVerifyChain", "WardRollForward", "WardCatchUp", "WardChainLinkAck"],
    ),
    (
        "revert",
        &["WardSync", "WardRollback", "WardChainLinkAck", "WardVerifyChain", "WardRollForward"],
    ),
    ("adversarialCatchUpToOlderHead", &["WardCatchUp", "WardChainLinkAck"]),
];

#[test]
fn the_device_call_table_is_the_one_every_relay_holds() {
    let rows = |t: &[(&str, &[&str])]| -> Vec<(String, Vec<String>)> {
        let mut rows: Vec<_> = t
            .iter()
            .map(|(m, names)| {
                let mut names: Vec<String> = names.iter().map(|n| n.to_string()).collect();
                names.sort();
                (m.to_string(), names)
            })
            .collect();
        rows.sort();
        rows
    };
    assert_eq!(rows(DEVICE_CALLS), rows(PINNED));
}

const WARD_CALLS: [&str; 9] = [
    "WardSync",
    "WardVerifyChain",
    "WardRollForward",
    "WardCatchUp",
    "WardRollback",
    "WardFlushQueue",
    "WardEntryAck",
    "WardChainLinkAck",
    "WardGetEntry",
];

#[tokio::test]
async fn each_method_reaches_the_device_with_its_own_messages_only() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let calls: Vec<Value> = WARD_CALLS.iter().map(|n| json!({"name": n, "message": {}})).collect();
    for method in
        ["openStore", "sync", "catchUp", "flush", "applyResult", "revert", "status", "serveEntry"]
    {
        let mut pipe = Scripted(vec![], None);
        let out =
            client.call(method, json!({ "deviceCalls": calls }), Some(&mut pipe)).await.unwrap();
        let allowed: Vec<&str> =
            PINNED.iter().find(|(m, _)| *m == method).map(|(_, n)| n.to_vec()).unwrap_or_default();
        let expected: Vec<&str> = WARD_CALLS.into_iter().filter(|n| allowed.contains(n)).collect();
        assert_eq!(pipe.0, expected, "{method}");
        for (name, reply) in WARD_CALLS.iter().zip(out["replies"].as_array().unwrap()) {
            if !allowed.contains(name) {
                assert_eq!(
                    reply,
                    &json!({
                        "name": "Failure",
                        "message": {"message": format!("wardd may not send {name} during {method}")}
                    })
                );
            }
        }
    }
}

#[tokio::test]
async fn a_rejoin_reaches_the_device_only_from_a_sync_asked_to_rejoin() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let rejoin =
        json!([{"name": "WardVerifyChain", "message": {"fork_counter": 2, "to_counter": 5}}]);
    for (method, asked) in [
        ("sync", json!(true)),
        ("sync", json!(false)),
        ("sync", Value::Null),
        ("sync", json!("yes")),
        ("flush", json!(true)),
        ("applyResult", json!(true)),
        ("revert", json!(true)),
    ] {
        let mut pipe = Scripted(vec![], None);
        let out = client
            .call(method, json!({ "deviceCalls": rejoin, "rejoin": asked }), Some(&mut pipe))
            .await
            .unwrap();
        if method == "sync" && asked == json!(true) {
            assert_eq!(pipe.0, ["WardVerifyChain"]);
            assert_eq!(out["replies"][0]["name"], "WardAdoptAck");
        } else {
            assert!(pipe.0.is_empty(), "{method} {asked}");
            assert_eq!(
                out["replies"][0]["message"]["message"],
                format!("wardd may not send a rejoin during {method} without rejoin: true")
            );
        }
    }
}

#[test]
fn a_verify_chain_without_fork_counter_is_no_rejoin() {
    for method in ["sync", "flush", "applyResult", "revert"] {
        for message in [json!({}), json!({"fork_counter": null, "to_counter": 3})] {
            assert_eq!(check_device_call(method, &json!({}), "WardVerifyChain", &message), Ok(()));
        }
        assert!(check_device_call(
            method,
            &json!({}),
            "WardVerifyChain",
            &json!({"fork_counter": 0})
        )
        .is_err());
    }
    // the MVP's sync: a catch-up, under every method that syncs
    for method in ["sync", "flush", "applyResult", "catchUp"] {
        assert_eq!(check_device_call(method, &json!({}), "WardCatchUp", &json!({})), Ok(()));
    }
    assert!(check_device_call("revert", &json!({}), "WardCatchUp", &json!({})).is_err());
    assert!(check_device_call("unknown", &json!({}), "WardSync", &json!({})).is_err());
}

#[tokio::test]
async fn wardds_codes_are_kept_and_a_hangup_is_an_error() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let err = client.call_without_device("refused", json!({})).await.err().unwrap();
    assert_eq!(err.code(), Some("needs_rejoin"));
    let err = client.call_without_device("hangup", json!({})).await.err().unwrap();
    assert!(matches!(err, RelayError::Connection(_)), "{err}");
}

#[tokio::test]
async fn the_thin_calls_send_the_contracts_params() {
    let (url, log) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let parent: Vec<u8> = (0..64).collect();
    client.open_store(&mut Scripted(vec![], None), Some(&[0xab; 32]), Some(&parent)).await.unwrap();
    client.serve_entry(json!({"entry_key": "aa"}), &[(vec![1], vec![2])]).await.unwrap();
    let log = log.lock().unwrap();
    assert_eq!(
        log[2]["params"],
        json!({
            "wardId": "ab".repeat(32),
            "wardOwnerSecret": "fa46e3e20d89f32d8e70c6864f06407a79d036a7cf851d2fcfbb5228ffce42d3"
        })
    );
    assert_eq!(log[3]["params"], json!({"request": {"entry_key": "aa"}, "staged": [["01", "02"]]}));
}

#[tokio::test]
async fn open_store_leaves_the_wallet_lookup_to_wardd() {
    let (url, _) = start_wardd().await;
    let mut client = WarddClient::connect(&url, "good").await.unwrap();
    let mut pipe = Scripted(vec![], None);
    let opened = client.open_store(&mut pipe, None, None).await.unwrap();
    // no wardId of its own: wardd asked the device, through the pipe
    assert_eq!(opened["params"], json!({}));
    assert_eq!(opened["reply"]["name"], "WardSyncAck");
    assert_eq!(pipe.0, vec!["WardSync".to_owned()]);
}

/// The pairing token the real wardd is started with.
const WARDD_TOKEN: &str = "7a1c4f0e9b2d8a63c5e1f7092b4d6a8ce3f10b5d7a9c2e4f6081a3b5c7d9e2f4";

/// With `WARDD_SUITE_DIR` set: the real wardd, on its unix socket.
#[tokio::test]
async fn against_real_wardd() {
    let Ok(suite) = std::env::var("WARDD_SUITE_DIR") else { return };
    let socket = socket_path("live");
    let dir = socket.parent().unwrap().to_owned();
    // wardd takes only a 32-byte hex token, from a file other users cannot read
    use std::os::unix::fs::PermissionsExt;
    std::fs::write(dir.join("token"), WARDD_TOKEN).unwrap();
    std::fs::set_permissions(dir.join("token"), std::fs::Permissions::from_mode(0o600)).unwrap();
    // `node --import tsx`, not the tsx binary: that one spawns a child node, and killing it would
    // orphan the daemon (holding the test runner's output pipe open)
    let mut wardd = std::process::Command::new("node")
        .args(["--import", "tsx", "packages/wardd/src/cli.ts", "--memory"])
        .args(["--socket", socket.to_str().unwrap()])
        .args([
            "--data-dir",
            dir.to_str().unwrap(),
            "--token-file",
            dir.join("token").to_str().unwrap(),
        ])
        .current_dir(&suite)
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .unwrap();
    let url = socket.clone();
    let mut client = None;
    for _ in 0..100 {
        if let Ok(c) = WarddClient::connect(&url, WARDD_TOKEN).await {
            client = Some(c);
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    let mut client = client.expect("wardd started");
    let opened =
        client.open_store(&mut Scripted(vec![], None), Some(&[7; 32]), None).await.unwrap();
    assert_eq!(opened, json!({"counter": 0, "root": null, "wmAvailable": true}));
    let status = client.status().await.unwrap();
    assert_eq!(status["wmCounter"], Value::Null);
    let err = WarddClient::connect(&url, "wrong").await.err().unwrap();
    assert_eq!(err.code(), Some("unauthorised"));
    client.close().await;
    wardd.kill().unwrap();
    wardd.wait().unwrap();
}
