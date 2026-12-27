# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.ui.layouts.common import emphasize_args


class TestEmphasizeArgs(unittest.TestCase):
    def test_spaces_belong_to_args(self):
        self.assertEqual(
            emphasize_args("{0} via {1} on {2}", "Swap", "Uniswap", "Ethereum"),
            [
                (True, "Swap"),
                " via",
                (True, " Uniswap"),
                " on",
                (True, " Ethereum"),
            ],
        )

    def test_reordered_args(self):
        # translations may use a different word order
        self.assertEqual(
            emphasize_args("Auf {1}: {0}.", "Swap", "Ethereum"),
            ["Auf", (True, " Ethereum"), ":", (True, " Swap"), "."],
        )

    def test_no_args(self):
        self.assertEqual(emphasize_args("Review"), ["Review"])

    def test_braces_in_args(self):
        # arguments are not trusted, they must not be parsed as placeholders
        self.assertEqual(
            emphasize_args("{0} via {1}", "{1}", "}{0}"),
            [(True, "{1}"), " via", (True, " }{0}")],
        )


if __name__ == "__main__":
    unittest.main()
