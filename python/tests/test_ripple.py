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

import pytest

from trezorlib import messages, ripple

MULTISIG_ACCOUNT = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
PAYMENT = {"Amount": 1000000, "Destination": "r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"}


def test_payment_backwards_compatible() -> None:
    msg = ripple.create_sign_tx_msg(
        {"TransactionType": "Payment", "Payment": PAYMENT, "Fee": 10, "Sequence": 1}
    )
    assert msg.payment == messages.RipplePayment(
        amount=1000000, destination="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
    )
    assert msg.multisign is None
    assert msg.account is None
    assert msg.signer_list_set is None


def test_multisign_payment() -> None:
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Multisign": True,
            "Account": MULTISIG_ACCOUNT,
            "Payment": PAYMENT,
            "Fee": 30,
            "Sequence": 5,
        }
    )
    assert msg.multisign is True
    assert msg.account == MULTISIG_ACCOUNT


def test_multisign_missing_account() -> None:
    with pytest.raises(ValueError, match="missing Account"):
        ripple.create_sign_tx_msg(
            {
                "TransactionType": "Payment",
                "Multisign": True,
                "Payment": PAYMENT,
                "Fee": 30,
                "Sequence": 5,
            }
        )


def test_multisign_account_delete_rejected() -> None:
    with pytest.raises(ValueError, match="not supported"):
        ripple.create_sign_tx_msg(
            {
                "TransactionType": "AccountDelete",
                "Multisign": True,
                "Account": MULTISIG_ACCOUNT,
                "AccountDelete": {"Destination": PAYMENT["Destination"]},
                "Fee": 30,
                "Sequence": 5,
            }
        )


@pytest.mark.parametrize("wrapped", (True, False))
def test_signer_list_set(wrapped: bool) -> None:
    entries = [
        {"Account": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H", "SignerWeight": 1},
        {"Account": "rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", "SignerWeight": 2},
    ]
    if wrapped:
        entries = [{"SignerEntry": e} for e in entries]
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "SignerListSet",
            "SignerListSet": {"SignerQuorum": 2, "SignerEntries": entries},
            "Fee": 12,
            "Sequence": 3,
        }
    )
    assert msg.signer_list_set == messages.RippleSignerListSet(
        signer_quorum=2,
        signer_entries=[
            messages.RippleSignerEntry(
                account="rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H", signer_weight=1
            ),
            messages.RippleSignerEntry(
                account="rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", signer_weight=2
            ),
        ],
    )


def test_signer_list_delete() -> None:
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "SignerListSet",
            "SignerListSet": {"SignerQuorum": 0},
            "Fee": 12,
            "Sequence": 3,
        }
    )
    assert msg.signer_list_set is not None
    assert msg.signer_list_set.signer_quorum == 0
    assert msg.signer_list_set.signer_entries == []


@pytest.mark.parametrize(
    "transaction, error",
    (
        ({"SignerListSet": {}}, "missing SignerQuorum"),
        (
            {"SignerListSet": {"SignerQuorum": 1, "SignerEntries": [{"Account": "r"}]}},
            "signer entry fields missing",
        ),
        ({}, "missing SignerListSet object"),
        (
            {"SignerListSet": {"SignerQuorum": 0}, "Payment": PAYMENT},
            "exactly one transaction object",
        ),
    ),
)
def test_signer_list_set_invalid(transaction: dict, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        ripple.create_sign_tx_msg(
            {
                "TransactionType": "SignerListSet",
                "Fee": 12,
                "Sequence": 3,
                **transaction,
            }
        )
