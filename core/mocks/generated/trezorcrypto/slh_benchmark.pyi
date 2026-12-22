from typing import *
from buffer_types import *


# upymod/modtrezorcrypto/modtrezorcrypto-slh_benchmark.h
def work_bytes(variant: int, params: int, flags: int = 0) -> int:
    """Size of the work buffer run() needs for this hash backend and
    parameter set, or 0 if the backend is not built on this device (the
    HASH peripheral backends exist only on STM32U5); flags as run()'s."""


# upymod/modtrezorcrypto/modtrezorcrypto-slh_benchmark.h
def features(variant: int, params: int, flags: int = 0) -> int:
    """What the world running this backend and parameter set is built
    with: 1 verify, 2 redundant computation, 8 steps, 0x20 redundant
    computation per step."""


# upymod/modtrezorcrypto/modtrezorcrypto-slh_benchmark.h
def where(variant: int, params: int, flags: int) -> int:
    """Which world runs this backend and parameter set: 1 kernel,
    2 secmon, 3 emulator, 4 the coreapp, 0 none."""


# upymod/modtrezorcrypto/modtrezorcrypto-slh_benchmark.h
def run(op: int, variant: int, params: int, work: bytearray | None) -> bool:
    """One SLH-DSA operation in the secure world, on the key, top-tree
    cache and signature kept in work: 1 hash known answers, 2 keygen,
    3 sign with the top tree cached, 4 sign rebuilding every tree,
    5 verify, 6 key and signature against known answers, 8 official
    vectors (NIST ACVP, SHRINCS BIP)."""


# upymod/modtrezorcrypto/modtrezorcrypto-slh_benchmark.h
def run_value(op: int, variant: int, params: int, work: bytearray) -> int:
    """An operation whose result is a number: 12 begin a stepped
    signature (returns the total progress), 13 its next step (the
    progress done), 14 finish it (1 if complete); 17 to 19 the same for
    a stepped key generation; 0 on failure. 21: why the last operation
    of a Rust variant failed (sec/slh_rust.h), 0 none."""


# upymod/modtrezorcrypto/modtrezorcrypto-slh_benchmark.h
def stash(value: str | None) -> str | None:
    """Keep value (at most 95 bytes) for a later session; return the value
    kept before. A benchmark run with the USB stack stopped leaves its
    result here for the host to read after reconnecting."""
