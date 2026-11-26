# F2 Authenticated entries

**Schedule:** 9 working days, 2027-01-08 to 2027-01-20. Back to the [task index](index.md).

Each entry is bound to its wallet, so a host cannot move an entry between wallets or modify it
without detection.

## F2.1 Implement record identities and derive entry keys

Derive wallet-scoped record identifiers and keys, so records stay isolated between wallets.

## F2.2 Implement identity and content authentication

Authenticate a record's identity and contents, rejecting modified records and records from another
wallet.

## F2.3 Add authenticated record messages and test vectors

Carry authenticated records through the protocol, and add shared vectors for encoding and
authentication.

## Related

- Docs: [entry privacy](../ward_leaf_encryption.md)
- Code on `ward-draft`: `core/src/apps/ward/keys.py`, `leaf.py`, `codec.py`
