from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from trezor.enums import BackupType


class WordValidityResult(Exception):
    def __init__(self, show_error: Callable[[], Awaitable[None]]) -> None:
        self.show_error = show_error


class IdentifierMismatch(WordValidityResult):
    def __init__(self) -> None:
        from .layout import show_identifier_mismatch

        super().__init__(show_identifier_mismatch)


class AlreadyAdded(WordValidityResult):
    def __init__(self) -> None:
        from .layout import show_already_added

        super().__init__(show_already_added)


class ThresholdReached(WordValidityResult):
    def __init__(self) -> None:
        from .layout import show_group_threshold

        super().__init__(show_group_threshold)


def check(
    backup_type: BackupType | None, mnemonic: list[str], partial: bool = True
) -> None:
    from trezor.enums import BackupType

    from . import recover

    # we can't perform any checks if the backup type was not yet decided
    if backup_type is None:
        return
    # there are no "on-the-fly" checks for BIP-39
    if backup_type is BackupType.Bip39:
        return

    previous_mnemonics = recover.fetch_previous_mnemonics()
    if previous_mnemonics is None:
        # this should not happen if backup_type is set
        raise RuntimeError

    if partial:
        _check_partial(backup_type, mnemonic, previous_mnemonics)
    else:
        for prefix_len in range(1, 1 + len(mnemonic)):
            _check_partial(backup_type, mnemonic[:prefix_len], previous_mnemonics)


def _check_partial(
    backup_type: BackupType,
    partial_mnemonic: list[str],
    previous_mnemonics: list[list[str]],
) -> None:
    from apps.common import backup_types

    if backup_types.is_slip39_backup_type(backup_type):
        if backup_types.is_slip39_advanced_backup_type(backup_type):
            _check_slip39_advanced(partial_mnemonic, previous_mnemonics)
        else:
            _check_slip39_basic(partial_mnemonic, previous_mnemonics)
    else:
        # there are no other backup types
        raise RuntimeError


def _check_slip39_basic(
    partial_mnemonic: list[str], previous_mnemonics: list[list[str]]
) -> None:
    # check if first 3 words of mnemonic match
    # we can check against the first one, others were checked already
    current_index = len(partial_mnemonic) - 1
    current_word = partial_mnemonic[-1]
    if current_index < 3:
        share_list = previous_mnemonics[0][0].split(" ")
        if share_list[current_index] != current_word:
            raise IdentifierMismatch
    elif current_index == 3:
        for share in previous_mnemonics[0]:
            share_list = share.split(" ")
            # check if the fourth word is different from previous shares
            if share_list[current_index] == current_word:
                raise AlreadyAdded


def _check_slip39_advanced(
    partial_mnemonic: list[str], previous_mnemonics: list[list[str]]
) -> None:
    import storage.recovery

    current_index = len(partial_mnemonic) - 1
    current_word = partial_mnemonic[-1]

    if current_index < 2:
        share_list = next(s for s in previous_mnemonics if s)[0].split(" ")
        if share_list[current_index] != current_word:
            raise IdentifierMismatch
    # check if we reached threshold in group
    elif current_index == 2:
        for i, group in enumerate(previous_mnemonics):
            if len(group) > 0:
                if current_word == group[0].split(" ")[current_index]:
                    remaining_shares = storage.recovery.fetch_slip39_remaining_shares()
                    # if backup_type is not None, some share was already entered -> remaining needs to be set
                    assert remaining_shares is not None
                    if remaining_shares[i] == 0:
                        raise ThresholdReached

    # check if share was already added for group
    elif current_index == 3:
        # we use the 3rd word from previously entered shares to find the group id
        group_identifier_word = partial_mnemonic[2]
        group_index = None
        for i, group in enumerate(previous_mnemonics):
            if len(group) > 0:
                if group_identifier_word == group[0].split(" ")[2]:
                    group_index = i

        if group_index is not None:
            group = previous_mnemonics[group_index]
            for share in group:
                if current_word == share.split(" ")[current_index]:
                    raise AlreadyAdded
