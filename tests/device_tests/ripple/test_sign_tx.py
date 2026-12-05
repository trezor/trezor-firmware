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
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import Cancelled, TrezorFailure
from trezorlib.tools import parse_path

pytestmark = [pytest.mark.altcoin, pytest.mark.ripple, pytest.mark.models("core")]


@pytest.mark.parametrize("chunkify", (True, False))
def test_ripple_sign_simple_tx(session: Session, chunkify: bool):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 100000000,
                "Destination": "rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws",
            },
            "Flags": 0x80000000,
            "Fee": 100000,
            "Sequence": 25,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/0"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "3045022100e243ef623675eeeb95965c35c3e06d63a9fc68bb37e17dc87af9c0af83ec057e02206ca8aa5eaab8396397aef6d38d25710441faf7c79d292ee1d627df15ad9346c0"
    )
    assert (
        resp.serialized_tx.hex()
        == "12000022800000002400000019614000000005f5e1006840000000000186a0732102131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe474473045022100e243ef623675eeeb95965c35c3e06d63a9fc68bb37e17dc87af9c0af83ec057e02206ca8aa5eaab8396397aef6d38d25710441faf7c79d292ee1d627df15ad9346c081148fb40e1ffa5d557ce9851a535af94965e0dd098883147148ebebf7304ccdf1676fefcf9734cf1e780826"
    )

    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 1,
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
            },
            "Fee": 10,
            "Sequence": 1,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/2"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "3044022069900e6e578997fad5189981b74b16badc7ba8b9f1052694033fa2779113ddc002206c8006ada310edf099fb22c0c12073550c8fc73247b236a974c5f1144831dd5f"
    )
    assert (
        resp.serialized_tx.hex()
        == "1200002280000000240000000161400000000000000168400000000000000a732103dbed1e77cb91a005e2ec71afbccce5444c9be58276665a3859040f692de8fed274463044022069900e6e578997fad5189981b74b16badc7ba8b9f1052694033fa2779113ddc002206c8006ada310edf099fb22c0c12073550c8fc73247b236a974c5f1144831dd5f8114bdf86f3ae715ba346b7772ea0e133f48828b766483148fb40e1ffa5d557ce9851a535af94965e0dd0988"
    )

    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 100000009,
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
                "DestinationTag": 123456,
            },
            "Flags": 0,
            "Fee": 100,
            "Sequence": 100,
            "LastLedgerSequence": 333111,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/2"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "30450221008770743a472bb2d1c746a53ef131cc17cc118d538ec910ca928d221db4494cf702201e4ef242d6c3bff110c3cc3897a471fed0f5ac10987ea57da63f98dfa01e94df"
    )
    assert (
        resp.serialized_tx.hex()
        == "120000228000000024000000642e0001e240201b00051537614000000005f5e109684000000000000064732103dbed1e77cb91a005e2ec71afbccce5444c9be58276665a3859040f692de8fed2744730450221008770743a472bb2d1c746a53ef131cc17cc118d538ec910ca928d221db4494cf702201e4ef242d6c3bff110c3cc3897a471fed0f5ac10987ea57da63f98dfa01e94df8114bdf86f3ae715ba346b7772ea0e133f48828b766483148fb40e1ffa5d557ce9851a535af94965e0dd0988"
    )


def test_ripple_sign_invalid_fee(session: Session):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 1,
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
            },
            "Flags": 1,
            "Fee": 1,
            "Sequence": 1,
        }
    )
    with pytest.raises(
        TrezorFailure,
        match="ProcessError: Fee must be in the range of 10 to 10,000 drops",
    ):
        ripple.sign_tx(session, parse_path("m/44h/144h/0h/0/2"), msg)


@pytest.mark.models("core")
def test_signtx_payment_req(session: Session):
    from trezorlib import ethereum, misc

    from ..payment_req import CoinPurchaseMemo, make_payment_request

    memo = CoinPurchaseMemo(
        amount="6.36 ETH",
        coin_name="Ethereum",
        slip44=60,
        address_n=parse_path("m/44h/60h/0h"),
    )
    memo.address_resp = ethereum.get_authenticated_address(session, memo.address_n)

    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 100000000,
                "Destination": "rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws",
            },
            "Flags": 0x80000000,
            "Fee": 100000,
            "Sequence": 25,
        }
    )
    nonce = misc.get_nonce(session)
    payment_req = make_payment_request(
        recipient_name="trezor.io",
        slip44=144,
        outputs=[(msg.payment.amount, msg.payment.destination)],
        memos=[memo],
        nonce=nonce,
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/0"), msg, payment_req=payment_req
    )
    assert (
        resp.signature.hex()
        == "3045022100e243ef623675eeeb95965c35c3e06d63a9fc68bb37e17dc87af9c0af83ec057e02206ca8aa5eaab8396397aef6d38d25710441faf7c79d292ee1d627df15ad9346c0"
    )
    assert (
        resp.serialized_tx.hex()
        == "12000022800000002400000019614000000005f5e1006840000000000186a0732102131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe474473045022100e243ef623675eeeb95965c35c3e06d63a9fc68bb37e17dc87af9c0af83ec057e02206ca8aa5eaab8396397aef6d38d25710441faf7c79d292ee1d627df15ad9346c081148fb40e1ffa5d557ce9851a535af94965e0dd098883147148ebebf7304ccdf1676fefcf9734cf1e780826"
    )

    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 100000009,
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
                "DestinationTag": 123456,
            },
            "Flags": 0,
            "Fee": 100,
            "Sequence": 100,
            "LastLedgerSequence": 333111,
        }
    )
    nonce = misc.get_nonce(session)
    address = f"{msg.payment.destination}?dt={msg.payment.destination_tag}"
    payment_req = make_payment_request(
        recipient_name="trezor.io",
        slip44=144,
        outputs=[(msg.payment.amount, address)],
        memos=[memo],
        nonce=nonce,
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/2"), msg, payment_req=payment_req
    )
    assert (
        resp.signature.hex()
        == "30450221008770743a472bb2d1c746a53ef131cc17cc118d538ec910ca928d221db4494cf702201e4ef242d6c3bff110c3cc3897a471fed0f5ac10987ea57da63f98dfa01e94df"
    )
    assert (
        resp.serialized_tx.hex()
        == "120000228000000024000000642e0001e240201b00051537614000000005f5e109684000000000000064732103dbed1e77cb91a005e2ec71afbccce5444c9be58276665a3859040f692de8fed2744730450221008770743a472bb2d1c746a53ef131cc17cc118d538ec910ca928d221db4494cf702201e4ef242d6c3bff110c3cc3897a471fed0f5ac10987ea57da63f98dfa01e94df8114bdf86f3ae715ba346b7772ea0e133f48828b766483148fb40e1ffa5d557ce9851a535af94965e0dd0988"
    )

    # DestinationTag == 0 is a valid tag and must not be treated as "no tag".
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Payment": {
                "Amount": 100000009,
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
                "DestinationTag": 0,
            },
            "Flags": 0,
            "Fee": 100,
            "Sequence": 100,
            "LastLedgerSequence": 333111,
        }
    )
    nonce = misc.get_nonce(session)
    address = f"{msg.payment.destination}?dt={msg.payment.destination_tag}"
    payment_req = make_payment_request(
        recipient_name="trezor.io",
        slip44=144,
        outputs=[(msg.payment.amount, address)],
        memos=[memo],
        nonce=nonce,
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/2"), msg, payment_req=payment_req
    )
    assert (
        resp.signature.hex()
        == "3044022034503ece085fcdbc5a9b64bad5bf4a3fec9337fbb24ced9a0ef8dc73918c963202204fdd102d7e406434de14a007dddaa19da69df91ccde2c06e544e29f9d37a2a04"
    )
    assert (
        resp.serialized_tx.hex()
        == "120000228000000024000000642e00000000201b00051537614000000005f5e109684000000000000064732103dbed1e77cb91a005e2ec71afbccce5444c9be58276665a3859040f692de8fed274463044022034503ece085fcdbc5a9b64bad5bf4a3fec9337fbb24ced9a0ef8dc73918c963202204fdd102d7e406434de14a007dddaa19da69df91ccde2c06e544e29f9d37a2a048114bdf86f3ae715ba346b7772ea0e133f48828b766483148fb40e1ffa5d557ce9851a535af94965e0dd0988"
    )


@pytest.mark.parametrize("chunkify", (True, False))
def test_signtx_account_delete(session: Session, chunkify: bool):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "AccountDelete",
            "AccountDelete": {
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
            },
            "Flags": 0,
            "Fee": 100,
            "Sequence": 100,
            "LastLedgerSequence": 333111,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/2"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "304402204e5380e0d81f20c45b92710ec27a214e2f0650e315f0ef737754bba418f7cca902202e77c5fcb7443b648f09e8089ca24f1b8cd1ade51713fd1f1163d29ff6a489d5"
    )
    assert (
        resp.serialized_tx.hex()
        == "12001522800000002400000064201b00051537684000000000000064732103dbed1e77cb91a005e2ec71afbccce5444c9be58276665a3859040f692de8fed27446304402204e5380e0d81f20c45b92710ec27a214e2f0650e315f0ef737754bba418f7cca902202e77c5fcb7443b648f09e8089ca24f1b8cd1ade51713fd1f1163d29ff6a489d58114bdf86f3ae715ba346b7772ea0e133f48828b766483148fb40e1ffa5d557ce9851a535af94965e0dd0988"
    )


def test_signtx_cancel(session: Session):

    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "AccountDelete",
            "AccountDelete": {
                "Destination": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H",
            },
            "Flags": 0,
            "Fee": 100,
            "Sequence": 100,
            "LastLedgerSequence": 333111,
        }
    )

    def input_flow():
        yield
        session.cancel()

    with pytest.raises(Cancelled), session.test_ctx as client:
        client.set_input_flow(input_flow)
        ripple.sign_tx(session, parse_path("m/44h/144h/0h/0/2"), msg)


MULTISIG_ACCOUNT = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
SIGNER_ENTRIES = [
    {"Account": "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H", "SignerWeight": 1},
    {"Account": "rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", "SignerWeight": 1},
    {"Account": "r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C", "SignerWeight": 2},
]

# Expected values below were cross-checked against xrpl-py's
# encode_for_multisigning / encode_for_signing and keypairs.is_valid_message.


@pytest.mark.parametrize("chunkify", (True, False))
def test_signtx_multisign_payment(session: Session, chunkify: bool):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Multisign": True,
            "Account": MULTISIG_ACCOUNT,
            "Payment": {
                "Amount": 1000000,
                "Destination": "r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C",
            },
            "Flags": 0x80000000,
            "Fee": 30,
            "Sequence": 5,
            "LastLedgerSequence": 1000,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/0"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "3044022073c242bf802d25b67fbfbd87a5eba7f29c044c42b2a268bab3900f323a1780c702201fab5b1b7d65df7aa5dd2816410020433b24a1d8a66f40a4ddd2456d53f65bf1"
    )
    assert (
        resp.serialized_tx.hex()
        == "12000022800000002400000005201b000003e86140000000000f424068400000000000001e73008114b5f762798a53d543a014caf8b297cff8f2f937e88314e851bbbe79e328e43d68f43445368133df5fba5af3e010732102131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe474463044022073c242bf802d25b67fbfbd87a5eba7f29c044c42b2a268bab3900f323a1780c702201fab5b1b7d65df7aa5dd2816410020433b24a1d8a66f40a4ddd2456d53f65bf181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1f1"
    )

    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Multisign": True,
            "Account": MULTISIG_ACCOUNT,
            "Payment": {
                "Amount": 1000000,
                "Destination": "r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C",
                "DestinationTag": 12345,
            },
            "Flags": 0,  # the device sets tfFullyCanonicalSig
            "Fee": 30,
            "Sequence": 5,
            "LastLedgerSequence": 1000,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/0h/0/2"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "3044022023b1e1dcb7befd92aad77413e12a1462e399528b1617fed05207cb420c03bafa02204caa4a81a7f27ba124c9186a3c0edb887756f9ead82e4c1de0af3f663a688e4f"
    )
    assert (
        resp.serialized_tx.hex()
        == "120000228000000024000000052e00003039201b000003e86140000000000f424068400000000000001e73008114b5f762798a53d543a014caf8b297cff8f2f937e88314e851bbbe79e328e43d68f43445368133df5fba5af3e010732103dbed1e77cb91a005e2ec71afbccce5444c9be58276665a3859040f692de8fed274463044022023b1e1dcb7befd92aad77413e12a1462e399528b1617fed05207cb420c03bafa02204caa4a81a7f27ba124c9186a3c0edb887756f9ead82e4c1de0af3f663a688e4f8114bdf86f3ae715ba346b7772ea0e133f48828b7664e1f1"
    )


@pytest.mark.parametrize("chunkify", (True, False))
def test_signtx_signer_list_set(session: Session, chunkify: bool):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "SignerListSet",
            "SignerListSet": {
                "SignerQuorum": 2,
                # the rippled / xrpl.js wrapped form is accepted too
                "SignerEntries": [{"SignerEntry": e} for e in SIGNER_ENTRIES],
            },
            "Flags": 0x80000000,
            "Fee": 12,
            "Sequence": 3,
            "LastLedgerSequence": 2000,
        }
    )
    resp = ripple.sign_tx(
        session, parse_path("m/44h/144h/1h/0/0"), msg, chunkify=chunkify
    )
    assert (
        resp.signature.hex()
        == "3044022027c1fa87243cb96e3975d2ad6dfe0ae61002fd49da88b763ded963539d6491aa02201426f256df2cc090201ffd2d92703cf456f97e9b8aefce8dd167655fe9641f55"
    )
    assert (
        resp.serialized_tx.hex()
        == "12000c22800000002400000003201b000007d020230000000268400000000000000c732103ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c74463044022027c1fa87243cb96e3975d2ad6dfe0ae61002fd49da88b763ded963539d6491aa02201426f256df2cc090201ffd2d92703cf456f97e9b8aefce8dd167655fe9641f558114c0426cfcb532e7523bd87b14e12c24c85121aaaaf4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f1"
    )


def test_signtx_signer_list_delete(session: Session):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "SignerListSet",
            "SignerListSet": {"SignerQuorum": 0},
            "Flags": 0x80000000,
            "Fee": 12,
            "Sequence": 4,
        }
    )
    resp = ripple.sign_tx(session, parse_path("m/44h/144h/1h/0/0"), msg)
    assert (
        resp.signature.hex()
        == "3044022017e8cc9afc9f588a4336319c7209028d61147a1d44f6ddca8f5599eb51ee268d02200cb24f7a6328b84881c467f65e033c477c73f94c612a3ddc2ddf841ca126c273"
    )
    assert (
        resp.serialized_tx.hex()
        == "12000c2280000000240000000420230000000068400000000000000c732103ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c74463044022017e8cc9afc9f588a4336319c7209028d61147a1d44f6ddca8f5599eb51ee268d02200cb24f7a6328b84881c467f65e033c477c73f94c612a3ddc2ddf841ca126c2738114c0426cfcb532e7523bd87b14e12c24c85121aaaa"
    )


def test_signtx_multisign_signer_list_set(session: Session):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "SignerListSet",
            "Multisign": True,
            "Account": MULTISIG_ACCOUNT,
            "SignerListSet": {"SignerQuorum": 3, "SignerEntries": SIGNER_ENTRIES},
            "Flags": 0x80000000,
            "Fee": 40,
            "Sequence": 6,
        }
    )
    resp = ripple.sign_tx(session, parse_path("m/44h/144h/0h/0/0"), msg)
    assert (
        resp.signature.hex()
        == "3045022100e2e79afc4037b4d15b4eecb18eb751d84ee54964cfbb44d8b4a19ca7a2a1fc31022007036c0928a5735ed9e36ae419b81e2ea792d49ab0a6738c7c5b56d017e7e21f"
    )
    assert (
        resp.serialized_tx.hex()
        == "12000c2280000000240000000620230000000368400000000000002873008114b5f762798a53d543a014caf8b297cff8f2f937e8f3e010732102131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe474473045022100e2e79afc4037b4d15b4eecb18eb751d84ee54964cfbb44d8b4a19ca7a2a1fc31022007036c0928a5735ed9e36ae419b81e2ea792d49ab0a6738c7c5b56d017e7e21f81148fb40e1ffa5d557ce9851a535af94965e0dd0988e1f1f4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f1"
    )


def _payment(**kwargs) -> messages.RippleSignTx:
    return messages.RippleSignTx(
        fee=30,
        sequence=5,
        payment=messages.RipplePayment(
            amount=1000000, destination="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
        ),
        **kwargs,
    )


def _signer_list_set(quorum: int, entries: list[tuple[str, int]]):
    return messages.RippleSignTx(
        fee=12,
        sequence=3,
        signer_list_set=messages.RippleSignerListSet(
            signer_quorum=quorum,
            signer_entries=[
                messages.RippleSignerEntry(account=a, signer_weight=w)
                for a, w in entries
            ],
        ),
    )


@pytest.mark.parametrize(
    "msg, error",
    (
        (_payment(multisign=True), "Missing multisign account"),
        (
            # m/44h/144h/0h/0/0 cannot co-sign for itself
            _payment(multisign=True, account="rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H"),
            "Multisign account must differ from signer",
        ),
        (
            _payment(account=MULTISIG_ACCOUNT),
            "Account does not match the signing key",
        ),
        (
            messages.RippleSignTx(
                fee=30,
                sequence=5,
                multisign=True,
                account=MULTISIG_ACCOUNT,
                account_delete=messages.RippleAccountDelete(
                    destination="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
                ),
            ),
            "Transaction type not supported for multisign",
        ),
        (
            messages.RippleSignTx(
                fee=30,
                sequence=5,
                payment=messages.RipplePayment(
                    amount=1, destination="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
                ),
                signer_list_set=messages.RippleSignerListSet(signer_quorum=0),
            ),
            "Invalid transaction type",
        ),
        (
            _signer_list_set(3, [("rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", 2)]),
            "Quorum exceeds total signer weight",
        ),
        (
            _signer_list_set(
                1,
                [
                    ("rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", 1),
                    ("rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", 1),
                ],
            ),
            "Invalid signer account",
        ),
        (
            # the account itself cannot be on its own SignerList
            _signer_list_set(1, [("rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H", 1)]),
            "Invalid signer account",
        ),
        (
            _signer_list_set(1, [("rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", 0)]),
            "Invalid signer weight",
        ),
        (
            _signer_list_set(1, [("rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", 0x10000)]),
            "Invalid signer weight",
        ),
        (_signer_list_set(1, []), "Invalid number of signer entries"),
        (
            _signer_list_set(0, [("rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", 1)]),
            "Signer entries must be empty to delete list",
        ),
    ),
    ids=[
        "no_account",
        "self_cosign",
        "account_mismatch",
        "account_delete",
        "two_types",
        "quorum_too_high",
        "duplicate_signer",
        "own_account_signer",
        "zero_weight",
        "weight_overflow",
        "no_entries",
        "delete_with_entries",
    ],
)
def test_signtx_invalid(session: Session, msg: messages.RippleSignTx, error: str):
    with pytest.raises(TrezorFailure, match=f"DataError: {error}"):
        ripple.sign_tx(session, parse_path("m/44h/144h/0h/0/0"), msg)


def test_signtx_multisign_cancel(session: Session):
    msg = ripple.create_sign_tx_msg(
        {
            "TransactionType": "Payment",
            "Multisign": True,
            "Account": MULTISIG_ACCOUNT,
            "Payment": {
                "Amount": 1000000,
                "Destination": "r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C",
            },
            "Fee": 30,
            "Sequence": 5,
        }
    )

    def input_flow():
        yield  # multisign warning
        session.cancel()

    with pytest.raises(Cancelled), session.test_ctx as client:
        client.set_input_flow(input_flow)
        ripple.sign_tx(session, parse_path("m/44h/144h/0h/0/0"), msg)
