# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.crypto import bip32
from trezor.messages import (
    HDNodeType,
    MiniscriptDerivation,
    MiniscriptKey,
    MiniscriptPolicy,
)
from trezor.wire import DataError

from apps.bitcoin import miniscript
from apps.bitcoin.keychain import _get_coin_by_name
from apps.common.coininfo import CoinInfo
from apps.common.keychain import get_keychain
from apps.common.paths import AlwaysMatchingSchema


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

_KEYS_10 = ",".join(f"pk(@{i})" for i in range(10))

# (descriptor, lifted policy)
lift_vectors = [
    ("wsh(pk(@0/<0;1>/*))", "pk(@0)"),
    ("wsh(pkh(@0/<0;1>/*))", "pk(@0)"),
    ("wsh(or_b(pk(@0/<0;1>/*),s:pk(@1/<0;1>/*)))", "or(pk(@0),pk(@1))"),
    ("wsh(sortedmulti(2,@0/<0;1>/*,@1/<0;1>/*))", "and(pk(@0),pk(@1))"),
    ("wsh(and_v(v:pk(@0/<0;1>/*),pk(@1/<0;1>/*)))", "and(pk(@0),pk(@1))"),
    ("wsh(sortedmulti(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))", "thresh(2,pk(@0),pk(@1),pk(@2))"),
    ("wsh(sortedmulti(1,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))", "or(pk(@0),pk(@1),pk(@2))"),
    (
        "wsh(thresh(3,pk(@0/<0;1>/*),s:pk(@1/<0;1>/*),s:pk(@2/<0;1>/*),sln:older(12960)))",
        "thresh(3,pk(@0),pk(@1),pk(@2),older(12960))",
    ),
    (
        "wsh(or_d(pk(@0/<0;1>/*),and_v(v:pkh(@1/<0;1>/*),older(123))))",
        "or(pk(@0),and(pk(@1),older(123)))",
    ),
    (
        "wsh(or_d(pk(@0/<0;1>/*),and_v(v:multi(2,@1/<0;1>/*,@2/<0;1>/*,@3/<0;1>/*),older(65535))))",
        "or(pk(@0),and(thresh(2,pk(@1),pk(@2),pk(@3)),older(65535)))",
    ),
    (
        "wsh(and_v(v:multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*),after(1893456000)))",
        "and(thresh(2,pk(@0),pk(@1),pk(@2)),after(1893456000))",
    ),
    (
        "wsh(and_v(v:pk(@0/<0;1>/*),older(4194305)))",  # time-based relative timelock
        "and(pk(@0),older(4194305))",
    ),
    (
        vectors[5][0],
        "or(and(thresh(2,pk(@0),pk(@1),pk(@2)),older(52596)),and(pk(@0),pk(@1)))",
    ),
    (
        vectors[7][0],  # nested and/or fragments are flattened
        f"or(and(or({_KEYS_10}),older(2016)),and(thresh(3,{_KEYS_10}),older(720)),and(thresh(5,{_KEYS_10}),older(60)),and(thresh(7,{_KEYS_10}),older(3)),and({_KEYS_10}))",
    ),
]
# fmt: on


@unittest.skipUnless(utils.USE_MINISCRIPT, "miniscript")
class TestMiniscript(TestCaseWithSeed):
    def setUp(self):
        self.coin = _get_coin_by_name("Bitcoin")
        self.keychain = await_result(
            get_keychain(self.coin.curve_name, [AlwaysMatchingSchema])
        )

    def derive_keys(self, count: int) -> list[MiniscriptKey]:
        keys = []
        for idx in range(count):
            path = [H_(48), H_(0), H_(idx), H_(2)]
            key = MiniscriptKey(
                node=_to_protobuf(self.keychain.derive(path)),
                derivation_path=path,
                root_fingerprint=self.keychain.root_fingerprint(),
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
        """Emulate registration process."""

        if isinstance(keys, int):
            keys = self.derive_keys(keys)
        policy = MiniscriptPolicy(descriptor=descriptor, keys=keys, own_index=own_index)
        if coin is None:
            coin = self.coin
        info = miniscript.validate_policy(self.keychain, coin, policy, name)
        return miniscript.RegisteredPolicy(policy, info, coin)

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

    def test_lift(self):
        from trezorminiscript import lift

        policy = lift(
            "wsh(or_d(pk(@0/<0;1>/*),and_v(v:multi(2,@1/<0;1>/*,@2/<0;1>/*,@3/<0;1>/*),older(65535))))"
        )
        expected = (
            "thresh",
            1,
            (
                ("pk", 0),
                (
                    "thresh",
                    2,
                    (
                        ("thresh", 2, (("pk", 1), ("pk", 2), ("pk", 3))),
                        ("older", 65535),
                    ),
                ),
            ),
        )
        self.assertEqual(policy, expected)

        # timelock larger than MicroPython small int
        policy = lift("wsh(and_v(v:pk(@0/<0;1>/*),after(1893456000)))")
        self.assertEqual(policy, ("thresh", 2, (("pk", 0), ("after", 1893456000))))

        for descriptor in (
            "wsh(and_v(v:pk(@0/<0;1>/*),sha256(e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855)))",
            "wsh(and_v(v:pk(@0/<0;1>/*),pk(@0/<0;1>/*)))",  # repeated keys
            "tr(pk(@0/<0;1>/*))",
        ):
            with self.assertRaises(ValueError):
                lift(descriptor)

    def test_format_policy(self):
        from trezorminiscript import lift

        for descriptor, expected in lift_vectors:
            policy = miniscript.format_policy(lift(descriptor))
            self.assertEqual(policy, expected)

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
            keys[0].derivation_path[-1] ^= 1
            self.register("wsh(pk(@0/<0;1>/*))", keys=keys)
        self.assertEqual(exc.value.message, "Own key derivation mismatch")

        with self.assertRaises(DataError) as exc:
            self.register("wsh(true)", keys=0)
        self.assertEqual(exc.value.message, "Invalid descriptor")

        with self.assertRaises(DataError) as exc:
            self.register(
                "wsh(and_v(v:pk(@0/<0;1>/*),sha256(e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855)))",
                keys=1,
            )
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


if __name__ == "__main__":
    unittest.main()
