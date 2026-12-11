# WARD

WARD lets a Trezor verify wallet data, such as address labels, while a host stores the encrypted
entries. For each passphrase wallet, the device tracks a **head** consisting of a change counter
and a root that commits to the entries.

The MVP authenticates each change against the device's own history. Two writers can produce
competing histories. The manager-backed design adds a [WARD Manager](ward_manager.md) that orders
changes across devices and attests the head it holds.

## Architecture

- [Participants and channels](ward-channels.md)
- [Entry privacy](ward_leaf_encryption.md) and [the authenticated tree](ward-trie.md)
- [A write from approval to adoption](ward_transitions.md#from-approval-to-adoption) and [competing writers](ward_transitions.md#competing-writers)
- [The head counter and C_leaf](leaf_plus_head_counter.md): the invariant and its corner cases
- [Catching up a second Trezor](ward_manager.md#catching-up-a-second-trezor)
- [Recovery after a manager restore](ward_roll_forward.md)
- [Recovery after data loss in Evolu](ward-trie.md#recovery-after-data-loss-in-evolu)

## Security and use

- [Threat model and accepted limitations](threat_model.md) · [Security gaps](gaps.md)
- [MVP gap mitigations](mvp_gap_mitigation.md): how wardd chooses among stored records, and tries again when a Trezor refuses one
- [Address labels, offline changes and backup](user_story.md)

## Use cases

- [Restoring miniscript policies](use-cases/restore_miniscript.md)
- [Automated miniscript backup](use-cases/automated_miniscript_backup.md)
- [Resolving offline conflicts](use-cases/offline_conflict_resolution.md)
- [A revert hiding a conflict with a queued change (Post-MVP gap)](use-cases/issues/revert_hides_a_queued_conflict.md)
- [Recovering from a fork](use-cases/fork_recovery.md): how the MVP forks with
  [two devices](use-cases/issues/fork_two_devices.md) or
  [a single device](use-cases/issues/fork_single_device.md), and after a
  [manager restore](use-cases/issues/fork_manager_restore.md)
- [Recovering changes from a dead branch (Post-MVP)](use-cases/dead_branch_recovery.md)

## Implementation

- [Implementation plan: firmware, host, online services and Suite](implementation/index.md)
