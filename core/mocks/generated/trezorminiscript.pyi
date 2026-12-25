from typing import *
from buffer_types import *


# rust/src/micropython/miniscript.rs
def collect_keys(descriptor: str) -> list[tuple[int, int, int]]:
    """Parse the descriptor string and returns a list of `KeyExpr` tuples."""


# rust/src/micropython/miniscript.rs
def max_weight_to_satisfy(descriptor: str) -> int:
    """Parse the descriptor string and returns max weight to satisfy."""


# rust/src/micropython/miniscript.rs
def compile(descriptor: str, derive_cb: Callable[[int, int, int], bytes]) -> bytes:
    """
    Parse the descriptor string and compile into `wsh()` inner script (before hashing).
    `derive_cb` is called for each KeyExpr in the descriptor, derives and returns the compressed secp256k1 public key.
    """
