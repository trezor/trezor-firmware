from typing import TYPE_CHECKING

from trezor import utils

from ..keychain import with_keychain

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Protocol

    from trezor.messages import SignTx, TxRequest

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain

    from ..authorization import CoinJoinAuthorization
    from . import approvers

    class SignerClass(Protocol):
        tx_req: TxRequest

        def __init__(  # pylint: disable=super-init-not-called
            self,
            tx: SignTx,
            keychain: Keychain,
            coin: CoinInfo,
            approver: approvers.Approver | None,
        ) -> None: ...

        async def signer(self) -> None: ...

    if utils.USE_MINISCRIPT:
        from trezor.messages import MiniscriptPolicy

        from apps.ward import WardStore

        from ..miniscript import RegisteredPolicy


class RegisteredPolicies:
    def __init__(self, registered_policies: Sequence[RegisteredPolicy]) -> None:
        self.registered_policies = registered_policies

    def __getitem__(self, i: int) -> RegisteredPolicy:
        if 0 <= i < len(self.registered_policies):
            return self.registered_policies[i]

        from trezor.wire import DataError

        raise DataError("Invalid policy index")

    def __bool__(self) -> bool:
        return bool(self.registered_policies)


NO_POLICIES = RegisteredPolicies(())  # always raises on access


if utils.USE_MINISCRIPT:
    from apps.ward import WardApp, with_ward

    from ..miniscript import load_policy

    @with_ward(WardApp.BITCOIN)
    async def _load_policies(
        coin: CoinInfo,
        policies: list[MiniscriptPolicy],
        ward: WardStore,
    ) -> RegisteredPolicies:

        # Async comprehensions (PEP-530) are not supported:
        # https://docs.micropython.org/en/v1.28.0/differences/python_36.html
        registered = []
        for policy in policies:
            registered.append(await load_policy(coin, policy, ward))
        return RegisteredPolicies(registered)


@with_keychain
async def sign_tx(
    msg: SignTx,
    keychain: Keychain,
    coin: CoinInfo,
    authorization: CoinJoinAuthorization | None = None,
) -> TxRequest:
    from trezor import TR
    from trezor.ui.layouts import show_continue_in_app

    from ..common import BITCOIN_NAMES
    from . import approvers, bitcoin

    approver: approvers.Approver | None = None
    if authorization:
        approver = approvers.CoinJoinApprover(msg, coin, authorization)

    extra_args = ()
    if utils.BITCOIN_ONLY or coin.coin_name in BITCOIN_NAMES:
        signer_class: type[SignerClass] = bitcoin.Bitcoin
        # avoid opening WARD if no policies are provided:
        if utils.USE_MINISCRIPT and msg.policies:
            # only passed to Bitcoin signer c-tor
            extra_args = (await _load_policies(coin, msg.policies),)
    else:
        if coin.decred:
            from . import decred

            signer_class = decred.Decred
        elif coin.overwintered:
            if msg.version == 5:
                from apps.zcash.signer import Zcash

                signer_class = Zcash
            else:
                from . import zcash_v4

                signer_class = zcash_v4.ZcashV4
        else:
            from . import bitcoinlike

            signer_class = bitcoinlike.Bitcoinlike

    signer = signer_class(msg, keychain, coin, approver, *extra_args)
    await signer.signer()
    show_continue_in_app(TR.send__transaction_signed)
    return signer.tx_req
