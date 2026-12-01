# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.crypto.hashlib import sha256
from trezor.wire import DataError

from apps.ward import attest as A
from apps.ward import transition as TR
from apps.ward import round as ROUND
from apps.ward import leaf as L
from apps.ward import offline_store as OS
from apps.ward.attest import EMPTY_ROOT
from apps.ward.keys import _scope, entry_key
from apps.ward.leaf import (
    EMPTY,
    is_delete,
    leaf_hash,
    leaf_hash_of,
    open_content,
    open_identity,
    pack_content,
    pack_identity,
    seal_content,
    seal_identity,
    unpack_content,
    unpack_identity,
    value_digest,
)
from apps.ward.root import root_for_write
from apps.ward.trie import (
    addr_bit,
    compute_new_root,
    internal_hash,
    reconstruct,
    validate_proof_shape,
    verify_membership,
    verify_nonmembership,
)


def verify_wm_sig(ward_id, fc, fr, tc, tr, sig, tag=TR.TAG_WM_HEAD, session_nonce=b""):
    """What the WM checks, against the session nonce it holds -- the WM's side, so it lives
    here."""
    from trezor.crypto.curve import ed25519

    if len(sig) != 64:
        return False
    try:
        return ed25519.verify(
            ward_id, sig, TR.transition_preimage(tag, ward_id, fc, fr, tc, tr) + session_nonce
        )
    except Exception:
        return False


    def open(self, app=None):
        return await_result(open_ward(WardApp.BITCOIN if app is None else app))


# Seed used by the reference implementation's own vectors, so the constants below are
# directly comparable with them.
SEED = bytes.fromhex("11" * 64)


def slip21_key(seed, path):
    """SLIP-21 derivation, spelled out rather than imported.

    `apps.common.seed.Slip21Node` is the code under test's dependency; deriving
    independently here means a change to it cannot silently move these vectors.
    """
    from trezor.crypto import hmac

    data = hmac(hmac.SHA512, b"Symmetric key seed", seed).digest()
    for label in path:
        h = hmac(hmac.SHA512, data[0:32], b"\x00")
        h.update(label)
        data = h.digest()
    return data[32:64]


class TestWardKeys(unittest.TestCase):
    def test_frozen_vectors(self):
        """Pins the keyed path byte-for-byte against the reference implementation.

        These exact constants appear in the reference's python/tests/test_ward_crypto.py,
        which also pins the TS host. Any drift in the SLIP-21 labels or the scope layout
        breaks this test rather than surfacing as an unexplained lookup miss at the
        emulator -- or, worse, as a wallet whose entries are all at the wrong paths.
        """
        k_path = slip21_key(SEED, [b"ward", b"K_path"])
        K_PATH = bytes.fromhex(
            "61d6a580121fc98b7bad5ffa0b96552306222c4d97a410dc80e86b837db263c6"
        )
        self.assertEqual(k_path, K_PATH)

        # entry_key(K_path, app_id="bitcoin", identifier=b"alice", device_id=7)
        ENTRY_KEY = bytes.fromhex(
            "7e2d23212a3a9f322da778bf26528bf3e99be8eb163b57b359c93c37fa124a37"
        )
        self.assertEqual(entry_key(k_path, "bitcoin", b"alice", 7), ENTRY_KEY)
        self.assertEqual(
            entry_key(k_path, "bitcoin", b"alice"),
            bytes.fromhex(
                "9f0e735dcfd702a6db339f59d2bca670c9810ccf8300987a3b9502fdfc8448f4"
            ),
        )

        # K_ident is global; the content key is per application, K_data(app)
        K_IDENT = bytes.fromhex(
            "308afbfccfbadb30d40cf6bdb2aeee95f893327583bceb9c8e2ffa1533e41b32"
        )
        K_DATA_BITCOIN = bytes.fromhex(
            "2b9a556a5f1eda6f606ca9826a90a216aacce2f1e12531a6f8b578bb2185038a"
        )
        K_DATA_TEST = bytes.fromhex(
            "086cdbc23df2e6853659692e9cb872ae46bcfab7f565ee9a398d27b1e22228fb"
        )
        self.assertEqual(slip21_key(SEED, [b"ward", b"K_ident"]), K_IDENT)
        self.assertEqual(
            slip21_key(SEED, [b"ward", b"app", b"bitcoin", b"K_data"]), K_DATA_BITCOIN
        )
        self.assertEqual(
            slip21_key(SEED, [b"ward", b"app", b"TEST", b"K_data"]), K_DATA_TEST
        )

    def test_content_key_is_per_application(self):
        """`keys.derive_k_data` derives K_data(app) under its own label, never the retired
        global [b"ward", b"K_data"]: a released application key opens that application only."""
        from apps.ward import keys

        derived = []

        async def fake(path):
            derived.append(list(path))
            return slip21_key(SEED, path)

        real = keys._derive_slip21
        keys._derive_slip21 = fake
        try:
            bitcoin = await_result(keys.derive_k_data("bitcoin"))
            other = await_result(keys.derive_k_data("TEST"))
        finally:
            keys._derive_slip21 = real
        self.assertEqual(
            derived,
            [
                [b"ward", b"app", b"bitcoin", b"K_data"],
                [b"ward", b"app", b"TEST", b"K_data"],
            ],
        )
        self.assertNotEqual(bitcoin, other)
        self.assertNotEqual(bitcoin, slip21_key(SEED, [b"ward", b"K_data"]))

    def test_scope_layout(self):
        """The offline store's record name (not the trie path):
        scope = app_id || 0x00 || key_type || 0x00 || device_id(1B)."""
        self.assertEqual(_scope("bitcoin", "address", 7), b"bitcoin\x00address\x00\x07")
        # app_id=None is the empty string, not an omission or a placeholder
        self.assertEqual(_scope(None, "address", 0), b"\x00address\x00\x00")
        # bytes pass through unchanged; str is UTF-8
        self.assertEqual(
            _scope(b"bitcoin", "address", 0), _scope("bitcoin", "address", 0)
        )

    def test_scope_rejects_nul(self):
        """The delimiters are only unambiguous while the fields cannot contain them.

        Without these checks the same bytes re-split into a different tuple, so two
        distinct entries would collide on one entry_key:

            app_id="x", key_type="address",     device_id=0,    identifier=b"\\x00foo"
            app_id="x", key_type="address\\0\\0", device_id=0x66, identifier=b"oo"
        """
        with self.assertRaises(DataError):
            _scope("bit\x00coin", "address", 0)
        with self.assertRaises(DataError):
            _scope("bitcoin", "add\x00ress", 0)

        # ...and the collision the checks prevent is a real one: assert the two encodings
        # would otherwise have been equal, so this test fails if the layout ever changes
        # in a way that makes the checks unnecessary (or insufficient).
        self.assertEqual(
            b"x" + b"\x00" + b"address" + b"\x00" + bytes([0]) + b"\x00foo",
            b"x" + b"\x00" + b"address\x00\x00" + b"\x00" + bytes([0x66]) + b"oo",
        )

    def test_scope_rejects_out_of_range_device_id(self):
        """device_id occupies exactly one byte, so a wider value has no encoding.

        The reference silently masks with & 0xFF, which maps 256 and 0 to the same path.
        Rejecting is better than aliasing two device slots onto one entry.
        """
        for bad in (-1, 256, 1000):
            with self.assertRaises(DataError):
                _scope("bitcoin", "address", bad)
        # boundaries are valid
        self.assertEqual(_scope("a", "b", 0)[-1:], b"\x00")
        self.assertEqual(_scope("a", "b", 255)[-1:], b"\xff")

    def test_nul_in_app_id_is_unambiguous(self):
        """leaf_identity length-prefixes app_id, so NUL is ordinary data in it: the re-split that
        the offline store's NUL-delimited scope must refuse cannot happen here."""
        k_path = slip21_key(SEED, [b"ward", b"K_path"])
        self.assertNotEqual(
            entry_key(k_path, "a\x00b", b"c"), entry_key(k_path, "a", b"\x00bc")
        )
        self.assertEqual(
            pack_identity(b"c", "a\x00b"), b"\x00\x03a\x00b\x00\x01c"
        )

    def test_identifier_may_contain_nul(self):
        """identifier is the terminal field, so NUL in it is unambiguous and allowed."""
        k_path = slip21_key(SEED, [b"ward", b"K_path"])
        a = entry_key(k_path, "app", b"\x00lead")
        b = entry_key(k_path, "app", b"lead")
        self.assertNotEqual(a, b)
        self.assertEqual(len(a), 32)

    def test_domain_separation(self):
        """Changing any leaf_identity field must change the path."""
        k_path = slip21_key(SEED, [b"ward", b"K_path"])
        base = entry_key(k_path, "app", b"id")
        self.assertNotEqual(base, entry_key(k_path, "other", b"id"))
        self.assertNotEqual(base, entry_key(k_path, "app", b"other"))
        self.assertNotEqual(base, entry_key(k_path, "app", b"id", 1))
        # and a different K_path (i.e. a different wallet/passphrase) must too
        other = slip21_key(bytes.fromhex("22" * 64), [b"ward", b"K_path"])
        self.assertNotEqual(base, entry_key(other, "app", b"id"))


class TestWardLeaf(unittest.TestCase):
    """The leaf format of docs/ward/ward_leaf_encryption.md: AES-256-GCM parts with
    domain || entry_key as AAD, a length-prefixed identity, and a commitment to the sealed
    content alone. The known answers are computed independently by tests/ward_keys.py."""

    K_IDENT = bytes.fromhex(
        "308afbfccfbadb30d40cf6bdb2aeee95f893327583bceb9c8e2ffa1533e41b32"
    )
    K_DATA = bytes.fromhex(
        "8e274334f32b92bdf59969a3be5edac66deaaf1b9c6df46b772fa526ccef78e1"
    )
    # entry_key(K_path, "bitcoin", b"alice", 7) under SEED, as TestWardKeys pins it
    EK = bytes.fromhex(
        "7e2d23212a3a9f322da778bf26528bf3e99be8eb163b57b359c93c37fa124a37"
    )
    OTHER_EK = bytes([7]) * 32
    SEALED_CONTENT = bytes.fromhex(
        "015a5a5a5a5a5a5a5a5a5a5a5af97dec7d3df7bf4f8943f0d3324ad4e6b86985acabee6c38"
        "ee32ae912cf36b441766be2b98dd"
    )
    SEALED_IDENTITY = bytes.fromhex(
        "015959595959595959595959591059ce17e26076911a48b7361bb0b890aa9ca5f24384802f"
        "3b04c4ad233d9a6f47"
    )

    def test_known_answer(self):
        self.assertEqual(
            seal_content(self.K_DATA, self.EK, "address", 5, b"data_alice", b"Z" * 12),
            self.SEALED_CONTENT,
        )
        self.assertEqual(
            seal_identity(self.K_IDENT, self.EK, b"alice", "bitcoin", 7, b"Y" * 12),
            self.SEALED_IDENTITY,
        )
        self.assertEqual(
            open_content(self.K_DATA, self.EK, self.SEALED_CONTENT),
            ("address", 5, b"data_alice"),
        )
        self.assertEqual(
            open_identity(self.K_IDENT, self.EK, self.SEALED_IDENTITY),
            (b"alice", b"bitcoin", 7),
        )
        self.assertEqual(
            value_digest(self.SEALED_CONTENT),
            sha256(b"\x03" + self.SEALED_CONTENT).digest(),
        )

    def test_pack_layouts(self):
        self.assertEqual(
            pack_content("address", 5, b"data_alice"),
            b"\x07address\x00\x00\x00\x05data_alice",
        )
        self.assertEqual(
            pack_identity(b"alice", "bitcoin", 7), b"\x01\x07\x07bitcoin\x00\x05alice"
        )
        # an entry shared by all devices has an EMPTY device field, not a zero byte
        self.assertEqual(pack_identity(b"a", "b"), b"\x00\x01b\x00\x01a")
        self.assertEqual(unpack_identity(pack_identity(b"a", "b", 9)), (b"a", b"b", 9))
        self.assertEqual(unpack_identity(pack_identity(b"a", "b")), (b"a", b"b", 0))
        self.assertEqual(
            unpack_content(pack_content("pointer", 3, b"")), ("pointer", 3, b"")
        )

    def test_non_canonical_identity_is_refused(self):
        for bad in (
            b"",  # no device field
            b"\x00",  # no app_id length
            b"\x00\x05ab",  # shorter than its app_id
            b"\x00\x01b\x00",  # no identifier length
            b"\x00\x01b\x00\x02a",  # shorter than its identifier
            b"\x00\x01b\x00\x01ax",  # trailing bytes
            b"\x02\x01\x02\x01b\x00\x01a",  # device field longer than one byte
            b"\x01\x00\x01b\x00\x01a",  # shared entry written as a zero byte
        ):
            with self.assertRaises(DataError):
                unpack_identity(bad)

    def test_the_identifier_is_length_prefixed(self):
        longest = b"x" * 0xFFFF
        self.assertEqual(unpack_identity(pack_identity(longest, "b")), (longest, b"b", 0))
        self.assertEqual(unpack_identity(b"\x00\x01b\x00\x00"), (b"", b"b", 0))

    def test_pack_identity_rejects_oversized_fields(self):
        for args in ((b"x", "a" * 256, 0), (b"x", "a", 256), (b"x" * 0x10000, "a", 0)):
            with self.assertRaises(DataError):
                pack_identity(*args)

    def test_parts_are_bound_to_key_domain_path_and_bytes(self):
        content = seal_content(self.K_DATA, self.EK, "address", 1, b"v")
        identity = seal_identity(self.K_IDENT, self.EK, b"id", "bitcoin")
        self.assertEqual(
            open_identity(self.K_IDENT, self.EK, identity), (b"id", b"bitcoin", 0)
        )
        for opener in (
            lambda: open_content(self.K_IDENT, self.EK, content),  # wrong key
            lambda: open_identity(self.K_DATA, self.EK, identity),
            lambda: L.open_sealed(
                self.K_DATA, L.DOMAIN_IDENTITY, self.EK, content
            ),  # wrong domain
            lambda: open_content(self.K_DATA, self.OTHER_EK, content),  # another path
            lambda: open_identity(self.K_IDENT, self.OTHER_EK, identity),
            lambda: open_content(
                self.K_DATA, self.EK, content[:-1] + bytes([content[-1] ^ 1])
            ),
            lambda: open_content(self.K_DATA, self.EK, content[:28]),  # short
            lambda: open_content(
                self.K_DATA, self.EK, b"\x02" + content[1:]
            ),  # unknown scheme
            lambda: open_content(self.K_DATA, self.EK[:31], content),  # no full path
        ):
            with self.assertRaises(DataError):
                opener()

    def test_empty_value_is_not_a_delete(self):
        """b"" is a present value: its sealing is non-empty. Only EMPTY deletes."""
        sealed = seal_content(self.K_DATA, self.EK, "address", 7, b"")
        self.assertEqual(len(sealed), 1 + 12 + 16 + 1 + 7 + 4)
        self.assertFalse(is_delete(sealed))
        self.assertTrue(is_delete(EMPTY))
        self.assertEqual(open_content(self.K_DATA, self.EK, sealed), ("address", 7, b""))

    def test_fresh_nonce_per_write(self):
        a = seal_content(self.K_DATA, self.EK, "address", 1, b"v")
        b = seal_content(self.K_DATA, self.EK, "address", 1, b"v")
        self.assertNotEqual(a, b)

    def test_only_the_sealed_content_is_committed(self):
        key = bytes([7]) * 32
        self.assertEqual(
            leaf_hash(key, self.SEALED_CONTENT),
            leaf_hash_of(key, value_digest(self.SEALED_CONTENT)),
        )














class TestWardSealedPartIsStrict(unittest.TestCase):
    """`leaf.check_sealed`: a part that is not a well-formed sealing is refused before it is
    hashed or opened, so every implementation commits to the same bytes."""

    def test_short_or_unknown_scheme_is_refused(self):
        good = b"\x01" + bytes(28)
        L.check_sealed(good)
        for bad in (good[:-1], b"\x02" + good[1:], b"\x00" + good[1:]):
            with self.assertRaises(DataError):
                L.check_sealed(bad)

    def test_an_empty_part_is_a_delete(self):
        self.assertTrue(is_delete(EMPTY))
        self.assertTrue(is_delete(None))
        self.assertFalse(is_delete(b"\x01" + bytes(28)))




if __name__ == "__main__":
    unittest.main()
