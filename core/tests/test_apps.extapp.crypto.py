# flake8: noqa: F403,F405
from common import *  # isort:skip


if utils.USE_APP_LOADING:
    from trezor.crypto import bip39
    from trezor.crypto.curve import nist256p1, secp256k1
    from trezor.wire import context

    from apps.common.keychain import Keychain
    from apps.common.paths import SLIP25_PURPOSE, AlwaysMatchingSchema
    from apps.extapp import crypto
    from apps.extapp.session import MSG_ID_ERROR, SERVICE_CRYPTO


class FakeApi:
    def deserialize_crypto_message(self, data):
        return None


class FakeSession:
    def __init__(self):
        self.sent = []

    def send(self, service, message_id, data):
        self.sent.append((service, message_id, data))

    def die(self, reason):
        raise AssertionError(reason)


class KeychainSession(FakeSession):
    def __init__(self, seed):
        super().__init__()
        self.seed = seed
        self.schemas = [AlwaysMatchingSchema]

    async def keychain(self, curve):
        return Keychain(self.seed, curve, self.schemas)


class FakeMessage:
    message_id = 0  # get_public_node
    data = b""


class PrivateNodeMessage:
    message_id = 5  # get_private_node
    data = b""


class FakeRandom:
    def __init__(self):
        self.calls = []

    def bytes(self, length, strong=False):
        self.calls.append((length, strong))
        return b"\x00" * length


class RandomBytesMessage:
    message_id = 6  # random bytes
    data = b""


class FakeImage:
    def __init__(self, high_trust, slip44=1):
        self._high_trust = high_trust
        self._slip44 = slip44

    def high_trust(self):
        return self._high_trust

    def slip44(self):
        return self._slip44


@unittest.skipUnless(utils.USE_APP_LOADING, "built without app loading")
class TestCryptoHandle(unittest.TestCase):
    def setUp(self):
        self.api = crypto.trezorcrypto_api
        self.handler = crypto._HANDLERS[FakeMessage.message_id]
        crypto.trezorcrypto_api = FakeApi()

    def tearDown(self):
        crypto.trezorcrypto_api = self.api
        crypto._HANDLERS[FakeMessage.message_id] = self.handler

    def handle_raising(self, exc, session):
        async def handler(_session, _obj):
            raise exc

        crypto._HANDLERS[FakeMessage.message_id] = handler
        return await_result(crypto.handle(session, FakeMessage()))

    def test_deserialize_not_a_buffer(self):
        # the real binding; `setUp` only stubs the module in `crypto`
        with self.assertRaises(TypeError):
            self.api.deserialize_crypto_message(data=123)

    def test_deserialize_random_bytes(self):
        # `random_bytes_encoding` in the api crate
        data = bytes([6, 0, 0, 0, 64]) + bytes(51)
        self.assertEqual(self.api.deserialize_crypto_message(data=data), 64)

    def test_failure_reported_to_app(self):
        session = FakeSession()
        self.handle_raising(ValueError("failed"), session)
        self.assertEqual(session.sent, [(SERVICE_CRYPTO, MSG_ID_ERROR, b"")])

    def test_unexpected_message_propagates(self):
        # e.g. the host sends another request instead of PassphraseAck
        session = FakeSession()
        with self.assertRaises(context.UnexpectedMessageException):
            self.handle_raising(context.UnexpectedMessageException(None), session)
        self.assertEqual(session.sent, [])

    def test_slip25_paths_forbidden(self):
        # even when the manifest matches them, e.g. for signing
        session = KeychainSession(bip39.seed(" ".join(["all"] * 12), ""))
        address_n = [SLIP25_PURPOSE, H_(0), H_(0)]
        with self.assertRaises(ValueError):
            await_result(
                crypto._ecdsa_sign_digest(session, (0, address_n, b"\x01" * 32, 0))
            )
        with self.assertRaises(ValueError):
            await_result(crypto._get_public_node(session, (0, address_n)))
        with self.assertRaises(ValueError):
            await_result(crypto._get_private_node(session, (0, address_n)))

    def test_private_node_needs_high_trust(self):
        session = FakeSession()
        session.image = FakeImage(False)
        with self.assertRaises(AssertionError):
            await_result(crypto.handle(session, PrivateNodeMessage()))
        self.assertEqual(session.sent, [])

        # a high-trust app gets past the check, to the stubbed deserializer
        session = FakeSession()
        session.image = FakeImage(True)
        await_result(crypto.handle(session, PrivateNodeMessage()))
        self.assertEqual(session.sent, [(SERVICE_CRYPTO, MSG_ID_ERROR, b"")])

    def test_random_bytes_needs_high_trust(self):
        session = FakeSession()
        session.image = FakeImage(False)
        with self.assertRaises(AssertionError):
            await_result(crypto.handle(session, RandomBytesMessage()))
        self.assertEqual(session.sent, [])

    def test_random_bytes(self):
        session = FakeSession()
        for length in (1, crypto._RANDOM_BYTES_MAX):
            data = await_result(crypto._random_bytes(session, length))
            self.assertEqual(len(data), length)
        self.assertNotEqual(
            await_result(crypto._random_bytes(session, crypto._RANDOM_BYTES_MAX)),
            await_result(crypto._random_bytes(session, crypto._RANDOM_BYTES_MAX)),
        )
        for length in (0, crypto._RANDOM_BYTES_MAX + 1):
            with self.assertRaises(ValueError):
                await_result(crypto._random_bytes(session, length))

    def test_random_bytes_not_strong(self):
        # no secure element request per 32 bytes
        fake = FakeRandom()
        random = crypto.random
        crypto.random = fake
        try:
            await_result(crypto._random_bytes(FakeSession(), 32))
        finally:
            crypto.random = random
        self.assertEqual(fake.calls, [(32, False)])

    def test_private_node(self):
        seed = bip39.seed(" ".join(["all"] * 12), "")
        session = KeychainSession(seed)
        address_n = [H_(44), H_(60), H_(0), 0, 0]
        raw = await_result(crypto._get_private_node(session, (0, address_n)))
        private_key = Keychain(seed, "secp256k1", [AlwaysMatchingSchema]).derive(
            address_n
        )
        # depth, parent fingerprint, child number, chain code, then as in an xprv
        self.assertEqual(
            raw,
            bytes.fromhex(
                "05161785b400000000"
                "31781a3a614d466d80e9bb16b5dd55eec981f4ef79b8ecfa29fb9d5954a76a70"
                "00"
            )
            + private_key.private_key(),
        )

    def test_ecdsa_sign_unsupported_curve(self):
        # guards against `_ECDSA_CURVES` growing without a signer for the curve
        session = KeychainSession(bip39.seed(" ".join(["all"] * 12), ""))
        ecdsa_curves = crypto._ECDSA_CURVES
        crypto._ECDSA_CURVES = crypto._CURVES
        try:
            with self.assertRaises(ValueError):
                await_result(
                    crypto._ecdsa_sign_digest(
                        session, (2, [H_(44), H_(1), H_(0)], b"\x01" * 32, 0)
                    )
                )
        finally:
            crypto._ECDSA_CURVES = ecdsa_curves

    def sign(self, curve_index, canonical, digest):
        seed = bip39.seed(" ".join(["all"] * 12), "")
        session = KeychainSession(seed)
        address_n = [H_(44), H_(1), H_(0)]
        name = crypto._CURVES[curve_index]
        node = Keychain(seed, name, [AlwaysMatchingSchema]).derive(address_n)
        result = await_result(
            crypto._ecdsa_sign_digest(
                session, (curve_index, address_n, digest, canonical)
            )
        )
        return result, node.private_key()

    def test_ecdsa_sign_recovery_id(self):
        # the recovery id, then `r ‖ s`: the id recovers the signing key
        digest = b"\x01" * 32
        for index, curve in ((0, secp256k1), (1, nist256p1)):
            result, private_key = self.sign(index, crypto._CANONICAL_ANY, digest)
            self.assertEqual(len(result), 65)
            recovery_id, signature = result[0], result[1:]
            self.assertTrue(recovery_id < 4)
            public_key = curve.publickey(private_key, False)
            self.assertTrue(curve.verify(public_key, signature, digest))
            recovered = curve.verify_recover(
                bytes([27 + recovery_id]) + signature, digest
            )
            self.assertEqual(recovered, public_key)

    def test_ecdsa_sign_ethereum_recovery_id(self):
        # Ethereum's `v` is 27 or 28, so the recovery id must fit in one bit
        for i in range(8):
            digest = bytes([i + 1]) * 32
            result, _ = self.sign(0, crypto._CANONICAL_ETHEREUM, digest)
            self.assertTrue(result[0] in (0, 1))

    def test_ecdsa_sign_canonical_nist256p1(self):
        # canonical signatures are secp256k1 only
        with self.assertRaises(ValueError):
            self.sign(1, crypto._CANONICAL_ETHEREUM, b"\x01" * 32)

    def address_mac(self, manifest_slip44, slip44):
        from apps.common.address_mac import get_address_mac
        from apps.extapp.session import _SLIP24_NAMESPACE

        seed = bip39.seed(" ".join(["all"] * 12), "")
        keychain = Keychain(seed, "", [], [_SLIP24_NAMESPACE])

        async def address_mac_keychain():
            return keychain

        session = KeychainSession(seed)
        session.image = FakeImage(False, manifest_slip44)
        address_n = [H_(44), H_(195), H_(0), 0, 0]
        address = "TKZ8y8C1iSm3QtzCHrmq7f9gEqLtiwgJ9W"
        get_keychain = crypto._address_mac_keychain
        crypto._address_mac_keychain = address_mac_keychain
        try:
            mac = await_result(
                crypto._get_address_mac(session, (address_n, address, slip44))
            )
        finally:
            crypto._address_mac_keychain = get_keychain
        self.assertEqual(mac, get_address_mac(address, slip44, address_n, keychain))

    def test_address_mac_manifest_slip44(self):
        self.address_mac(195, 195)

    def test_address_mac_other_slip44_forbidden(self):
        # e.g. a MAC that passes for a Bitcoin address of the same path
        with self.assertRaises(ValueError):
            self.address_mac(195, 0)
        with self.assertRaises(ValueError):
            self.address_mac(195, H_(195))


if __name__ == "__main__":
    unittest.main()
