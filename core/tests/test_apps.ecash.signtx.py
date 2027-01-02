# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.crypto import bip39
from trezor.enums import AmountUnit, OutputScriptType
from trezor.enums.RequestType import TXFINISHED, TXINPUT, TXMETA, TXOUTPUT
from trezor.messages import (
    PrevInput,
    PrevOutput,
    PrevTx,
    SignTx,
    TxAckInput,
    TxAckInputWrapper,
    TxAckOutput,
    TxAckOutputWrapper,
    TxAckPrevInput,
    TxAckPrevInputWrapper,
    TxAckPrevMeta,
    TxAckPrevOutput,
    TxAckPrevOutputWrapper,
    TxInput,
    TxOutput,
    TxRequest,
    TxRequestDetailsType,
    TxRequestSerializedType,
)

from apps.bitcoin.keychain import _get_schemas_for_coin
from apps.bitcoin.sign_tx import bitcoinlike
from apps.common import coins
from apps.common.keychain import Keychain

EMPTY_SERIALIZED = TxRequestSerializedType(serialized_tx=bytearray())


class TestSignTxSchnorr(unittest.TestCase):
    # pylint: disable=C0301

    def test_one_one_fee_schnorr(self):

        coin = coins.by_name("Ecash")

        ptx1 = PrevTx(
            version=2, lock_time=0, inputs_count=4, outputs_count=1, extra_data_len=0
        )
        pinp1 = PrevInput(
            script_sig=bytes.fromhex(
                "41feb5e3a3ac24adc26ddcf47d37941cc3993444e1d70bba67450c38f952aeedcbcad7749cafad4f180d52fd36c16d87de9854a67e1dda55ff818e001831b4e3bc41210302def391c906113518b4068c2727ec54d0ef722407e0cf4cfa6af593e16467bd"
            ),
            prev_hash=bytes.fromhex(
                "a0204513c56a14941732e2cb0e517dca76a73bc7181df756e7eca7f4d2d08aff"
            ),
            prev_index=2,
            sequence=4294967295,
        )
        pinp2 = PrevInput(
            script_sig=bytes.fromhex(
                "41d4191084558ed964e83378c4572a8a4b683d27d71bdef2ef836f9621dec607f35410aed42917a3caff97cb856d8e2894f156459a8fbb287074cffe6d91c5906f41210302def391c906113518b4068c2727ec54d0ef722407e0cf4cfa6af593e16467bd"
            ),
            prev_hash=bytes.fromhex(
                "d36ba414ffea2797a61bc9eab5bbb21c6d455f02c26ffac2ccfb33ddcd8797cb"
            ),
            prev_index=1,
            sequence=4294967295,
        )
        pinp3 = PrevInput(
            script_sig=bytes.fromhex(
                "41e6df48af0991a750bd3e0b615a97e0d28814f1caa726c8f4d1c5884757141db9b574368c893d78b366c7105ddacc1a3912094ef32aa27baa11bdb421a7ee807d41210302def391c906113518b4068c2727ec54d0ef722407e0cf4cfa6af593e16467bd"
            ),
            prev_hash=bytes.fromhex(
                "fa3f0a673743d649b5a749bb6da976494c5a4d0beb18c97f130016d7b06bb629"
            ),
            prev_index=103,
            sequence=4294967295,
        )
        pinp4 = PrevInput(
            script_sig=bytes.fromhex(
                "410d8348c86870b455e62dca7b97d0a329ac9599ddc1a4f815d35673cef1578f1985f5cbe0b10785dd456671f04c1710c4d87295494a71fc98ba0f4d3eaa994e1141210302def391c906113518b4068c2727ec54d0ef722407e0cf4cfa6af593e16467bd"
            ),
            prev_hash=bytes.fromhex(
                "b710798683fb3a6de172023a86aa97b3c57539b0a8695bc538e2d1c2a5a39c05"
            ),
            prev_index=0,
            sequence=4294967295,
        )

        pout1 = PrevOutput(
            script_pubkey=bytes.fromhex(
                "76a914e803b4dca9785e78ec4cffa524492f6e653b164288ac"
            ),
            amount=1005328,
        )

        inp1 = TxInput(
            address_n=[2147483692, 2147484547, 2147483648, 0, 0],
            prev_hash=bytes.fromhex(
                "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
            ),
            prev_index=0,
            amount=1005328,
            multisig=None,
            sequence=4294967293,
        )
        out1 = TxOutput(
            address="ecash:qqhmlncr43wslrc2220amqzasxwc32a2yux75u2cv8",
            amount=1005000,
            script_type=OutputScriptType.PAYTOADDRESS,
            multisig=None,
        )
        tx = SignTx(
            coin_name=coin.coin_name,
            version=2,
            lock_time=0,
            inputs_count=1,
            outputs_count=1,
            use_schnorr=True,
        )

        # precomputed tx weight is 768
        fee_rate = 328 / (768 / 4)

        messages = [
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(request_index=0, tx_hash=None),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckInput(tx=TxAckInputWrapper(input=inp1)),
            TxRequest(
                request_type=TXOUTPUT,
                details=TxRequestDetailsType(request_index=0, tx_hash=None),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckOutput(tx=TxAckOutputWrapper(output=out1)),
            ui.confirm_output(
                out1, coin, AmountUnit.BITCOIN, 0, False, [H_(44), H_(899), H_(0)]
            ),
            ui.confirm_total(
                1005328,
                328,
                fee_rate,
                coin,
                AmountUnit.BITCOIN,
                inp1.address_n[:3],
            ),
            # ButtonRequest(code=ButtonRequest_ConfirmOutput),
            # ButtonRequest(code=ButtonRequest_SignTx),
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(request_index=0, tx_hash=None),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckInput(tx=TxAckInputWrapper(input=inp1)),
            TxRequest(
                request_type=TXMETA,
                details=TxRequestDetailsType(
                    request_index=None,
                    tx_hash=bytes.fromhex(
                        "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
                    ),
                ),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckPrevMeta(tx=ptx1),
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(
                    request_index=0,
                    tx_hash=bytes.fromhex(
                        "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
                    ),
                ),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckPrevInput(tx=TxAckPrevInputWrapper(input=pinp1)),
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(
                    request_index=1,
                    tx_hash=bytes.fromhex(
                        "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
                    ),
                ),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckPrevInput(tx=TxAckPrevInputWrapper(input=pinp2)),
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(
                    request_index=2,
                    tx_hash=bytes.fromhex(
                        "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
                    ),
                ),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckPrevInput(tx=TxAckPrevInputWrapper(input=pinp3)),
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(
                    request_index=3,
                    tx_hash=bytes.fromhex(
                        "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
                    ),
                ),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckPrevInput(tx=TxAckPrevInputWrapper(input=pinp4)),
            TxRequest(
                request_type=TXOUTPUT,
                details=TxRequestDetailsType(
                    request_index=0,
                    tx_hash=bytes.fromhex(
                        "c448e5b89a924d22e8748ef53b384fe8023b0c1cc9ff1e9f66433f86ebc267a7"
                    ),
                ),
                serialized=EMPTY_SERIALIZED,
            ),
            TxAckPrevOutput(tx=TxAckPrevOutputWrapper(output=pout1)),
            TxRequest(
                request_type=TXINPUT,
                details=TxRequestDetailsType(request_index=0, tx_hash=None),
                serialized=TxRequestSerializedType(
                    serialized_tx=bytes.fromhex("0200000001")
                ),
            ),
            TxAckInput(tx=TxAckInputWrapper(input=inp1)),
            TxRequest(
                request_type=TXOUTPUT,
                details=TxRequestDetailsType(request_index=0, tx_hash=None),
                serialized=TxRequestSerializedType(
                    signature_index=0,
                    signature=bytes.fromhex(
                        "1dbbd8d81e309ecfb1432b274a62fb904092dd672e9de3cf3fa432caba4f358aeead74f7677ee680a0c7717620d5b3e43e9801361bd4a0360f54bb41f9cb5876"
                    ),
                    serialized_tx=bytes.fromhex(
                        "a767c2eb863f43669f1effc91c0c3b02e84f383bf58e74e8224d929ab8e548c40000000064411dbbd8d81e309ecfb1432b274a62fb904092dd672e9de3cf3fa432caba4f358aeead74f7677ee680a0c7717620d5b3e43e9801361bd4a0360f54bb41f9cb5876412102a75e13474b0e5fcf14a99f10f60d41b5209974c1a278d0460920e40f0e15bb4dfdffffff01"
                    ),
                ),
            ),
            TxAckOutput(tx=TxAckOutputWrapper(output=out1)),
            TxRequest(
                request_type=TXFINISHED,
                details=TxRequestDetailsType(),
                serialized=TxRequestSerializedType(
                    signature_index=None,
                    signature=None,
                    serialized_tx=bytes.fromhex(
                        "c8550f00000000001976a9142fbfcf03ac5d0f8f0a529fdd805d819d88abaa2788ac00000000"
                    ),
                ),
            ),
        ]
        seed = bip39.seed(
            " ".join(["all"] * 12),
            "",
        )
        ns = _get_schemas_for_coin(coin)
        keychain = Keychain(seed, coin.curve_name, ns)
        signer = bitcoinlike.Bitcoinlike(tx, keychain, coin, None)

        run_signer(self, signer, messages)


if __name__ == "__main__":
    unittest.main()
