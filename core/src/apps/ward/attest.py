
# The empty-tree stand-in inside fixed-width preimages: sha256(0x02), domain-separated from the
# leaf (0x00), internal (0x01) and value (0x03) tags. A unit test asserts the value.
EMPTY_ROOT = (
    b"\xdb\xc1\xb4\xc9\x00\xff\xe4\x8d\x57\x5b\x5d\xa5\xc6\x38\x04\x01"
    b"\x25\xf6\x5d\xb0\xfe\x3e\x24\x49\x4b\x76\xea\x98\x64\x57\xd9\x86"
)


def root_or_empty(root: bytes | None) -> bytes:
    """A root in its preimage form: itself, or the empty-tree stand-in."""
    return root if root is not None else EMPTY_ROOT


def same_root(a: "bytes | None", b: "bytes | None") -> bool:
    """Equal as trees: `None` and EMPTY_ROOT both mean the empty tree."""
    return root_or_empty(a) == root_or_empty(b)


def app_root(root: "bytes | None") -> "bytes | None":
    """A root in app form: the empty tree as None."""
    return None if root == EMPTY_ROOT else root
