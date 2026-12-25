from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trezor.messages import ContactGetIdentity, ContactIdentity


async def get_identity(msg: ContactGetIdentity) -> ContactIdentity:
    """This wallet's contact identity, shown as a contact ID on request so that
    another user can compare it before adding the contact."""
    from trezor.messages import ContactIdentity

    from apps.common import contacts

    pubkey = await contacts.identity_pubkey()

    if msg.show_display:
        from trezor.ui.layouts import show_pubkey

        await show_pubkey(
            contacts.encode_contact_id(pubkey),
            "Contact ID",
            br_name="show_contact_id",
        )

    return ContactIdentity(pubkey=pubkey)
