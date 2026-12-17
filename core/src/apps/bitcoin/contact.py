"""Pay-to-contact in the bitcoin app (experimental, bitcoin testnets only).

The bitcoin app calls this module only for a coin that `common.contacts_enabled`
accepts, so mainnet never gets here. Bitcoin-only firmware does not contain it.
The contact model itself is shared with the other coin apps
(apps.common.contacts); this module only adds the bitcoin rules.
"""

from typing import TYPE_CHECKING

from trezor.wire import DataError

from apps.common import contacts

if TYPE_CHECKING:
    from trezor.messages import ContactInfo, GetAddress, TxOutput

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain


async def attest_address(
    msg: GetAddress, keychain: Keychain, coin: CoinInfo, address: str
) -> ContactInfo | None:
    """Attest `address` if it is a single-sig receive address on a standard
    receive path, otherwise None.

    No screen, so that the host can supply a contact with unused addresses. The
    Trezor signs only an address it derived itself, and the payer's Trezor
    checks the signature before it names the contact, so a host cannot get a
    foreign address attested. A host can still collect these non-expiring
    proofs of ownership without the user knowing.
    """
    from .keychain import validate_path_against_script_type

    if (
        msg.multisig
        or not contacts.is_attestable_path(msg.address_n)
        or not keychain.is_in_keychain(msg.address_n)
        or not validate_path_against_script_type(coin, msg)
        or not contacts.is_attestable_address(address)
    ):
        return None
    return await contacts.attest_address(coin.slip44, address)


def sanitize_output(txo: TxOutput) -> None:
    """A contact attestation names the owner of an external address only, and
    a payment request screen would not show the name."""
    from trezor.enums import OutputScriptType

    assert txo.contact is not None
    if (
        not contacts.check_fields(txo.contact)
        or not txo.address
        or txo.address_n
        or txo.multisig
        or txo.script_type == OutputScriptType.PAYTOOPRETURN
        or txo.payment_req_index is not None
    ):
        raise DataError("Invalid contact attestation.")


async def output_label(txo: TxOutput, coin: CoinInfo) -> str | None:
    """The contact name to show for `txo`, or None (`contacts.contact_label`)."""
    from .common import contacts_enabled

    if not contacts_enabled(coin) or txo.contact is None or txo.address is None:
        return None
    return await contacts.contact_label(txo.contact, coin.slip44, txo.address)
