from typing import *
from buffer_types import *


# rust/src/micropython/miniscript.rs
def collect_keys(descriptor: str) -> list[tuple[int, int, int]]:
    """Parse the descriptor string and returns a list of `KeyExpr` tuples."""


# rust/src/micropython/miniscript.rs
def compile(descriptor: str, derive_fn: Callable[[int, int, int], bytes]) -> bytes:
    """Parse the descriptor string and compile into `wsh()` inner script (before hashing)."""
