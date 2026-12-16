from typing import TYPE_CHECKING

from trezor.crypto import bip32
from trezor.crypto.hashlib import sha256
from trezor.messages import MiniscriptRegisteredInfo
from trezor.protobuf import dump_message_buffer
from trezor.wire import DataError, ProcessError

if TYPE_CHECKING:
    from trezor.messages import (
        MiniscriptDerivation,
        MiniscriptKey,
        MiniscriptPolicy,
    )
    from trezorminiscript import PolicyNode

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain
    from apps.ward import WardStore


def derive_node(key: MiniscriptKey, *address_n: int) -> bip32.HDNode:
    # Miniscript nodes use only secp256k1 curve.
    node = key.node
    if node.private_key is not None:
        raise DataError("Private key not allowed")

    node = bip32.HDNode(
        depth=node.depth,
        fingerprint=node.fingerprint,
        child_num=node.child_num,
        chain_code=node.chain_code,
        public_key=node.public_key,
    )
    for idx in address_n:
        # use public derivation
        node.derive(idx, True)
    return node


def validate_policy(
    keychain: Keychain, coin: CoinInfo, policy: MiniscriptPolicy, name: str
) -> MiniscriptRegisteredInfo:
    from trezorminiscript import collect_keys

    from ..common import BITCOIN_NAMES

    if coin.coin_name not in BITCOIN_NAMES:
        raise DataError("Unsupported coin")

    if not name:
        # TODO: more checks (i.e. no duplicates, avoid whitespace, etc.)
        raise DataError("Invalid policy name")

    public_keys = (derive_node(key).public_key() for key in policy.keys)
    if len(set(public_keys)) != len(policy.keys):
        raise DataError("Duplicate keys")  # public keys must be unique

    # Collect children indices (per key expression) to detect duplicates.
    children_per_key = [set() for _ in policy.keys]

    if "#" in policy.descriptor:
        raise DataError("Descriptor checksum not allowed")

    # Make sure key expressions are in canonical BIP-388 order
    try:
        key_expressions = collect_keys(policy.descriptor)
    except ValueError:
        raise DataError("Invalid descriptor")

    next_key_idx = 0
    for key_idx, external_idx, internal_idx in key_expressions:
        if key_idx >= len(policy.keys):
            raise DataError("Out of range key index")

        if key_idx > next_key_idx:
            raise DataError("Non-canonical key order")
        elif key_idx == next_key_idx:
            next_key_idx += 1

        current_idxs = children_per_key[key_idx]
        for change_idx in (external_idx, internal_idx):
            if change_idx in current_idxs:
                raise DataError("Duplicate change index")
            current_idxs.add(change_idx)

    if not all(children_per_key):
        raise DataError("Unused key information")  # all keys must be used

    if 0 <= policy.own_index < len(policy.keys):
        own_key = policy.keys[policy.own_index]
    else:
        raise DataError("Invalid own index")

    if own_key.root_fingerprint != keychain.root_fingerprint():
        raise DataError("Own key fingerprint mismatch")

    own_derivation_path = own_key.derivation_path
    children = children_per_key[policy.own_index]

    for change_idx in children:
        # 1. check that all change derivation paths are valid
        # 2. compare own node with derived one
        first_child = [change_idx, 0]
        from_root = keychain.derive(own_derivation_path + first_child).public_key()
        if from_root != derive_node(own_key, *first_child).public_key():
            raise DataError("Own key derivation mismatch")

    return MiniscriptRegisteredInfo(name=name)


def format_policy(node: PolicyNode) -> str:
    """Stringify a lifted semantic policy (see `trezorminiscript.lift()`)."""
    if len(node) == 3:
        # ("thresh", k, (child, ...))
        _, k, children = node
        args = ",".join(format_policy(child) for child in children)
        if k == len(children):
            return f"and({args})"
        if k == 1:
            return f"or({args})"
        return f"thresh({k},{args})"

    # ("pk", key_index), ("after", n) or ("older", n)
    name, value = node
    if name == "pk":
        return f"pk(@{value})"
    return f"{name}({value})"


class RegisteredPolicy:
    def __init__(
        self, policy: MiniscriptPolicy, info: MiniscriptRegisteredInfo, coin: CoinInfo
    ) -> None:
        """MUST be created via registration flow or `load_policy()` below."""

        if coin.bech32_prefix is None:
            raise DataError("Unsupported coin")

        self.policy = policy
        self.info = info
        # cached from `CoinInfo`
        self.bech32_prefix = coin.bech32_prefix

    def script_wsh(self, derivation: MiniscriptDerivation) -> bytes:
        from trezorminiscript import compile

        keys = self.policy.keys

        def _derive_fn(key_idx: int, *children: int) -> bytes:
            # either external (1st child) or internal (2nd child)
            child_idx = children[derivation.internal]
            return derive_node(keys[key_idx], child_idx, derivation.index).public_key()

        return compile(self.policy.descriptor, _derive_fn)

    def address_wsh(self, derivation: MiniscriptDerivation) -> str:
        from ..addresses import _address_p2wsh

        return _address_p2wsh(
            sha256(self.script_wsh(derivation)).digest(),
            self.bech32_prefix,
        )


async def store_policy(
    coin: CoinInfo,
    policy: MiniscriptPolicy,
    info: MiniscriptRegisteredInfo,
    ward: WardStore,
) -> None:
    ward = ward.subscope(coin.coin_name.encode())
    key = dump_message_buffer(policy)
    value = dump_message_buffer(info)
    await ward.set(key, value)


async def load_policy(
    coin: CoinInfo, policy: MiniscriptPolicy, ward: WardStore
) -> RegisteredPolicy:
    ward = ward.subscope(coin.coin_name.encode())
    key = dump_message_buffer(policy)
    if (value := await ward.get(key)) is None:
        raise ProcessError("Unregistered policy")

    from trezor.protobuf import decode

    info = decode(value, MiniscriptRegisteredInfo, True)  # True: info is experimental
    return RegisteredPolicy(policy, info, coin)
