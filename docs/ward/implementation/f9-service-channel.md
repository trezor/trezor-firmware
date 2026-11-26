# F9 Service channel

**Schedule:** 28 working days, 2027-05-25 to 2027-07-01. Back to the [task index](index.md).

The Trezor reaches wardd directly on a separate interface, without the wallet application relaying
the exchange. The plan has no subtasks for this task yet.

## Related

- Docs: [dedicated service channel](../ward-channels.md#dedicated-service-channel)
- Code on `ward-draft`: `core/src/apps/ward/service.py`, `reset_service.py`. The THP service path
  is gated behind `USE_WARD_SERVICE_THP`.
