from typing import TYPE_CHECKING

from . import seed

if TYPE_CHECKING:
    from trezor.messages import (
        CardanoAddress,
        CardanoAddressParametersType,
        CardanoGetAddress,
    )

    from apps.common.keychain import Keychain as Slip21Keychain


def _can_attest(parameters: CardanoAddressParametersType, address: str) -> bool:
    """Attest only a base address of an account's receive key, staked by the
    same account: the address that wallets show to receive."""
    from trezor.enums import CardanoAddressType

    from apps.common import contacts

    from .helpers.paths import ACCOUNT_PATH_LENGTH, CHAIN_STAKING_KEY
    from .seed import is_shelley_path

    address_n = parameters.address_n  # local_cache_attribute
    staking = parameters.address_n_staking  # local_cache_attribute
    return (
        parameters.address_type == CardanoAddressType.BASE
        and is_shelley_path(address_n)
        and contacts.is_attestable_path(address_n)
        and len(staking) == 5
        and staking[:ACCOUNT_PATH_LENGTH] == address_n[:ACCOUNT_PATH_LENGTH]
        and staking[3] == CHAIN_STAKING_KEY
        and staking[4] == 0
        and contacts.is_attestable_address(address)
    )


@seed.with_keychain
async def get_address(
    msg: CardanoGetAddress, keychain: seed.Keychain, slip21_keychain: Slip21Keychain
) -> CardanoAddress:
    from trezor import log, wire
    from trezor.messages import CardanoAddress

    from apps.common.address_mac import get_address_mac

    from . import addresses
    from .helpers.credential import (
        Credential,
        is_standard_own_address,
        should_show_credentials,
    )
    from .helpers.paths import SLIP44_ID
    from .helpers.utils import validate_network_info
    from .layout import show_cardano_address, show_credentials

    address_parameters = msg.address_parameters  # local_cache_attribute

    validate_network_info(msg.network_id, msg.protocol_magic)
    addresses.validate_address_parameters(address_parameters)

    try:
        address = addresses.derive_human_readable(
            keychain, address_parameters, msg.protocol_magic, msg.network_id
        )
    except ValueError as e:
        if __debug__:
            log.exception(__name__, e)
        raise wire.ProcessError("Deriving address failed")

    # The MAC vouches for the address in payment requests, so it is issued only
    # for an address that the wallet is known to fully control.
    mac = None
    if is_standard_own_address(address_parameters):
        mac = get_address_mac(
            address, SLIP44_ID, address_parameters.address_n, slip21_keychain
        )
    if msg.show_display:
        # _display_address
        if should_show_credentials(address_parameters):
            await show_credentials(
                Credential.payment_credential(address_parameters),
                Credential.stake_credential(address_parameters),
            )
        await show_cardano_address(
            address_parameters, address, msg.protocol_magic, chunkify=bool(msg.chunkify)
        )

    contact = None
    if msg.contact_attestation and _can_attest(address_parameters, address):
        from apps.common import contacts

        # No screen, so that the host can supply a contact with unused addresses.
        # The Trezor signs only an address it derived itself, and the payer's
        # Trezor checks the signature before it names the contact, so a host
        # cannot get a foreign address attested. A host can still collect these
        # non-expiring proofs of ownership without the user knowing.
        contact = await contacts.attest_address(SLIP44_ID, address)

    return CardanoAddress(address=address, mac=mac, contact=contact)
