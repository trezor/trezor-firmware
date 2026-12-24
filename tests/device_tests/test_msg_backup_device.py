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

import itertools

import pytest
import shamir_mnemonic as shamir

from trezorlib import device, messages, models
from trezorlib._internal.k1n1 import SEED_LEN, K1N1Tag, tap_over_debuglink
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutType
from trezorlib.exceptions import Cancelled, TrezorFailure
from trezorlib.testing import translations as TR

from ..common import (
    MNEMONIC12,
    MNEMONIC_SLIP39_ADVANCED_20,
    MNEMONIC_SLIP39_CUSTOM_SECRET,
    MNEMONIC_SLIP39_SINGLE_EXT_20,
    MNEMONIC_SLIP39_BASIC_20_3of6,
    MNEMONIC_SLIP39_CUSTOM_1of1,
)
from ..input_flows import (
    FlowAdapter,
    InputFlowBip39Backup,
    InputFlowSlip39AdvancedBackup,
    InputFlowSlip39AdvancedBackupBackNavigation,
    InputFlowSlip39AdvancedCustomBackup,
    InputFlowSlip39BasicBackup,
    InputFlowSlip39BasicBackupBackNavigation,
    InputFlowSlip39CustomBackup,
    normal,
    try_to_cancel,
)
from ..input_flows_helpers import k1n1_handle_read, k1n1_handle_write

FLOW_ADAPTERS = [normal, try_to_cancel()]


@pytest.mark.models("core")  # TODO we want this for t1 too
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC12)
@pytest.mark.parametrize("adapt_flow", FLOW_ADAPTERS, ids=lambda f: f.__name__)
def test_backup_bip39(
    session: Session, adapt_flow: "FlowAdapter", backup_method: messages.BackupMethod
):
    assert session.features.backup_availability == messages.BackupAvailability.Required

    with session.test_ctx as client:
        IF = InputFlowBip39Backup(session, method=backup_method)
        client.set_input_flow(adapt_flow(session, IF.get()))
        device.backup(session, backup_method=backup_method)

    assert IF.mnemonic == MNEMONIC12
    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False
    assert session.features.backup_type is messages.BackupType.Bip39


SLIP39_BASIC_PARAMS = list(itertools.product([True, False], FLOW_ADAPTERS))
SLIP39_BASIC_IDS = [
    f"{['no_click_info', 'click_info'][click_info]}_{adapt_flow.__name__}"
    for click_info, adapt_flow in SLIP39_BASIC_PARAMS
]


@pytest.mark.models("eckhart")
@pytest.mark.capabilities(messages.Capability.K1N1)
@pytest.mark.emulator
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC12)
def test_backup_k1n1_card_problems(session: Session):
    # A corrupted card and a card that already holds a share are not written to.
    debug = session.debug
    written = None

    def input_flow():
        nonlocal written
        assert (yield).name == "backup_nfc_before"
        debug.press_yes()

        assert (yield).name == "backup_write"
        tap_over_debuglink(debug, K1N1Tag(seed=b"\xff" * SEED_LEN))
        assert (yield).name == "backup_retry"
        assert TR.k1n1__err_damaged in debug.read_layout().text_content()
        debug.press_yes()

        assert (yield).name == "backup_write"
        k1n1_handle_read(debug, b"another share")
        assert (yield).name == "backup_write"
        assert TR.k1n1__card_used_title in debug.read_layout().title()

        written = k1n1_handle_write(debug).decode()

    with session.test_ctx as client:
        client.set_input_flow(input_flow)
        device.backup(session, backup_method=messages.BackupMethod.K1N1)

    assert written == MNEMONIC12


def _k1n1_cancel_from_menu(session: Session, confirm: bool) -> None:
    """On the screen waiting for a card, choose Cancel in the menu and answer the
    confirmation."""
    debug = session.debug
    debug.click(debug.screen_buttons.menu())
    debug.button_actions.navigate_to_menu_item(0)
    layout = debug.read_layout()
    assert TR.k1n1__cancel_backup_title in layout.title()
    assert TR.k1n1__cancel_backup_confirm in layout.text_content()
    if confirm:
        debug.click(debug.screen_buttons.ok())
    else:
        debug.click(debug.screen_buttons.cancel())


@pytest.mark.models("eckhart")
@pytest.mark.capabilities(messages.Capability.K1N1)
@pytest.mark.emulator
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC12)
def test_backup_k1n1_cancel_declined(session: Session):
    # Declining the confirmation goes back to the menu, and the backup goes on.
    debug = session.debug
    written = None

    def input_flow():
        nonlocal written
        assert (yield).name == "backup_nfc_before"
        debug.press_yes()

        assert (yield).name == "backup_write"
        _k1n1_cancel_from_menu(session, confirm=False)
        # close the menu
        debug.click(debug.screen_buttons.menu())
        assert TR.k1n1__title_backup in debug.read_layout().title()

        written = k1n1_handle_write(debug).decode()

    with session.test_ctx as client:
        client.set_input_flow(input_flow)
        device.backup(session, backup_method=messages.BackupMethod.K1N1)

    assert written == MNEMONIC12
    session.refresh_features()
    assert session.features.unfinished_backup is False
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )


@pytest.mark.models("eckhart")
@pytest.mark.capabilities(messages.Capability.K1N1)
@pytest.mark.emulator
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC12)
def test_backup_k1n1_cancel(session: Session):
    # A cancelled backup counts as interrupted: it can't be started again.
    debug = session.debug

    def input_flow():
        assert (yield).name == "backup_nfc_before"
        debug.press_yes()

        assert (yield).name == "backup_write"
        _k1n1_cancel_from_menu(session, confirm=True)

    with session.test_ctx as client, pytest.raises(Cancelled):
        client.set_input_flow(input_flow)
        device.backup(session, backup_method=messages.BackupMethod.K1N1)

    session.refresh_features()
    assert session.features.unfinished_backup is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )


@pytest.mark.models("core")
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_BASIC_20_3of6)
@pytest.mark.parametrize(
    "click_info,adapt_flow",
    SLIP39_BASIC_PARAMS,
    ids=SLIP39_BASIC_IDS,
)
def test_backup_slip39_basic(
    session: Session,
    click_info: bool,
    adapt_flow: "FlowAdapter",
    backup_method: messages.BackupMethod,
):
    if click_info and session.layout_type is LayoutType.Caesar:
        pytest.skip("click_info not implemented on T2B1")

    assert session.features.backup_availability == messages.BackupAvailability.Required

    with session.test_ctx as client:
        IF = InputFlowSlip39BasicBackup(session, click_info, method=backup_method)
        client.set_input_flow(adapt_flow(session, IF.get()))
        device.backup(session, backup_method=backup_method)

    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False
    assert session.features.backup_type is messages.BackupType.Slip39_Basic

    expected_ms = shamir.combine_mnemonics(MNEMONIC_SLIP39_BASIC_20_3of6)
    actual_ms = shamir.combine_mnemonics(IF.mnemonics[:3])
    assert expected_ms == actual_ms


@pytest.mark.models("core")
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_SINGLE_EXT_20)
@pytest.mark.parametrize("adapt_flow", FLOW_ADAPTERS, ids=lambda f: f.__name__)
def test_backup_slip39_single(
    session: Session, adapt_flow: "FlowAdapter", backup_method: messages.BackupMethod
):
    assert session.features.backup_availability == messages.BackupAvailability.Required

    with session.test_ctx as client:
        IF = InputFlowBip39Backup(session, method=backup_method)
        client.set_input_flow(adapt_flow(session, IF.get()))
        device.backup(session, backup_method=backup_method)

    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )

    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False
    assert session.features.backup_type is messages.BackupType.Slip39_Single_Extendable
    assert shamir.combine_mnemonics([IF.mnemonic]) == shamir.combine_mnemonics(
        MNEMONIC_SLIP39_SINGLE_EXT_20
    )


SLIP39_ADVANCED_PARAMS = list(itertools.product([True, False], FLOW_ADAPTERS))
SLIP39_ADVANCED_IDS = [
    f"{['no_click_info', 'click_info'][click_info]}_{adapt_flow.__name__}"
    for click_info, adapt_flow in SLIP39_ADVANCED_PARAMS
]


@pytest.mark.models("core")
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_ADVANCED_20)
@pytest.mark.parametrize(
    "click_info,adapt_flow",
    SLIP39_ADVANCED_PARAMS,
    ids=SLIP39_ADVANCED_IDS,
)
def test_backup_slip39_advanced(
    session: Session,
    click_info: bool,
    adapt_flow: "FlowAdapter",
    backup_method: messages.BackupMethod,
):
    if click_info and session.layout_type is LayoutType.Caesar:
        pytest.skip("click_info not implemented on T2B1")

    assert session.features.backup_availability == messages.BackupAvailability.Required

    with session.test_ctx as client:
        IF = InputFlowSlip39AdvancedBackup(
            session, click_info, backup_method=backup_method
        )
        client.set_input_flow(adapt_flow(session, IF.get()))
        device.backup(session, backup_method=backup_method)

    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False
    assert session.features.backup_type is messages.BackupType.Slip39_Advanced

    expected_ms = shamir.combine_mnemonics(MNEMONIC_SLIP39_ADVANCED_20)
    actual_ms = shamir.combine_mnemonics(
        IF.mnemonics[:3] + IF.mnemonics[5:8] + IF.mnemonics[10:13]
    )
    assert expected_ms == actual_ms


@pytest.mark.models("t2,safe")  # going back is supported on all core layouts
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_BASIC_20_3of6)
def test_backup_slip39_basic_back_navigation(
    session: Session, backup_method: messages.BackupMethod
):
    with session.test_ctx as client:
        IF = InputFlowSlip39BasicBackupBackNavigation(session, method=backup_method)
        client.set_input_flow(IF.get())
        device.backup(session, backup_method=backup_method)

    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False
    assert session.features.backup_type is messages.BackupType.Slip39_Basic

    # the flow went back and forth and settled on 3-of-3 shares
    assert len(IF.mnemonics) == 3
    expected_ms = shamir.combine_mnemonics(MNEMONIC_SLIP39_BASIC_20_3of6)
    actual_ms = shamir.combine_mnemonics(IF.mnemonics)
    assert expected_ms == actual_ms


@pytest.mark.models("t2,safe")  # going back is supported on all core layouts
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_ADVANCED_20)
def test_backup_slip39_advanced_back_navigation(
    session: Session, backup_method: messages.BackupMethod
):
    with session.test_ctx as client:
        IF = InputFlowSlip39AdvancedBackupBackNavigation(session, method=backup_method)
        client.set_input_flow(IF.get())
        device.backup(session, backup_method=backup_method)

    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False
    assert session.features.backup_type is messages.BackupType.Slip39_Advanced

    # the flow went back and forth and settled on groups 2-of-3 and 3-of-5
    # with group threshold 2
    assert [len(group) for group in IF.mnemonics] == [3, 5]
    expected_ms = shamir.combine_mnemonics(MNEMONIC_SLIP39_ADVANCED_20)
    actual_ms = shamir.combine_mnemonics(IF.mnemonics[0][:2] + IF.mnemonics[1][:3])
    assert expected_ms == actual_ms


SLIP39_CUSTOM_PARAMS = [
    (threshold, count, adapt_flow)
    for threshold, count in ((1, 1), (2, 2), (3, 5))
    for adapt_flow in FLOW_ADAPTERS
]
SLIP39_CUSTOM_IDS = [
    f"{threshold}_of_{count}_{adapt_flow.__name__}"
    for threshold, count, adapt_flow in SLIP39_CUSTOM_PARAMS
]


@pytest.mark.models("core")
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_CUSTOM_1of1[0])
@pytest.mark.parametrize(
    "share_threshold,share_count,adapt_flow",
    SLIP39_CUSTOM_PARAMS,
    ids=SLIP39_CUSTOM_IDS,
)
def test_backup_slip39_custom(
    session: Session,
    share_threshold: int,
    share_count: int,
    adapt_flow: "FlowAdapter",
    backup_method: messages.BackupMethod,
):
    assert session.features.backup_availability == messages.BackupAvailability.Required

    with session.test_ctx as client:
        IF = InputFlowSlip39CustomBackup(
            session, share_count, backup_method=backup_method
        )
        client.set_input_flow(adapt_flow(session, IF.get()))
        device.backup(
            session,
            group_threshold=1,
            groups=[(share_threshold, share_count)],
            backup_method=backup_method,
        )

    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False

    assert len(IF.mnemonics) == share_count
    assert (
        shamir.combine_mnemonics(IF.mnemonics[-share_threshold:]).hex()
        == MNEMONIC_SLIP39_CUSTOM_SECRET
    )


SLIP39_ADVANCED_CUSTOM_PARAMS = [
    (group_threshold, groups, adapt_flow)
    for group_threshold, groups in (
        (1, ((2, 3),)),
        (2, ((2, 3), (1, 1))),
    )
    for adapt_flow in FLOW_ADAPTERS
]
SLIP39_ADVANCED_CUSTOM_IDS = [
    f"{group_threshold}_of_{len(groups)}_groups_{adapt_flow.__name__}"
    for group_threshold, groups, adapt_flow in SLIP39_ADVANCED_CUSTOM_PARAMS
]


@pytest.mark.models("core")
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_CUSTOM_1of1[0])
@pytest.mark.parametrize(
    "group_threshold,groups,adapt_flow",
    SLIP39_ADVANCED_CUSTOM_PARAMS,
    ids=SLIP39_ADVANCED_CUSTOM_IDS,
)
def test_backup_slip39_advanced_custom(
    session: Session,
    group_threshold: int,
    groups: "list[tuple[int, int]]",
    adapt_flow: "FlowAdapter",
    backup_method: messages.BackupMethod,
):
    assert session.features.backup_availability == messages.BackupAvailability.Required

    with session.test_ctx as client:
        IF = InputFlowSlip39AdvancedCustomBackup(
            session, groups, backup_method=backup_method
        )
        client.set_input_flow(adapt_flow(session, IF.get()))
        device.backup(
            session,
            group_threshold=group_threshold,
            groups=groups,
            backup_method=backup_method,
        )

    session.refresh_features()
    assert session.features.initialized is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False

    assert [len(group) for group in IF.mnemonics] == [
        count for _threshold, count in groups
    ]

    selected_mnemonics: list[str] = []
    for (member_threshold, _member_count), group_mnemonics in zip(
        groups[:group_threshold], IF.mnemonics
    ):
        selected_mnemonics.extend(group_mnemonics[:member_threshold])

    assert (
        shamir.combine_mnemonics(selected_mnemonics).hex()
        == MNEMONIC_SLIP39_CUSTOM_SECRET
    )


SLIP39_INVALID_GROUPS_PARAMS = [
    (((0, 3),), "Invalid group 0"),
    (
        ((5, 3),),
        "Invalid group 0",
    ),
    (
        ((2, 3), (1, 0)),
        "Invalid group 1",
    ),
    (
        ((1, 1), (0, 2)),
        "Invalid group 1",
    ),
    (((1, 2),), "Invalid group 0"),
    (((2, 20),), "Invalid group 0"),
    (((1, 1),) * 17, "Too many groups provided, max is 16"),
]
SLIP39_INVALID_GROUPS_IDS = [
    "zero_member_threshold",
    "insufficient_shares_group_0",
    "insufficient_shares_group_1",
    "zero_member_threshold_group_1",
    "member_threshold_1_multiple_shares",
    "too_many_shares_group_0",
    "too_many_groups",
]


@pytest.mark.models("core")
@pytest.mark.setup_client(needs_backup=True, mnemonic=MNEMONIC_SLIP39_CUSTOM_1of1[0])
@pytest.mark.parametrize(
    "groups,error_message",
    SLIP39_INVALID_GROUPS_PARAMS,
    ids=SLIP39_INVALID_GROUPS_IDS,
)
def test_backup_slip39_advanced_invalid_groups(
    session: Session,
    groups: "list[tuple[int, int]]",
    error_message: str,
):
    # the parameters are validated before any UI is shown, so no input flow is needed
    with pytest.raises(
        TrezorFailure,
        match=".*" + error_message,
    ) as exc_info:
        device.backup(session, group_threshold=1, groups=groups)

    assert exc_info.value.code == messages.FailureType.DataError

    # the device must not get into the "unfinished backup" state
    session.refresh_features()
    assert session.features.backup_availability == messages.BackupAvailability.Required
    assert session.features.unfinished_backup is False


# we only test this with bip39 because the code path is always the same
@pytest.mark.setup_client(no_backup=True)
def test_no_backup_fails(session: Session, backup_method: messages.BackupMethod):
    session.ensure_unlocked()
    assert session.features.initialized is True
    assert session.features.no_backup is True
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )

    # backup attempt should fail because no_backup=True
    with pytest.raises(TrezorFailure, match=r".*Seed already backed up"):
        device.backup(session, backup_method=backup_method)


# we only test this with bip39 because the code path is always the same
@pytest.mark.setup_client(needs_backup=True)
def test_interrupt_backup_fails(session: Session, backup_method: messages.BackupMethod):
    session.ensure_unlocked()
    assert session.features.initialized is True
    assert session.features.backup_availability == messages.BackupAvailability.Required
    assert session.features.unfinished_backup is False
    assert session.features.no_backup is False

    # start backup
    resp = session.call_raw(messages.BackupDevice(backup_method=backup_method))
    assert isinstance(resp, messages.ButtonRequest)

    # interrupt backup
    if session.model in models.LEGACY_MODELS:
        with pytest.raises(Cancelled):
            # backup can be cancelled on legacy
            session.call(messages.Cancel())
    else:
        # backup cancellation is ignored by Core models
        resp = session.call_raw(messages.Cancel())
        assert isinstance(resp, messages.Failure)
        assert resp.code == messages.FailureType.InProgress
        assert resp.message == "Backup in progress"

        # use debuglink to fail the backup
        session.test_ctx.restart_event_loop()

    # check that device state is as expected
    assert session.features.initialized is True
    session.refresh_features()
    assert (
        session.features.backup_availability == messages.BackupAvailability.NotAvailable
    )
    assert session.features.unfinished_backup is True
    assert session.features.no_backup is False

    # Second attempt at backup should fail
    with pytest.raises(TrezorFailure, match=r".*Seed already backed up"):
        device.backup(session, backup_method=backup_method)
