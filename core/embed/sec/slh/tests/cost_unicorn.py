#!/usr/bin/env python3
"""What one redundant signature costs, counted in Unicorn on the image itself:
the secure benchmark's entry (slh_bench_local) in the world's ELF, as
stack_scrub_unicorn.py runs it (the same machine: the HASH peripheral's
engine model, the RNG stand-in). For each variant:params, keygen (not
counted), then one redundant signature in steps with the top tree cached
(SIGN_BEGIN | REDUNDANT, the steps, SIGN_FINISH: the device benchmark's
sign-cached-redundant-progress without the progress bar, which is the
caller's).

  cost_unicorn.py <secmon.elf> <variant>:<params> [...] [--seeds N] [--json FILE]
                                          (make cost_unicorn ELF=... COST_ARGS=...)

--seeds N signs N times, each with its own RNG stand-in seed, and gives the
mean, fewest and most: what the RNG decides (random delays: a few draws a
unit, so one signature is no estimate of their cost) needs several.

Counted:
  instructions   every instruction the signer runs, by basic block (each
                 block's length decoded once from its Thumb-2 halfwords)
  HASH words     words written to the HASH peripheral's DIN
  HASH blocks    SHA-256 blocks the engine compresses (from the bytes of each
                 digest and its padding)
  digests        DCALs

The engine model is always ready, so the time the device waits for the
engine is not in the instruction count: HASH blocks give it (about 66 cycles
a block on the STM32U5). Instructions are not cycles either (flash wait
states, multi-cycle loads); docs/core/misc/slh-countermeasures/cost.md
relates the counts to the device's times.

Variants and sets as core/src/apps/benchmark/slh.py numbers them: the C
signer on the HASH peripheral 3, BLAKE2 4, Keccak-256 over ADRS 6, over
ADRSc 7; the Rust signer 11, 9, 12, 10. Sets: 128s 0, SHRINCS 1, Bonsai 2,
leanSPHINCS-128 3, leanSPHINCS-160 4.
"""

import json
import sys
import time
from pathlib import Path

from unicorn import UC_HOOK_BLOCK

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I: not on the path
from stack_scrub_unicorn import (  # noqa: E402
    OPS,
    REDUNDANT,
    WORK,
    WORK_SIZE,
    Machine,
    option,
)


class Counting(Machine):
    def __init__(self, path):
        self.counting = False  # before the machine's init, which may write
        super().__init__(path)
        self.insns = self.words_in = self.blocks = self.digests = 0
        self.lens = {}
        self.uc.hook_add(UC_HOOK_BLOCK, self.on_block)

    def on_block(self, uc, addr, size, _):
        if not self.counting:
            return
        n = self.lens.get((addr, size))
        if n is None:
            code = bytes(uc.mem_read(addr, size))
            n, i = 0, 0
            while i < size:
                hw = code[i] | code[i + 1] << 8
                i += 4 if hw >> 11 in (0b11101, 0b11110, 0b11111) else 2
                n += 1
            self.lens[(addr, size)] = n
        self.insns += n

    def on_write(self, uc, access, addr, size, value, user):
        off = addr - 0x520C0400
        if self.counting:
            if off == 0x04:
                self.words_in += 1
            elif off == 0x08 and value & 0x100:
                self.digests += 1
                nblw = value & 0x1F
                n = len(self.buf) - (0 if nblw == 0 else 4 - nblw // 8)
                self.blocks += (n + 9 + 63) // 64
        super().on_write(uc, access, addr, size, value, user)


def count(m, variant, params, seed=0):
    """One redundant signature in steps after keygen, the RNG stand-in seeded
    with seed (0: the machine's own): the counts, or None where the build
    has no such variant or set."""
    wb = m.run_once((OPS["WORK_BYTES"], variant, params, 0, 0), scrub=True)[0]
    if not 0 < wb <= WORK_SIZE:
        return None
    if m.run_once((OPS["KEYGEN"], variant, params, WORK, wb), scrub=True)[0] != 1:
        return {"ok": False}
    if seed:
        m.rng = (0x12345678 ^ seed * 0x9E3779B9) & 0xFFFFFFFF or 1
    m.insns = m.words_in = m.blocks = m.digests = 0
    m.counting = True
    total = m.run_once(
        (OPS["SIGN_BEGIN"] | REDUNDANT, variant, params, WORK, wb), scrub=True
    )[0]
    steps = 0
    for _ in range(400):
        r = m.run_once((OPS["SIGN_STEP"], variant, params, WORK, wb), scrub=True)[0]
        steps += 1
        if r == 0 or r >= total:
            break
    ok = m.run_once((OPS["SIGN_FINISH"], variant, params, WORK, wb), scrub=True)[0]
    m.counting = False
    return {
        "ok": ok == 1,
        "steps": steps,
        "insns": m.insns,
        "hash_words": m.words_in,
        "hash_blocks": m.blocks,
        "digests": m.digests,
    }


KEYS = ("insns", "hash_words", "hash_blocks", "digests")


def main():
    argv = sys.argv[1:]
    out = option(argv, "--json", None)
    seeds = int(option(argv, "--seeds", "1"))
    m = Counting(argv[0])
    res, failed = {}, False
    for a in argv[1:]:
        v, p = (int(x) for x in a.split(":"))
        t = time.time()
        runs = []
        for i in range(seeds):
            r = count(m, v, p, seed=i if seeds > 1 else 0)
            if r is None or not r["ok"]:
                break
            runs.append(r)
        if r is None:
            print(f"variant {v:2d} params {p}: not in this build", flush=True)
            continue
        if not r["ok"]:
            res[a] = r
            failed = True
            print(f"variant {v:2d} params {p}: FAILED", flush=True)
            continue
        r = dict(runs[0])
        for k in KEYS:
            vals = [x[k] for x in runs]
            r[k] = sum(vals) / len(vals)
            r[k + "_min"], r[k + "_max"] = min(vals), max(vals)
        r["seeds"] = len(runs)
        res[a] = r
        spread = (
            f" (fewest {r['insns_min']:,}, most {r['insns_max']:,} over {seeds})"
            if seeds > 1
            else ""
        )
        print(
            f"variant {v:2d} params {p}: {r['insns']:,.0f} instructions{spread}, "
            f"{r['hash_blocks']:,.0f} HASH blocks ({r['digests']:,.0f} digests, "
            f"{r['hash_words']:,.0f} words), {r['steps']} steps "
            f"({time.time() - t:.0f} s)",
            flush=True,
        )
    if out:
        with open(out, "w") as f:
            json.dump(res, f, indent=1)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
