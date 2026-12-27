# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.ui.layouts.common import emphasize_args


class TestEmphasizeArgs(unittest.TestCase):
    def test_separate_lines(self):
        self.assertEqual(
            emphasize_args("{0} via {1} on {2}", "Swap", "Uniswap V3", "Ethereum"),
            [
                (True, "Swap"),
                "\n",
                "via",
                "\n",
                (True, "Uniswap V3"),
                "\n",
                "on",
                "\n",
                (True, "Ethereum"),
            ],
        )

    def test_reordered_args(self):
        # translations may use a different word order
        self.assertEqual(
            emphasize_args("Auf {1} {0}", "Swap", "Ethereum"),
            ["Auf", "\n", (True, "Ethereum"), "\n", (True, "Swap")],
        )

    def test_no_args(self):
        self.assertEqual(emphasize_args("Review"), ["Review"])

    def test_braces_in_args(self):
        # arguments are not trusted, they must not be parsed as placeholders
        self.assertEqual(
            emphasize_args("{0} via {1}", "{1}", "}{0}"),
            [(True, "{1}"), "\n", "via", "\n", (True, "}{0}")],
        )


if __name__ == "__main__":
    unittest.main()
