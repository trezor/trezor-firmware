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

# XDR decoding tool available at:
#   https://www.stellar.org/laboratory/#xdr-viewer
#
# ## Test Info
#
# The default mnemonic generates the following Stellar keypair at path 44'/148'/0':
#   GAXSFOOGF4ELO5HT5PTN23T5XE6D5QWL3YBHSVQ2HWOFEJNYYMRJENBV
#   SDK6NSLLKX5UE3DSXGK56MEMTZBOJ6XT3LLA33BEAZUYGO6TXMHNRUPB
#
# ### Testing a new Operation
#
# 1. Start at the Stellar transaction builder: https://www.stellar.org/laboratory/#txbuilder?network=test
#   (Verify that the "test" network is active in the upper right)
#
# 2. Fill out the fields at the top as you like. We use mostly these values:
#   Source account: GAXSFOOGF4ELO5HT5PTN23T5XE6D5QWL3YBHSVQ2HWOFEJNYYMRJENBV
#   Transaction sequence number: 1000
#   Base fee: 100
#   Memo: None
#   Time Bounds: 461535181, 1575234180
#
# 3. Select the operation to test, such as Create Account
#
# 4. Fill out the fields for the operation
#
# 5. Scroll down to the bottom of the page and click "Sign in Transaction Signer"
#
# 6. Copy the generated XDR and add it as an "xdr" field to your test case
#
# 7. In the first "Add Signer" text box enter the secret key: SDK6NSLLKX5UE3DSXGK56MEMTZBOJ6XT3LLA33BEAZUYGO6TXMHNRUPB
#
# 8. Scroll down to the signed XDR blob and click "View in XDR Viewer"
#
# 9. Scroll down to the bottom and look at the "signatures" section. The Trezor should generate the same signature
#

import json
from base64 import b64decode, b64encode

import pytest
from stellar_sdk import Asset, Keypair, TransactionEnvelope
from stellar_sdk import auth as stellar_auth
from stellar_sdk import xdr as stellar_xdr

from trezorlib import btc, device, messages, misc, protobuf, stellar
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import TrezorFailure
from trezorlib.stellar_sdk_helpers import (
    from_authorization_entry,
    from_envelope,
)
from trezorlib.tools import parse_path

from ...common import COMMON_FIXTURES_DIR, parametrize_using_common_fixtures
from ...input_flows import InputFlowShowAddressQRCode
from ..payment_req import (
    CoinPurchaseMemo,
    RefundMemo,
    TextDetailsMemo,
    make_payment_request,
)

pytestmark = [pytest.mark.altcoin, pytest.mark.stellar]


def parse_asset_hints(parameters):
    """The fixture's asset hints as SDK objects (SEP-11: `native` or CODE:ISSUER)."""

    return [
        Asset.native() if hint == "native" else Asset(*hint.split(":"))
        for hint in parameters.get("asset_hints", ())
    ]


def parameters_to_proto(session, parameters):
    tx_data = parameters["tx"]
    ops_data = parameters["operations"]
    ext_data = parameters.get("ext")

    tx_data["address_n"] = parse_path(parameters["address_n"])
    tx_data["network_passphrase"] = parameters["network_passphrase"]
    tx_data["num_operations"] = len(ops_data)

    if ext_data:
        soroban_data_hex = ext_data.get("soroban_data")
        soroban_data = bytes.fromhex(soroban_data_hex) if soroban_data_hex else None
        ext = messages.StellarTxExt(v=ext_data["v"], soroban_data=soroban_data)
    else:
        ext = messages.StellarTxExt(v=0)

    if parameters.get("payment_request"):
        purchase_memo = CoinPurchaseMemo(
            amount="0.00001 BTC",
            coin_name="Bitcoin",
            slip44=0,
            address_n=parse_path("m/44h/0h/0h/0/0"),
        )
        purchase_memo.address_resp = btc.get_authenticated_address(
            session, purchase_memo.coin_name, purchase_memo.address_n
        )
        refund_memo = RefundMemo(address_n=parse_path("m/44h/148h/1h"))
        refund_memo.address_resp = stellar.get_authenticated_address(
            session, refund_memo.address_n, False
        )
        text_details_memo = TextDetailsMemo(
            title="Are you sure...",
            text="... you want to swap your valuable tokens for some sats?",
        )
        memos = [purchase_memo, refund_memo, text_details_memo]
        nonce = misc.get_nonce(session)
        payment_request = make_payment_request(
            recipient_name="trezor.io",
            slip44=148,
            outputs=[
                (
                    o.get("amount", 0),
                    o["destination_account"],
                )
                for o in parameters["operations"]
            ],
            memos=memos,
            nonce=nonce,
        )
    else:
        payment_request = None

    def make_op(operation_data):
        type_name = operation_data["_message_type"]
        assert type_name.startswith("Stellar") and type_name.endswith("Op")
        cls = getattr(messages, type_name)
        return protobuf.dict_to_proto(cls, operation_data)

    tx = protobuf.dict_to_proto(messages.StellarSignTx, tx_data)
    if payment_request:
        tx.payment_req = payment_request
    operations = [make_op(op) for op in ops_data]
    return tx, operations, ext


@parametrize_using_common_fixtures("stellar/sign_tx.json")
def test_sign_tx(session: Session, parameters, result):
    tx, operations, ext = parameters_to_proto(session, parameters)

    # check fixture consistency
    envelope = TransactionEnvelope.from_xdr(
        parameters["xdr"], parameters["network_passphrase"]
    )
    tx_parsed, operations_parsed, ext_parsed = from_envelope(
        envelope, asset_hints=parse_asset_hints(parameters)
    )
    tx_parsed.address_n = parse_path(parameters["address_n"])
    # payment requests are not encoded in XDR
    tx_parsed.payment_req = tx.payment_req

    assert tx == tx_parsed
    for op, op_parsed in zip(operations, operations_parsed, strict=True):
        assert op == op_parsed
    assert ext == ext_parsed

    if "signature" in result:
        pubkey = bytes.fromhex(result["public_key"])
        keypair = Keypair.from_raw_ed25519_public_key(pubkey)
        keypair.verify(envelope.hash(), b64decode(result["signature"]))

        response = stellar.sign_tx(
            session,
            tx,
            operations,
            ext,
            tx.address_n,
            tx.network_passphrase,
        )
        assert response.public_key.hex() == result["public_key"]
        assert b64encode(response.signature).decode() == result["signature"]
    elif "error_message" in result:
        with pytest.raises(TrezorFailure, match=result["error_message"]):
            stellar.sign_tx(
                session,
                tx,
                operations,
                ext,
                tx.address_n,
                tx.network_passphrase,
            )
    else:
        assert False, "Invalid expected result"


@pytest.mark.models("core")
def test_sign_tx_asset_hint_mismatch(session: Session):
    """A hint that does not derive to the invoked contract is ignored.

    trezorlib never produces such a hint (it only attaches self-derived
    matches), so forge one directly in the protobuf of a valid fixture.
    """
    fixtures = json.loads(
        (COMMON_FIXTURES_DIR / "stellar" / "sign_tx.json").read_text()
    )
    parameters = next(
        t
        for t in fixtures["tests"]
        if t["name"] == "StellarInvokeHostFunction-sac-transfer"
    )["parameters"]
    tx, operations, ext = parameters_to_proto(session, parameters)

    hint = operations[0].function.invoke_contract.asset_hint
    assert hint is not None
    hint.code = "USDX"

    stellar.sign_tx(
        session,
        tx,
        operations,
        ext,
        tx.address_n,
        tx.network_passphrase,
    )


@pytest.mark.models("core")
@parametrize_using_common_fixtures("stellar/sign_soroban_authorization.json")
def test_sign_soroban_authorization(session: Session, parameters, result):
    authorization = protobuf.dict_to_proto(
        messages.StellarSorobanAuthorizationWithAddress, parameters["authorization"]
    )

    # check fixture consistency
    entry = stellar_xdr.SorobanAuthorizationEntry.from_xdr(parameters["xdr"])
    assert (
        from_authorization_entry(
            entry,
            parameters["network_passphrase"],
            asset_hints=parse_asset_hints(parameters),
        )
        == authorization
    )

    if "signature" in result:
        assert entry.credentials.address_v2 is not None
        payload = stellar_auth.authorization_payload_hash(
            stellar_auth.build_authorization_preimage(
                entry,
                valid_until_ledger_sequence=entry.credentials.address_v2.signature_expiration_ledger.uint32,
                network_passphrase=parameters["network_passphrase"],
            )
        )
        pubkey = bytes.fromhex(result["public_key"])
        keypair = Keypair.from_raw_ed25519_public_key(pubkey)
        keypair.verify(payload, b64decode(result["signature"]))

        response = stellar.sign_soroban_authorization(
            session,
            parse_path(parameters["address_n"]),
            parameters["network_passphrase"],
            authorization,
        )
        assert response.public_key.hex() == result["public_key"]
        assert b64encode(response.signature).decode() == result["signature"]
    elif "error_message" in result:
        with pytest.raises(TrezorFailure, match=result["error_message"]):
            stellar.sign_soroban_authorization(
                session,
                parse_path(parameters["address_n"]),
                parameters["network_passphrase"],
                authorization,
            )
    else:
        assert False, "Invalid expected result"


@parametrize_using_common_fixtures("stellar/get_address.json")
def test_get_address(session: Session, parameters, result):
    address_n = parse_path(parameters["path"])
    address = stellar.get_address(session, address_n, show_display=True)
    assert address == result["address"]


@pytest.mark.models("core")
@parametrize_using_common_fixtures("stellar/get_address.json")
def test_get_address_chunkify_details(session: Session, parameters, result):
    with session.test_ctx as client:
        IF = InputFlowShowAddressQRCode(session)
        client.set_input_flow(IF.get())
        address_n = parse_path(parameters["path"])
        address = stellar.get_address(
            session, address_n, show_display=True, chunkify=True
        )
        assert address == result["address"]


@pytest.mark.models("legacy", reason="Core is covered by unit tests")
@pytest.mark.parametrize("request_type", ("get_address_show", "get_address", "sign_tx"))
def test_slip25_locked_with_safety_checks_disabled(session: Session, request_type: str):
    # A SLIP-25 path is rejected at every safety check level.
    device.apply_settings(
        session, safety_checks=messages.SafetyCheckLevel.PromptTemporarily
    )

    address_n = parse_path("m/10025h/148h/0h")
    with (
        session.test_ctx as client,
        pytest.raises(TrezorFailure, match="Forbidden key path"),
    ):
        client.set_expected_responses([messages.Failure])
        if request_type == "sign_tx":
            tx = messages.StellarSignTx(
                network_passphrase=stellar.DEFAULT_NETWORK_PASSPHRASE,
                source_account="GAXSFOOGF4ELO5HT5PTN23T5XE6D5QWL3YBHSVQ2HWOFEJNYYMRJENBV",
                fee=100,
                sequence_number=1000,
                timebounds_start=0,
                timebounds_end=0,
                memo_type=messages.StellarMemoType.NONE,
                num_operations=1,
            )
            operations = [messages.StellarBumpSequenceOp(bump_to=1001)]
            stellar.sign_tx(
                session, tx, operations, messages.StellarTxExt(v=0), address_n
            )
        else:
            stellar.get_address(
                session, address_n, show_display=request_type == "get_address_show"
            )
