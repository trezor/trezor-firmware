# Around the signer

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · [Hardening the comparison](comparison.md) ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
**Around the signer** · [Hardening](hardening.md) · [Gaps](gaps.md) · [Testing](testing.md)

## In short

The signer runs inside a larger system: it keeps a cached top tree between
signatures, drives the HASH peripheral, reads a message from its caller,
uses a stack, keeps an open session between steps, and returns to its
caller after every step. Each of these is
a way in, and each has a guard (the step boundaries are still open).

```mermaid
flowchart TD
    subgraph A["Cached top tree"]
        A1["Corrupted cache from keygen<br/>or memory fault"]:::fault --> A2["Top layer's path checked<br/>against PK.root before release"] --> A3["Refused"]:::guard
    end
    subgraph B["HASH peripheral"]
        B1["Another caller uses the<br/>engine mid-signature"]:::fault --> B2["Busy word: re-entry refused;<br/>other users stop the device"] --> B3["Stopped"]:::guard
    end
    subgraph C["Message"]
        C1["Message changed<br/>between the passes"]:::fault --> C2["Message digest compared<br/>in both passes"] --> C3["Refused"]:::guard
    end
    subgraph D["Stack"]
        D1["Secrets left in the<br/>signer's stack frames"]:::fault --> D2["The whole unused stack<br/>zeroed after every operation"] --> D3["Nothing left"]:::guard
    end
    subgraph F["Open session"]
        F1["Signing flow stops:<br/>key left in the session"]:::fault --> F2["Ended on storage lock<br/>and wipe, suspend,<br/>5 s without a step"] --> F3["Wiped"]:::guard
    end
    subgraph E["Step boundaries (open)"]
        E1["Each step's return marks<br/>where a unit starts"]:::fault --> E2["Orders drawn per pass;<br/>end-of-step checks must<br/>withstand an exactly<br/>timed fault"] --> E3["Partly covered"]:::pending
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
    classDef pending fill:#fff4d6,stroke:#b7791f,color:#000
```

| guard | status | cost | new avenue |
|---|---|---|---|
| cached top tree checked against PK.root | on | a few bytes; no extra hashing (the path is computed anyway) | none |
| HASH guard (busy word, smcall check, driver check) | on where the signer drives HASH (T3W1 secmon, T3B1/T3T1 kernels) | small | a misuse stops the device (denial of service by the caller) |
| message checked between the passes | on | one SHA-256 of the message per pass | with count-every-refusal, a caller who changes the message counts as an attacker |
| stack scrub | on | 92 B, about 0.2 ms per operation | none |
| [session lifetime](#the-open-session): ended on storage lock and wipe, suspend, and after `SLH_IDLE_MS` (5 s) without a step | on in secmon and kernel signers; the coreapp signer (T2T1, T2B1) has none of the three | one system timer; about 430 B flash and 8 B RAM (T3W1 secmon) | a caller pausing longer than the timeout loses the session (refused, not counted) |
| [memory errors](#memory-errors): SRAM2's ECC flags read over the signature | on where the signer runs on the STM32U5 (T3W1, T3B1, T3T1; not T3T2) | about 170 B, no time | a real memory error during a signature refuses it |
| step boundaries | **open** | - | they mark each unit's start for an attacker |

## In depth

### The cached top tree

Keygen keeps the top layer's tree for signing (the "cached" signatures).
The top layer's authentication path is released only if it leads to
PK.root, so a wrong cached node never leaves. With
[count-every-refusal](lockout.md#count-every-refusal), `slh_sign_begin`
checks the cache against PK.root first and refuses (uncounted: the cache
may be the caller's).

### The HASH peripheral

While signing, smcalls that use the HASH engine stop the device, the HASH
driver stops it on any use, and the signer refuses to re-enter (a busy
word checked twice: one skipped check does not enter). This keeps a second
user from changing the engine's state mid-signature (`smcall_dispatch.c`,
`hash_processor.c`, `slh_secure_bench.c`).

### The message

The message digest and the positions are derived again in pass 2 from R
(see [Recomputation](recomputation.md#units-and-passes)). A caller that
changes the message between the passes makes pass 2 disagree; without
count-every-refusal that refusal is exempt from the lockout
(`msg_unchanged`), with it it counts.

### The stack scrub

After every operation the signer's entry zeroes the stack below it: the
signers' frames hold hash states, PRF outputs and chain values, some keyed
with SK.seed. In every embedded world (secmon, the kernel, the coreapp:
each on its own stack section) it zeroes the section from its start up to
the stack pointer (`clear_unused_stack`), so the scrub does not depend on
how deep a build goes; the host tests use a fixed 12 KB. Before, a fixed 6
KB scrub left 729 B of a single-pass signature's frames below it (the
deepest signature reaches 7.3 KB with the default sets, 10.4 KB with
Bonsai), found by running every operation in Unicorn on the world's real
stack (`stack_scrub_unicorn.py`).

### The open session

A stepped signature's session holds SK.seed (in its hash context; SK.prf
too for Bonsai), R, the shuffle nonce and, in the checked modes, the
signature so far, in the signer's world RAM until the next begin or
finish. A flow that stops stepping (the user walks away, the coreapp
restarts, an error screen) used to leave the key there until the next
reboot. Nothing else in the firmware keeps a key past the storage's lock:
`storage_lock` wipes the storage's cached keys. `slh_sessions_end`
(`bench/slh_secure_bench.c`) ends the C and Rust sessions and wipes the
checked signature buffer; it is called by

- the storage's lock and wipe (`storage_lock_hook`, storage.c), so a session
  ends with the cached keys;
- suspend (`suspend_secure_drivers_hook`, suspend_io.c);
- the idle timeout: a one-shot system timer, set again as every operation
  leaves a session open and stopped when none is; after `SLH_IDLE_MS`
  (5000 ms, 0 for none) without an operation it ends the session.

Each ending is a refusal of the next step, not counted as a fault: the
caller stopped, nothing was attacked. Nothing is ended while an operation
runs: the timer, which fires in an interrupt, leaves the session to the
running operation (which sets the timer again as it leaves); a lock or a
suspend that comes in an interrupt during an operation is ended as that
operation leaves. With no timer to be had the session ends as the
operation leaves (fails closed). A reboot or halt zeroes all of RAM
anyway. The coreapp signer (T2T1, T2B1) sees neither the lock (the
storage is the kernel's) nor a timer: its sessions end only with a new
begin, a finish or a reboot.

Not yet: re-deriving SK.seed at every step from the unlocked storage,
so that an open session holds no key at all (with the production key
derivation).

### Memory errors

The signer's session and stack live in SRAM2 on the STM32U5 worlds that
sign (T3W1 and D002 secmon, the T3B1, T3T1 and D003 kernels), and the
option bytes keep SRAM2's ECC on (SECDED per 32-bit word). The hardware
corrects one flipped bit and only flags two: nothing in the firmware
enabled RAMCFG's interrupt or NMI for SRAM2, so a two-bit laser flip in a
WOTS digit, a position or a chain value (Wagner et al.) went into the
signature unnoticed.

The flags update only while their interrupt enables are set (ST's errata,
ES0595 2.2.10 for the Safe 7's STM32U5Fx/5Gx): polling ISR alone, as the
first version did, sees nothing ([hardening](hardening.md#h5-memory-check-windows)). Each
operation of the signer (a begin, every step) is a window:
`slh_memory_begin` sets SEIE and DEIE with the RAMCFG vector disabled and
clears the flags, `slh_memory_end` reads them and restores IER, the
vector's pending bit and RAMCFG's clock; the session keeps what each window
saw, and the final check reads it and the current window into its verdict
and again into the release token. A flag refuses the signature and counts a
fault: a double error, and a corrected single one too (inside a window only
the signer and secure code run on SRAM2; its natural rate is far below one
in a window, and otherwise it is a free probe of the attacker's aim).
Nothing between the signer's operations is seen or can clear a window's
record, and nothing outlives an operation. The STM32U5 implementation is
`stm32u5/slh_memory_ecc.c`; elsewhere weak no-ops (the C signer) or the
`Platform` defaults (Rust). Not covered: T3T2 (its secmon RAM is SRAM3, ECC
off), T2T1 and T2B1 (no SRAM ECC), three or more bits in one word,
registers. The system-wide alternative, the double-error NMI made fatal in
`NMI_Handler` next to the flash ECC case, is for the platform.

### Step boundaries are a trigger

Stepped signing returns to the caller after every unit (a FORS tree or all
of FORS, a layer) with the progress count, and the caller redraws the
screen: from outside, each unit's start is marked in both passes, with
which pass and which layer it is.

- The marks do not help the same fault land on the same work twice: the
  orders inside a unit and of the FORS trees are drawn per pass.
- They do help with the end of a step: the unit's digest, verdict, copy and
  copy check run a fixed time after its start, and no shuffle moves them.
  That path must therefore withstand an exactly timed fault, which is what
  the fault simulation's glitches and pairs and the digest patterns are
  for. Hiding the boundary is not counted on: a power trace shows it too.

Options, by cost (none chosen):

- one call for the signature (`slh_sign_checked`) and progress drawn by the
  caller from elapsed time (a signature's duration is known): no boundary
  but the call's start; nothing changes in the signer;
- `SLH_STEPS_FORS_ONCE`: 1 + d marks a pass instead of k + d;
- a random pause between a unit and its release (the dummy work is a
  pattern of its own, as with the random delays).

### Tests

- The stack: `stack_scrub_unicorn.py` (any world's ELF; every operation
  with and without the scrub; fails on any byte left or a write below the
  stack section), on T3W1 secmon on every push and on every model by hand
  (the workflow input `world_emulation`).
- The cached top tree and the message: host tests (a wrong cache refused,
  a changed message refused and, with count-every-refusal, counted).
