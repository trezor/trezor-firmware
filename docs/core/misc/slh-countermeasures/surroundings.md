# Around the signer

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · [Memory check](memory-check.md) ·
[Set and hash](key-binding.md) · **Around the signer** ·
[Limits](limits.md) · [Testing](testing.md)

## In short

The signer runs inside a larger system: it keeps a cached top tree between
signatures, drives the HASH peripheral, uses a stack, keeps an open
session between steps, and is built into images of several kinds. Each of
these has a guard. None of them is one of the four fault countermeasures;
they are what remains around them.

```mermaid
flowchart TD
    subgraph A["Cached top tree"]
        A1["A wrong leaf in the cache"]:::fault --> A2["Top layer's path released only<br/>if it leads to PK.root"] --> A3["Refused"]:::guard
    end
    subgraph B["HASH peripheral"]
        B1["Another caller uses the<br/>engine mid-signature,<br/>or the engine stops"]:::fault --> B2["Busy word: re-entry refused;<br/>other users and a stuck wait<br/>stop the device"] --> B3["Stopped"]:::guard
    end
    subgraph D["Stack"]
        D1["Secrets left in the<br/>signer's stack frames"]:::fault --> D2["The whole unused stack<br/>zeroed after every operation"] --> D3["Nothing left"]:::guard
    end
    subgraph F["Open session"]
        F1["Signing flow stops:<br/>key left in the session"]:::fault --> F2["Ended on storage lock<br/>and wipe, suspend,<br/>5 s without a step"] --> F3["Wiped"]:::guard
    end
    subgraph P["Production build"]
        P1["A single-pass signature,<br/>or the benchmark interface"]:::fault --> P2["Refused at run time;<br/>does not compile"] --> P3["Not there"]:::guard
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

| guard | where |
|---|---|
| cached top tree checked against PK.root | every signer |
| HASH guard (busy word, smcall check, driver check), bounded waits | where the signer drives the HASH peripheral: T3W1 and T3T2 secmon, the T3B1 and T3T1 kernels |
| stack scrub | every signer |
| sessions ended on storage lock and wipe, suspend, and after `SLH_IDLE_MS` without a step | secmon and kernel signers; the coreapp signer (T2T1, T2B1) has none of the three |
| production signs redundantly only; no benchmark interface | production builds |

## In depth

### The cached top tree

Key generation keeps the top layer's leaves for signing (the "cached"
signatures), so signing does not rebuild the top tree. The top layer's
authentication path is copied into the signature only if it leads to
PK.root, in both passes, so a wrong cached leaf never leaves; pass 1
refuses it before anything is written.

The leaf that signs is not read from the cache but computed from the
session's key, which is what makes the same check cover the key in the
hash context: [the signing leaf](shared-values.md#the-signing-leaf).

Stepped key generation folds the leaves into PK.root in its own session as
it computes them, never from the cache read back, so a cache the caller
changes cannot choose the root.

### The HASH peripheral

While an operation of the signer runs, smcalls that would use the HASH
engine stop the device, the HASH driver stops it on any other use, and the
signer's entry refuses to re-enter (a busy word). This keeps a second user
from changing the engine's state in the middle of a digest
(`smcall_dispatch.c`, `hash_processor.c`, `bench/slh_secure_bench.c`).

Every wait for the engine is bounded (`stm32u5/slh_hash_sha2_hw.c`): a
flag not set within the bound is an engine that stopped (a clock or a
fault), and the device stops as on any fatal error instead of hanging in
the signer. It is not a refusal: the step's digests would be garbage.

### The stack scrub

After every operation the signer's entry zeroes the stack below it: the
signer's frames hold hash states, PRF outputs and chain values, some keyed
with SK.seed. In every embedded world (secmon, the kernel, the coreapp:
each on its own stack section) it zeroes the section from its start up to
the stack pointer (`clear_unused_stack`), so the scrub does not depend on
how deep a build goes; the host tests use a fixed size.
`tests/stack_scrub_unicorn.py` runs every operation in Unicorn on a
world's real stack and fails on any byte left
([testing](testing.md#other-host-and-ci-checks)).

### The open session

A stepped signature's session holds SK.seed (in its hash context; SK.prf
too), R and the first pass's unit digests in the signer's world RAM until
the next begin or finish. Nothing else in the firmware keeps a key past
the storage's lock: `storage_lock` wipes the storage's cached keys.
`slh_sessions_end` (`bench/slh_secure_bench.c`) ends the open sessions; it
is called by

- the storage's lock and wipe (`storage_lock_hook`), so a session ends
  with the cached keys;
- suspend (`suspend_secure_drivers_hook`);
- the idle timeout: a one-shot system timer, set again as every operation
  leaves a session open and stopped when none is; after `SLH_IDLE_MS`
  (5000 ms, 0 for none) without an operation it ends the session.

Each ending is a refusal of the next step. Nothing is ended while an
operation runs: a lock, a suspend or the timer that comes in an interrupt
during an operation takes effect as that operation leaves. A reboot or
halt zeroes all of RAM anyway. The coreapp signer (T2T1, T2B1) sees
neither the lock (the storage is the kernel's) nor a timer: its sessions
end only with a new begin, a finish or a reboot.

### Production builds

A production build (the firmware's `PRODUCTION=1`) signs redundantly only.
`SLH_REQUIRE_REDUNDANT` defaults to 1 there: a single-pass session is
refused at begin and the single-pass path is not built in; a build that
turns `SLH_REQUIRE_REDUNDANT` or `SLH_HAVE_REDUNDANT` off, or any of the
other countermeasures (`SLH_R_TWICE`, `SLH_R_THRICE`, `SLH_DECODE_TWICE`,
`SLH_MEMORY_CHECK`), or keeps fewer than 8 bytes of a unit's digest, does
not compile. Each closes a route one fault takes that the second pass
does not: without R's replays, one skipped Keccak permutation puts SK.prf
in the signature as R. Development builds and
the benchmark's single-pass operations may leave it off, the default
there.

The benchmark interface (`bench/slh_secure_bench.c`) is not a production
interface: it takes the key from the caller's work buffer and writes keys
back, and it checks the caller's top cache against the caller's PK.root.
A production build that includes it does not compile. A production
interface has to hold the key and PK.root in the signer's world, check the
cache against its own PK.root, expose only the schemes' entry points with
their framing, and take the message once.

### Tests

- `make production` (host): a `PRODUCTION=1` build refuses single-pass
  signing by every entry, signs redundantly, and does not compile with
  redundancy, any other countermeasure off, or the benchmark interface.
- The stack: `stack_scrub_unicorn.py`.
- The cached top tree: `top_root_test`
  ([testing](testing.md#the-fault-tests)).
