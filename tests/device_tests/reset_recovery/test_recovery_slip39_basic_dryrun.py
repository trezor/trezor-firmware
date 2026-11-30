# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

import pytest

from trezorlib import device, messages
from trezorlib._internal.k1n1 import SEED_LEN, K1N1Tag, tap_over_debuglink
from trezorlib.debuglink import DebugSession as Session
from trezorlib.exceptions import TrezorFailure
from trezorlib.testing import translations as TR

from ...input_flows import InputFlowSlip39BasicRecoveryDryRun
from ...input_flows_helpers import RecoveryFlow, k1n1_handle_read

pytestmark = pytest.mark.models("core")

SHARES_20_2of3 = [
    "crush merchant academic acid dream decision orbit smug trend trust painting slice glad crunch veteran lunch friar satoshi engage aquatic",
    "crush merchant academic agency devote eyebrow disaster island deploy flip toxic budget numerous airport loyalty fitness resident learn sympathy daughter",
    "crush merchant academic always course verdict rescue paces fridge museum energy solution space ladybug junction national biology game fawn coal",
]

INVALID_SHARES_20_2of3 = [
    "gesture necklace academic acid civil round fiber buyer swing ancient jerky kitchen chest dining enjoy tension museum increase various rebuild",
    "gesture necklace academic agency decrease justice ounce dragon shaped unknown material answer dress wrote smell family squeeze diet angry husband",
]


@pytest.mark.setup_client(mnemonic=SHARES_20_2of3[0:2])
def test_2of3_dryrun(session: Session, backup_method: messages.BackupMethod):
    with session.test_ctx as client:
        IF = InputFlowSlip39BasicRecoveryDryRun(
            session, SHARES_20_2of3[1:3], method=backup_method
        )
        client.set_input_flow(IF.get())
        device.recover(
            session,
            passphrase_protection=False,
            pin_protection=False,
            label="label",
            type=messages.RecoveryType.DryRun,
            backup_method=backup_method,
        )


@pytest.mark.setup_client(mnemonic=SHARES_20_2of3[0:2])
def test_2of3_invalid_seed_dryrun(
    session: Session, backup_method: messages.BackupMethod
):
    # test fails because of different seed on device
    with (
        session.test_ctx as client,
        pytest.raises(
            TrezorFailure, match=r"The seed does not match the one in the device"
        ),
    ):
        IF = InputFlowSlip39BasicRecoveryDryRun(
            session, INVALID_SHARES_20_2of3, mismatch=True, method=backup_method
        )
        client.set_input_flow(IF.get())
        device.recover(
            session,
            passphrase_protection=False,
            pin_protection=False,
            label="label",
            type=messages.RecoveryType.DryRun,
            backup_method=backup_method,
        )


@pytest.mark.setup_client(mnemonic=SHARES_20_2of3[0:2])
def test_2of3_partial_dryrun(session: Session, backup_method: messages.BackupMethod):
    # The check is stopped after one card. A card rejected before it is not counted.
    if backup_method is not messages.BackupMethod.K1N1:
        pytest.skip("K1N1 only")

    # valid words, invalid checksum
    invalid_share = SHARES_20_2of3[1].split(" ")[:-1] + ["academic"]
    done_text = None

    def input_flow():
        nonlocal done_text
        yield from REC.confirm_dry_run()
        yield from REC.input_mnemonic(invalid_share, backup_method)
        yield from REC.warning_invalid_recovery_share()
        yield from REC.input_mnemonic(SHARES_20_2of3[1].split(" "), backup_method)
        assert (yield).name == "check_continue"
        session.debug.press_no()
        # The result closes by itself, immediately in test builds (no animations).
        # Read the layout that comes up after "check_continue".
        layout = session.debug.read_layout(wait=True)
        if TR.k1n1__continue_checking in layout.text_content():
            layout = session.debug.wait_layout()
        assert TR.words__title_done in layout.title()
        done_text = layout.text_content()

    with session.test_ctx as client:
        REC = RecoveryFlow(client)
        client.set_input_flow(input_flow)
        device.recover(
            session,
            passphrase_protection=False,
            pin_protection=False,
            label="label",
            type=messages.RecoveryType.DryRun,
            backup_method=backup_method,
        )

    assert done_text is not None
    expected = TR.format(
        "k1n1__only_x_cards_checked_template_plural",
        count=1,
        plural=TR.plurals__x_cards_checked.split("|")[0],
    )
    assert expected in done_text


@pytest.mark.setup_client(mnemonic=SHARES_20_2of3[0:2])
def test_2of3_dryrun_card_problems(
    session: Session, backup_method: messages.BackupMethod
):
    # An empty, a repeated and a corrupted card are rejected, the check goes on.
    if backup_method is not messages.BackupMethod.K1N1:
        pytest.skip("K1N1 only")
    debug = session.debug

    def card_rejected(message: str):
        assert (yield).name == "recovery_retry"
        assert message in debug.read_layout().text_content()
        debug.press_yes()
        assert (yield).name == "backup_read"

    def input_flow():
        yield from REC.confirm_dry_run()
        assert (yield).name == "backup_read"
        k1n1_handle_read(debug, None)
        yield from card_rejected(TR.k1n1__err_empty)

        k1n1_handle_read(debug, SHARES_20_2of3[1].encode())
        assert (yield).name == "check_continue"
        debug.press_yes()
        assert (yield).name == "backup_read"
        k1n1_handle_read(debug, SHARES_20_2of3[1].encode())
        yield from card_rejected(TR.k1n1__err_already_used)

        tap_over_debuglink(debug, K1N1Tag(seed=b"\xff" * SEED_LEN))
        yield from card_rejected(TR.k1n1__err_damaged)

        k1n1_handle_read(debug, SHARES_20_2of3[2].encode())

    with session.test_ctx as client:
        REC = RecoveryFlow(client)
        client.set_input_flow(input_flow)
        device.recover(
            session,
            passphrase_protection=False,
            pin_protection=False,
            label="label",
            type=messages.RecoveryType.DryRun,
            backup_method=backup_method,
        )
