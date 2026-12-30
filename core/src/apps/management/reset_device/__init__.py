from micropython import const
from typing import TYPE_CHECKING

import storage
import storage.device as storage_device
import trezorui_api
from trezor import TR
from trezor.crypto import hmac, slip39
from trezor.enums import BackupType, MessageType
from trezor.ui.layouts import BR_CODE_OTHER, confirm_action, confirm_properties
from trezor.wire import ProcessError

from apps.common import backup_types
from apps.common.lock_manager import with_prolonged_suspend_time

from . import layout

if __debug__:
    import storage.debug

if TYPE_CHECKING:
    from buffer_types import AnyBytes
    from collections.abc import Sequence

    from trezor.messages import ResetDevice, Success
    from trezor.ui.layouts import PropertyType


BAK_T_BIP39 = BackupType.Bip39  # global_import_cache
BAK_T_SLIP39_BASIC = BackupType.Slip39_Basic  # global_import_cache
BAK_T_SLIP39_ADVANCED = BackupType.Slip39_Advanced  # global_import_cache
BAK_T_SLIP39_SINGLE_EXT = BackupType.Slip39_Single_Extendable  # global_import_cache
BAK_T_SLIP39_BASIC_EXT = BackupType.Slip39_Basic_Extendable  # global_import_cache
BAK_T_SLIP39_ADVANCED_EXT = BackupType.Slip39_Advanced_Extendable  # global_import_cache
_DEFAULT_BACKUP_TYPE = BAK_T_BIP39
_ENTROPY_SIZE = const(32)


async def reset_device(msg: ResetDevice) -> Success:
    from trezor import config, utils
    from trezor.crypto import bip39, random
    from trezor.messages import EntropyAck, EntropyRequest, Success
    from trezor.pin import render_empty_loader
    from trezor.ui.layouts import (
        confirm_reset_device,
        prompt_backup,
        show_wallet_created_success,
    )
    from trezor.wire.context import call, continue_on_errors, try_get_ctx_ids

    from apps.common.request_pin import request_pin_confirm

    backup_type = msg.backup_type  # local_cache_attribute

    # Force extendable backup.
    if backup_type == BAK_T_SLIP39_BASIC:
        backup_type = BAK_T_SLIP39_BASIC_EXT

    if backup_type == BAK_T_SLIP39_ADVANCED:
        backup_type = BAK_T_SLIP39_ADVANCED_EXT

    # validate parameters and device state
    _validate_reset_device(msg)

    # make sure user knows they're setting up a new wallet
    await confirm_reset_device()

    # Rendering empty loader so users do not feel a freezing screen
    render_empty_loader(config.StorageMessage.PROCESSING_MSG)

    # wipe storage to make sure the device is in a clear state (except protocol cache)
    storage.reset(excluded=try_get_ctx_ids())

    # Check backup type, perform type-specific handling
    if backup_types.is_slip39_backup_type(backup_type):
        # set SLIP39 parameters
        storage_device.set_slip39_iteration_exponent(slip39.DEFAULT_ITERATION_EXPONENT)
    elif backup_type != BAK_T_BIP39:
        # Unknown backup type.
        raise RuntimeError

    storage_device.set_backup_type(backup_type)

    # request and set new PIN
    if msg.pin_protection:
        newpin = await request_pin_confirm()
        if not config.change_pin(newpin, None):
            raise ProcessError("Failed to set PIN")

    prev_int_entropy = None
    while True:
        # generate internal entropy
        int_entropy = random.bytes(_ENTROPY_SIZE, True)
        if len(int_entropy) != _ENTROPY_SIZE:
            utils.halt("Invalid internal entropy")

        if __debug__:
            storage.debug.reset_internal_entropy[:] = int_entropy

        entropy_commitment = (
            hmac(hmac.SHA256, int_entropy, b"").digest() if msg.entropy_check else None
        )

        # request external entropy and compute the master secret
        entropy_ack = await call(
            EntropyRequest(
                entropy_commitment=entropy_commitment, prev_entropy=prev_int_entropy
            ),
            EntropyAck,
        )
        ext_entropy = entropy_ack.entropy

        if len(ext_entropy) * 8 < msg.strength:
            raise ProcessError("Insufficient external entropy")

        # For SLIP-39 this is the Encrypted Master Secret
        secret = _compute_secret_from_entropy(int_entropy, ext_entropy, msg.strength)

        if backup_type == BAK_T_BIP39:
            # in BIP-39 we store mnemonic string instead of the secret
            secret = bip39.from_data(secret).encode()

        if not msg.entropy_check or await _entropy_check(secret):
            break

        prev_int_entropy = int_entropy

    # If either of skip_backup or no_backup is specified, we are not doing backup now.
    # Otherwise, we try to do it.
    perform_backup = not msg.no_backup and not msg.skip_backup

    # Wallet created successfully
    await show_wallet_created_success()

    # If doing backup, ask the user to confirm.
    if perform_backup:
        perform_backup = await prompt_backup()

    # avoid failing backup process due to I/O-related errors
    with continue_on_errors("Backup in progress"):
        # generate and display backup information for the master secret
        if perform_backup:
            # choose backup handler (prompt the user if method is `None`)
            handler = await layout.choose_backup_handler(msg.backup_method)
            await backup_seed(
                handler=handler,
                backup_type=backup_type,
                mnemonic_secret=secret,
            )

        # write settings and master secret into storage
        if msg.label is not None:
            storage_device.set_label(msg.label)
        storage_device.set_passphrase_enabled(bool(msg.passphrase_protection))
        storage_device.store_mnemonic_secret(
            secret=secret,  # for SLIP-39, this is the EMS
            needs_backup=not perform_backup,
            no_backup=bool(msg.no_backup),
        )

        # if we backed up the wallet, show success message
        if perform_backup:
            await handler.show_success()

    return Success(message="Initialized")  # TODO: Why "Initialized?"


async def _entropy_check(secret: bytes) -> bool:
    """Returns True to indicate that entropy check loop should end."""
    from trezor.messages import EntropyCheckContinue, EntropyCheckReady, GetPublicKey
    from trezor.wire.context import call_any

    from apps.bitcoin.get_public_key import get_public_key
    from apps.common import coininfo, paths
    from apps.common.keychain import Keychain
    from apps.common.mnemonic import get_seed

    seed = get_seed(mnemonic_secret=secret)

    msg = EntropyCheckReady()
    while True:
        req = await call_any(
            msg,
            MessageType.EntropyCheckContinue,
            MessageType.GetPublicKey,
        )
        assert req.MESSAGE_WIRE_TYPE is not None

        if EntropyCheckContinue.is_type_of(req):
            return req.finish

        assert GetPublicKey.is_type_of(req)
        req.show_display = False
        curve_name = req.ecdsa_curve_name or coininfo.by_name(req.coin_name).curve_name
        keychain = Keychain(seed, curve_name, [paths.AlwaysMatchingSchema])
        msg = await get_public_key(req, keychain=keychain)


async def _backup_bip39(handler: layout.BackupHandler, mnemonic: str) -> None:
    words = mnemonic.split()
    await handler.intro(num_of_words=len(words))
    await layout.show_and_confirm_single_share(handler, words)


async def _backup_slip39_single(
    handler: layout.BackupHandler,
    encrypted_master_secret: bytes,
    extendable: bool,
) -> None:
    mnemonics = _get_slip39_mnemonics(encrypted_master_secret, 1, ((1, 1),), extendable)
    words = mnemonics[0][0].split()

    # for a single 1-of-1 group, we use the same layouts as for BIP39
    await handler.intro(num_of_words=len(words))
    await layout.show_and_confirm_single_share(handler, words)


async def _backup_slip39_basic(
    handler: layout.BackupHandler,
    encrypted_master_secret: bytes,
    num_of_words: int,
    extendable: bool,
) -> None:
    group_threshold = 1

    await handler.intro()

    share_count: int | None = None
    share_threshold: int | None = None

    # Let the user go back and forth between the steps, keeping the already
    # entered values. `BACK` results can only occur on layouts that support
    # going back; other layouts only ever confirm and march forward.
    step = 0
    while True:
        if step == 0:
            # checklist: set number of shares
            # (no going back from the first step)
            await layout.slip39_show_checklist(0, advanced=False)
            step = 1
        elif step == 1:
            # get number of shares
            result = await layout.slip39_prompt_number_of_shares(
                num_of_words, init_value=share_count
            )
            if result is trezorui_api.BACK:
                step = 0
            else:
                assert isinstance(result, int)
                share_count = result
                step = 2
        elif step == 2:
            # checklist: set threshold
            assert share_count is not None
            result = await layout.slip39_show_checklist(
                1, advanced=False, count=share_count, back_button=True
            )
            step = 1 if result is trezorui_api.BACK else 3
        elif step == 3:
            # get threshold
            assert share_count is not None
            result = await layout.slip39_prompt_threshold(
                share_count, init_value=share_threshold
            )
            if result is trezorui_api.BACK:
                step = 2
            else:
                assert isinstance(result, int)
                share_threshold = result
                step = 4
        else:
            # checklist: write down and check the shares
            assert share_count is not None and share_threshold is not None
            result = await layout.slip39_show_checklist(
                2,
                advanced=False,
                count=share_count,
                threshold=share_threshold,
                back_button=True,
            )
            if result is trezorui_api.BACK:
                step = 3
            else:
                break

    assert share_count is not None and share_threshold is not None
    mnemonics = _get_slip39_mnemonics(
        encrypted_master_secret,
        group_threshold,
        ((share_threshold, share_count),),
        extendable,
    )

    # show and confirm individual shares
    await layout.slip39_basic_show_and_confirm_shares(
        handler, mnemonics[0], share_threshold
    )


async def _prompt_slip39_groups(
    num_of_words: int,
    groups_count: int,
    groups: list[tuple[int, int]],
) -> bool:
    """Prompt for the share count and threshold of each group, letting the
    user go back and forth between the groups. The entered (threshold, share
    count) pairs are stored in `groups`, preselecting the previously entered
    values.

    Returns False if the user wants to go back from the first group,
    otherwise True.
    """
    group_index = 0
    # share count of the group currently being configured
    pending_share_count: int | None = None
    # whether to prompt for the group's share count or go straight to its
    # threshold (used when going back to a previous group)
    prompt_shares = True
    while group_index < groups_count:
        if prompt_shares:
            # get number of shares of the current group
            result = await layout.slip39_prompt_number_of_shares(
                num_of_words,
                group_index,
                init_value=(
                    pending_share_count
                    if pending_share_count is not None
                    else groups[group_index][1]
                    if group_index < len(groups)
                    else None
                ),
            )
            if result is trezorui_api.BACK:
                if group_index == 0:
                    return False  # back to the checklist
                # back to the previous group's threshold
                group_index -= 1
                pending_share_count = groups[group_index][1]
                prompt_shares = False
                continue
            assert isinstance(result, int)
            pending_share_count = result

        # get threshold of the current group
        assert pending_share_count is not None
        result = await layout.slip39_prompt_threshold(
            pending_share_count,
            group_index,
            init_value=(groups[group_index][0] if group_index < len(groups) else None),
        )
        if result is trezorui_api.BACK:
            # back to the current group's number of shares
            prompt_shares = True
            continue
        assert isinstance(result, int)
        group = (result, pending_share_count)
        if group_index < len(groups):
            groups[group_index] = group
        else:
            assert group_index == len(groups)
            groups.append(group)
        pending_share_count = None
        group_index += 1
        prompt_shares = True
    return True


async def _backup_slip39_advanced(
    handler: layout.BackupHandler,
    encrypted_master_secret: bytes,
    num_of_words: int,
    extendable: bool,
) -> None:
    await handler.intro()

    groups_count: int | None = None
    group_threshold: int | None = None
    groups: list[tuple[int, int]] = []

    # Let the user go back and forth between the steps, keeping the already
    # entered values. `BACK` results can only occur on layouts that support
    # going back; other layouts only ever confirm and march forward.
    step = 0
    while True:
        if step == 0:
            # checklist: set number of groups
            # (no going back from the first step)
            await layout.slip39_show_checklist(0, advanced=True)
            step = 1
        elif step == 1:
            # get number of groups
            result = await layout.slip39_advanced_prompt_number_of_groups(
                init_value=groups_count
            )
            if result is trezorui_api.BACK:
                step = 0
            else:
                assert isinstance(result, int)
                groups_count = result
                # keep the already entered groups that still fit
                del groups[groups_count:]
                step = 2
        elif step == 2:
            # checklist: set group threshold
            assert groups_count is not None
            result = await layout.slip39_show_checklist(
                1, advanced=True, count=groups_count, back_button=True
            )
            step = 1 if result is trezorui_api.BACK else 3
        elif step == 3:
            # get group threshold
            assert groups_count is not None
            result = await layout.slip39_advanced_prompt_group_threshold(
                groups_count, init_value=group_threshold
            )
            if result is trezorui_api.BACK:
                step = 2
            else:
                assert isinstance(result, int)
                group_threshold = result
                step = 4
        elif step == 4:
            # checklist: set sizes and thresholds of the individual groups
            assert groups_count is not None and group_threshold is not None
            result = await layout.slip39_show_checklist(
                2,
                advanced=True,
                count=groups_count,
                threshold=group_threshold,
                back_button=True,
            )
            step = 3 if result is trezorui_api.BACK else 5
        else:
            # get sizes and thresholds of the individual groups
            assert step == 5 and groups_count is not None
            if await _prompt_slip39_groups(num_of_words, groups_count, groups):
                break
            step = 4  # back to the checklist

    assert group_threshold is not None
    mnemonics = _get_slip39_mnemonics(
        encrypted_master_secret, group_threshold, groups, extendable
    )

    # show and confirm individual shares
    await layout.slip39_advanced_show_and_confirm_shares(
        handler,
        mnemonics,
        thresholds=[m for (m, n) in groups],
        group_threshold=group_threshold,
    )


async def backup_slip39_custom(
    handler: layout.BackupHandler,
    encrypted_master_secret: bytes,
    group_threshold: int,
    groups: Sequence[tuple[int, int]],
    extendable: bool,
) -> None:
    # show and confirm individual shares
    if len(groups) == 1 and groups[0][0] == 1 and groups[0][1] == 1:
        await _backup_slip39_single(handler, encrypted_master_secret, extendable)
    else:
        mnemonics = _get_slip39_mnemonics(
            encrypted_master_secret, group_threshold, groups, extendable
        )
        if len(groups) == 1:
            if handler.CONFIRM_SCHEME:  # Skipped for K1N1
                await confirm_action(
                    "warning_shamir_backup",
                    TR.reset__title_shamir_backup,
                    description=TR.reset__create_x_of_y_multi_share_backup_template.format(
                        groups[0][0], groups[0][1]
                    ),
                    verb=TR.buttons__continue,
                )
            await layout.slip39_basic_show_and_confirm_shares(
                handler, mnemonics[0], groups[0][0]
            )
        else:
            await confirm_action(
                "warning_shamir_advanced_backup",
                TR.reset__recovery_wallet_backup_title,
                description=TR.backup__info_multi_group_backup.format(
                    len(groups), group_threshold
                ),
                verb=TR.buttons__continue,
            )

            props: list[PropertyType] = []
            for idx, (threshold, n_group) in enumerate(groups):
                props.append(
                    (
                        TR.recovery__group_num_template.format(idx + 1),
                        TR.backup__info_n_of_m_template.format(threshold, n_group),
                        False,
                    )
                )
            await confirm_properties(
                "shamir_advanced_backup_groups",
                TR.reset__recovery_wallet_backup_title,
                props,
                br_code=BR_CODE_OTHER,
                verb=TR.buttons__continue,
            )
            await layout.slip39_advanced_show_and_confirm_shares(
                handler,
                mnemonics,
                thresholds=[m for (m, n) in groups],
                group_threshold=group_threshold,
            )


def _get_slip39_mnemonics(
    encrypted_master_secret: bytes,
    group_threshold: int,
    groups: Sequence[tuple[int, int]],
    extendable: bool,
) -> list[list[str]]:
    if extendable:
        identifier = slip39.generate_random_identifier()
    else:
        identifier = storage_device.get_slip39_identifier()

    iteration_exponent = storage_device.get_slip39_iteration_exponent()
    if identifier is None or iteration_exponent is None:
        raise ValueError

    # generate the mnemonics
    return slip39.split_ems(
        group_threshold,
        groups,
        identifier,
        extendable,
        iteration_exponent,
        encrypted_master_secret,
    )


def _validate_reset_device(msg: ResetDevice) -> None:
    from trezor.wire import UnexpectedMessage

    backup_type = msg.backup_type or _DEFAULT_BACKUP_TYPE
    if backup_types.is_slip39_backup_type(backup_type):
        if msg.strength not in (128, 256):
            raise ProcessError("Invalid strength (has to be 128 or 256 bits)")
    elif backup_type == BAK_T_BIP39:
        if msg.strength not in (128, 192, 256):
            raise ProcessError("Invalid strength (has to be 128, 192 or 256 bits)")
    else:
        raise ProcessError("Backup type not implemented")

    if storage_device.is_initialized():
        raise UnexpectedMessage("Already initialized")


def _compute_secret_from_entropy(
    int_entropy: AnyBytes, ext_entropy: AnyBytes, strength_bits: int
) -> bytes:
    from trezor.crypto import hashlib

    # combine internal and external entropy
    ehash = hashlib.sha256()
    ehash.update(int_entropy)
    ehash.update(ext_entropy)
    entropy = ehash.digest()
    # take a required number of bytes
    strength = strength_bits // 8
    secret = entropy[:strength]
    return secret


@with_prolonged_suspend_time
async def backup_seed(
    handler: layout.BackupHandler,
    backup_type: BackupType,
    mnemonic_secret: bytes,
) -> None:
    if backup_types.is_slip39_backup_type(backup_type):
        num_of_words = backup_types.get_num_of_words_per_share(
            backup_type, len(mnemonic_secret)
        )
        extendable = backup_types.is_extendable_backup_type(backup_type)
        if backup_types.is_slip39_advanced_backup_type(backup_type):
            await _backup_slip39_advanced(
                handler, mnemonic_secret, num_of_words, extendable
            )
        elif backup_type == BAK_T_SLIP39_SINGLE_EXT:
            await _backup_slip39_single(handler, mnemonic_secret, extendable)
        else:
            await _backup_slip39_basic(
                handler, mnemonic_secret, num_of_words, extendable
            )
    else:
        await _backup_bip39(handler, mnemonic_secret.decode())
