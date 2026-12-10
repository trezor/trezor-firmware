from typing import *
from buffer_types import *


# rust/src/micropython/miniscript.rs
def collect_keys(descriptor: str) -> list[tuple[int, int, int]]:
    """Parse the descriptor string and returns a list of `KeyExpr` tuples."""


# rust/src/micropython/miniscript.rs
def compile(descriptor: str, derive_cb: Callable[[int, int, int], bytes]) -> bytes:
    """
    Parse the descriptor string and compile into `wsh()` inner script (before hashing).
    `derive_cb` is called for each KeyExpr in the descriptor, derives and returns the compressed secp256k1 public key.
    """


# rust/src/micropython/miniscript.rs
def lift(descriptor: str) -> str:
    """
    Parse the descriptor string and return its semantic policy, e.g.
    `or(pk(@0/<0;1>/*),and(pk(@1/<0;1>/*),older(52596)))`: `wsh()` and
    the miniscript wrappers are dropped and fragments are reduced to
    `pk`, `and`, `or`, `thresh`, `older` and `after`.
    """
