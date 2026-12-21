# flake8: noqa: F403,F405
from typing import TYPE_CHECKING

from common import *  # isort:skip
from mock import MockAsync, patch
from mock_storage import mock_storage
from storage import cache
from trezor.crypto import bip32, bip39
from trezor.enums import (
    AmountUnit,
    InputScriptType,
    OutputScriptType,
    RequestType,
    SafetyCheckLevel,
)
from trezor.enums.RequestType import TXFINISHED, TXINPUT, TXMETA, TXOUTPUT
from trezor.messages import (
    HDNodeType,
    MiniscriptDerivation,
    MiniscriptKey,
    MiniscriptPolicy,
    MiniscriptRedeemPolicyType,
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
from trezor.wire import DataError

from apps.bitcoin import miniscript
from apps.bitcoin.keychain import (
    _get_coin_by_name,
    _get_keychain_for_coin,
    _get_schemas_for_coin,
)
from apps.bitcoin.miniscript.get_address import _derive_address
from apps.bitcoin.sign_tx import RegisteredPolicies, bitcoin
from apps.common import paths, safety_checks
from apps.common.coininfo import CoinInfo
from apps.common.keychain import ForbiddenKeyPath, Keychain, get_keychain
from apps.common.paths import AlwaysMatchingSchema

if TYPE_CHECKING:
    from collections.abc import Callable

    from apps.common.paths import Bip32Path


def _to_protobuf(node: bip32.HDNode) -> HDNodeType:
    return HDNodeType(
        depth=node.depth(),
        fingerprint=node.fingerprint(),
        child_num=node.child_num(),
        chain_code=node.chain_code(),
        public_key=node.public_key(),
        private_key=None,
    )


# fmt: off
vectors = [
    (
        "wsh(pk(@0/<0;1>/*))", 1,
        (0, 0, "bc1qr930twjk2dsky398d5fhqg0emznx6kyznlpufqhph3xcttjttfussx7ulz"),
        (1, 0, "bc1q550up5vrsj60fgmv9ucnwtuqh2eqq83yxkr6l2zhz9jy30k27s5s35w7ph"),
        (0, 1, "bc1q7x3wh6dmpnkc3uh7hf72ef9wy6cwg26encark224tz9cz6n4pres96su80"),
        (1, 1, "bc1qjm50q2k20m2jtc49qadpgl0fj3vwa2u8jc4trdh9f2exwmkjpcvqgpvmaq"),
    ),
    (
        "wsh(pk(@0/<1;0>/*))", 1,
        (0, 0, "bc1q550up5vrsj60fgmv9ucnwtuqh2eqq83yxkr6l2zhz9jy30k27s5s35w7ph"),
        (1, 0, "bc1qr930twjk2dsky398d5fhqg0emznx6kyznlpufqhph3xcttjttfussx7ulz"),
        (0, 1, "bc1qjm50q2k20m2jtc49qadpgl0fj3vwa2u8jc4trdh9f2exwmkjpcvqgpvmaq"),
        (1, 1, "bc1q7x3wh6dmpnkc3uh7hf72ef9wy6cwg26encark224tz9cz6n4pres96su80"),
    ),
    (
        "wsh(pk(@0/<6;7>/*))", 1,
        (0, 0, "bc1qut4xaea8v584pr6lag886786973qnqa2z83wlham5qqzh93jsaasfl6vyk"),
        (1, 0, "bc1qw0dwulnhjc7mmn276gwdhzwzhl0j8k220y90mf37pattyphvx2rsu4vn6u"),
        (0, 1, "bc1qzkyejy6zhqg6wfa39g3qscxdh5va8reaxfy2et0e44u9fglqvcxst9rlmz"),
        (1, 1, "bc1q0zs96ds7l3jy2y5mlac7hkz26txwyvluk9tt0dlfe706qqx7ey8sv5n98s"),
    ),
    (
        "wsh(sortedmulti(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))", 3,
        (0, 0, "bc1q5efrp8r9v25udgamh9snl8vr5estfu0rw27rqh7gh7aet6m4pzqqu2rvpj"),
        (1, 0, "bc1q2tn5ushx2cgrkaehcyyewhrckk96sfnll7m0y40g0qf7cxx2xnrqcfeusw"),
        (0, 1, "bc1qz3mhvl4js6kfd055s7af4et2kxp734mnps3jx9euu5gw7657nqdqdknjt8"),
        (1, 1, "bc1qcj3qt8rqmgasa2ympq4l8fl6k7jr6yp2d4upl90hjs7mnrkrmd3sc485c3"),
    ),
    (
        "wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))", 3,
        (0, 0, "bc1qqn9s63wly66rhzyz36hwzsa83augj5lve3ucqk5cpt5yvvze5ctsdfcg88"),
        (1, 0, "bc1qhxvthrpqz89p9quyrq5persyg3xd6q5wfj47ytzej6vvsn2fsj6qykkyla"),
        (0, 1, "bc1qruya3qxs6dt4eccqwyjjwxcxwrjaprazsqusl37ava90u492zp9q6mj9u4"),
        (1, 1, "bc1qcj3qt8rqmgasa2ympq4l8fl6k7jr6yp2d4upl90hjs7mnrkrmd3sc485c3"),
    ),
    (
        "wsh(or_d(pk(@0/<0;1>/*),and_v(v:pkh(@0/<2;3>/*),older(1))))", 1,
        (0, 0, "bc1qg8s07humkhhrjc90dd476ds96pk3j2m0j7hjm7wwada0pqa7h9nsvwa6gt"),
        (0, 1, "bc1q2hc2p5d6lg5775vslh9d7y7vz80djekr7sw4r98zgwe2zxnkj0jsn3834v"),
        (1, 0, "bc1qwmmzux5wk07z6kmda7qxanxxkj06sl3m5fnvdgcy5qjse22utdnsxee56f"),
        (1, 1, "bc1qqqrz03za38krw5ru63e5m9zqjfyj2k7fe382asv6e27xvu70psdqwrjd9z"),
    ),
    (
        "wsh(or_b(pk(@0/<0;1>/*),s:pk(@1/<0;1>/*)))", 2,
        (0, 0, "bc1q4u3z07f6yzkfaljj0uuemq2mjgrjawzzhkg03lrcsumehplf2lrq0azagq"),
        (1, 0, "bc1q48yw8yteg42uyg8u5lf84ea805a9t6zf84s2nguk9wxdfjjcpl9qr0xt9f"),
        (0, 1_000_000, "bc1q2lxykfsntf6ezky9sgwqd8e3ecg0vj48p8hkgmrau0gfevvw4e3s4pr0c0"),
        (1, 1_000_000, "bc1qhaedck6salvy4cfrefdeur43cm95echvj9ykmekylz9gq4398rtq6rypk7"),
    ),
    (
        "wsh(or_i(and_v(v:thresh(2,pkh(@0/<2;3>/*),a:pkh(@1/<2;3>/*),a:pkh(@2/<0;1>/*)),older(52596)),and_v(v:pk(@0/<0;1>/*),pk(@1/<0;1>/*))))", 3,
        (0, 0, "bc1qq9qsddmfrtum0vczu3npw04x5z0jzg5nm97rfa74gs77ekhjtp5suydz50"),
        (1, 0, "bc1qn0gkhs2lz67mq7csu89zre7s6xgsn7g0q7uwrke6d2zjhaz2hdusalaa9j"),
        (0, 1, "bc1qgtk84ptzdc07j8w89930kwc0e0l2mfwzvmagx42pwhygckten5gqynfmvn"),
        (1, 1, "bc1qzpwjvx7u3swskedr4pwam2sk9tlrrkglrfp08unamslkxp7wuqwq668cuj"),
    ),
    (
        "wsh(and_v(v:multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*),after(1893456000)))", 3,
        (0, 0, "bc1q28j0xp53nvwnjmaduem8dk5jruk6pfl87fwn6tke5ldh9j8khaws0ddp03"),
        (1, 0, "bc1qkaa7zt6hgtxjqu4jx72kptg7cmptt7l5an5md2e49prh86yvf8dqxew5eq"),
        (0, 1, "bc1qrra3pwr3r5xa2atu20jgl449sp5xdsr77uamnt32k3rfg8pu2hpsnf2ja6"),
        (1, 1, "bc1q9n6pdh4044tem7pkyr6c22zlkyq60es7exxmwdu4w7ldmdaptplqwu4qmc"),
    ),
    (
        "wsh(andor(multi(1,@0/<8;9>/*,@1/<8;9>/*,@2/<8;9>/*,@3/<8;9>/*,@4/<8;9>/*,@5/<8;9>/*,@6/<8;9>/*,@7/<8;9>/*,@8/<8;9>/*,@9/<8;9>/*),older(2016),andor(multi(3,@0/<6;7>/*,@1/<6;7>/*,@2/<6;7>/*,@3/<6;7>/*,@4/<6;7>/*,@5/<6;7>/*,@6/<6;7>/*,@7/<6;7>/*,@8/<6;7>/*,@9/<6;7>/*),older(720),or_i(and_v(v:thresh(5,pkh(@0/<4;5>/*),a:pkh(@1/<4;5>/*),a:pkh(@2/<4;5>/*),a:pkh(@3/<4;5>/*),a:pkh(@4/<4;5>/*),a:pkh(@5/<4;5>/*),a:pkh(@6/<4;5>/*),a:pkh(@7/<4;5>/*),a:pkh(@8/<4;5>/*),a:pkh(@9/<4;5>/*)),older(60)),or_i(and_v(v:thresh(7,pkh(@0/<2;3>/*),a:pkh(@1/<2;3>/*),a:pkh(@2/<2;3>/*),a:pkh(@3/<2;3>/*),a:pkh(@4/<2;3>/*),a:pkh(@5/<2;3>/*),a:pkh(@6/<2;3>/*),a:pkh(@7/<2;3>/*),a:pkh(@8/<2;3>/*),a:pkh(@9/<2;3>/*)),older(3)),and_v(v:and_v(v:and_v(v:and_v(v:and_v(v:and_v(v:and_v(v:and_v(v:and_v(v:pk(@0/<0;1>/*),pk(@1/<0;1>/*)),pk(@2/<0;1>/*)),pk(@3/<0;1>/*)),pk(@4/<0;1>/*)),pk(@5/<0;1>/*)),pk(@6/<0;1>/*)),pk(@7/<0;1>/*)),pk(@8/<0;1>/*)),pk(@9/<0;1>/*)))))))", 10,
        (0, 0, "bc1qzcqnsqnejhwezgt3ylxvejrn4s25dp5dcgq80snl7tj7ep7cx6qq0fek79"),
        (1, 0, "bc1q65smrc3gzgccswd5cyvv2l5ac7svn3zaqrljjc7ay70phq7pv35s2qj08f"),
        (0, 1, "bc1q7jalkh0efxmafx2xc5k3t3xephr28wqnzudar676rdp8gn8d2dqstrn42k"),
        (1, 1, "bc1qu9qpnlll7mx7d4rg6vq9pxar548tew84jt42z5km0qh7ecayspzsq6hgdv"),
    )
]
# fmt: on


def _bip48_mainnet_liana(account: int) -> Bip32Path:
    """Mainnet BIP48 path - used for the positive tests below."""
    return [H_(48), H_(0), H_(account), H_(2)]


def _bip48_testnet_liana(account: int) -> Bip32Path:
    """Testnet BIP48 path - is not in mainnet keychain."""
    return [H_(48), H_(1), H_(account), H_(2)]


def _bip84_mainnet(account: int) -> Bip32Path:
    """Mainnet BIP84 single-sig path - not supported by Miniscript."""
    return [H_(84), H_(0), H_(account)]


@unittest.skipUnless(utils.USE_MINISCRIPT, "miniscript")
class TestMiniscript(TestCaseWithSeed):
    def setUp(self):
        self.coin = _get_coin_by_name("Bitcoin")
        self.keychain = await_result(_get_keychain_for_coin(self.coin))
        cache.clear_all()

    def derive_keys(
        self,
        count: int,
        path_func: Callable[[int], Bip32Path] = _bip48_mainnet_liana,
    ) -> list[MiniscriptKey]:
        xpub_keychain = await_result(
            get_keychain(self.coin.curve_name, [AlwaysMatchingSchema])
        )
        keys = []
        for account in range(count):
            path = path_func(account)
            key = MiniscriptKey(
                node=_to_protobuf(xpub_keychain.derive(path)),
                derivation_path=path,
                root_fingerprint=xpub_keychain.root_fingerprint(),
            )
            keys.append(key)

        return keys

    def register(
        self,
        descriptor: str,
        keys: int | list[MiniscriptKey],
        own_index: int = 0,
        name: str = "name",
        coin: CoinInfo | None = None,
    ) -> miniscript.RegisteredPolicy:
        """Emulate registration process (without storage)."""

        if isinstance(keys, int):
            keys = self.derive_keys(keys)
        policy = MiniscriptPolicy(descriptor=descriptor, keys=keys, own_index=own_index)
        if coin is None:
            coin = self.coin
        info = await_result(
            miniscript.validate_policy(self.keychain, coin, policy, name)
        )
        return miniscript.RegisteredPolicy(policy, info, coin)

    def derive_address(
        self,
        registered: miniscript.RegisteredPolicy,
        derivation: MiniscriptDerivation,
        *,
        display: bool,
    ):
        return await_result(
            _derive_address(
                self.keychain, self.coin, registered, derivation, show_display=display
            )
        )

    def test_valid(self):
        for descriptor, keys_count, *tests in vectors:
            keys = self.derive_keys(keys_count)
            for own_index in range(keys_count):
                registered = self.register(descriptor, keys=keys, own_index=own_index)
                for internal, index, addr in tests:
                    deriv = MiniscriptDerivation(internal=internal, index=index)
                    self.assertEqual(registered.address_wsh(deriv), addr)

    def test_collect(self):
        from trezorminiscript import collect_keys

        keys = collect_keys("wsh(sortedmulti(2,@0/<1;2>/*,@3/<4;5>/*,@6/<7;8>/*))")
        self.assertEqual(keys, [(0, 1, 2), (3, 4, 5), (6, 7, 8)])

    def test_raise_during_compile(self):
        from trezorminiscript import compile

        # MicroPython errors should propagate from Rust.
        def derive_fn(*args):
            raise MemoryError

        with self.assertRaises(MemoryError):
            compile("wsh(pk(@0/<0;1>/*))", derive_fn)

    def test_invalid(self):
        with self.assertRaises(DataError) as exc:
            self.register("tr(pk(@0/<0;1>/*))", keys=1)
        self.assertEqual(exc.value.message, "Invalid descriptor")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(multi(2,@0/<0;1>/*,@2/<0;1>/*,@1/<0;1>/*))", keys=3)
        self.assertEqual(exc.value.message, "Non-canonical key order")

        for i in range(3):
            with self.assertRaises(DataError) as exc:
                self.register("wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))", keys=i)
            self.assertEqual(exc.value.message, "Out of range key index")

        with self.assertRaises(DataError) as exc:
            keys = self.derive_keys(3)
            keys[2] = keys[0]
            self.register("wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))", keys=keys)
        self.assertEqual(exc.value.message, "Duplicate keys")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(multi(2,@0/<0;1>/*,@0/<1;2>/*))", keys=1)
        self.assertEqual(exc.value.message, "Duplicate change index")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(pk(@0/<0;0>/*))", keys=1)
        self.assertEqual(exc.value.message, "Duplicate change index")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(pk(@0/<0;1>/*))", keys=2)
        self.assertEqual(exc.value.message, "Unused key information")

        for i in (-2, -1, 3, 4):
            with self.assertRaises(DataError) as exc:
                self.register(
                    "wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))",
                    keys=3,
                    own_index=i,
                )
            self.assertEqual(exc.value.message, "Invalid own index")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(pk(@0/<0;1>/*))", keys=1, name="")
        self.assertEqual(exc.value.message, "Invalid policy name")

        with self.assertRaises(DataError) as exc:
            keys = self.derive_keys(1)
            keys[0].root_fingerprint ^= 1
            self.register("wsh(pk(@0/<0;1>/*))", keys=keys)
        self.assertEqual(exc.value.message, "Own key fingerprint mismatch")

        with self.assertRaises(DataError) as exc:
            keys = self.derive_keys(1)
            keys[0].derivation_path[2] ^= 1  # use wrong BIP-48 account
            self.register("wsh(pk(@0/<0;1>/*))", keys=keys)
        self.assertEqual(exc.value.message, "Own key derivation mismatch")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(true)", keys=0)
        self.assertEqual(exc.value.message, "Invalid descriptor")

        with self.assertRaises(DataError) as exc:
            self.register("wsh{pk(@0/<0;1>/*)}", keys=1)
        self.assertEqual(exc.value.message, "Invalid descriptor")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(pk(@0/<0;1>/*))#01234567", 1)
        self.assertEqual(exc.value.message, "Descriptor checksum not allowed")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(pk(@0/<0;1>/*))#", 1)
        self.assertEqual(exc.value.message, "Descriptor checksum not allowed")

    @mock_storage
    def test_forbidden_paths(self):
        # using a forbidden path fails in strict mode, and warns otherwise.
        keys = self.derive_keys(1, path_func=_bip48_testnet_liana)

        # fail on forbidden path (invalid coin, testnet vs. mainnet keychain)
        self.assertTrue(safety_checks.is_strict())
        with self.assertRaises(ForbiddenKeyPath):
            self.register("wsh(pk(@0/<0;1>/*))", keys=keys)

        # warning with disabled safety checks
        safety_checks.apply_setting(SafetyCheckLevel.PromptTemporarily)
        self.assertFalse(safety_checks.is_strict())
        with _approve_path_warning():
            registered = self.register("wsh(pk(@0/<0;1>/*))", keys=keys)

        derivation = MiniscriptDerivation(internal=False, index=0)
        with _approve_path_warning():
            self.derive_address(registered, derivation, display=True)
        # no confirmation
        self.derive_address(registered, derivation, display=False)

        # back to strict mode
        safety_checks.apply_setting(SafetyCheckLevel.Strict)
        with self.assertRaises(ForbiddenKeyPath):
            self.derive_address(registered, derivation, display=True)
        with self.assertRaises(ForbiddenKeyPath):
            self.derive_address(registered, derivation, display=False)

    @mock_storage
    def test_singlesig_paths(self):
        # using single-sig paths for Miniscript always triggers a warning.
        keys = self.derive_keys(1, path_func=_bip84_mainnet)

        # warn on unknown path (same coin, BIP-84 instead of BIP-48)
        self.assertTrue(safety_checks.is_strict())
        with _approve_path_warning():
            registered = self.register("wsh(pk(@0/<0;1>/*))", keys=keys)
        derivation = MiniscriptDerivation(internal=False, index=0)
        with _approve_path_warning():
            self.derive_address(registered, derivation, display=True)
        # no confirmation
        self.derive_address(registered, derivation, display=False)

        # same with disabled safety checks
        safety_checks.apply_setting(SafetyCheckLevel.PromptTemporarily)
        self.assertFalse(safety_checks.is_strict())
        with _approve_path_warning():
            self.register("wsh(pk(@0/<0;1>/*))", keys=keys)
        with _approve_path_warning():
            self.derive_address(registered, derivation, display=True)
        # no confirmation
        self.derive_address(registered, derivation, display=False)


class _approve_path_warning:
    def __init__(self):
        self.mock = MockAsync()
        self._patch = patch(paths, "show_path_warning", self.mock)

    def __enter__(self) -> MockAsync:
        self._patch.__enter__()
        return self.mock

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._patch.__exit__(exc_type, exc_val, exc_tb)
        if exc_type is None and not self.mock.calls:
            raise AssertionError("No path warning shown")


# Signing tests, adapted from `tests/device_tests/bitcoin/test_miniscript.py`.

_SLIP14_MNEMONIC = " ".join(["all"] * 12)

# BIP-48 P2WSH account for testnets: m/48'/1'/0'/2'
_ACCOUNT_PATH = [H_(48), H_(1), H_(0), H_(2)]

# Root fingerprints of SLIP-14 seed with the following passphrases
# (matching `TEST_XPUBS` in the device tests).
_ROOT_FINGERPRINTS = {
    "": 0x5C9E228D,
    "a": 0x6D96BC8F,
    "d": 0xCAB51272,
}

_EMPTY_SERIALIZED = TxRequestSerializedType(serialized_tx=bytearray())

# Previous transactions (from `tests/txcache/signet/`)
TXHASH_23226f = bytes.fromhex(
    "23226fb045a90ea1f613ae4873b1182e496edc69f8b834b11ceb5c30ed9d8e7c"
)
TXHASH_e3b01d = bytes.fromhex(
    "e3b01dca905ce2dd469c16255cc95a701a6125b8c4dfd48c4d68fe83952ecf6b"
)
TXHASH_b0fe9c = bytes.fromhex(
    "b0fe9c7fd6545c8dc696041b85b229ef109f3275d44156edaa17289aa688e13e"
)

# Each previous transaction has a single input and a single output.
_PREV_TXS = {
    TXHASH_23226f: (
        PrevTx(
            version=2,
            lock_time=324_337,
            inputs_count=1,
            outputs_count=1,
            extra_data_len=0,
        ),
        PrevInput(
            prev_hash=bytes.fromhex(
                "176a03846bc47b759e25334813bcf3341d1e2e7c061d6b46127f4c49d8bf91f5"
            ),
            prev_index=0,
            script_sig=b"",
            sequence=0xFFFF_FFFD,
        ),
        PrevOutput(
            amount=37_440,
            script_pubkey=bytes.fromhex(
                "00205cdf78d896f615789f023c759d02048453b93c1346a47b80394bf63705590691"
            ),
        ),
    ),
    TXHASH_e3b01d: (
        PrevTx(
            version=2,
            lock_time=324_330,
            inputs_count=1,
            outputs_count=1,
            extra_data_len=0,
        ),
        PrevInput(
            prev_hash=bytes.fromhex(
                "94b3a9d228782692027453c2023726801f081cebf5e92c57042cfe7dd1779907"
            ),
            prev_index=0,
            script_sig=b"",
            sequence=1,
        ),
        PrevOutput(
            amount=38_498,
            script_pubkey=bytes.fromhex(
                "00208538ab4b96c0aa00c1be0b6b5b3032f0fc1d0e57a57416b55e1e75c7fa510771"
            ),
        ),
    ),
    TXHASH_b0fe9c: (
        PrevTx(
            version=2,
            lock_time=324_345,
            inputs_count=1,
            outputs_count=1,
            extra_data_len=0,
        ),
        PrevInput(
            prev_hash=bytes.fromhex(
                "b809a3e12838a82106f35e8983666e0ddb196575f1dc9f5b3355666a5a18518b"
            ),
            prev_index=0,
            script_sig=b"",
            sequence=0xFFFF_FFFD,
        ),
        PrevOutput(
            amount=36_951,
            script_pubkey=bytes.fromhex(
                "0020ab8736deb3d8a158ef0d66b1e7256dee9c5e0c496017189bfabfbd89917cb40c"
            ),
        ),
    ),
}


def _redeem(internal: bool, index: int) -> MiniscriptRedeemPolicyType:
    return MiniscriptRedeemPolicyType(
        policy_index=0,
        derivation=MiniscriptDerivation(internal=internal, index=index),
    )


def _tx_request(
    request_type: RequestType,
    request_index: int | None = None,
    tx_hash: bytes | None = None,
) -> TxRequest:
    return TxRequest(
        request_type=request_type,
        details=TxRequestDetailsType(request_index=request_index, tx_hash=tx_hash),
        serialized=_EMPTY_SERIALIZED,
    )


def _signing_messages(
    inp: TxInput, out: TxOutput, ui_calls: list, signature: bytes
) -> list:
    """Expected messages for signing a non-serialized 1-input 1-output transaction."""
    prev_tx, prev_inp, prev_out = _PREV_TXS[inp.prev_hash]
    return (
        [
            # approve inputs & outputs
            _tx_request(TXINPUT, 0),
            TxAckInput(tx=TxAckInputWrapper(input=inp)),
            _tx_request(TXOUTPUT, 0),
            TxAckOutput(tx=TxAckOutputWrapper(output=out)),
        ]
        + ui_calls
        + [
            # verify previous transaction
            _tx_request(TXINPUT, 0),
            TxAckInput(tx=TxAckInputWrapper(input=inp)),
            _tx_request(TXMETA, tx_hash=inp.prev_hash),
            TxAckPrevMeta(tx=prev_tx),
            _tx_request(TXINPUT, 0, tx_hash=inp.prev_hash),
            TxAckPrevInput(tx=TxAckPrevInputWrapper(input=prev_inp)),
            _tx_request(TXOUTPUT, 0, tx_hash=inp.prev_hash),
            TxAckPrevOutput(tx=TxAckPrevOutputWrapper(output=prev_out)),
            # sign segwit input (no serialization)
            _tx_request(TXINPUT, 0),
            TxAckInput(tx=TxAckInputWrapper(input=inp)),
            TxRequest(
                request_type=TXFINISHED,
                details=TxRequestDetailsType(),
                serialized=TxRequestSerializedType(
                    serialized_tx=bytearray(),
                    signature_index=0,
                    signature=signature,
                ),
            ),
        ]
    )


@unittest.skipUnless(utils.USE_MINISCRIPT, "miniscript")
class TestMiniscriptSignTx(unittest.TestCase):
    def setUp(self):
        self.coin = _get_coin_by_name("Signet")

    def keychain(self, passphrase: str) -> Keychain:
        seed = bip39.seed(_SLIP14_MNEMONIC, passphrase)
        keychain = Keychain(
            seed, self.coin.curve_name, _get_schemas_for_coin(self.coin)
        )
        self.assertEqual(keychain.root_fingerprint(), _ROOT_FINGERPRINTS[passphrase])
        return keychain

    def account_key(self, passphrase: str) -> MiniscriptKey:
        """BIP-48 account xpub (from `TEST_XPUBS` in the device tests)."""
        seed = bip39.seed(_SLIP14_MNEMONIC, passphrase)
        keychain = Keychain(seed, self.coin.curve_name, [AlwaysMatchingSchema])
        return MiniscriptKey(
            node=_to_protobuf(keychain.derive(_ACCOUNT_PATH)),
            derivation_path=_ACCOUNT_PATH,
            root_fingerprint=_ROOT_FINGERPRINTS[passphrase],
        )

    def register(
        self,
        keychain: Keychain,
        name: str,
        descriptor: str,
        keys: list[MiniscriptKey],
    ) -> tuple[MiniscriptPolicy, RegisteredPolicies]:
        """Emulate registration process (without storage)."""
        # Like `btc.register_policy()`, own key is found by its root fingerprint
        fingerprints = [key.root_fingerprint for key in keys]
        own_index = fingerprints.index(keychain.root_fingerprint())
        policy = MiniscriptPolicy(descriptor=descriptor, keys=keys, own_index=own_index)
        info = await_result(
            miniscript.validate_policy(keychain, self.coin, policy, name)
        )
        registered = miniscript.RegisteredPolicy(policy, info, self.coin)
        return policy, RegisteredPolicies([registered])

    def sign_tx(
        self,
        keychain: Keychain,
        policy: MiniscriptPolicy,
        registered: RegisteredPolicies,
        lock_time: int,
        messages: list,
    ) -> None:
        tx = SignTx(
            coin_name=self.coin.coin_name,
            version=2,
            lock_time=lock_time,
            inputs_count=1,
            outputs_count=1,
            serialize=False,
            policies=[policy],
        )
        signer = bitcoin.Bitcoin(tx, keychain, self.coin, None, registered)
        run_signer(self, signer, messages)

    def test_spend_liana_decay(self):
        DESC = "wsh(or_i(and_v(v:thresh(1,pkh(@0/<2;3>/*),a:pkh(@1/<2;3>/*)),older(1)),and_v(v:pk(@1/<0;1>/*),pk(@0/<0;1>/*))))"
        # 2-of-2, decays to 1-of-2, ALL x 12, passphrase: 'a', ''
        keys = [self.account_key("a"), self.account_key("")]
        keychain = self.keychain("")
        policy, registered = self.register(keychain, "Liana", DESC, keys)

        # Spend from primary path
        inp1 = TxInput(
            address_n=_ACCOUNT_PATH + [1, 3],
            amount=37_440,
            prev_hash=TXHASH_23226f,
            prev_index=0,
            script_type=InputScriptType.SPENDWITNESS,
            miniscript=_redeem(internal=True, index=3),
            sequence=0xFFFF_FFFD,
        )
        out1 = TxOutput(
            address="tb1qd90cgqfysmpsv6qkzg0yy33n8v6nfx84957q8c",
            amount=37_134,
            script_type=OutputScriptType.PAYTOWITNESS,
        )
        fee = 37_440 - 37_134
        # precomputed tx size is 153 vB (using policy's max satisfaction weight)
        fee_rate = fee / 153
        ui_calls = [
            ui.confirm_output(
                out1, self.coin, AmountUnit.BITCOIN, 0, False, _ACCOUNT_PATH
            ),
            ui.confirm_nondefault_locktime(324_341, False),
            ui.confirm_total(
                37_440, fee, fee_rate, self.coin, AmountUnit.BITCOIN, _ACCOUNT_PATH
            ),
        ]
        signature = bytes.fromhex(
            "3045022100c6e2d81a8b4f03371f0e7687fe1a45ac128beaf79afba8725b849e0807cadb2402202f464a9a9d14b959262179f52afe1874391a7556e887a083a1091aa44c7b89ab"
        )
        self.sign_tx(
            keychain,
            policy,
            registered,
            lock_time=324_341,
            messages=_signing_messages(inp1, out1, ui_calls, signature),
        )

        # Spend from recovery path (after the relative timelock)
        inp1 = TxInput(
            address_n=_ACCOUNT_PATH + [2, 2],
            amount=38_498,
            prev_hash=TXHASH_e3b01d,
            prev_index=0,
            script_type=InputScriptType.SPENDWITNESS,
            miniscript=_redeem(internal=False, index=2),
            sequence=1,
        )
        # Send to the same policy (as change)
        out1 = TxOutput(
            amount=38_134,
            script_type=OutputScriptType.PAYTOWITNESS,
            miniscript=_redeem(internal=False, index=3),
        )
        fee = 38_498 - 38_134
        # precomputed tx size is 165 vB (using policy's max satisfaction weight)
        fee_rate = fee / 165
        ui_calls = [
            # no output confirmation (change)
            ui.confirm_nondefault_locktime(324_334, False),
            ui.confirm_total(
                fee, fee, fee_rate, self.coin, AmountUnit.BITCOIN, _ACCOUNT_PATH
            ),
        ]
        signature = bytes.fromhex(
            "3045022100a0189c2c2b57aeb522c2737c52039e8d4f3d197c31a28330822c0aa0ae01d15f022023020852beec45a2052e4c54822825d530a5bfc9bdfb88a3c38669bfea4657a2"
        )
        self.sign_tx(
            keychain,
            policy,
            registered,
            lock_time=324_334,
            messages=_signing_messages(inp1, out1, ui_calls, signature),
        )

    def test_spend_sparrow(self):
        DESC = "wsh(sortedmulti(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))"
        # 2-of-3 multisig, ALL x 12, passphrase: '', 'a', 'd'
        passphrases = ("", "a", "d")
        keys = [self.account_key(p) for p in passphrases]

        expected_sigs = [
            "304402202ef958e880e7b4941983ecd2be4aec62c4160e81971992c2ddc87caec76435bf02207ee489081cfa2c0bed32feeaf1554683435ffa8ecb2caa42c80d1d626cef4b54",
            "3044022023924b17e02e72172270562f92442eb17dba63f4bb87b1edd57515bda66ca56a0220413abaf216b5f5adb955242dd1b43a2f0ac02a05a0a783d2611bd855307ea4ab",
            "3045022100c50d7f39af5bffac21c8249e340455e7b038b3e5d509632932db06ba7ac53ccb02204f7323e8d4c7e82e8211d02abcab24634686c74be3ff915f457fbc395f0bdcd4",
        ]

        inp1 = TxInput(
            address_n=_ACCOUNT_PATH + [0, 0],
            amount=36_951,
            prev_hash=TXHASH_b0fe9c,
            prev_index=0,
            script_type=InputScriptType.SPENDWITNESS,
            miniscript=_redeem(internal=False, index=0),
            sequence=0xFFFF_FFFD,
        )
        out1 = TxOutput(
            address="tb1qes4nf8qaud4mac0es9nytzk0kky26ymdx64mnu6hwn3kmx7f4wfs8q7cnz",
            amount=36_780,
            script_type=OutputScriptType.PAYTOWITNESS,
        )
        fee = 36_951 - 36_780
        # precomputed tx size is 158 vB (using policy's max satisfaction weight)
        fee_rate = fee / 158

        for i, passphrase in enumerate(passphrases):
            # Each passphrase is a different wallet (registering its own policy)
            keychain = self.keychain(passphrase)
            policy, registered = self.register(keychain, "2-of-3", DESC, keys)
            self.assertEqual(policy.own_index, i)

            ui_calls = [
                ui.confirm_output(
                    out1, self.coin, AmountUnit.BITCOIN, 0, False, _ACCOUNT_PATH
                ),
                ui.confirm_nondefault_locktime(324_345, False),
                ui.confirm_total(
                    36_951, fee, fee_rate, self.coin, AmountUnit.BITCOIN, _ACCOUNT_PATH
                ),
            ]
            # https://mempool.space/signet/tx/9805d1cd6fe5cf8206d34a9f346ba105d3043931f610b7ed657e144c8b522df1
            signature = bytes.fromhex(expected_sigs[i])
            self.sign_tx(
                keychain,
                policy,
                registered,
                lock_time=324_345,
                messages=_signing_messages(inp1, out1, ui_calls, signature),
            )


if __name__ == "__main__":
    unittest.main()
