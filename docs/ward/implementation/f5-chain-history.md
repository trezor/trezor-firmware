# F5 Chain history verification

**Schedule:** 13 working days, 2027-02-04 to 2027-02-22. The subtasks add up to 19 days and run to
2027-03-02. Back to the [task index](index.md).

A Trezor adopts a newer head only after verifying every transition from a head it already trusts.

## F5.1 Implement authenticated transition records

Encode and authenticate transitions linking the previous trusted state to the next state.

## F5.2 Implement complete chain verification and adoption

Verify every transition from the trusted anchor before adopting the proposed head.

## F5.3 Add bounded history transfer and interruption handling

Transfer history in bounded chunks, and resume safely after an interrupted device session.

## F5.4 Offline sync corner cases

Handle the corner cases of synchronizing a device that was offline. The plan does not detail this
task yet.

## F5.5 Test missing, reordered and forged transitions

Exercise incomplete, reordered and forged history, and verify that the trusted state stays
unchanged.

## Related

- Docs: [transitions and sessions](../ward_transitions.md),
  [catching up a second Trezor](../ward_manager.md#catching-up-a-second-trezor)
- Code on `ward-draft`: `core/src/apps/ward/transition.py`, `verify_chain.py`, `catch_up.py`,
  `adopt.py`, `ingest.py`
