# flake8: noqa: F403,F405
from typing import TYPE_CHECKING

from common import *  # isort:skip
from mock import MockAsync, patch
from mock_storage import mock_storage
from storage import cache
from trezor.crypto import bip32
from trezor.enums import SafetyCheckLevel
from trezor.messages import (
    CoinJoinRequest,
    HDNodeType,
    MiniscriptDerivation,
    MiniscriptKey,
    MiniscriptPolicy,
    MiniscriptRedeemPolicyType,
    SignTx,
    TxInput,
)
from trezor.wire import DataError

from apps.bitcoin import miniscript
from apps.bitcoin.keychain import _get_coin_by_name, _get_keychain_for_coin
from apps.bitcoin.miniscript.get_address import _derive_address
from apps.bitcoin.sign_tx import RegisteredPolicies
from apps.bitcoin.sign_tx.bitcoin import Bitcoin
from apps.common import paths, safety_checks
from apps.common.coininfo import CoinInfo
from apps.common.keychain import ForbiddenKeyPath, get_keychain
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

    def test_signtx_sanity(self):
        registered = self.register("wsh(pk(@0/<0;1>/*))", keys=1)
        policies = RegisteredPolicies([registered.policy])
        tx = SignTx(
            version=2,
            inputs_count=1,
            outputs_count=1,
            serialize=True,  # not supported
            policies=policies,
        )
        with self.assertRaises(DataError) as exc:
            Bitcoin(tx, self.keychain, self.coin, None, [registered])
        self.assertEqual(exc.value.message, "No serialization with Miniscript.")

        tx = SignTx(
            version=2,
            inputs_count=1,
            outputs_count=1,
            serialize=False,
            coinjoin_request=CoinJoinRequest(  # not supported
                fee_rate=0, no_fee_threshold=0, min_registrable_amount=0
            ),
            policies=policies,
        )
        with self.assertRaises(DataError) as exc:
            Bitcoin(tx, self.keychain, self.coin, None, [registered])
        self.assertEqual(exc.value.message, "No coinjoin with Miniscript.")

    def test_derivation_checks(self):
        # first key can
        registered = self.register(
            "wsh(sortedmulti(2,@0/<0;1>/*,@1/<4;5>/*,@0/<2;3>/*))", keys=2
        )
        path = registered.policy.keys[0].derivation_path
        policies = RegisteredPolicies([registered.policy])
        tx = SignTx(
            version=2,
            inputs_count=1,
            outputs_count=1,
            serialize=False,
            policies=policies,
        )

        signer = Bitcoin(tx, self.keychain, self.coin, None, [registered])

        # make sure address_n matches Miniscript derivation
        kwargs = dict(
            prev_hash=bytes(32),
            prev_index=0,
            amount=100,
            miniscript=MiniscriptRedeemPolicyType(
                policy_index=0,
                derivation=MiniscriptDerivation(internal=True, index=7),
            ),
        )
        for change in [1, 3]:
            # allowed change indices
            signer.input_derive_script(TxInput(address_n=path + [change, 7], **kwargs))

        for suffix in ([0, 7], [2, 7], [1, 0], [3, 0]):
            # test external vs. internal, and also other indices
            with self.assertRaises(DataError):
                signer.input_derive_script(TxInput(address_n=path + suffix, **kwargs))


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


if __name__ == "__main__":
    unittest.main()
