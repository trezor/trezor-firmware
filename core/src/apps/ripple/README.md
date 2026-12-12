# Ripple

MAINTAINER = Tomas Susanka <tomas.susanka@satoshilabs.com>

AUTHOR = Tomas Susanka <tomas.susanka@satoshilabs.com>

REVIEWER = Jan Pochyla <jan.pochyla@satoshilabs.com>

-----

## Documentation

Ripple's documentation can be found [here](https://developers.ripple.com/) and on the deprecated [wiki](https://wiki.ripple.com).

## Transactions

Ripple has different transaction types, see the [documentation](https://developers.ripple.com/transaction-formats.html) for the structure and the list of all transaction types. The concept is somewhat similar to Stellar. However, Stellar's transaction is composed of operations, whereas in Ripple each transaction is simply of some transaction type.

We support only the following transaction types:

- [Payment](https://xrpl.org/docs/references/protocol/transactions/types/payment), the simple "A pays B" scenario (XRP only),
- [AccountDelete](https://xrpl.org/docs/references/protocol/transactions/types/accountdelete),
- [SignerListSet](https://xrpl.org/docs/references/protocol/transactions/types/signerlistset), which sets up (or removes) the list of signers that can [multi-sign](https://xrpl.org/docs/concepts/accounts/multi-signing) for the account.

Other transaction types might be added later on.

### Multi-signing

With `multisign` set, the device signs as one of the members of the SignerList of `account`, which is a different account than the one derived from `address_n`. In that case:

- `account` is serialized as the Account field and SigningPubKey is serialized as an empty blob,
- the signed data are `"SMT\0" || serialized tx || AccountID of the signer` (instead of `"STX\0" || serialized tx`), hashed with SHA-512Half,
- `serialized_tx` in the response contains a `Signers` array with this device as the only `Signer`. Combining the Signers of multiple signers (sorted by AccountID) and submitting the transaction is up to the host.
- the user is warned that the account is not theirs and has to confirm the multi-signed account before the transaction details.

Only Payment and SignerListSet can be multi-signed. The device always sets the `tfFullyCanonicalSig` flag, so the other signers must sign the transaction with that flag set as well. The device cannot check that the signer is currently on the account's ledger SignerList.

We currently sign transactions using ECDSA and the secp256k1 curve same as in Bitcoin. Ripple also supports ed25519, which is currently not supported by Trezor, although the implementation would be quite straightforward.

Non-XRP currencies are not supported. Float and negative amounts are not supported.

#### Transactions Explorer

[Bithomp](https://bithomp.com/) seems to work fine.

#### Submitting a transaction

You can use [ripple-lib](https://github.com/ripple/ripple-lib) and its [submit](https://github.com/ripple/ripple-lib/blob/develop/docs/index.md#submit) method to publish a transaction into the Ripple network. Python-trezor returns a serialized signed transaction, which is exactly what you provide as an argument into the submit function.

## Serialization format

Ripple uses its own [serialization format](https://wiki.ripple.com/Binary_Format). In a simple case, the first nibble of a first byte denotes the type and the second nibble the field. The actual data follow.

Our implementation in `serialize.py` is a simplification of the protocol tailored for the supported transaction types only.

## Tests

Unit tests are located in the `tests` directory, device tests are in the python-trezor repository.
