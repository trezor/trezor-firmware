from typing import TYPE_CHECKING

from trezor.crypto import base58
from trezor.wire import DataError

from apps.common.keychain import with_slip44_keychain

from . import CURVE, PATTERNS, SLIP44_ID
from .transaction import Transaction, replace_blockhash
from .types import AdditionalTxInfo, is_address_reference

if TYPE_CHECKING:
    from trezor.messages import SolanaSignTx, SolanaTxSignature

    from apps.common.keychain import Keychain as Slip21Keychain
    from apps.common.payment_request import PaymentRequestVerifier


@with_slip44_keychain(
    *PATTERNS, slip44_id=SLIP44_ID, curve=CURVE, slip21_namespaces=[[b"SLIP-0024"]]
)
async def sign_tx(
    msg: SolanaSignTx,
    keychain: Slip21Keychain,
) -> SolanaTxSignature:
    from trezor import TR
    from trezor.crypto.curve import ed25519
    from trezor.messages import SolanaTxSignature
    from trezor.ui.layouts import show_continue_in_app

    from apps.common import seed

    node = keychain.derive(msg.address_n)
    signer_public_key = seed.remove_ed25519_prefix(node.public_key())

    if msg.payment_req:
        from apps.common.payment_request import PaymentRequestVerifier

        verifier = PaymentRequestVerifier(msg.payment_req, SLIP44_ID, keychain)
    else:
        verifier = None

    # The review has a scope of its own so that the parsed transaction can be
    # freed before the serialized one is copied below.
    blockhash_offset = await _review_tx(msg, signer_public_key, verifier)

    serialized_tx = msg.serialized_tx

    # Whether the field holds a durable nonce, which must stay as it is, depends on
    # the state of the chain, so it is up to the host not to ask for a replacement.
    if msg.replace_blockhash:
        from trezor.messages import SolanaBlockhash, SolanaBlockhashRequest
        from trezor.wire.context import call

        recent_blockhash = await call(SolanaBlockhashRequest(), SolanaBlockhash)
        serialized_tx = replace_blockhash(
            serialized_tx, blockhash_offset, recent_blockhash.blockhash
        )

    signature = ed25519.sign(node.private_key(), serialized_tx)
    show_continue_in_app(TR.send__transaction_signed)
    return SolanaTxSignature(signature=signature)


async def _review_tx(
    msg: SolanaSignTx,
    signer_public_key: bytes,
    verifier: PaymentRequestVerifier | None,
) -> int:
    """
    Shows the transaction to the user. Returns the offset of the blockhash in the
    serialized transaction.
    """
    from trezor import TR
    from trezor.enums import ButtonRequestType
    from trezor.ui.layouts import confirm_metadata, confirm_solana_blind_signing

    from .layout import confirm_transaction
    from .predefined_transaction import (
        get_native_transfer_instructions,
        get_token_transfer_instructions,
        try_confirm_predefined_transaction,
    )

    address_n = msg.address_n  # local_cache_attribute

    try:
        transaction: Transaction = Transaction(msg.serialized_tx)
    except Exception:
        raise DataError("Invalid transaction")

    # The blockhash that is about to be replaced is not shown.
    blockhash = None if msg.replace_blockhash else transaction.blockhash

    skip_review = False
    if transaction.blind_signing:
        # reviewing a lengthy transaction may run into timeouts on the host
        skip_review = await confirm_solana_blind_signing()

    if not skip_review and transaction.required_signers_count > 1:
        await confirm_metadata(
            "multiple_signers",
            TR.solana__multiple_signers,
            TR.solana__transaction_requires_x_signers_template.format(
                transaction.required_signers_count
            ),
            br_code=ButtonRequestType.Other,
        )

    if _has_unsupported_instructions(transaction):
        fee = None
    else:
        fee = transaction.calculate_fee()

    additional_tx_info = AdditionalTxInfo.from_solana_tx_additional_info(
        msg.additional_info
    )

    if verifier is not None:
        visible_instructions = transaction.get_visible_instructions()
        transfer_instructions = get_native_transfer_instructions(visible_instructions)
        if transfer_instructions:
            for transfer_instruction in transfer_instructions:
                if is_address_reference(transfer_instruction.recipient_account):
                    raise DataError(
                        "Payment request cannot be used with ALT-referenced accounts"
                    )
                verifier.add_output(
                    transfer_instruction.lamports,
                    base58.encode(transfer_instruction.recipient_account[0]),
                )
        else:
            token_transfer_instructions = get_token_transfer_instructions(
                visible_instructions
            )
            for transfer_token_instruction in token_transfer_instructions:
                if is_address_reference(transfer_token_instruction.destination_account):
                    raise DataError(
                        "Payment request cannot be used with ALT-referenced accounts"
                    )
                verifier.add_output(
                    transfer_token_instruction.amount,
                    base58.encode(transfer_token_instruction.destination_account[0]),
                )

        verifier.verify()

    if not skip_review and not await try_confirm_predefined_transaction(
        transaction,
        fee,
        address_n,
        signer_public_key,
        blockhash,
        additional_tx_info,
        msg.payment_req,
        bool(msg.chunkify),
    ):
        await confirm_instructions(
            address_n, signer_public_key, transaction, additional_tx_info
        )
        await confirm_transaction(blockhash, fee)

    return transaction.blockhash_offset


def _has_unsupported_instructions(transaction: Transaction) -> bool:
    visible_instructions = transaction.get_visible_instructions()
    for instruction in visible_instructions:
        if not (
            instruction.is_program_supported and instruction.is_instruction_supported
        ):
            return True
    return False


async def confirm_instructions(
    signer_path: list[int],
    signer_public_key: bytes,
    transaction: Transaction,
    additional_info: AdditionalTxInfo,
) -> None:
    visible_instructions = transaction.get_visible_instructions()
    instructions_count = len(visible_instructions)
    for instruction_index, instruction in enumerate(visible_instructions, 1):
        if not instruction.is_program_supported:
            from .layout import confirm_unsupported_program_confirm

            await confirm_unsupported_program_confirm(
                instruction,
                instructions_count,
                instruction_index,
                signer_path,
                signer_public_key,
            )
        elif not instruction.is_instruction_supported:
            from .layout import confirm_unsupported_instruction_confirm

            await confirm_unsupported_instruction_confirm(
                instruction,
                instructions_count,
                instruction_index,
                signer_path,
                signer_public_key,
            )
        else:
            from .layout import confirm_instruction

            await confirm_instruction(
                instruction,
                instructions_count,
                instruction_index,
                signer_path,
                signer_public_key,
                additional_info.definitions,
            )
