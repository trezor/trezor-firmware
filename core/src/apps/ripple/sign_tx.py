from typing import TYPE_CHECKING

from trezor.messages import RipplePayment, RippleSignedTx

from apps.common.keychain import auto_keychain

if TYPE_CHECKING:
    from trezor.messages import RippleSignTx

    from apps.common.keychain import Keychain


# NOTE: it is one big function because that way it is the most flash-space-efficient
@auto_keychain(__name__, slip21_namespaces=[[b"SLIP-0024"]])
async def sign_tx(msg: RippleSignTx, keychain: Keychain) -> RippleSignedTx:
    from trezor import TR, wire
    from trezor.crypto import der
    from trezor.crypto.curve import secp256k1
    from trezor.crypto.hashlib import sha512
    from trezor.ui.layouts import show_continue_in_app, show_warning
    from trezor.wire import ProcessError

    from apps.common import paths

    from . import SLIP44_ID, helpers, layout
    from .serialize import serialize

    payment = msg.payment
    account_delete = msg.account_delete
    signer_list_set = msg.signer_list_set
    if (
        (payment is not None)
        + (account_delete is not None)
        + (signer_list_set is not None)
    ) != 1:
        raise wire.DataError("Invalid transaction type")
    if msg.payment_req and payment is None:
        raise wire.DataError("Payment request requires a Payment transaction")

    await paths.validate_path(keychain, msg.address_n)

    node = keychain.derive(msg.address_n)
    pubkey = node.public_key()
    signer_address = helpers.address_from_public_key(pubkey)

    if msg.multisign:
        # Signing as one of the signers in the SignerList of `msg.account`,
        # see https://xrpl.org/docs/concepts/accounts/multi-signing
        if account_delete is not None or msg.payment_req:
            raise wire.DataError("Transaction type not supported for multisign")
        source_address = msg.account
        if not source_address:
            raise wire.DataError("Missing multisign account")
        # A multi-signed transaction has an empty SigningPubKey
        tx_pubkey = b""
    else:
        if msg.account is not None and msg.account != signer_address:
            raise wire.DataError("Account does not match the signing key")
        source_address = signer_address
        tx_pubkey = pubkey
    # also validates the address checksum
    signer_account_id = helpers.decode_address(signer_address)
    source_account_id = helpers.decode_address(source_address)
    if msg.multisign and source_account_id == signer_account_id:
        raise wire.DataError("Multisign account must differ from signer")

    if payment is not None and payment.amount > helpers.MAX_ALLOWED_AMOUNT:
        raise ProcessError("Amount exceeds maximum allowed amount.")

    if signer_list_set is not None:
        entries = signer_list_set.signer_entries
        if signer_list_set.signer_quorum == 0:
            # quorum 0 without entries deletes the SignerList
            if entries:
                raise wire.DataError("Signer entries must be empty to delete list")
        else:
            if not 1 <= len(entries) <= helpers.MAX_SIGNER_ENTRIES:
                raise wire.DataError("Invalid number of signer entries")
            total_weight = 0
            seen: list[bytes] = []
            for entry in entries:
                if not 1 <= entry.signer_weight <= helpers.MAX_SIGNER_WEIGHT:
                    raise wire.DataError("Invalid signer weight")
                account_id = helpers.decode_address(entry.account)
                if account_id in seen or account_id == source_account_id:
                    raise wire.DataError("Invalid signer account")
                seen.append(account_id)
                total_weight += entry.signer_weight
            if signer_list_set.signer_quorum > total_weight:
                raise wire.DataError("Quorum exceeds total signer weight")

    # Setting canonical flag
    # Our ECDSA implementation already returns fully-canonical signatures,
    # so we're enforcing it in the transaction using the designated flag
    # - see https://wiki.ripple.com/Transaction_Malleability#Using_Fully-Canonical_Signatures
    # - see https://github.com/trezor/trezor-crypto/blob/3e8974ff8871263a70b7fbb9a27a1da5b0d810f7/ecdsa.c#L791
    # NOTE: in multisign mode, the other signers must sign the transaction
    # with this flag set as well.
    msg.flags |= helpers.FLAG_FULLY_CANONICAL

    tx = serialize(msg, source_address, tx_pubkey)
    if msg.multisign:
        # Multi-signing data is prefixed with 'SMT' and suffixed with the
        # AccountID of the signer, so that the signature is bound to the signer.
        to_sign = helpers.HASH_TX_MULTISIGN.to_bytes(4, "big") + tx + signer_account_id
    else:
        to_sign = helpers.HASH_TX_SIGN.to_bytes(4, "big") + tx

    if msg.fee < helpers.MIN_FEE or msg.fee > helpers.MAX_FEE:
        raise ProcessError("Fee must be in the range of 10 to 10,000 drops")

    if msg.multisign:
        await layout.confirm_multisign(
            source_address, signer_address, msg.address_n, bool(msg.chunkify)
        )

    if msg.payment_req:
        assert RipplePayment.is_type_of(payment)
        from apps.common.payment_request import PaymentRequestVerifier

        verifier = PaymentRequestVerifier(msg.payment_req, SLIP44_ID, keychain)
        address = payment.destination
        if payment.destination_tag is not None:
            address += f"?dt={payment.destination_tag}"
        verifier.add_output(payment.amount, address)
        verifier.verify()
        await layout.require_confirm_payment_request(
            address, msg.payment_req, msg.address_n
        )
        await layout.require_confirm_total(payment.amount + msg.fee, msg.fee)
    elif payment is not None:
        if payment.destination_tag is not None:
            await layout.require_confirm_destination_tag(payment.destination_tag)
        else:
            await show_warning(
                br_name="confirm_destination_tag",
                content=TR.ripple__destination_tag_missing,
            )

        await layout.require_confirm_tx(
            payment.destination, payment.amount, chunkify=bool(msg.chunkify)
        )

        await layout.require_confirm_total(payment.amount + msg.fee, msg.fee)
    elif signer_list_set is not None:
        await layout.confirm_signer_list_set(
            signer_list_set.signer_quorum,
            signer_list_set.signer_entries,
            msg.fee,
            bool(msg.chunkify),
        )
    else:
        assert account_delete is not None
        await layout.confirm_account_deletion(
            source_address,
            msg.address_n,
            account_delete.destination,
            msg.fee,
            bool(msg.chunkify),
        )

    # Signs and encodes signature into DER format
    first_half_of_sha512 = sha512(to_sign).digest()[:32]
    sig = secp256k1.sign(node.private_key(), first_half_of_sha512)
    sig_encoded = der.encode_signature(sig)

    if msg.multisign:
        tx = serialize(
            msg, source_address, tx_pubkey, signer=(signer_address, pubkey, sig_encoded)
        )
    else:
        tx = serialize(msg, source_address, pubkey, sig_encoded)
    show_continue_in_app(TR.send__transaction_signed)
    return RippleSignedTx(signature=sig_encoded, serialized_tx=tx)
