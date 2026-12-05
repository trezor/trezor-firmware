# Serializes into the Ripple Format
#
# Inspired by https://github.com/miracle2k/ripple-python and https://github.com/ripple/ripple-lib
# Docs at https://wiki.ripple.com/Binary_Format and https://developers.ripple.com/transaction-common-fields.html
#
# The first four bits specify the field type (int16, int32, account..)
# the other four the record type (amount, fee, destination..) and then
# the actual data follow. This currently only supports the Payment,
# AccountDelete and SignerListSet transaction types, the fields that are
# required for them, and the Signers array of a multi-signed transaction.

from micropython import const
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from collections.abc import Sequence
    from typing import Any

    from trezor.messages import RippleSignTx
    from trezor.utils import Writer

    # (object_field_key, fields of the inner object as (field_type, field_key, value))
    ArrayItem = tuple[int, Sequence[tuple[int, int, Any]]]
    FieldValue = int | AnyBytes | str | tuple[ArrayItem, ...] | None
    Field = tuple[int, int, FieldValue]
    # (account, signing_pub_key, txn_signature)
    Signer = tuple[str, AnyBytes, AnyBytes]


_FIELD_TYPE_INT16 = const(1)
_FIELD_TYPE_INT32 = const(2)
_FIELD_TYPE_AMOUNT = const(6)
_FIELD_TYPE_VL = const(7)
_FIELD_TYPE_ACCOUNT = const(8)
_FIELD_TYPE_OBJECT = const(14)
_FIELD_TYPE_ARRAY = const(15)

_FIELD_KEY_SIGNER_ENTRY = const(11)  # SignerEntry inner object
_FIELD_KEY_SIGNER = const(16)  # Signer inner object

_OBJECT_END_MARKER = const(0xE1)
_ARRAY_END_MARKER = const(0xF1)


def serialize(
    msg: RippleSignTx,
    source_address: str,
    pubkey: AnyBytes,
    signature: AnyBytes | None = None,
    signer: Signer | None = None,
) -> bytearray:
    """Serialize the transaction.

    `source_address` is the Account field of the transaction. For a multi-signed
    transaction it is the multi-signed account and `pubkey` must be empty (the
    SigningPubKey field is then serialized as an empty blob). `signer`, if
    present, is serialized as a Signers array containing a single Signer.
    """
    payment = msg.payment
    account_delete = msg.account_delete
    signer_list_set = msg.signer_list_set

    signers: tuple[ArrayItem, ...] | None = None
    if signer is not None:
        signer_address, signer_pubkey, signer_signature = signer
        signers = (
            (
                _FIELD_KEY_SIGNER,
                (  # must be sorted the same way as the top-level fields
                    (_FIELD_TYPE_VL, 3, signer_pubkey),  # signingPubKey
                    (_FIELD_TYPE_VL, 4, signer_signature),  # txnSignature
                    (_FIELD_TYPE_ACCOUNT, 1, signer_address),  # account
                ),
            ),
        )

    # must be sorted numerically first by type and then by name
    fields_to_write: Sequence[Field]
    if payment is not None:
        fields_to_write = (  # field_type, field_key, value
            (_FIELD_TYPE_INT16, 2, 0),  # payment type is 0
            (_FIELD_TYPE_INT32, 2, msg.flags),  # flags
            (_FIELD_TYPE_INT32, 4, msg.sequence),  # sequence
            (_FIELD_TYPE_INT32, 14, payment.destination_tag),  # destinationTag
            (_FIELD_TYPE_INT32, 27, msg.last_ledger_sequence),  # lastLedgerSequence
            (_FIELD_TYPE_AMOUNT, 1, payment.amount),  # amount
            (_FIELD_TYPE_AMOUNT, 8, msg.fee),  # fee
            (_FIELD_TYPE_VL, 3, pubkey),  # signingPubKey
            (_FIELD_TYPE_VL, 4, signature),  # txnSignature
            (_FIELD_TYPE_ACCOUNT, 1, source_address),  # account
            (_FIELD_TYPE_ACCOUNT, 3, payment.destination),  # destination
            (_FIELD_TYPE_ARRAY, 3, signers),  # signers
        )
    elif signer_list_set is not None:
        signer_entries = tuple(
            (
                _FIELD_KEY_SIGNER_ENTRY,
                (
                    (_FIELD_TYPE_INT16, 3, entry.signer_weight),  # signerWeight
                    (_FIELD_TYPE_ACCOUNT, 1, entry.account),  # account
                ),
            )
            for entry in signer_list_set.signer_entries
        )
        fields_to_write = (  # SignerListSet transaction
            (_FIELD_TYPE_INT16, 2, 12),  # signerListSet type is 12
            (_FIELD_TYPE_INT32, 2, msg.flags),  # flags
            (_FIELD_TYPE_INT32, 4, msg.sequence),  # sequence
            (_FIELD_TYPE_INT32, 27, msg.last_ledger_sequence),  # lastLedgerSequence
            (_FIELD_TYPE_INT32, 35, signer_list_set.signer_quorum),  # signerQuorum
            (_FIELD_TYPE_AMOUNT, 8, msg.fee),  # fee
            (_FIELD_TYPE_VL, 3, pubkey),  # signingPubKey
            (_FIELD_TYPE_VL, 4, signature),  # txnSignature
            (_FIELD_TYPE_ACCOUNT, 1, source_address),  # account
            (_FIELD_TYPE_ARRAY, 3, signers),  # signers
            # signerEntries is omitted when the SignerList is being deleted
            (_FIELD_TYPE_ARRAY, 4, signer_entries or None),  # signerEntries
        )
    else:
        assert account_delete is not None
        fields_to_write = (  # AccountDelete transaction
            (_FIELD_TYPE_INT16, 2, 21),  # accountDelete type is 21
            (_FIELD_TYPE_INT32, 2, msg.flags),  # flags
            (_FIELD_TYPE_INT32, 4, msg.sequence),  # sequence
            (_FIELD_TYPE_INT32, 27, msg.last_ledger_sequence),  # lastLedgerSequence
            (_FIELD_TYPE_AMOUNT, 8, msg.fee),  # fee
            (_FIELD_TYPE_VL, 3, pubkey),  # signingPubKey
            (_FIELD_TYPE_VL, 4, signature),  # txnSignature
            (_FIELD_TYPE_ACCOUNT, 1, source_address),  # Holder account
            # Destination account for remaining XRP
            (_FIELD_TYPE_ACCOUNT, 3, account_delete.destination),
            (_FIELD_TYPE_ARRAY, 3, signers),  # signers
        )

    w = bytearray()
    for field_type, field_key, value in fields_to_write:
        _write(w, field_type, field_key, value)
    return w


def _write_header(w: Writer, field_type: int, field_key: int) -> None:
    if field_key <= 0xF:
        w.append((field_type << 4) | field_key)
    else:
        # this concerns two-bytes fields such as lastLedgerSequence
        w.append(field_type << 4)
        w.append(field_key)


def _write(w: Writer, field_type: int, field_key: int, value: FieldValue) -> None:
    from . import helpers

    if value is None:
        return

    _write_header(w, field_type, field_key)

    if field_type == _FIELD_TYPE_INT16:
        assert isinstance(value, int)
        w.extend(value.to_bytes(2, "big"))
    elif field_type == _FIELD_TYPE_INT32:
        assert isinstance(value, int)
        w.extend(value.to_bytes(4, "big"))
    elif field_type == _FIELD_TYPE_AMOUNT:
        assert isinstance(value, int)

        # serialize_amount
        if value < 0:
            raise ValueError("Only non-negative integers are supported")
        if value > helpers.MAX_ALLOWED_AMOUNT:
            raise ValueError("Value is too large")
        serialized_amount = bytearray(value.to_bytes(8, "big"))
        serialized_amount[0] &= 0x7F  # clear first bit to indicate XRP
        serialized_amount[0] |= 0x40  # set second bit to indicate positive number

        w.extend(serialized_amount)
    elif field_type == _FIELD_TYPE_ACCOUNT:
        assert isinstance(value, str)
        write_bytes_varint(w, helpers.decode_address(value))
    elif field_type == _FIELD_TYPE_VL:
        # XXX this should be AnyBytes, but that doesn't exist at runtime
        assert isinstance(value, (bytes, bytearray, memoryview))
        write_bytes_varint(w, value)
    elif field_type == _FIELD_TYPE_ARRAY:
        # STArray of STObjects, e.g. Signers or SignerEntries
        assert isinstance(value, tuple)
        for object_key, object_fields in value:
            _write_header(w, _FIELD_TYPE_OBJECT, object_key)
            for inner_type, inner_key, inner_value in object_fields:
                _write(w, inner_type, inner_key, inner_value)
            w.append(_OBJECT_END_MARKER)
        w.append(_ARRAY_END_MARKER)
    else:
        raise ValueError("Unknown field type")


def write_bytes_varint(w: Writer, value: AnyBytes) -> None:
    """Serialize a variable length bytes."""
    append = w.append  # local_cache_attribute

    # write_varint
    # Implements variable-length int encoding from Ripple.
    # See: https://ripple.com/wiki/Binary_Format#Variable_Length_Data_Encoding
    val = len(value)
    if val < 0:
        raise ValueError("Only non-negative integers are supported")
    elif val < 192:
        append(val)
    elif val <= 12480:
        val -= 193
        append(193 + rshift(val, 8))
        append(val & 0xFF)
    elif val <= 918744:
        val -= 12481
        append(241 + rshift(val, 16))
        append(rshift(val, 8) & 0xFF)
        append(val & 0xFF)
    else:
        raise ValueError("Value is too large")

    w.extend(value)


def rshift(val: int, n: int) -> int:
    """
    Implements signed right-shift.
    See: http://stackoverflow.com/a/5833119/15677
    """
    return (val % 0x1_0000_0000) >> n
