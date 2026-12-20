from micropython import const
from typing import TYPE_CHECKING

from trezor import utils
from trezor.enums import OutputScriptType
from trezor.wire import DataError, ProcessError

from apps.common import safety_checks

from ..common import CHANGE_OUTPUT_TO_INPUT_SCRIPT_TYPES, input_is_external_unverified
from ..keychain import validate_path_against_script_type
from . import NO_POLICIES, layout, tx_weight
from .tx_info import OriginalTxInfo

if TYPE_CHECKING:
    from buffer_types import AnyBytes

    from trezor.crypto import bip32
    from trezor.messages import PaymentRequest, SignTx, TxInput, TxOutput

    from apps.common.coininfo import CoinInfo
    from apps.common.keychain import Keychain
    from apps.common.payment_request import PaymentRequestVerifier

    from ..authorization import CoinJoinAuthorization
    from . import RegisteredPolicies
    from .bitcoin import Bitcoin
    from .tx_info import TxInfo


# An Approver object computes the transaction totals and either prompts the user
# to confirm transaction parameters (output addresses, amounts and fees) or uses
# an Authorization object to verify that the user authorized a transaction with
# these parameters to be executed.
class Approver:
    def __init__(
        self,
        tx: SignTx,
        coin: CoinInfo,
        registered_policies: RegisteredPolicies = NO_POLICIES,
    ) -> None:
        self.coin = coin
        self.registered_policies = registered_policies
        self.weight = tx_weight.TxWeightCalculator(registered_policies)
        self.payment_req_verifier: PaymentRequestVerifier | None = None

        # amounts in the current transaction
        self.total_in = 0  # sum of input amounts
        self.external_in = 0  # sum of external input amounts
        self.total_out = 0  # sum of output amounts
        self.change_out = 0  # sum of change output amounts

        # amounts in original transactions when this is a replacement transaction
        self.orig_total_in = 0  # sum of original input amounts
        self.orig_external_in = 0  # sum of original external input amounts
        self.orig_total_out = 0  # sum of original output amounts
        self.orig_change_out = 0  # sum of original change output amounts

        self.amount_unit = tx.amount_unit
        self.has_unverified_external_input = False

        # output numbering to be used in confirmation dialogs
        self.external_output_index = 0

    def is_payjoin(self) -> bool:
        # A PayJoin is a replacement transaction which manipulates the external inputs of the
        # original transaction. A replacement transaction is not allowed to remove any inputs from
        # the original, so the condition below is equivalent to external_in > orig_external_in.
        return self.external_in != self.orig_external_in

    def _add_input(self, txi: TxInput) -> None:
        self.weight.add_input(txi)
        self.total_in += txi.amount
        if txi.orig_hash:
            self.orig_total_in += txi.amount

    async def add_internal_input(self, txi: TxInput, node: bip32.HDNode) -> None:
        self._add_input(txi)

    def check_internal_input(self, txi: TxInput) -> None:
        pass

    def add_external_input(self, txi: TxInput) -> None:
        self._add_input(txi)

        if input_is_external_unverified(txi):
            self.has_unverified_external_input = True
            if safety_checks.is_strict():
                raise ProcessError("Unverifiable external input.")
        else:
            self.external_in += txi.amount
            if txi.orig_hash:
                self.orig_external_in += txi.amount

    async def _add_output(self, txo: TxOutput, script_pubkey: AnyBytes) -> None:
        self.weight.add_output(script_pubkey)
        self.total_out += txo.amount

    async def add_payment_request(
        self,
        payment_request: PaymentRequest,
        keychain: Keychain,
        _tx_info: TxInfo | None,
        _txo: TxOutput,
    ) -> None:
        from apps.common.payment_request import PaymentRequestVerifier

        self.finish_payment_request()
        self.payment_req_verifier = PaymentRequestVerifier(
            payment_request, self.coin.slip44, keychain
        )

    def finish_payment_request(self) -> None:
        if self.payment_req_verifier:
            self.payment_req_verifier.verify()
        self.payment_req_verifier = None

    async def add_change_output(self, txo: TxOutput, script_pubkey: AnyBytes) -> None:
        await self._add_output(txo, script_pubkey)
        self.change_out += txo.amount
        if self.payment_req_verifier:
            # txo.address filled in by output_derive_script().
            assert txo.address is not None
            self.payment_req_verifier.add_output(txo.amount, txo.address, change=True)

    def add_orig_change_output(self, txo: TxOutput) -> None:
        self.orig_total_out += txo.amount
        self.orig_change_out += txo.amount

    async def add_external_output(
        self,
        txo: TxOutput,
        script_pubkey: AnyBytes,
        tx_info: TxInfo | None,
        orig_txo: TxOutput | None = None,
    ) -> None:
        await self._add_output(txo, script_pubkey)
        if self.payment_req_verifier:
            # External outputs have txo.address filled by definition.
            assert txo.address is not None
            self.payment_req_verifier.add_output(txo.amount, txo.address)

    def add_orig_external_output(self, txo: TxOutput) -> None:
        self.orig_total_out += txo.amount

    async def approve_orig_txids(
        self, tx_info: TxInfo, orig_txs: list[OriginalTxInfo]
    ) -> None:
        raise NotImplementedError

    async def approve_tx(
        self,
        tx_info: TxInfo,
        orig_txs: list[OriginalTxInfo],
        signer: Bitcoin | None,
    ) -> None:
        self.finish_payment_request()


class BasicApprover(Approver):
    # the maximum number of change-outputs allowed without user confirmation
    MAX_SILENT_CHANGE_COUNT = 2

    def __init__(
        self,
        tx: SignTx,
        coin: CoinInfo,
        registered_policies: RegisteredPolicies = NO_POLICIES,
    ) -> None:
        super().__init__(tx, coin, registered_policies)
        self.change_count = 0  # the number of change-outputs
        self.foreign_address_confirmed = False
        self.chunkify = bool(tx.chunkify)

    async def add_internal_input(self, txi: TxInput, node: bip32.HDNode) -> None:
        if not validate_path_against_script_type(self.coin, txi):
            await layout.confirm_foreign_address(txi.address_n)
            self.foreign_address_confirmed = True

        await super().add_internal_input(txi, node)

    def check_internal_input(self, txi: TxInput) -> None:
        # Sanity check not critical for security.
        # The main reason for this is that we are not comfortable with using the same private key
        # in multiple signatures schemes (ECDSA and Schnorr) and we want to be sure that the user
        # went through a warning screen before we sign the input.
        if (
            not validate_path_against_script_type(self.coin, txi)
            and not self.foreign_address_confirmed
        ):
            raise ProcessError("Transaction has changed during signing")

    async def _add_output(self, txo: TxOutput, script_pubkey: AnyBytes) -> None:
        paths = []
        if txo.address_n:
            paths.append(txo.address_n)
        elif utils.USE_MINISCRIPT and txo.miniscript:
            policy = self.registered_policies[txo.miniscript.policy_index]
            paths.extend(policy.own_paths(txo.miniscript.derivation))

        for path in paths:
            if not validate_path_against_script_type(
                self.coin,
                address_n=path,
                script_type=CHANGE_OUTPUT_TO_INPUT_SCRIPT_TYPES[txo.script_type],
                multisig=bool(txo.multisig),
                miniscript=bool(txo.miniscript),
            ):
                await layout.confirm_foreign_address(path)

        await super()._add_output(txo, script_pubkey)

    async def add_change_output(self, txo: TxOutput, script_pubkey: AnyBytes) -> None:
        await super().add_change_output(txo, script_pubkey)
        self.change_count += 1

    async def add_external_output(
        self,
        txo: TxOutput,
        script_pubkey: AnyBytes,
        tx_info: TxInfo | None,
        orig_txo: TxOutput | None = None,
    ) -> None:
        await super().add_external_output(txo, script_pubkey, tx_info, orig_txo)

        # This function handles the confirmation logic relating to replacement transactions, which
        # allow users to make modifications to transactions that they already signed without having
        # to re-approve the entire transaction again. This is useful for fee bumps or payjoins.
        #
        # As a general rule for replacement transactions, approve_tx() ensures that any increase in
        # the amount the user is spending goes towards the mining fee.
        #
        # A payjoin is a replacement transaction that increases the amount supplied by external
        # inputs. Payjoins allow increasing existing external outputs and adding new ones without
        # confirmation, while decreasing external outputs is not allowed. The combination of this
        # no-decrease rule and approve_tx()'s spending invariant ensures that any increase to
        # external outputs is paid for by new external inputs rather than by the user. Without the
        # no-decrease rule, one external output's decrease could silently fund another's increase.
        #
        # Non-payjoin replacement transactions are only allowed to decrease the value of external
        # outputs. This may be needed to bump the mining fee if the original transaction transfers
        # the entire account balance, aka "Send Max".

        if orig_txo:
            # This is an external output in a replacement transaction, referencing an original output.
            if txo.amount < orig_txo.amount:
                # Payjoin transactions must not decrease external outputs. See top comment.
                if self.is_payjoin():
                    raise ProcessError(
                        "Reducing original output amounts is not supported."
                    )

                # Non-payjoin replacement transactions are allowed to decrease external outputs
                # upon user confirmation. See top comment.
                await layout.confirm_modify_output(
                    txo, orig_txo, self.coin, self.amount_unit
                )
            elif txo.amount > orig_txo.amount:
                # Payjoin transactions may silently increase the value of external outputs, but
                # non-payjoins cannot. See top comment.
                if not self.is_payjoin():
                    raise ProcessError(
                        "Increasing original output amounts is not supported."
                    )
        elif self.orig_total_in:
            # This is a new external output in a replacement transaction.
            if txo.script_type == OutputScriptType.PAYTOOPRETURN:
                raise ProcessError(
                    "Adding new OP_RETURN outputs in replacement transactions is not supported."
                )
            # Payjoin transactions may silently introduce new external outputs, but non-payjoins
            # cannot. See top comment.
            if not self.is_payjoin():
                raise ProcessError(
                    "Adding new external outputs in replacement transactions is not supported."
                )
        elif txo.payment_req_index is None:
            # This is an external output in a standard transaction not referencing a payment request.
            source_path = (
                tx_info.change_detector.wallet_path.get_path() if tx_info else None
            )
            await layout.confirm_output(
                txo,
                self.coin,
                self.amount_unit,
                self.external_output_index,
                self.chunkify,
                source_path,
            )
            self.external_output_index += 1
        else:
            # This is an external output in a standard transaction referencing a payment request,
            # which is confirmed separately.
            pass

    async def add_payment_request(
        self,
        payment_request: PaymentRequest,
        keychain: Keychain,
        tx_info: TxInfo | None,
        txo: TxOutput,
    ) -> None:
        await super().add_payment_request(payment_request, keychain, tx_info, txo)
        if payment_request.amount is None:
            raise DataError("Missing payment request amount.")

        source_path = (
            tx_info.change_detector.wallet_path.get_path() if tx_info else None
        )

        assert txo.address

        await layout.show_payment_request_details(
            txo.address,
            payment_request,
            self.coin,
            self.amount_unit,
            source_path,
        )

    async def approve_orig_txids(
        self, tx_info: TxInfo, orig_txs: list[OriginalTxInfo]
    ) -> None:
        if not orig_txs:
            return

        title = self._replacement_title(tx_info, orig_txs)
        for orig in orig_txs:
            await layout.confirm_replacement(title, orig.orig_hash)

    def _replacement_title(
        self, tx_info: TxInfo, orig_txs: list[OriginalTxInfo]
    ) -> str:
        from trezor import TR

        if self.is_payjoin():
            return TR.bitcoin__title_payjoin
        elif tx_info.rbf_disabled() and any(
            not orig.rbf_disabled() for orig in orig_txs
        ):
            return TR.bitcoin__title_finalize_transaction
        elif len(orig_txs) > 1:
            return TR.bitcoin__title_meld_transaction
        else:
            return TR.bitcoin__title_update_transaction

    async def approve_tx(
        self,
        tx_info: TxInfo,
        orig_txs: list[OriginalTxInfo],
        signer: Bitcoin | None,
    ) -> None:
        from trezor import TR
        from trezor.wire import NotEnoughFunds

        coin = self.coin  # local_cache_attribute
        amount_unit = self.amount_unit  # local_cache_attribute

        await super().approve_tx(tx_info, orig_txs, signer)

        if self.has_unverified_external_input:
            await layout.confirm_unverified_external_input()

        if tx_info.change_detector.wallet_path.get_path() is None:
            await layout.confirm_multiple_accounts()

        fee = self.total_in - self.total_out

        # some coins require negative fees for reward TX
        if fee < 0 and not coin.negative_fee:
            raise NotEnoughFunds("Not enough funds")

        total = self.total_in - self.change_out
        spending = total - self.external_in
        # tx size can be over-estimated in Miniscript
        tx_size_vB = self.weight.get_virtual_size()
        fee_rate = fee / tx_size_vB
        fee_rate_label = (
            TR.confirm_total__min_fee_rate
            if self.registered_policies
            else TR.confirm_total__fee_rate
        )
        # fee_threshold = (coin.maxfee per byte * tx size)
        fee_threshold = (coin.maxfee_kb / 1000) * tx_size_vB

        # fee > (coin.maxfee per byte * tx size)
        if fee > fee_threshold:
            if fee > 10 * fee_threshold and safety_checks.is_strict():
                raise DataError("The fee is unexpectedly large")
            await layout.confirm_feeoverthreshold(fee, coin, amount_unit)

        if self.change_count > self.MAX_SILENT_CHANGE_COUNT:
            await layout.confirm_change_count_over_threshold(self.change_count)

        if orig_txs:
            # Replacement transaction.
            orig_spending = (
                self.orig_total_in - self.orig_change_out - self.orig_external_in
            )
            orig_fee = self.orig_total_in - self.orig_total_out

            if fee < 0 or orig_fee < 0:
                raise ProcessError(
                    "Negative fees not supported in transaction replacement."
                )

            # Replacement transactions are only allowed to make amendments which
            # do not increase the amount that we are spending on external outputs.
            # In other words, the total amount being sent out of the wallet must
            # not increase by more than the fee difference (so additional funds
            # can only go towards the fee, which is confirmed by the user).
            if spending - orig_spending > fee - orig_fee:
                raise ProcessError("Invalid replacement transaction.")

            # Replacement transactions must not change the effective nLockTime.
            lock_time = 0 if tx_info.lock_time_disabled() else tx_info.tx.lock_time
            for orig in orig_txs:
                orig_lock_time = 0 if orig.lock_time_disabled() else orig.tx.lock_time
                if lock_time != orig_lock_time:
                    raise ProcessError(
                        "Original transactions must have same effective nLockTime as replacement transaction."
                    )

            if not self.is_payjoin():
                if signer is not None:
                    signer.init_signing()
                title = self._replacement_title(tx_info, orig_txs)
                # Not a PayJoin: Show the actual fee difference, since any difference in the fee is
                # coming entirely from the user's own funds and from decreases of external outputs.
                # We consider the decreases as belonging to the user.
                await layout.confirm_modify_fee(
                    title, fee - orig_fee, fee, fee_rate, coin, amount_unit
                )
            elif spending > orig_spending:
                if signer is not None:
                    signer.init_signing()
                title = self._replacement_title(tx_info, orig_txs)
                # PayJoin and user is spending more: Show the increase in the user's contribution
                # to the fee, ignoring any contribution from external inputs. Decreasing of
                # external outputs is not allowed in PayJoin, so there is no need to handle those.
                await layout.confirm_modify_fee(
                    title, spending - orig_spending, fee, fee_rate, coin, amount_unit
                )
            else:
                # PayJoin and user is not spending more: When new external inputs are involved and
                # the user is paying less, the scenario can be open to multiple interpretations and
                # the dialog would likely cause more confusion than what it's worth, see PR #1292.
                pass
        else:
            # Standard transaction.
            if tx_info.tx.lock_time > 0:
                await layout.confirm_nondefault_locktime(
                    tx_info.tx.lock_time, tx_info.lock_time_disabled()
                )

            if signer is not None:
                signer.init_signing()

            if not self.external_in:
                await layout.confirm_total(
                    total,
                    fee,
                    (fee_rate_label, fee_rate),
                    coin,
                    amount_unit,
                    tx_info.change_detector.wallet_path.get_path(),
                )
            else:
                await layout.confirm_joint_total(spending, total, coin, amount_unit)


class CoinJoinApprover(Approver):
    # Minimum registrable output amount accepted by the coinjoin coordinator.
    # The coinjoin request may specify an even lower amount.
    MIN_REGISTRABLE_OUTPUT_AMOUNT = const(5000)

    # Largest possible weight of an output supported by Trezor (P2TR or P2WSH).
    MAX_OUTPUT_WEIGHT = 4 * (8 + 1 + 1 + 1 + 32)

    # Mask for the no_fee bits in coinjoin_flags.
    COINJOIN_FLAGS_NO_FEE = const(0x02)

    def __init__(
        self,
        tx: SignTx,
        coin: CoinInfo,
        authorization: CoinJoinAuthorization,
    ) -> None:
        super().__init__(tx, coin)

        if not tx.coinjoin_request:
            raise DataError("Missing coinjoin request.")

        self.request = tx.coinjoin_request
        self.authorization = authorization
        self.coordination_fee_base = 0

        # Upper bound on the user's contribution to the weight of the transaction.
        # Doesn't support Miniscript.
        self.our_weight = tx_weight.TxWeightCalculator()

    async def add_internal_input(self, txi: TxInput, node: bip32.HDNode) -> None:
        self.our_weight.add_input(txi)
        if not self.authorization.check_internal_input(txi):
            raise ProcessError("Unauthorized path")

        # Add to coordination_fee_base, except for remixes and small inputs which are
        # not charged a coordination fee.
        no_fee = bool(txi.coinjoin_flags & self.COINJOIN_FLAGS_NO_FEE)
        if txi.amount > self.request.no_fee_threshold and not no_fee:
            self.coordination_fee_base += txi.amount

        await super().add_internal_input(txi, node)

    def check_internal_input(self, txi: TxInput) -> None:
        # Sanity check not critical for security.
        # The main reason for this is that we are not comfortable with using the same private key
        # in multiple signatures schemes (ECDSA and Schnorr) and we want to be sure that the user
        # went through a warning screen before we sign the input.
        if not self.authorization.check_internal_input(txi):
            raise ProcessError("Unauthorized path")

    def add_external_input(self, txi: TxInput) -> None:
        super().add_external_input(txi)

        # External inputs should always be verifiable in coinjoin. This check
        # is not critical for security, we are just being cautious, because
        # coinjoin is automated and this is not a very legitimate use-case.
        if input_is_external_unverified(txi):
            raise ProcessError("Unverifiable external input.")

    async def add_change_output(self, txo: TxOutput, script_pubkey: bytes) -> None:
        await super().add_change_output(txo, script_pubkey)
        self.our_weight.add_output(script_pubkey)

    async def approve_orig_txids(
        self, tx_info: TxInfo, orig_txs: list[OriginalTxInfo]
    ) -> None:
        pass

    async def approve_tx(
        self,
        tx_info: TxInfo,
        orig_txs: list[OriginalTxInfo],
        signer: Bitcoin | None,
    ) -> None:
        from ..authorization import FEE_RATE_DECIMALS

        await super().approve_tx(tx_info, orig_txs, signer)

        # The mining fee of the transaction as a whole.
        mining_fee = self.total_in - self.total_out

        # The maximum mining fee that the user should be paying.
        our_max_mining_fee = (
            self.authorization.params.max_fee_per_kvbyte
            * self.our_weight.get_virtual_size()
            / 1000
        )

        # The coordination fee for the user's inputs.
        our_coordination_fee = (
            min(
                self.request.fee_rate,
                self.authorization.params.max_coordinator_fee_rate,
            )
            * self.coordination_fee_base
            / pow(10, FEE_RATE_DECIMALS + 2)
        )

        # Total fees that the user is paying.
        our_fees = self.total_in - self.external_in - self.change_out

        # For the next step we need to estimate an upper bound on the mining fee used by the
        # coordinator. The coordinator does not include the base weight of the transaction when
        # computing the mining fee, so we take this into account.
        max_fee_per_weight_unit = mining_fee / (
            self.weight.get_weight() - self.weight.get_base_weight()
        )

        # Calculate the minimum registrable output amount in a coinjoin plus the mining fee that it
        # would cost to register. Amounts below this value are left to the coordinator or miners
        # and effectively constitute an extra fee for the user.
        min_allowed_output_amount_plus_fee = (
            min(self.request.min_registrable_amount, self.MIN_REGISTRABLE_OUTPUT_AMOUNT)
            + max_fee_per_weight_unit * self.MAX_OUTPUT_WEIGHT
        )

        if our_fees > (
            our_coordination_fee
            + our_max_mining_fee
            + min_allowed_output_amount_plus_fee
        ):
            raise ProcessError("Total fee over threshold.")

        if not self.authorization.approve_sign_tx(tx_info.tx):
            raise ProcessError("Exceeded number of coinjoin rounds.")

    async def _add_output(self, txo: TxOutput, script_pubkey: bytes) -> None:
        await super()._add_output(txo, script_pubkey)

        if txo.address_n and not self.authorization.check_internal_output(txo):
            raise ProcessError("Unauthorized path")

        if txo.payment_req_index:
            raise DataError("Unexpected payment request.")
