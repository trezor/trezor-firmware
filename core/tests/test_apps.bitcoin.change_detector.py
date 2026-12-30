# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.enums import InputScriptType, MultisigPubkeysOrder, OutputScriptType
from trezor.enums.MultisigPubkeysOrder import LEXICOGRAPHIC, PRESERVED
from trezor.messages import (
    HDNodeType,
    MiniscriptDerivation,
    MiniscriptRedeemPolicyType,
    MultisigRedeemScriptType,
    TxInput,
    TxOutput,
)
from trezor.wire import ProcessError

from apps.bitcoin.sign_tx.change_detector import ChangeDetector

# all all all all all all all all all all all all/45/0
xpub1 = HDNodeType(
    depth=2,
    fingerprint=50263508,
    child_num=0,
    chain_code=bytes.fromhex(
        "8eb1f96a45dcb693dbad61f5184871d999127a37f1b0d4dae9964eaf3fb0e15b"
    ),
    public_key=bytes.fromhex(
        "03922315cd2d2d874e4c55add2e0ea41af9c2957f02c0abe0f55285d364a067b61"
    ),
)

# all all all all all all all all all all all all/45/1
xpub2 = HDNodeType(
    depth=2,
    fingerprint=50263508,
    child_num=1,
    chain_code=bytes.fromhex(
        "acad50a7e52e44841d42bec6886df516974f8d366bc471a8515dfc69a6692700"
    ),
    public_key=bytes.fromhex(
        "02e6f3bf3093b45705e3d838490377e0d99eed911ca01990d1e94acd445dee59e8"
    ),
)

# all all all all all all all all all all all all/45/2
xpub3 = HDNodeType(
    depth=2,
    fingerprint=50263508,
    child_num=2,
    chain_code=bytes.fromhex(
        "5204b124a264b0bbf86360e365f0c9a0cb6e3ea57dda97196af015d64ccfa6b1"
    ),
    public_key=bytes.fromhex(
        "021cd5d138ba442c7f8ee9a2b8f4e254dc599a57d42c69b7194074135a0ba82926"
    ),
)


def get_multisig(
    path: list[int], xpubs: list[HDNodeType], pubkeys_order: MultisigPubkeysOrder
) -> MultisigRedeemScriptType:
    assert len(xpubs) >= 2
    return MultisigRedeemScriptType(
        nodes=xpubs,
        signatures=b"" * len(xpubs),
        address_n=path[-2:],
        m=2,
        pubkeys_order=pubkeys_order,
    )


def get_singlesig_input(path: list[int]) -> TxInput:
    return TxInput(
        address_n=path,
        amount=1_000_000,
        prev_hash=bytes(32),
        prev_index=0,
        script_type=InputScriptType.SPENDADDRESS,
    )


def get_multisig_input(
    path: list[int], xpubs: list[HDNodeType], pubkeys_order: MultisigPubkeysOrder
) -> TxInput:
    return TxInput(
        address_n=path,
        amount=1_000_000,
        prev_hash=bytes(32),
        prev_index=0,
        script_type=InputScriptType.SPENDMULTISIG,
        multisig=get_multisig(path, xpubs, pubkeys_order),
    )


def get_internal_multisig_output(
    path: list[int], xpubs: list[HDNodeType], pubkeys_order: MultisigPubkeysOrder
) -> TxOutput:
    return TxOutput(
        address_n=path,
        amount=1_000_000,
        script_type=OutputScriptType.PAYTOMULTISIG,
        multisig=get_multisig(path, xpubs, pubkeys_order),
    )


def get_internal_singlesig_output(path: list[int]) -> TxOutput:
    return TxOutput(
        address_n=path,
        amount=1_000_000,
        script_type=OutputScriptType.PAYTOADDRESS,
    )


def get_external_singlesig_output():
    return TxOutput(
        address="1JAd7XCBzGudGpJQSDSfpmJhiygtLQWaGL",
        amount=1_000_000,
        script_type=OutputScriptType.PAYTOADDRESS,
    )


def get_miniscript(path: list[int], policy_index: int) -> MiniscriptRedeemPolicyType:
    assert len(path) >= 2
    derivation = MiniscriptDerivation(
        # Liana uses BIP-48 with even/odd change indices for external/internal addresses
        internal=(path[-2] % 2 == 1),
        index=path[-1],
    )
    return MiniscriptRedeemPolicyType(policy_index=policy_index, derivation=derivation)


def get_miniscript_input(path: list[int], policy_index: int) -> TxInput:
    return TxInput(
        address_n=path,
        amount=1_000_000,
        prev_hash=bytes(32),
        prev_index=0,
        script_type=InputScriptType.SPENDWITNESS,
        miniscript=get_miniscript(path, policy_index),
    )


def get_miniscript_output(path: list[int], policy_index: int) -> TxInput:
    return TxOutput(
        address_n=[],
        amount=1_000_000,
        script_type=OutputScriptType.PAYTOWITNESS,
        miniscript=get_miniscript(path, policy_index),
    )


def _iter_paths():
    """Test a few Liana-like derivation paths."""
    for i in range(4):
        for j in range(4):
            yield [H_(48), H_(0), H_(0), H_(2), i, j]


class TestChangeDetector(unittest.TestCase):
    def setUp(self):
        self.d = ChangeDetector()

    def test_singlesig(self):
        # Different change and account indices
        self.d.add_input(get_singlesig_input([H_(45), 0, 0, 0]))
        self.d.add_input(get_singlesig_input([H_(45), 0, 0, 1]))
        self.d.add_input(get_singlesig_input([H_(45), 0, 1, 0]))
        self.d.add_input(get_singlesig_input([H_(45), 0, 1, 1]))

        # Same outputs as inputs
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is True
        )
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 1]))
            is True
        )
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 1, 0]))
            is True
        )
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 1, 1]))
            is True
        )

        # Different account index
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 1, 0, 0]))
            is False
        )

        # Multisig instead of singlesig
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_singlesig_different_account_indices(self):
        # Different account indices
        self.d.add_input(get_singlesig_input([H_(45), 0, 0, 0]))
        self.d.add_input(get_singlesig_input([H_(45), 1, 0, 0]))

        # Same outputs as inputs
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 1, 0, 0]))
            is False
        )

        # Multisig instead of singlesig
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 1, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 1, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_unsorted_multisig(self):
        # Different change and account index
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 1], [xpub1, xpub2], PRESERVED)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 1, 0], [xpub1, xpub2], PRESERVED)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 1, 1], [xpub1, xpub2], PRESERVED)
        )

        # Same outputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 1], [xpub1, xpub2], PRESERVED
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 1, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 1, 1], [xpub1, xpub2], PRESERVED
                )
            )
            is True
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # Different account index
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 1, 0, 0]))
            is False
        )

        # Different order of xpubs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub2, xpub1], PRESERVED
                )
            )
            is False
        )

        # Sorted instead of unsorted
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )

        # Different xpubs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub3], PRESERVED
                )
            )
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_sorted_multisig(self):
        # Different change and account index
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 1], [xpub1, xpub2], LEXICOGRAPHIC)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 1, 0], [xpub1, xpub2], LEXICOGRAPHIC)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 1, 1], [xpub1, xpub2], LEXICOGRAPHIC)
        )

        # Same outputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 1], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 1, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 1, 1], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is True
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # Different account index
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 1, 0, 0]))
            is False
        )

        # Different order of xpubs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub2, xpub1], LEXICOGRAPHIC
                )
            )
            is True
        )

        # Unsorted instead of sorted
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )

        # Different xpubs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub3], LEXICOGRAPHIC
                )
            )
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_unsorted_multisig_different_xpubs_order(self):
        # Different order of xpubs
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub2, xpub1], PRESERVED)
        )

        # Same ouputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub2, xpub1], PRESERVED
                )
            )
            is False
        )

        # Sorted instead of unsorted
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub2, xpub1], LEXICOGRAPHIC
                )
            )
            is False
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_sorted_multisig_different_xpubs_order(self):
        # Different order of xpubs
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub2, xpub1], LEXICOGRAPHIC)
        )

        # Same ouputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is True
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub2, xpub1], LEXICOGRAPHIC
                )
            )
            is True
        )

        # Sorted instead of unsorted
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub2, xpub1], PRESERVED
                )
            )
            is False
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_unsorted_multisig_different_xpubs(self):
        # Different xpubs
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub3], PRESERVED)
        )

        # Same ouputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub3], PRESERVED
                )
            )
            is False
        )

        # Sorted instead of unsorted
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub3], LEXICOGRAPHIC
                )
            )
            is False
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_sorted_multisig_different_xpubs(self):
        # Different xpubs
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub3], LEXICOGRAPHIC)
        )

        # Same ouputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub3], LEXICOGRAPHIC
                )
            )
            is False
        )

        # Sorted instead of unsorted
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub3], PRESERVED
                )
            )
            is False
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    def test_mixed_sorted_and_unsorted_multisig_1(self):
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED)
        )
        self.d.add_input(
            get_multisig_input([H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC)
        )

        # Same ouputs as inputs
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], PRESERVED
                )
            )
            is False
        )
        assert (
            self.d.output_is_change(
                get_internal_multisig_output(
                    [H_(45), 0, 0, 0], [xpub1, xpub2], LEXICOGRAPHIC
                )
            )
            is False
        )

        # Singlesig instead of multisig
        assert (
            self.d.output_is_change(get_internal_singlesig_output([H_(45), 0, 0, 0]))
            is False
        )

        # External output
        assert self.d.output_is_change(get_external_singlesig_output()) is False

    @unittest.skipUnless(utils.USE_MINISCRIPT, "miniscript")
    def test_miniscript_match(self):
        for path in _iter_paths():
            self.d.add_input(get_miniscript_input(path, policy_index=0))

        for path in _iter_paths():
            for k in range(2):
                out = get_miniscript_output(path, policy_index=k)
                self.assertEqual(self.d.output_is_change(out), k == 0)

        for path in _iter_paths():
            self.d.check_input(get_miniscript_input(path, policy_index=0))
            with self.assertRaises(ProcessError):
                self.d.check_input(get_miniscript_input(path, policy_index=1))

    def test_miniscript_mismatch(self):
        for path in _iter_paths():
            for k in range(2):
                self.d.add_input(get_miniscript_input(path, policy_index=k))

        for path in _iter_paths():
            for k in range(2):
                out = get_miniscript_output(path, policy_index=k)
                self.assertFalse(self.d.output_is_change(out))


if __name__ == "__main__":
    unittest.main()
