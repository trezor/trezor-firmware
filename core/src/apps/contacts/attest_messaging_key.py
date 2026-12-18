from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import (
        ContactAttestMessagingKey,
        ContactMessagingKeyAttestation,
    )


async def attest_messaging_key(
    msg: ContactAttestMessagingKey,
) -> ContactMessagingKeyAttestation:
    """Sign the host's messaging key with the contact identity, once the user
    confirms, so that contacts can send this wallet messages.

    The attestation cannot move money: a payer's Trezor names an address only
    after the identity attested the address itself. It only says where to send
    messages for this identity.
    """
    from trezor import TR
    from trezor.crypto.curve import bip340
    from trezor.enums import ButtonRequestType
    from trezor.messages import ContactMessagingKeyAttestation
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from apps.common import contacts

    messaging_pubkey = msg.messaging_pubkey
    if len(messaging_pubkey) != contacts.PUBKEY_LEN or not bip340.verify_publickey(
        messaging_pubkey
    ):
        raise DataError("Invalid messaging pubkey")

    pubkey = await contacts.identity_pubkey()
    await confirm_properties(
        "contact_attest_messaging_key",
        "Allow contact messages",
        (("Contact ID", contacts.encode_contact_id(pubkey), True),),
        br_code=ButtonRequestType.Other,
        verb=TR.buttons__allow,
    )

    pubkey, signature = await contacts.attest_messaging_key(messaging_pubkey)
    return ContactMessagingKeyAttestation(pubkey=pubkey, signature=signature)
