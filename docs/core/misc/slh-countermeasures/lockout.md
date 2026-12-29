# Counting faults

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · **Counting faults** ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · [Gaps](gaps.md) · [Testing](testing.md)

## In short

Fault attacks take tuning: the attacker tries a glitch, sees whether it
worked, adjusts and tries again. Every countermeasure above turns a failed
try into a **detection**. The lockout counts detections and, after a few,
refuses to sign, so the attacker cannot tune indefinitely.

```mermaid
flowchart TD
    subgraph A["Tuning the glitch"]
        A1["Glitch, refused,<br/>adjust, repeat"]:::fault --> A2["Each detection counted"] --> A3["After 3: signing refused<br/>until reset"]:::guard
    end
    subgraph B["Hiding the detection"]
        B1["Second fault turns a<br/>detection into a plain<br/>refusal (uncounted)"]:::fault --> B2["Count every refusal:<br/>no uncounted path left"] --> B3["Counted"]:::guard
    end
    subgraph C["Resetting the count"]
        C1["Reset the device<br/>after every 3 tries"]:::fault --> C2["Persistent count in the<br/>Optiga's monotonic counter"] --> C3["After 10: signing refused<br/>until the device is wiped"]:::guard
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

| part | status | flash C / Rust | limit |
|---|---|--:|---|
| lockout in RAM (`SLH_HARDEN_LOCKOUT`) | on | 52 / 110 B | 3 detections a boot (`SLH_FAULT_LIMIT`) |
| count every refusal (`SLH_COUNT_REFUSALS`) | built, off by default; on in CI | 36 / 84 B | - |
| persistent lockout (`SLH_FAULT_STORE`, Optiga counter 0xE123) | built, off; needs provisioning | 48 B (C) | 10 detections a wipe (`SLH_FAULT_LIMIT_PERSISTENT`) |

No measurable time, except one Optiga counter write per detection with the
persistent lockout.

### What the attacker needs now

- **With the RAM lockout:** a reset after every 3 detected faults. Each
  shuffle miss and each caught fault counts, so tuning costs a reset per 3
  tries.
- **With count-every-refusal:** no second fault that hides a detection: in
  the fault simulation the silent refusals drop from hundreds to a handful,
  all before the attacked unit is computed.
- **With the persistent lockout:** 10 detected faults per device, then a
  wipe (which erases the seed, so the attacker loses the key they were
  attacking).

### New avenues

- **Denial of service.** Three faults lock signing until a reset; with the
  persistent count, ten lock it until a wipe. An attacker with physical
  access could do that, but such an attacker can also just wipe the device.
- **Trusted callers.** With count-every-refusal, a caller that changes the
  message or the cached top tree during a signature counts as an attack.
  The callers (the coreapp's work buffer, the kernel) are trusted with
  these inputs.
- **Counter wear** (persistent): a monotonic counter in the Optiga, written
  once per detection.

## In depth

### The lockout

`fault_detected()` counts each detection; `slh_sign_begin` refuses once the
count reaches `SLH_FAULT_LIMIT` (3). The count is in RAM, so a reset clears
it. Every detection also wipes the session.

### Count every refusal

A refused signature is not always counted toward the lockout without this
switch: a mismatch is exempt when `msg_unchanged()` says the caller changed
the message between the passes, a wrong top-tree cache is exempt as the
caller's, and some early refusals in `run_unit` return without counting.
One more fault (a glitch in `msg_unchanged`'s SHA-256 or `memcmp`, or in
`run_unit`'s first instructions) then turns a detected fault into an
uncounted refusal: nothing leaks, but the attempt does not move the
lockout. Harmless while the count is in RAM; it matters once the lockout is
persistent.

`SLH_COUNT_REFUSALS` (off by default, the production decision; on in CI):
each step marks a detection pending, cleared by a step that completes; any
refusal counts once; a refusal whose count a fault skipped is counted by
the next `slh_sign_begin`; an unfinished redundant session counts at
`slh_sign_finish`; the top cache is checked against PK.root in
`slh_sign_begin`. Measured on a scratch build, CI's default schemes, fault
simulation as in CI:

| variant | flash fast / small | silent refusals: glitch, reg. bit flip, reg. flood, instr. bit flip (T3W1 secmon) |
|---|--:|---|
| none (today's default) | 27,691 / 24,500 B | 596, 5,814, 303, 376 |
| exempt a changed message, two checks | +304 / +308 B | 61, 66, 3, 47 |
| the same, checks nested | +344 / +348 B | 41, 51, 1, 34 |
| **no exemption: every refusal counts** | **+108 / +112 B** | **20, 15, 1, 9** |

Any exemption is a branch a glitch can jump. Without one, the only silent
refusals left are in `slh_sign_step`'s first two lines (`!s->active`,
`session_intact`): the step returns before the unit, and the attacker's
fault, is computed, so no detection is hidden. No variant leaks.
Recommended for production: no exemption.

### Persistent lockout

`SLH_FAULT_STORE` (off): every detection is counted in the Optiga's
monotonic counter 0xE123 (the PIN code uses 0xE120..0xE122) before the
refusal returns (`slh_fault_store_optiga.c`, through the
`slh_fault_detected` hook), and `slh_sign_begin` refuses once it holds
`SLH_FAULT_LIMIT_PERSISTENT` (10). A wipe resets it:
`storage_wiped_hook()`, at the end of `init_wiped_storage()`, runs after
`storage_wipe()` and on the first boot after a bootloader wipe. It fails
closed: an unreadable counter, or a detection the Optiga did not count,
refuses signing. The per-boot limit stays. Built where the signer's world
drives the Optiga (T3W1 secmon; T3B1 and T3T1 kernels), not on T2T1 or the
emulator.

Pending before production: the counter's access conditions provisioned as
the PIN counters' are (change from the secure world only, metadata locked).
They are not written by this code, since Optiga metadata writes can be
irreversible. With `SLH_COUNT_REFUSALS` off, the silent refusals above
never reach the store.

### What a year of tries gives

With the 8-byte per-unit digest (see [Recomputation](recomputation.md#the-per-unit-digest-8-bytes)),
a single fault that changes one pass gets through by chance 2^-64 a try:
2^-39 over a year of nothing but faulted signatures on one device, and 5 ×
10^-19 with the persistent count's 10 tries a wipe.

### Tests

- Host tests: three detections refuse further signing; `test_slh_sign_count
  fault` (every refusal counted); `test_slh_sign_store store` (a simulated
  store: 10 detections over 10 boots lock signing, a wipe unlocks it).
- Fault simulation with count-every-refusal on and off (CI entries), the
  silent refusals reported.
