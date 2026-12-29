# Hardening the comparison

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) · **Hardening the comparison** ·
[Shuffles and delays](shuffles.md) · [Counting faults](lockout.md) ·
[Around the signer](surroundings.md) · [Hardening](hardening.md) · [Gaps](gaps.md) · [Testing](testing.md)

## In short

[Recomputation](recomputation.md) only helps if the comparison of the two
passes cannot itself be skipped. An attacker who corrupts a unit can try a
second fault on the check: skip the compare, flip the flag that says
"equal", jump over the refusal or straight to the release. Each of these
has a guard, so that one more fault is never enough.

```mermaid
flowchart TD
    subgraph A["Compare skipped or flag flipped"]
        A1["Skip the compare /<br/>flip 'equal'"]:::fault --> A2["The verdict is a word<br/>built by arithmetic, checked<br/>twice against a constant<br/>read from memory"] --> A3["Refused"]:::guard
    end
    subgraph B["Verdict skipped entirely"]
        B1["Jump over<br/>the verdict"]:::fault --> B2["Infective release: the bytes<br/>were XORed with a mask that is<br/>zero only if the passes agree"] --> B3["Noise released,<br/>no secret value"]:::guard
    end
    subgraph C["Copy faulted"]
        C1["Glitch during the copy<br/>to the caller"]:::fault --> C2["Copy hashed again<br/>and compared"] --> C3["Refused"]:::guard
    end
    subgraph D["Units skipped or repeated"]
        D1["Skip a unit, repeat one,<br/>skip a step counter"]:::fault --> D2["Each pass counts its units<br/>and bytes; the final check<br/>wants each exactly once"] --> D3["Refused"]:::guard
    end
    subgraph E["Jump to the end"]
        E1["Call finish early /<br/>flip the mode to single pass"]:::fault --> E2["Release token read twice;<br/>mode kept as a word,<br/>confirmed before use"] --> E3["Refused"]:::guard
    end
    classDef fault fill:#fde2e2,stroke:#c0392b,color:#000
    classDef guard fill:#e3f4e1,stroke:#2e7d32,color:#000
```

### Cost

T3W1 secmon, small build, C / Rust; time on the Safe 7, 128s redundant
signature with all parts on (7,381 ms) and SHRINCS cached (4,880 ms):

| part | flash | time |
|---|--:|--:|
| infective release | 272 / 238 B | 1.2% (128s), 1.4% (SHRINCS) |
| copy check | 160 / 154 B | not measurable |
| unit counts and lengths in the verdict | 32 / 20 B | not measurable |
| poison before the second computation | 0 B in the default mode | none |
| verdict words, release token, dispatch words | always on | not measurable |
| all switchable parts together (`SLH_FAULT_HARDENING`) | 532 / 482 B | 1.4% (128s), 1.5% (SHRINCS) |

### What the attacker needs now

- **Skipping the comparison** takes more than one fault. The fault
  simulation tries, on the compiled signer, every single glitch (1 to 8
  instructions skipped), every register bit flip, register flood and
  instruction bit flip, and every pair of one-instruction skips, on top of
  a corrupted unit: none leaves it in the caller's buffer (C and Rust).
- **Skipping the verdict** releases noise: removing the mask needs SK.seed.
  The attacker must also skip the infection, and then the copy check, and
  then the counts.

### New avenues

- **More keyed hashing of SK.seed.** The infection runs two HMACs keyed with
  SK.seed per 32 bytes of each unit. Each is another place where a power
  measurement sees SK.seed being used.
- None from the words, counts or token: they add no data that leaves.

## In depth

### Verdict words

A difference between the passes changes the verdict word arithmetically,
never through a branch: `agree_word` ORs the digests' byte differences,
adds a term that is nonzero unless the loop ran to its end, and returns
`OK_WORD` plus that times an odd constant; the byte counts and unit counts
are added on top. The word is checked twice: the second check, and the copy check,
compare against `OK_WORD` read from memory, not against a register the first
check left. Fault simulation found the compiled C comparing the second
check with the first one's register, so one skip of the infection plus one
more skip (or one 5-instruction glitch) released a corrupted unit; and Rust
code with `black_box(OK_WORD)` doing the same. Both now load the constant
from memory (`ok_word()`; in Rust `*black_box(&place)`, which forces a real
load, where `black_box(value)` does not after a comparison on that value).

### Infective release

Before release, `infect()` (`slh_steps.c`) XORs the unit's bytes with a
mask from both passes' digests x and y:

```
buf ^= K(x) ^ K(y),  K(d) = HMAC-SHA256(SK.seed, nonce || d || block#), per 32-byte block
```

Equal digests give a zero mask and the bytes leave unchanged; different
digests give a pseudorandom mask that nobody without SK.seed can remove. It
is arithmetic, not a branch, so skipping a check does not bypass it. The
nonce is fresh per signature (hardware RNG), because deterministic
infection was broken (Lomné, Roche, Thillard 2012; Battistello, Giraud
2013); the scheme follows Gierlichs, Schmidt, Tunstall (2012). It costs 32
B of RAM and 1.2-1.4% of a redundant signature (128s 7,381 → 7,292 ms
without it). Without it the copy check still stops a skipped verdict in the
host tests; infection is what holds when that check is skipped too.

### Copy check

After the unit is copied to the caller's buffer, the copy is hashed again
and compared with pass 1's digest (with its own pattern and byte count, see
[digests that cannot be skipped](recomputation.md#digests-that-cannot-be-skipped)).
A fault during the copy, or a released copy changed afterwards, is refused.

### Unit counts

Each pass counts its units and the bytes it wrote; the final check wants
every unit exactly once and the signature's length reached, and adds the
counts to its verdict word. A skipped unit, a repeated one or a skipped
step counter leaves a count that does not match.

### Poison

Before the second computation, the buffers it writes are filled with a
fixed byte, so a skipped second computation leaves no copy of pass 1's
bytes. It applies to the signature-recomputation and per-step modes; the
default per-unit mode releases nothing from pass 1 and needs none (0 B).

### Release token and dispatch words

- `slh_sign_finish` releases only with the token the final check sets, read
  twice: jumping straight to finish releases nothing.
- The session's mode and parameter pointer are kept as words and checked
  each step. A unit takes the unchecked single-pass path only in a session
  confirmed single-pass (`single_confirmed`: the mode and flag read again,
  the constant from memory). Fault simulation found the first version
  sending everything but a redundant session down the unchecked path, so
  one skipped load of `mode_w` released a pass-2 unit unchecked; and the
  Rust version comparing the constant with itself after the optimizer
  folded the read.

### Production signs redundantly

`SLH_REQUIRE_REDUNDANT` refuses single-pass signing. Production builds
sign redundantly only (BIP 363): with the firmware's `PRODUCTION=1` it
defaults to on, and a production build that turns it or
`SLH_HAVE_REDUNDANT` off does not compile (`#error`). The Rust signer
follows: sec's `production` feature turns on trezor-slh's `production`,
which turns `require-redundant` on and stops a build with it or `redundant`
off (`compile_error!`). Development builds may leave it off; the benchmark
build does, as it times single passes too. It also removes the
single-pass code: 120 B (C) and 322 B (Rust) less. Checked by `make
production`, `make production_rust` and switches.sh's `production`.

### Switches

`SLH_FAULT_HARDENING` (on) turns on the parts that have a switch:
`SLH_HARDEN_INFECT`, `SLH_HARDEN_COPY`, `SLH_HARDEN_COUNTS`,
`SLH_HARDEN_POISON`, `SLH_HARDEN_LOCKOUT` (see [Counting faults](lockout.md));
the verdict word read twice, the release token and the dispatch words are
always on. Rust: the features `harden-infect`, `harden-copy`,
`harden-counts`, `harden-poison`, `harden-lockout`.

### Tests

- Host tests: the verdict forced, the second computation skipped, the
  infection skipped, a copy changed after it was made (hook 8); each guard
  disabled makes its test fail.
- Fault simulation on the compiled signer (`fisim`, both signers, gated):
  single glitches, flips, floods and pairs of skips on a pass-2 release
  step with a corrupted unit; plus a deterministic sweep of every glitch of
  1-8 instructions at every address of the step (`glitch_sweep.py`). See
  [Testing](testing.md).
- The removal check (`mutate.py`): each of these guards removed in turn
  must make a test fail, or be explained in `tests/mutants_allow.txt`.
