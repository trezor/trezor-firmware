# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.crypto.curve import bip340
from trezor.messages import ContactInfo
from trezor.wire import DataError

from apps.common import contacts
from apps.common.paths import HARDENED

H = HARDENED

# NIP-19 example key, any valid x-only key will do
OTHER_PUBKEY = bytes.fromhex(
    "3bf0c63fcb93463407af97a5e5ee64fa883d107ef9e558472c4eb9aaaefa459d"
)
OTHER_CONTACT_ID = "contact180cvv07tjdrrgpa0j7j7tmnyl2yr6yr7l8j4s3evf6u64th6gkwsh4yruf"

SLIP44_ADA = 1815
# "all all all ..." m/1852'/1815'/4'/0/0 staked by m/1852'/1815'/4'/2/0
ADDRESS = (
    "addr1q8v42wjda8r6mpfj40d36znlgfdcqp7jtj03ah8skh6u8wnrqua2vw243tmjfjt0h5wsru6"
    "appuz8c0pfd75ur7myyeqsx9990"
)
TESTNET_ADDRESS = (
    "addr_test1qrv42wjda8r6mpfj40d36znlgfdcqp7jtj03ah8skh6u8wnrqua2vw243tmjfjt0h5"
    "wsru6appuz8c0pfd75ur7myyeqnsc9fs"
)

# BIP-340 test vector 0 key; the signature over
# attestation_digest(SLIP44_ADA, ADDRESS) was made with the BIP-340 reference
# implementation and aux_rand = 0.
SECRET_3 = bytes.fromhex(
    "0000000000000000000000000000000000000000000000000000000000000003"
)
PUBKEY_3 = bytes.fromhex(
    "f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9"
)
SIGNATURE_3 = bytes.fromhex(
    "efe6c954bca3c963b8dfb0299b2dec4d6c3a9edb86cda73cb44a53f292638e77"
    "40e80b6e9baa7543b162ae946198bd7737cecd9be8fa59bb19b039829c5448b4"
)


class TestContacts(unittest.TestCase):
    def test_attestation_digest(self):
        # SHA256(SHA256(tag) || SHA256(tag) || u32_be(slip44) || utf8(address)),
        # computed with Python's hashlib
        self.assertEqual(
            contacts.attestation_digest(SLIP44_ADA, ADDRESS),
            bytes.fromhex(
                "880a72e76227086097c18151e277c7b32e3d179797de75d1c54027a079b67771"
            ),
        )
        self.assertEqual(
            contacts.attestation_digest(SLIP44_ADA, TESTNET_ADDRESS),
            bytes.fromhex(
                "19e45dc6468338eb294e0e10079c067d5cd7014b23abe1b5ccea96f035685e28"
            ),
        )

    def test_verify_attestation_reference_vector(self):
        A = SLIP44_ADA
        self.assertTrue(contacts.verify_attestation(PUBKEY_3, SIGNATURE_3, A, ADDRESS))
        # bound to the coin and to the address
        self.assertFalse(contacts.verify_attestation(PUBKEY_3, SIGNATURE_3, 0, ADDRESS))
        self.assertFalse(
            contacts.verify_attestation(PUBKEY_3, SIGNATURE_3, A, ADDRESS[:-1] + "l")
        )
        self.assertFalse(
            contacts.verify_attestation(PUBKEY_3, SIGNATURE_3, A, TESTNET_ADDRESS)
        )
        # and to the key
        self.assertFalse(
            contacts.verify_attestation(OTHER_PUBKEY, SIGNATURE_3, A, ADDRESS)
        )
        flipped = bytearray(SIGNATURE_3)
        flipped[10] ^= 1
        self.assertFalse(
            contacts.verify_attestation(PUBKEY_3, bytes(flipped), A, ADDRESS)
        )

    def test_verify_attestation_roundtrip(self):
        secret = bip340.generate_secret()
        pubkey = bip340.publickey(secret)
        signature = bip340.sign(secret, contacts.attestation_digest(2, ADDRESS))
        self.assertTrue(contacts.verify_attestation(pubkey, signature, 2, ADDRESS))
        self.assertFalse(contacts.verify_attestation(pubkey, signature, 0, ADDRESS))

    def test_verify_attestation_shapes(self):
        self.assertFalse(
            contacts.verify_attestation(PUBKEY_3[:31], SIGNATURE_3, SLIP44_ADA, ADDRESS)
        )
        self.assertFalse(
            contacts.verify_attestation(PUBKEY_3, SIGNATURE_3[:63], SLIP44_ADA, ADDRESS)
        )
        self.assertFalse(
            contacts.verify_attestation(PUBKEY_3, SIGNATURE_3, SLIP44_ADA, "")
        )

    def test_encode_contact_id(self):
        self.assertEqual(contacts.encode_contact_id(OTHER_PUBKEY), OTHER_CONTACT_ID)
        with self.assertRaises(DataError):
            contacts.encode_contact_id(OTHER_PUBKEY[:31])

    def test_messaging_key_digest(self):
        # SHA256(SHA256(tag) || SHA256(tag) || messaging_pubkey), computed with
        # Python's hashlib
        self.assertEqual(
            contacts.messaging_key_digest(OTHER_PUBKEY),
            bytes.fromhex(
                "0f15a54848d4bfb9074cb813ed1d94d3f332a13c45e338fdb774107537f7c30f"
            ),
        )

    def test_messaging_key_digest_is_not_an_address_digest(self):
        # The same bytes under the other tag give another digest.
        self.assertNotEqual(
            contacts.messaging_key_digest(OTHER_PUBKEY),
            contacts.attestation_digest(0, OTHER_PUBKEY.hex()),
        )

    def test_is_attestable_address(self):
        self.assertTrue(contacts.is_attestable_address(ADDRESS))
        self.assertTrue(contacts.is_attestable_address(TESTNET_ADDRESS))
        self.assertTrue(
            contacts.is_attestable_address("1BoatSLRHtKNngkdXEeobR76b53LETtpyT")
        )
        self.assertTrue(contacts.is_attestable_address("a" * 128))
        self.assertFalse(contacts.is_attestable_address(""))
        self.assertFalse(contacts.is_attestable_address("a" * 129))
        self.assertFalse(contacts.is_attestable_address("bitcoincash:qr95sy3j"))
        self.assertFalse(contacts.is_attestable_address(ADDRESS + " "))
        self.assertFalse(contacts.is_attestable_address(ADDRESS + "é"))

    def test_is_attestable_path(self):
        self.assertTrue(contacts.is_attestable_path([1852 | H, 1815 | H, 4 | H, 0, 0]))
        self.assertTrue(contacts.is_attestable_path([84 | H, 0 | H, 0 | H, 0, 0]))
        self.assertTrue(contacts.is_attestable_path([44 | H, 1 | H, 5 | H, 0, 999]))
        # change and staking keys
        self.assertFalse(contacts.is_attestable_path([84 | H, 0 | H, 0 | H, 1, 0]))
        self.assertFalse(contacts.is_attestable_path([1852 | H, 1815 | H, 4 | H, 2, 0]))
        # index too high
        self.assertFalse(contacts.is_attestable_path([84 | H, 0 | H, 0 | H, 0, 1000]))
        # unhardened account
        self.assertFalse(contacts.is_attestable_path([84 | H, 0 | H, 0, 0, 0]))
        # SLIP-25
        self.assertFalse(
            contacts.is_attestable_path([10025 | H, 0 | H, 0 | H, 1 | H, 0, 0])
        )
        self.assertFalse(contacts.is_attestable_path([84 | H, 0 | H, 0 | H, 0]))

    def test_display_name(self):
        self.assertEqual(contacts.display_name("Alice"), "Alice")
        self.assertEqual(contacts.display_name("Bob & Co."), "Bob & Co.")
        self.assertEqual(contacts.display_name("x" * 32), "x" * 32)
        for bad in (
            "",
            "x" * 33,
            " Alice",
            "Alice ",
            "Al\nice",
            "Al\tice",
            "Alice\x7f",
            "Alicé",  # non-ASCII
            "Al​ice",  # zero-width space
            "Al‮ice",  # bidi override
        ):
            self.assertIsNone(contacts.display_name(bad), repr(bad))

    def test_check_fields(self):
        pk, sig, mac = PUBKEY_3, SIGNATURE_3, bytes(32)

        def contact(pubkey, signature, name, mac):
            return ContactInfo(pubkey=pubkey, signature=signature, name=name, mac=mac)

        self.assertTrue(contacts.check_fields(contact(pk, sig, None, None)))
        self.assertTrue(contacts.check_fields(contact(pk, sig, "Alice", mac)))
        for args in (
            (pk[:31], sig, None, None),
            (pk, sig[:63], None, None),
            (pk, sig, "Alice", None),
            (pk, sig, None, mac),
            (pk, sig, "Alice", mac[:31]),
        ):
            self.assertFalse(contacts.check_fields(contact(*args)))

    def test_compute_name_mac(self):
        key = bytes(range(32))
        # HMAC-SHA256(key, pubkey || name), computed with Python's hmac
        self.assertEqual(
            contacts.compute_name_mac(key, OTHER_PUBKEY, "Alice"),
            bytes.fromhex(
                "6bef9964313aafb512138cc9e3828ae4302d02113bf8ec3af2908348d05ff5aa"
            ),
        )
        self.assertEqual(
            contacts.compute_name_mac(key, OTHER_PUBKEY, "Alicf"),
            bytes.fromhex(
                "0912d4b3a3270db2aaabc558fdaaea9a2897411fd823c8611ab5c1a465f61f5b"
            ),
        )
        with self.assertRaises(DataError):
            contacts.compute_name_mac(key, OTHER_PUBKEY[:31], "Alice")


if __name__ == "__main__":
    unittest.main()
