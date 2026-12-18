from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import NostrAuthorizeContact, NostrContactAuthorization


async def authorize_contact(msg: NostrAuthorizeContact) -> NostrContactAuthorization:
    """Bind a contact name to a contact identity key, once the user confirms both.

    The returned MAC lets transaction signing show the name for an output whose
    address the identity attested (apps.common.contacts).
    """
    from trezor import TR
    from trezor.crypto.curve import bip340
    from trezor.enums import ButtonRequestType
    from trezor.messages import NostrContactAuthorization
    from trezor.ui.layouts import confirm_properties
    from trezor.wire import DataError

    from apps.common import contacts

    pubkey = msg.pubkey
    # A key that is not on the curve can never verify an attestation.
    if len(pubkey) != contacts.PUBKEY_LEN or not bip340.verify_publickey(pubkey):
        raise DataError("Invalid contact pubkey")
    name = contacts.display_name(msg.name)
    if name is None:
        raise DataError("Invalid contact name")

    # The user should compare the npub with the one the contact's own Trezor
    # shows (NostrGetPubkey with show_display): the host chose it.
    await confirm_properties(
        "nostr_authorize_contact",
        "Add contact",
        (
            ("Name", name, False),
            ("Nostr public key", contacts.encode_npub(pubkey), True),
        ),
        br_code=ButtonRequestType.Other,
        verb=TR.buttons__confirm,
    )

    return NostrContactAuthorization(mac=await contacts.name_mac(pubkey, name))
