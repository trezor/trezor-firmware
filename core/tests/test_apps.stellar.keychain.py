# flake8: noqa: F403,F405
from common import *  # isort:skip

from mock import patch

from apps.common import safety_checks
from apps.common.keychain import ForbiddenKeyPath, with_slip44_keychain

if not utils.BITCOIN_ONLY:
    from apps.stellar import CURVE, PATTERN, SLIP44_ID


@unittest.skipUnless(not utils.BITCOIN_ONLY, "altcoin")
class TestStellarKeychain(TestCaseWithSeed):
    def test_slip25_locked_with_safety_checks_disabled(self):
        # A SLIP-25 path is rejected at every safety check level.
        slip25_path = [H_(10025), H_(148), H_(0)]
        nonstandard_path = [H_(44), H_(148), H_(0), H_(0)]

        # the keychain of GetAddress, SignTx and SignSorobanAuthorization
        @with_slip44_keychain(PATTERN, slip44_id=SLIP44_ID, curve=CURVE)
        async def handler(msg, keychain):
            keychain.verify_path(nonstandard_path)
            with self.assertRaises(ForbiddenKeyPath):
                keychain.verify_path(slip25_path)

        with patch(safety_checks, "is_strict", lambda: False):
            await_result(handler(None))


if __name__ == "__main__":
    unittest.main()
