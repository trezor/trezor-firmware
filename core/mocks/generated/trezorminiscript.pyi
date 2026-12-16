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
PolicyNode = tuple[str, int] | tuple[str, int, tuple["PolicyNode", ...]]


# rust/src/micropython/miniscript.rs
def lift(descriptor: str) -> PolicyNode:
    """
    Parse the descriptor string and lift it into a semantic policy tree of nested tuples:
    `("pk", key_index)`, `("after", n)`, `("older", n)` or `("thresh", k, (child, ...))`.
    """
