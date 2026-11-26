# F1 Offline cache in miniscript

**Schedule:** 16 working days, 2026-10-23 to 2026-11-13. Back to the [task index](index.md).

The Trezor keeps offline records for the active passphrase wallet in its own storage. In the
miniscript release these records hold policy approvals, so a registered policy can be reused offline
without asking the host. The records later become the offline queue that WARD publishes from.

## F1.1 Implement persistent offline record storage

Store offline policy records durably so they remain available after a device restart.

## F1.2 Implement offline add, update, delete and lookup

Add device operations to create, change, remove and retrieve offline records.

## F1.3 Add listing and storage capacity handling

Return stored record summaries, and report when storage cannot accept more data.

## F1.4 Implement authenticated queue backup export

Export queued records with authentication data, so a backup can be checked before it is restored.

## F1.5 Implement backup validation and restore

Validate a backup's authenticity and contents before restoring its records to device storage.

## F1.6 Connect policy registration and offline reuse

Use locally stored policy approvals during registration and in later offline wallet operations.

## Related

- Docs: [offline changes and backup](../user_story.md#keeping-a-contact-while-offline),
  [mini-WARD to MVP](../miniscript_to_mvp.md)
- Code on `ward-draft`: `core/src/apps/ward/offline_store.py`, `core/src/storage/ward.py`,
  `queue_set_entry.py`, `queue_get_entry.py`, `queue_delete_entry.py`, `pin_cached_entry.py`,
  `erase_cached_entry.py`. Policy registration (F1.6) is not part of `ward-draft`.
