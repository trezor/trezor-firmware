# flake8: noqa: F403,F405
from common import *  # isort:skip

if not utils.BITCOIN_ONLY:
    from trezor.crypto import der
    from trezor.crypto.curve import secp256k1
    from trezor.crypto.hashlib import sha512
    from trezor.messages import (
        RipplePayment,
        RippleSignerEntry,
        RippleSignerListSet,
        RippleSignTx,
    )

    from apps.ripple import helpers
    from apps.ripple.serialize import serialize


@unittest.skipUnless(not utils.BITCOIN_ONLY, "altcoin")
class TestRippleSerializer(unittest.TestCase):
    def test_transactions(self):
        # from https://github.com/miracle2k/ripple-python
        source_address = "r3P9vH81KBayazSTrQj6S25jW6kDb779Gi"
        payment = RipplePayment(
            amount=200000000, destination="r3kmLJN5D28dHuH8vZNUZpMC43pEHpaocV"
        )
        common = RippleSignTx(
            address_n=None,
            fee=10,
            flags=None,
            sequence=1,
            last_ledger_sequence=None,
            payment=payment,
        )
        self.assertEqual(
            serialize(common, source_address, pubkey=None),
            bytes.fromhex(
                "120000240000000161400000000bebc20068400000000000000a811450f97a072f1c4357f1ad84566a609479d927c9428314550fc62003e785dc231a1058a05e56e3f09cf4e6"
            ),
        )

        source_address = "r3kmLJN5D28dHuH8vZNUZpMC43pEHpaocV"
        payment = RipplePayment(
            amount=1, destination="r3P9vH81KBayazSTrQj6S25jW6kDb779Gi"
        )
        common = RippleSignTx(
            address_n=None,
            fee=99,
            flags=None,
            sequence=99,
            last_ledger_sequence=None,
            payment=payment,
        )
        self.assertEqual(
            serialize(common, source_address, pubkey=None),
            bytes.fromhex(
                "12000024000000636140000000000000016840000000000000638114550fc62003e785dc231a1058a05e56e3f09cf4e6831450f97a072f1c4357f1ad84566a609479d927c942"
            ),
        )

        # https://github.com/ripple/ripple-binary-codec/blob/4581f1b41e712f545ba08be15e188a557c731ecf/test/fixtures/data-driven-tests.json#L1579
        source_address = "r9TeThyi5xiuUUrFjtPKZiHcDxs7K9H6Rb"
        payment = RipplePayment(
            amount=25000000, destination="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
        )
        common = RippleSignTx(
            address_n=None,
            fee=10,
            flags=0,
            sequence=2,
            last_ledger_sequence=None,
            payment=payment,
        )
        self.assertEqual(
            serialize(common, source_address, pubkey=None),
            bytes.fromhex(
                "120000220000000024000000026140000000017d784068400000000000000a81145ccb151f6e9d603f394ae778acf10d3bece874f68314e851bbbe79e328e43d68f43445368133df5fba5a"
            ),
        )

        # https://github.com/ripple/ripple-binary-codec/blob/4581f1b41e712f545ba08be15e188a557c731ecf/test/fixtures/data-driven-tests.json#L1651
        source_address = "rGWTUVmm1fB5QUjMYn8KfnyrFNgDiD9H9e"
        payment = RipplePayment(
            amount=200000, destination="rw71Qs1UYQrSQ9hSgRohqNNQcyjCCfffkQ"
        )
        common = RippleSignTx(
            address_n=None,
            fee=15,
            flags=0,
            sequence=144,
            last_ledger_sequence=None,
            payment=payment,
        )
        # 201b005ee9ba removed from the test vector because last ledger sequence is not supported
        self.assertEqual(
            serialize(common, source_address, pubkey=None),
            bytes.fromhex(
                "12000022000000002400000090614000000000030d4068400000000000000f8114aa1bd19d9e87be8069fdbf6843653c43837c03c6831467fe6ec28e0464dd24fb2d62a492aac697cfad02"
            ),
        )

        # https://github.com/ripple/ripple-binary-codec/blob/4581f1b41e712f545ba08be15e188a557c731ecf/test/fixtures/data-driven-tests.json#L1732
        source_address = "r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
        payment = RipplePayment(
            amount=25000000,
            destination="rBqSFEFg2B6GBMobtxnU1eLA1zbNC9NDGM",
            destination_tag=4146942154,
        )
        common = RippleSignTx(
            address_n=None,
            fee=12,
            flags=0,
            sequence=1,
            last_ledger_sequence=None,
            payment=payment,
        )
        self.assertEqual(
            serialize(common, source_address, pubkey=None),
            bytes.fromhex(
                "120000220000000024000000012ef72d50ca6140000000017d784068400000000000000c8114e851bbbe79e328e43d68f43445368133df5fba5a831476dac5e814cd4aa74142c3ab45e69a900e637aa2"
            ),
        )

    def test_transactions_for_signing(self):
        # https://github.com/ripple/ripple-binary-codec/blob/4581f1b41e712f545ba08be15e188a557c731ecf/test/signing-data-encoding-test.js
        source_address = "r9LqNeG6qHxjeUocjvVki2XR35weJ9mZgQ"
        payment = RipplePayment(
            amount=1000, destination="rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
        )
        common = RippleSignTx(
            address_n=None,
            fee=10,
            flags=2147483648,
            sequence=1,
            last_ledger_sequence=None,
            payment=payment,
        )

        tx = serialize(
            common,
            source_address,
            pubkey=bytes.fromhex(
                "ed5f5ac8b98974a3ca843326d9b88cebd0560177b973ee0b149f782cfaa06dc66a"
            ),
        )
        network_prefix = helpers.HASH_TX_SIGN.to_bytes(4, "big")
        tx = network_prefix + tx

        self.assertEqual(tx[0:4], bytes.fromhex("53545800"))  # signing prefix
        self.assertEqual(tx[4:7], bytes.fromhex("120000"))  # transaction type
        self.assertEqual(tx[7:12], bytes.fromhex("2280000000"))  # flags
        self.assertEqual(tx[12:17], bytes.fromhex("2400000001"))  # sequence
        self.assertEqual(tx[17:26], bytes.fromhex("6140000000000003e8"))  # amount
        self.assertEqual(tx[26:35], bytes.fromhex("68400000000000000a"))  # fee
        self.assertEqual(
            tx[35:70],
            bytes.fromhex(
                "7321ed5f5ac8b98974a3ca843326d9b88cebd0560177b973ee0b149f782cfaa06dc66a"
            ),
        )  # signing pub key
        self.assertEqual(
            tx[70:92], bytes.fromhex("81145b812c9d57731e27a2da8b1830195f88ef32a3b6")
        )  # account
        self.assertEqual(
            tx[92:114], bytes.fromhex("8314b5f762798a53d543a014caf8b297cff8f2f937e8")
        )  # destination
        self.assertEqual(len(tx[114:]), 0)  # that's it

    # Test vectors below were generated with xrpl-py's binary codec
    # (encode_for_signing / encode_for_multisigning / encode) and the signatures
    # verified with xrpl-py's keypairs, see the PR description.
    MULTISIG_ACCOUNT = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
    SIGNER_ADDRESS = "rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H"  # m/44h/144h/0h/0/0
    SIGNER_PUBKEY = bytes.fromhex(
        "02131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe4"
    )

    def _signer_entries(self):
        return [
            RippleSignerEntry(
                account="rNaqKtKrMSwpwZSzRckPf7S96DkimjkF4H", signer_weight=1
            ),
            RippleSignerEntry(
                account="rBKz5MC2iXdoS3XgnNSYmF69K1Yo4NS3Ws", signer_weight=1
            ),
            RippleSignerEntry(
                account="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C", signer_weight=2
            ),
        ]

    def _check_multisign(
        self, msg, unsigned_tx, multisigning_data, signature, signed_tx
    ):
        # unsigned multi-signed tx has an empty SigningPubKey (0x7300)
        tx = serialize(msg, self.MULTISIG_ACCOUNT, pubkey=b"")
        self.assertEqual(tx, bytes.fromhex(unsigned_tx))

        to_sign = (
            helpers.HASH_TX_MULTISIGN.to_bytes(4, "big")
            + tx
            + helpers.decode_address(self.SIGNER_ADDRESS)
        )
        self.assertEqual(to_sign[0:4], b"SMT\x00")
        self.assertEqual(to_sign, bytes.fromhex(multisigning_data))

        # the reference signature verifies against our multi-signing digest
        digest = sha512(to_sign).digest()[:32]
        sig = bytes.fromhex(signature)
        self.assertTrue(
            secp256k1.verify(self.SIGNER_PUBKEY, der.decode_signature(sig), digest)
        )

        # the result carries a Signers array with a single Signer
        tx = serialize(
            msg,
            self.MULTISIG_ACCOUNT,
            pubkey=b"",
            signer=(self.SIGNER_ADDRESS, self.SIGNER_PUBKEY, sig),
        )
        self.assertEqual(tx, bytes.fromhex(signed_tx))

    def test_multisign_payment(self):
        msg = RippleSignTx(
            address_n=None,
            fee=30,
            flags=0x8000_0000,
            sequence=5,
            last_ledger_sequence=1000,
            payment=RipplePayment(
                amount=1000000, destination="r4BPgS7DHebQiU31xWELvZawwSG2fSPJ7C"
            ),
            multisign=True,
            account=self.MULTISIG_ACCOUNT,
        )
        self._check_multisign(
            msg,
            "12000022800000002400000005201b000003e86140000000000f424068400000000000001e73008114b5f762798a53d543a014caf8b297cff8f2f937e88314e851bbbe79e328e43d68f43445368133df5fba5a",
            "534d540012000022800000002400000005201b000003e86140000000000f424068400000000000001e73008114b5f762798a53d543a014caf8b297cff8f2f937e88314e851bbbe79e328e43d68f43445368133df5fba5a8fb40e1ffa5d557ce9851a535af94965e0dd0988",
            "3044022073c242bf802d25b67fbfbd87a5eba7f29c044c42b2a268bab3900f323a1780c702201fab5b1b7d65df7aa5dd2816410020433b24a1d8a66f40a4ddd2456d53f65bf1",
            "12000022800000002400000005201b000003e86140000000000f424068400000000000001e73008114b5f762798a53d543a014caf8b297cff8f2f937e88314e851bbbe79e328e43d68f43445368133df5fba5af3e010732102131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe474463044022073c242bf802d25b67fbfbd87a5eba7f29c044c42b2a268bab3900f323a1780c702201fab5b1b7d65df7aa5dd2816410020433b24a1d8a66f40a4ddd2456d53f65bf181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1f1",
        )

    def test_signer_list_set(self):
        msg = RippleSignTx(
            address_n=None,
            fee=12,
            flags=0x8000_0000,
            sequence=3,
            last_ledger_sequence=2000,
            signer_list_set=RippleSignerListSet(
                signer_quorum=2, signer_entries=self._signer_entries()
            ),
        )
        source_address = "rJX2KwzaLJDyFhhtXKi3htaLfaUH2tptEX"  # m/44h/144h/1h/0/0
        pubkey = bytes.fromhex(
            "03ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c"
        )
        tx = serialize(msg, source_address, pubkey)
        self.assertEqual(
            helpers.HASH_TX_SIGN.to_bytes(4, "big") + tx,
            bytes.fromhex(
                "5354580012000c22800000002400000003201b000007d020230000000268400000000000000c732103ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c8114c0426cfcb532e7523bd87b14e12c24c85121aaaaf4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f1"
            ),
        )
        sig = bytes.fromhex(
            "3044022027c1fa87243cb96e3975d2ad6dfe0ae61002fd49da88b763ded963539d6491aa02201426f256df2cc090201ffd2d92703cf456f97e9b8aefce8dd167655fe9641f55"
        )
        self.assertEqual(
            serialize(msg, source_address, pubkey, sig),
            bytes.fromhex(
                "12000c22800000002400000003201b000007d020230000000268400000000000000c732103ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c74463044022027c1fa87243cb96e3975d2ad6dfe0ae61002fd49da88b763ded963539d6491aa02201426f256df2cc090201ffd2d92703cf456f97e9b8aefce8dd167655fe9641f558114c0426cfcb532e7523bd87b14e12c24c85121aaaaf4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f1"
            ),
        )

    def test_signer_list_delete(self):
        msg = RippleSignTx(
            address_n=None,
            fee=12,
            flags=0x8000_0000,
            sequence=4,
            last_ledger_sequence=None,
            signer_list_set=RippleSignerListSet(signer_quorum=0, signer_entries=[]),
        )
        source_address = "rJX2KwzaLJDyFhhtXKi3htaLfaUH2tptEX"
        pubkey = bytes.fromhex(
            "03ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c"
        )
        # SignerEntries must be omitted entirely
        self.assertEqual(
            helpers.HASH_TX_SIGN.to_bytes(4, "big")
            + serialize(msg, source_address, pubkey),
            bytes.fromhex(
                "5354580012000c2280000000240000000420230000000068400000000000000c732103ad39f736debafb1805ad09b5df9a6a7f795511430bf75ce4fed6904c1ddf438c8114c0426cfcb532e7523bd87b14e12c24c85121aaaa"
            ),
        )

    def test_multisign_signer_list_set(self):
        # Signers (sfSigners, 0xf3) must be serialized before SignerEntries (0xf4)
        msg = RippleSignTx(
            address_n=None,
            fee=40,
            flags=0x8000_0000,
            sequence=6,
            last_ledger_sequence=None,
            signer_list_set=RippleSignerListSet(
                signer_quorum=3, signer_entries=self._signer_entries()
            ),
            multisign=True,
            account=self.MULTISIG_ACCOUNT,
        )
        self._check_multisign(
            msg,
            "12000c2280000000240000000620230000000368400000000000002873008114b5f762798a53d543a014caf8b297cff8f2f937e8f4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f1",
            "534d540012000c2280000000240000000620230000000368400000000000002873008114b5f762798a53d543a014caf8b297cff8f2f937e8f4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f18fb40e1ffa5d557ce9851a535af94965e0dd0988",
            "3045022100e2e79afc4037b4d15b4eecb18eb751d84ee54964cfbb44d8b4a19ca7a2a1fc31022007036c0928a5735ed9e36ae419b81e2ea792d49ab0a6738c7c5b56d017e7e21f",
            "12000c2280000000240000000620230000000368400000000000002873008114b5f762798a53d543a014caf8b297cff8f2f937e8f3e010732102131facd1eab748d6cddc492f54b04e8c35658894f4add2232ebc5afe7521dbe474473045022100e2e79afc4037b4d15b4eecb18eb751d84ee54964cfbb44d8b4a19ca7a2a1fc31022007036c0928a5735ed9e36ae419b81e2ea792d49ab0a6738c7c5b56d017e7e21f81148fb40e1ffa5d557ce9851a535af94965e0dd0988e1f1f4eb13000181148fb40e1ffa5d557ce9851a535af94965e0dd0988e1eb13000181147148ebebf7304ccdf1676fefcf9734cf1e780826e1eb1300028114e851bbbe79e328e43d68f43445368133df5fba5ae1f1",
        )


if __name__ == "__main__":
    unittest.main()
