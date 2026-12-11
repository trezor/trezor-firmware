# testapp

A test-only app that exposes every SDK crypto function (`trezor_app_sdk::crypto`)
and high-trust function (`trezor_app_sdk::high_trust`) to the host, so device
tests can exercise them end to end: from the app, through the app API, to Core.

**Never ship it.** It hands out private keys. It is dev-signed only and must
stay out of every release bundle.

## How it works

Each wire request names one crypto function and carries its parameters one to
one (`protob/testapp.proto`). The app calls the function and answers with its
result. An error the function returns comes back to the host as a `Failure`
whose code is the SDK's `Error::kind()`. Like any app, it handles one request
per run: Core starts it anew for the next one.

A parameter the function's types can't hold (a digest that isn't 32 bytes), or
the app's heap can't (a random buffer over 4 KiB), is refused with
`InvalidArgument` before the function is called.

| Request | Function | Response |
|---|---|---|
| `Hash` | `get_hasher`, fed `chunks` one update at a time | `Digest` |
| `Hmac` | `get_hmac`, fed `chunks` one update at a time | `Digest` |
| `GetPublicNode` | `get_public_node`, plus `PublicNode::to_xpub` if `xpub_magic` is set | `PublicNode` |
| `EcdsaSignDigest` | `ecdsa_sign_digest` | `RecoverableSignature` |
| `Ed25519Sign` | `ed25519_sign` | `Signature` |
| `GetAddressMac` | `get_address_mac` | `AddressMac` |
| `CheckAddressMac` | `check_address_mac` | `Success` |
| `EcdsaVerify` | `ecdsa_verify_digest` of the message's SHA-256 digest | `Success` |
| `EcdsaVerifyDigest` | `ecdsa_verify_digest` | `Success` |
| `EcdsaRecoverPubkey` | `ecdsa_recover_pubkey` | `PublicKey` |
| `EcdsaUncompressPubkey` | `ecdsa_uncompress_pubkey` | `PublicKey` |
| `Ed25519Verify` | `ed25519_verify` | `Success` |
| `Base58Encode` / `Base58Decode` | `base58_encode` / `base58_decode` | `Base58` / `Data` |
| `Base58CheckEncode` / `Base58CheckDecode` | `base58check_encode` / `base58check_decode` | `Base58` / `Data` |
| `GetPrivateNode` | `high_trust::get_private_node` | `PrivateNode` |
| `FillRandomBuffer` | `high_trust::fill_random_buffer` | `Data` |

The manifest allows secp256k1 and testnet BIP-44 paths
(`m/44'/1'/account'/change/address_index/**`), so signing works there and is
refused elsewhere. `app-ring = 1` makes it high-trust, so Core serves it the
`high_trust` API.

## Device tests

`tests/` follows the tron app's layout. Expected values never come from the
device:

- `tests/fixtures/*.json` hold static vectors computed with independent
  implementations: `hashlib`/`hmac`, pycryptodome (Keccak), trezorlib's base58,
  and BIP-32 derivation of the `all all ... all` seed.
- Signatures to verify are made on the host (`ecdsa`, `cryptography`); signatures the device makes are checked with `ecdsa`.

Build an emulator with app loading and debuglink, build the app, start the
emulator, then run the tests:

```sh
xtask build firmware -e -m T3W1 -p test-live --apps true
cd sdk/apps
cargo app-tool build -p testapp -m t3w1 --lang en -d -e
cargo app-tool device-test -p testapp -m t3w1 -e
```
