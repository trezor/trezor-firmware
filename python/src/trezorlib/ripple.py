# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import messages
from .protobuf import dict_to_proto
from .tools import dict_from_camelcase, workflow

if TYPE_CHECKING:
    from .client import Session
    from .tools import Address

REQUIRED_FIELDS = ("Fee", "Sequence", "TransactionType")
REQUIRED_PAYMENT_FIELDS = ("Amount", "Destination")
REQUIRED_ACCOUNT_DELETE_FIELDS = ("Destination",)
REQUIRED_SIGNER_ENTRY_FIELDS = ("Account", "SignerWeight")
TRANSACTION_TYPES = ("Payment", "AccountDelete", "SignerListSet")
MULTISIGN_TRANSACTION_TYPES = ("Payment", "SignerListSet")


def get_address(*args: Any, **kwargs: Any) -> str:
    return get_authenticated_address(*args, **kwargs).address


@workflow(capability=messages.Capability.Ripple)
def get_authenticated_address(
    session: Session,
    address_n: Address,
    show_display: bool = False,
    chunkify: bool = False,
) -> messages.RippleAddress:
    return session.call(
        messages.RippleGetAddress(
            address_n=address_n, show_display=show_display, chunkify=chunkify
        ),
        expect=messages.RippleAddress,
    )


@workflow(capability=messages.Capability.Ripple)
def sign_tx(
    session: Session,
    address_n: Address,
    msg: messages.RippleSignTx,
    chunkify: bool = False,
    payment_req: messages.PaymentRequest | None = None,
) -> messages.RippleSignedTx:
    msg.address_n = address_n
    msg.chunkify = chunkify
    msg.payment_req = payment_req
    return session.call(msg, expect=messages.RippleSignedTx)


def create_sign_tx_msg(transaction: dict) -> messages.RippleSignTx:
    """Create a RippleSignTx message from a JSON-like dict.

    Besides the common fields, the dict must contain exactly one object named
    after the transaction type (`Payment`, `AccountDelete` or `SignerListSet`).

    To co-sign a transaction as a member of another account's SignerList, set
    `"Multisign": true` and `"Account"` to the multi-signed account.
    """
    if not all(transaction.get(k) for k in REQUIRED_FIELDS):
        raise ValueError("Some of the required fields missing")
    tx_type = transaction["TransactionType"]
    if tx_type not in TRANSACTION_TYPES:
        raise ValueError(
            "Only Payment, AccountDelete and SignerListSet transaction types are supported"
        )
    if sum(1 for t in TRANSACTION_TYPES if t in transaction) > 1:
        raise ValueError("Transaction must contain exactly one transaction object")
    if tx_type not in transaction:
        raise ValueError(f"{tx_type} transaction missing {tx_type} object")
    if tx_type == "Payment":
        if not all(transaction["Payment"].get(k) for k in REQUIRED_PAYMENT_FIELDS):
            raise ValueError("Some of the required payment fields missing")
    elif tx_type == "AccountDelete":
        if not all(
            transaction["AccountDelete"].get(k) for k in REQUIRED_ACCOUNT_DELETE_FIELDS
        ):
            raise ValueError("Some of the required account delete fields missing")
    elif tx_type == "SignerListSet":
        transaction = _normalize_signer_list_set(transaction)

    if transaction.get("Multisign"):
        if tx_type not in MULTISIGN_TRANSACTION_TYPES:
            raise ValueError(f"Multisign is not supported for {tx_type}")
        if not transaction.get("Account"):
            raise ValueError("Multisign transaction missing Account")

    converted = dict_from_camelcase(transaction)
    return dict_to_proto(messages.RippleSignTx, converted)


def _normalize_signer_list_set(transaction: dict) -> dict:
    signer_list_set = dict(transaction["SignerListSet"])
    if signer_list_set.get("SignerQuorum") is None:
        raise ValueError("SignerListSet missing SignerQuorum")
    entries = []
    for entry in signer_list_set.get("SignerEntries", []):
        # accept the xrpl.js / rippled form {"SignerEntry": {...}} as well
        entry = entry.get("SignerEntry", entry)
        if not all(entry.get(k) for k in REQUIRED_SIGNER_ENTRY_FIELDS):
            raise ValueError("Some of the required signer entry fields missing")
        entries.append(
            {"Account": entry["Account"], "SignerWeight": entry["SignerWeight"]}
        )
    signer_list_set["SignerEntries"] = entries
    return {**transaction, "SignerListSet": signer_list_set}
