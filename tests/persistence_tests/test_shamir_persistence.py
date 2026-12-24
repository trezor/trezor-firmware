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

from trezorlib import debuglink, device, messages
from trezorlib.debuglink import DebugLink, LayoutType
from trezorlib.messages import RecoveryStatus
from trezorlib.testing import translations as TR
from trezorlib.testing.device_handler import BackgroundDeviceHandler

from ..click_tests import common, recovery
from ..common import MNEMONIC_SLIP39_ADVANCED_20, MNEMONIC_SLIP39_BASIC_20_3of6
from ..emulators import Emulator
from ..input_flows_helpers import k1n1_handle_read
from ..upgrade_tests import core_only


def _restart(
    device_handler: BackgroundDeviceHandler, core_emulator: Emulator
) -> DebugLink:
    device_handler.restart(core_emulator)
    return device_handler.debuglink()


def _choose_wordlist(debug: DebugLink, k1n1: bool) -> None:
    """K1N1 builds ask for the backup type whenever a recovery starts or resumes
    without one."""
    if k1n1:
        debug.synchronize_at(
            lambda layout: TR.backup__type_have in layout.text_content()
        )
        debug.click(debug.screen_buttons.word_check_words()[1])


@core_only
def test_abort(core_emulator: Emulator):
    device_handler = BackgroundDeviceHandler(core_emulator.client)
    debug = device_handler.debuglink()
    features = device_handler.features()

    assert features.recovery_status == RecoveryStatus.Nothing
    k1n1 = messages.Capability.K1N1 in features.capabilities

    session = device_handler.client.get_seedless_session()
    device_handler.run_with_provided_session(
        session, device.recover, pin_protection=False
    )

    recovery.confirm_recovery(debug)
    _choose_wordlist(debug, k1n1)
    layout = debug.read_layout()
    assert TR.recovery__num_of_words in layout.text_content()

    debug = _restart(device_handler, core_emulator)
    features = device_handler.features()

    assert features.recovery_status == RecoveryStatus.Recovery

    _choose_wordlist(debug, k1n1)
    assert TR.recovery__num_of_words in debug.read_layout().text_content()
    # clicking at 24 in word choice
    recovery.select_number_of_words(debug, 24)

    # Cancelling the backup
    text_content = debug.read_layout().text_content()
    assert any(
        needle in text_content
        for needle in [
            TR.recovery__enter_each_word,
            TR.recovery__enter_backup,
        ]
    )

    if debug.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
        # cancel in the menu
        debug.click(debug.screen_buttons.menu())
        debug.button_actions.navigate_to_menu_item(0)
    else:
        layout = common.go_back(debug)
        assert TR.recovery__title_cancel_recovery.lower() in layout.title().lower()
        for _ in range(layout.page_count()):
            common.go_next(debug)

    assert debug.read_layout().main_component() == "Homescreen"

    # create a new client, since the existing THP channel state has been wiped
    test_ctx = core_emulator.client
    test_ctx.client._invalidate()
    device_handler = BackgroundDeviceHandler(core_emulator.client)
    features = device_handler.features()
    assert features.recovery_status == RecoveryStatus.Nothing


@core_only
def test_recovery_single_reset(core_emulator: Emulator):
    device_handler = BackgroundDeviceHandler(core_emulator.client)
    debug = device_handler.debuglink()
    features = device_handler.features()

    assert features.initialized is False
    assert features.recovery_status == RecoveryStatus.Nothing
    k1n1 = messages.Capability.K1N1 in features.capabilities

    session = device_handler.client.get_seedless_session()
    device_handler.run_with_provided_session(
        session, device.recover, pin_protection=False
    )

    recovery.confirm_recovery(debug)
    _choose_wordlist(debug, k1n1)

    recovery.select_number_of_words(debug)

    debug = _restart(device_handler, core_emulator)
    features = device_handler.features()
    assert features.recovery_status == RecoveryStatus.Recovery

    # we need to enter the number of words again, that's a feature
    _choose_wordlist(debug, k1n1)
    recovery.select_number_of_words(debug)
    recovery.enter_shares(debug, MNEMONIC_SLIP39_BASIC_20_3of6)
    recovery.finalize(debug)

    features = device_handler.features()
    assert features.initialized is True
    assert features.recovery_status == RecoveryStatus.Nothing


@core_only
@pytest.mark.protocol("v1")
def test_recovery_on_old_wallet(core_emulator: Emulator):
    """Check that the recovery workflow started on a disconnected device can survive
    handling by the old Wallet.

    While Suite will send a RecoveryDevice message and hook into the running recovery
    flow, old Wallet can't do that and instead must repeatedly ask for features (via
    Initialize+GetFeatures). At minimum, these two messages must not interrupt the
    running recovery.
    """

    def assert_mnemonic_keyboard(debug: DebugLink) -> None:
        layout = debug.read_layout()
        if debug.layout_type == LayoutType.Caesar:
            # UI Caesar (TS3) has the keyboard wrapped in a Frame
            assert "MnemonicKeyboard" in layout.all_components()
        else:
            assert layout.main_component() == "MnemonicKeyboard"

    device_handler = BackgroundDeviceHandler(core_emulator.client)

    debug = device_handler.debuglink()
    features = device_handler.features()

    assert features.initialized is False
    assert features.recovery_status == RecoveryStatus.Nothing

    # enter recovery mode
    session = device_handler.client.get_seedless_session()
    device_handler.run_with_provided_session(
        session, device.recover, pin_protection=False
    )

    recovery.confirm_recovery(debug)

    # restart to get into stand-alone recovery
    debug = _restart(device_handler, core_emulator)
    features = device_handler.features()
    assert features.recovery_status == RecoveryStatus.Recovery

    # enter number of words
    recovery.select_number_of_words(debug)

    first_share = MNEMONIC_SLIP39_BASIC_20_3of6[0]
    words = first_share.split(" ")

    # start entering first share
    text_content = debug.read_layout().text_content()
    assert any(
        needle in text_content
        for needle in [
            TR.recovery__enter_any_share,
            TR.recovery__enter_each_word,
        ]
    )
    debug.press_yes()
    assert_mnemonic_keyboard(debug)

    # enter first word
    debug.input(words[0])
    layout = debug.read_layout()

    # while keyboard is open, hit the device with Initialize/GetFeatures
    device_handler.client.get_seedless_session().call(messages.Initialize())
    device_handler.client.refresh_features()

    # try entering remaining 19 words
    for word in words[1:]:
        assert_mnemonic_keyboard(debug)
        debug.input(word)
        layout = debug.read_layout()

    # check that we entered the first share successfully
    text_content = layout.text_content().strip()

    assert (
        TR.format(
            "recovery__x_more_shares_needed_template_plural",
            count=2,
            plural="shares",
        )
        in text_content
    )

    # try entering the remaining shares
    for share in MNEMONIC_SLIP39_BASIC_20_3of6[1:3]:
        recovery.enter_share(debug, share)

    recovery.finalize(debug)

    # check that the recovery succeeded
    features = device_handler.features()
    assert features.initialized is True
    assert features.recovery_status == RecoveryStatus.Nothing


@core_only
def test_recovery_multiple_resets(core_emulator: Emulator):
    def enter_shares_with_restarts(debug: DebugLink) -> None:
        shares = MNEMONIC_SLIP39_ADVANCED_20
        share_num = [1, 5, 3, 4]
        group_num = [2, 3, 3, 3]
        layout = debug.read_layout()
        expected_text = TR.recovery__enter_any_share
        if debug.layout_type in (LayoutType.Delizia, LayoutType.Eckhart):
            expected_text = TR.recovery__enter_each_word
        remaining = len(shares)
        for idx, share in enumerate(shares):
            assert expected_text in layout.text_content()
            layout = recovery.enter_share(debug, share)
            remaining -= 1
            expected_text = (
                TR.format(
                    "recovery__share_from_group_entered_template",
                    share_num[idx],
                    group_num[idx],
                )
                if debug.layout_type is LayoutType.Eckhart
                else TR.recovery__you_have_entered
            )
            debug = _restart(device_handler, core_emulator)
            if idx < len(shares) - 1:
                _choose_wordlist(debug, k1n1)

        assert TR.recovery__wallet_recovered in layout.text_content()

    device_handler = BackgroundDeviceHandler(core_emulator.client)
    debug = device_handler.debuglink()
    features = device_handler.features()

    assert features.initialized is False
    assert features.recovery_status == RecoveryStatus.Nothing
    k1n1 = messages.Capability.K1N1 in features.capabilities

    # start device and recovery
    session = device_handler.client.get_seedless_session()
    device_handler.run_with_provided_session(
        session, device.recover, pin_protection=False
    )

    recovery.confirm_recovery(debug)
    _choose_wordlist(debug, k1n1)

    # set number of words
    recovery.select_number_of_words(debug)

    # restart
    debug = _restart(device_handler, core_emulator)
    features = device_handler.features()
    assert features.recovery_status == RecoveryStatus.Recovery

    # enter the number of words again, that's a feature!
    _choose_wordlist(debug, k1n1)
    recovery.select_number_of_words(debug)

    # enter shares and restart after each one
    enter_shares_with_restarts(debug)
    debug = device_handler.debuglink()
    assert debug.read_layout().main_component() == "Homescreen"

    features = device_handler.features()
    assert features.initialized is True
    assert features.recovery_status == RecoveryStatus.Nothing


@core_only
def test_k1n1_partial_check_after_restart(core_emulator: Emulator):
    """The K1N1s read before a restart count in the result of a stopped check."""
    if messages.Capability.K1N1 not in core_emulator.client.features.capabilities:
        pytest.skip("K1N1 only")

    device.wipe(core_emulator.client.get_seedless_session())
    debuglink.load_device(
        core_emulator.client.get_seedless_session(),
        mnemonic=MNEMONIC_SLIP39_BASIC_20_3of6,
        pin="",
        passphrase_protection=False,
        label="test",
    )

    device_handler = BackgroundDeviceHandler(core_emulator.client)
    debug = device_handler.debuglink()
    session = device_handler.client.get_seedless_session()
    device_handler.run_with_provided_session(
        session,
        device.recover,
        type=messages.RecoveryType.DryRun,
        backup_method=messages.BackupMethod.K1N1,
    )
    recovery.confirm_recovery(debug, "reset__check_wallet_backup_title")

    # two of the three needed cards
    debug.synchronize_at(
        lambda layout: TR.k1n1__recovery_start in layout.text_content()
    )
    k1n1_handle_read(debug, MNEMONIC_SLIP39_BASIC_20_3of6[0].encode())
    debug.synchronize_at(
        lambda layout: TR.k1n1__continue_checking in layout.text_content()
    )
    debug.press_yes()
    debug.synchronize_at(lambda layout: TR.k1n1__check_next in layout.text_content())
    k1n1_handle_read(debug, MNEMONIC_SLIP39_BASIC_20_3of6[1].encode())
    # the second card is stored once the next card is asked for
    debug.synchronize_at(lambda layout: TR.k1n1__check_next in layout.text_content())

    # Restart without `device_handler`, the new client handles the rest with an
    # input flow like in device tests.
    device_handler.kill_task()
    core_emulator.restart()
    debug = core_emulator.client.debug
    assert core_emulator.client.features.recovery_status == RecoveryStatus.Recovery

    # resume from the host (like Suite does) and stop the check
    done_text = None

    def input_flow():
        nonlocal done_text
        assert (yield).name == "check_continue"
        # resumed, no card was read yet
        text = debug.read_layout().text_content()
        assert TR.k1n1__continue_checking in text
        assert TR.k1n1__card_ok not in text
        debug.press_no()
        # The result closes by itself, immediately in test builds (no animations).
        # Read the layout that comes up after "check_continue".
        layout = debug.read_layout(wait=True)
        if TR.k1n1__continue_checking in layout.text_content():
            layout = debug.wait_layout()
        assert TR.words__title_done in layout.title()
        done_text = layout.text_content()

    session = core_emulator.client.get_seedless_session()
    with session.test_ctx as client:
        client.set_input_flow(input_flow)
        device.recover(
            session,
            type=messages.RecoveryType.DryRun,
            backup_method=messages.BackupMethod.K1N1,
        )

    assert done_text is not None
    expected = TR.format(
        "k1n1__only_x_cards_checked_template_plural",
        count=2,
        plural=TR.plurals__x_cards_checked.split("|")[-1],
    )
    assert expected in done_text
