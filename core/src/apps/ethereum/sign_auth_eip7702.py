from typing import TYPE_CHECKING

from .keychain import with_keychain_from_chain_id

if TYPE_CHECKING:
    from trezor.messages import EthereumAuth7702Signature, EthereumSignAuth7702

    from apps.common.keychain import Keychain

    from .definitions import Definitions


@with_keychain_from_chain_id
async def sign_auth_eip7702(
    msg: EthereumSignAuth7702,
    keychain: Keychain,
    defs: Definitions,
) -> EthereumAuth7702Signature:
    from trezor import TR
    from trezor.messages import EthereumAuth7702Signature
    from trezor.ui.layouts import show_continue_in_app

    from apps.common import paths

    from .sign_tx_eip1559 import confirm_eip7702, sign_eip7702

    address_n = msg.address_n
    await paths.validate_path(keychain, address_n)

    # Unlike in a transaction, the nonce comes from the host:
    # the authorization may be sent by another account.
    delegate_bytes = await confirm_eip7702(
        defs, address_n, msg.chain_id, msg.delegate, msg.nonce
    )
    signature = sign_eip7702(
        keychain.derive(address_n), msg.chain_id, delegate_bytes, msg.nonce
    )

    if delegate_bytes == b"\x00" * 20:  # -> revocation
        show_continue_in_app(TR.ethereum__revoke_done)
    else:
        show_continue_in_app(TR.ethereum__auth_done)

    return EthereumAuth7702Signature(
        signature_v=signature[0] - 27,
        signature_r=signature[1:33],
        signature_s=signature[33:],
    )
