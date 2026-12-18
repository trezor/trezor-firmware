"""Pay-to-contact (experimental).

A contact is a nostr identity: the NIP-06 key at m/44'/1237'/0'/0/0, which
NostrGetPubkey returns. Two independent bindings name a transaction output:

- address -> identity: the receiver's Trezor signs one of its own receive
  addresses with its identity key (`attest_address`, e.g. on
  CardanoGetAddress.contact_attestation). Anyone can verify the signature,
  nobody else can make it.
- identity -> name: the payer's Trezor shows a name and an npub, and once its
  user confirms (NostrAuthorizeContact), it returns a MAC over both under a key
  only this wallet has. The host keeps the contact list with the MACs.

The payer's Trezor shows the name only if both verify, so a host cannot name an
address after a contact unless that contact attested it and this wallet's user
authorized that name for that identity.

The MAC is a stand-in for a contact roster that the device can check for
freshness: a MAC never expires, so the host can keep showing a removed or
renamed contact under its old name. `contact_label` is the only place that a
roster lookup would replace.

Nothing here is specific to a coin: the attestation commits to the SLIP-44
coin type, and a coin app passes a ContactInfo (messages-common.proto) in and
out. This module must not import `apps.nostr`: coin apps use it.
"""

from micropython import const
from typing import TYPE_CHECKING

from apps.common.paths import HARDENED

if TYPE_CHECKING:
    from buffer_types import AnyBytes

    from trezor.messages import ContactInfo

    from apps.common.paths import Bip32Path

# m/44'/1237'/0'/0/0, the NIP-06 nostr identity key (same as NostrGetPubkey)
IDENTITY_PATH = [44 | HARDENED, 1237 | HARDENED, HARDENED, 0, 0]
_IDENTITY_SLIP44 = const(1237)
_IDENTITY_CURVE = "secp256k1"

_ATTESTATION_TAG = b"trezor/contact-address/v1"
# A Cardano testnet base address has 108 characters.
_MAX_ADDRESS_LEN = const(128)
# Only the first receive addresses of an account can be attested, so that an
# attested address is always found by the receiver's own wallet discovery.
_MAX_ADDRESS_INDEX = const(1000)

_NAME_MAC_KEY_PATH = [b"TREZOR", b"Contact name MAC key"]
_MAX_NAME_LEN = const(32)

PUBKEY_LEN = const(32)
SIGNATURE_LEN = const(64)
MAC_LEN = const(32)


def is_attestable_address(address: str) -> bool:
    """Address charset accepted by both the producer and the verifier.

    Letters and digits, and "_" for the Cardano testnet prefix "addr_test".
    """
    # Bytes, not characters: indexing or iterating a str interns every
    # character it yields as a qstr, so a host-chosen string would grow the
    # qstr pool.
    data = address.encode()
    if not 1 <= len(data) <= _MAX_ADDRESS_LEN:
        return False
    for b in data:
        if not (
            0x30 <= b <= 0x39 or 0x61 <= b <= 0x7A or 0x41 <= b <= 0x5A or b == 0x5F
        ):
            return False
    return True


def is_attestable_path(address_n: Bip32Path) -> bool:
    """A BIP-44-shaped receive path: purpose'/coin'/account'/0/index < 1000.

    Rejects change addresses, deeper (e.g. SLIP-25) and unhardened account
    paths. The caller still checks the purpose and the address type.
    """
    if len(address_n) != 5:
        return False
    for i in range(3):
        if not address_n[i] & HARDENED:
            return False
    return address_n[3] == 0 and address_n[4] < _MAX_ADDRESS_INDEX


def attestation_digest(slip44: int, address: str) -> bytes:
    """SHA256(SHA256(tag) || SHA256(tag) || u32_be(slip44) || utf8(address)).

    A BIP-340 tagged hash. A NIP-01 event id is a plain SHA256 of a JSON array,
    so no NostrSignEvent signature can pass as an address attestation.
    """
    from trezor.crypto.hashlib import sha256

    tag_digest = sha256(_ATTESTATION_TAG).digest()
    ctx = sha256(tag_digest)
    ctx.update(tag_digest)
    ctx.update(slip44.to_bytes(4, "big"))
    ctx.update(address.encode())
    return ctx.digest()


def encode_npub(pubkey: AnyBytes) -> str:
    """bech32 `npub1...` (NIP-19) of a 32-byte x-only public key."""
    from trezor.crypto import bech32
    from trezor.wire import DataError

    if len(pubkey) != PUBKEY_LEN:
        raise DataError("Invalid contact pubkey")
    data = bech32.convertbits(pubkey, 8, 5)
    return bech32.bech32_encode("npub", data, bech32.Encoding.BECH32)


def display_name(name: str) -> str | None:
    """`name` if a trusted screen may show it as-is, otherwise None.

    Only non-empty printable ASCII without a leading or trailing space: no
    control, zero-width, bidi or look-alike character can make one contact pass
    for another.
    """
    data = name.encode()  # bytes for the same reason as in is_attestable_address
    if not 1 <= len(data) <= _MAX_NAME_LEN:
        return None
    if data[0] == 0x20 or data[-1] == 0x20:
        return None
    for b in data:
        if not 0x20 <= b <= 0x7E:
            return None
    return name


def check_fields(contact: ContactInfo) -> bool:
    """Whether the contact of an output has the right shape.

    The attestation needs a pubkey and a signature of the right length, and a
    name needs the MAC that authorized it.
    """
    mac = contact.mac  # local_cache_attribute
    return (
        len(contact.pubkey) == PUBKEY_LEN
        and len(contact.signature) == SIGNATURE_LEN
        and (contact.name is None) == (mac is None)
        and (mac is None or len(mac) == MAC_LEN)
    )


def verify_attestation(
    pubkey: AnyBytes, signature: AnyBytes, slip44: int, address: str
) -> bool:
    from trezor.crypto.curve import bip340

    if len(pubkey) != PUBKEY_LEN or len(signature) != SIGNATURE_LEN:
        return False
    if not is_attestable_address(address):
        return False
    return bip340.verify(pubkey, signature, attestation_digest(slip44, address))


async def attest_address(slip44: int, address: str) -> ContactInfo:
    """Sign an attestation of `address` with the identity key.

    Returns the x-only pubkey and the signature. The caller must have derived
    the address itself.
    """
    from trezor.crypto.curve import bip340
    from trezor.messages import ContactInfo
    from trezor.wire import DataError

    from apps.common.keychain import get_keychain
    from apps.common.paths import PATTERN_BIP44, PathSchema

    if not is_attestable_address(address):
        raise DataError("Address cannot be attested")

    schema = PathSchema.parse(PATTERN_BIP44, _IDENTITY_SLIP44)
    keychain = await get_keychain(_IDENTITY_CURVE, [schema])
    with keychain:
        node = keychain.derive(IDENTITY_PATH)
        pubkey = node.public_key()[-32:]
        signature = bip340.sign(node.private_key(), attestation_digest(slip44, address))
    return ContactInfo(pubkey=pubkey, signature=signature)


def compute_name_mac(key: AnyBytes, pubkey: AnyBytes, name: str) -> bytes:
    """HMAC-SHA256(key, pubkey || utf8(name)).

    `pubkey` has a fixed length, so the concatenation is unambiguous.
    """
    from trezor import utils
    from trezor.crypto import hmac
    from trezor.wire import DataError

    if len(pubkey) != PUBKEY_LEN:
        raise DataError("Invalid contact pubkey")
    mac = utils.HashWriter(hmac(hmac.SHA256, key))
    mac.extend(pubkey)
    mac.extend(name.encode())
    return mac.get_digest()


async def name_mac(pubkey: AnyBytes, name: str) -> bytes:
    """The MAC of a contact name under k = Key(m/"TREZOR"/"Contact name MAC key").

    The key depends on the seed and the passphrase, so a contact authorized in
    one wallet is not a contact of another.
    """
    from apps.common.keychain import get_keychain

    keychain = await get_keychain(_IDENTITY_CURVE, [], [_NAME_MAC_KEY_PATH])
    with keychain:
        key = keychain.derive_slip21(_NAME_MAC_KEY_PATH).key()
    return compute_name_mac(key, pubkey, name)


async def check_name_mac(pubkey: AnyBytes, name: str, mac: AnyBytes) -> bool:
    from trezor import utils

    if len(mac) != MAC_LEN:
        return False
    return utils.consteq(await name_mac(pubkey, name), mac)


async def contact_label(contact: ContactInfo, slip44: int, address: str) -> str | None:
    """The contact name to show for an output to `address`, or None.

    The name only if the contact attested the address and this wallet's user
    authorized the name for that contact. Anything else leaves the bare address
    on the screen, as without contact data: the host can always leave the
    contact out, so refusing to sign would not protect the user.
    """
    from trezor import log

    pubkey = contact.pubkey  # local_cache_attribute
    name = contact.name  # local_cache_attribute
    mac = contact.mac  # local_cache_attribute
    if name is None or mac is None:
        return None

    # address -> identity
    if not verify_attestation(pubkey, contact.signature, slip44, address):
        log.warning(__name__, "contact attestation does not verify")
        return None

    # identity -> name, as this wallet's user authorized it
    if not await check_name_mac(pubkey, name, mac):
        log.warning(__name__, "contact name MAC does not verify")
        return None

    return display_name(name)
