# Memory check

[Overview](index.md) · [Attacks](attacks.md) · [Recomputation](recomputation.md) ·
[Shared values](shared-values.md) · **Memory check** ·
[Set and hash](key-binding.md) · [Around the signer](surroundings.md) ·
[Limits](limits.md) · [Testing](testing.md)

## In short

A bit flipped in a value that sits in RAM (a laser shot, Wagner et al.) is
read by whichever pass comes next, and by both passes if the value is kept
for the whole signature. The STM32U5's SRAM2 has ECC: it corrects one
flipped bit in a word and flags two. The signer reads those flags over
every operation of a signature and refuses on any of them
(`SLH_MEMORY_CHECK`, on by default).

| | |
|---|---|
| a window | `slh_sign_begin` and every `slh_sign_step`, each on its own |
| a flag at the window's end | the operation fails: begin returns false, a step returns -1; the signature buffer and the session are zeroed |
| which flags | a double error, and a corrected single one too |
| where it acts | where the signer's session and stack are in SRAM2 on the STM32U5: T3W1 and D002 secmon, the T3B1, T3T1 and D003 kernels |
| elsewhere | weak no-ops: no check |

## In depth

### Windows

`slh_memory_begin` opens a window and `slh_memory_end` closes it and
returns what it saw; both are weak no-ops unless the platform provides
them. An operation that sees a flag refuses there, so what it computed,
wrote or kept is never used. Nothing between the signer's operations is
seen: an operation refuses on what its own window saw.

A corrected single error refuses as well: inside a window only the signer
and secure code run on SRAM2, so its natural rate is far below one in a
window.

Key generation and verification have no window.

### On the STM32U5

`stm32u5/slh_memory_ecc.c`. The signer's session and stack live in SRAM2
in each world that signs there, and the option bytes keep SRAM2's ECC on
(SECDED per 32-bit word). The hardware corrects a single flipped bit and
only flags a double one; nothing else in the firmware reads the flags.

The flags update only while their interrupt enables are set (ST's errata
sheets: "SRAM ECC error flags and addresses are updated only if interrupt
is enabled", ES0595 2.2.10 for the Safe 7's STM32U5Fx/5Gx). With IER at
its reset value they never rise, and a check that only polls ISR sees
nothing. So a window sets SEIE and DEIE with the RAMCFG vector disabled
in the NVIC and clears the flags when it opens, and when it closes reads
the flags and puts back IER, the vector's pending bit and RAMCFG's clock
as it found them. The interrupt is never taken.

### Not covered

- T3T2: its secmon RAM is SRAM3, ECC off.
- T2T1 and T2B1: the STM32F4 has no SRAM ECC.
- Three or more flipped bits in one word, and registers.
- The windows have not been run on a device here: the host test raises
  simulated flags ([testing](testing.md#not-tested-here)). A window whose
  enables did not take effect would read no flags.

### Tests

`./test_slh_sign fault`, `memory_window_test`: a flag raised in any one
window of a redundant signature (begin, each step of either pass) refuses
it there and leaves the buffer zeroed; flags raised between the
operations change nothing; no window is left open.
