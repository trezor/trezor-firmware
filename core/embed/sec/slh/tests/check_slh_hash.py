#!/usr/bin/env python3
"""Compare test_slh_hash output with hashlib / pycryptodome references."""

import hashlib
import sys

from Crypto.Hash import keccak


def adrs(
    layout: str,
    layer: int = 3,
    tree: int = 0x0102030405060708,
    typ: int = 3,
    words: tuple[int, int, int] = (7, 9, 0x1234),
) -> bytes:
    if layout == "packed":
        # Starknet L1's BLAKE2s: five little-endian words.
        return b"".join(
            x.to_bytes(4, "little")
            for x in (
                layer | typ << 16,
                tree & 0xFFFFFFFF,
                tree >> 32,
                words[0] | words[1] << 16,
                words[2],
            )
        )
    w = b"".join(x.to_bytes(4, "big") for x in words)
    if layout == "full":
        return (
            layer.to_bytes(4, "big")
            + tree.to_bytes(12, "big")
            + typ.to_bytes(4, "big")
            + w
        )
    return bytes([layer]) + tree.to_bytes(8, "big") + bytes([typ]) + w


def k256(data: bytes) -> bytes:
    return keccak.new(digest_bits=256, data=data).digest()


LAYOUT = {
    "sha2": "c",
    "shake": "full",
    "shake128": "full",
    "keccak": "full",
    "keccak-c": "c",
    "blake2": "c",
    "blake2s": "packed",
}
# Other implementations of the same constructions.
SAME = {"sha2-opt": "sha2", "sha2-small": "sha2", "sha2-hw-reseed": "sha2"}


def thash(name: str, pk: bytes, a: bytes, msg: bytes, n: int, t: bool = False) -> bytes:
    if name == "sha2":
        return hashlib.sha256(pk.ljust(64, b"\0") + a + msg).digest()[:n]
    if name == "shake":
        return hashlib.shake_256(pk + a + msg).digest(n)
    if name == "shake128":
        return hashlib.shake_128(pk + a + msg).digest(n)
    if name in ("keccak", "keccak-c"):
        return k256(pk + a + msg)[:n]
    if name == "blake2":
        if t:
            return hashlib.blake2b(pk.ljust(128, b"\0") + a + msg).digest()[:n]
        return hashlib.blake2s(pk.ljust(64, b"\0") + a + msg).digest()[:n]
    if name == "blake2s":
        # Starknet L1's BLAKE2s instantiation (starknet-l1 slh_blake2s.rs):
        # BLAKE2s-256 of 08 00 00 00 || tag || PK.seed || ADRS || M, the tag
        # by function: T_l, PRF (the address types WOTS_PRF 5 and FORS_PRF
        # 6), F (n bytes) or H (2n bytes).
        typ = int.from_bytes(a[2:4], "little")
        function = "T" if t else "P" if typ in (5, 6) else "F" if len(msg) <= n else "H"
        frame = (8).to_bytes(4, "little") + f"SLH-{function}/v0".encode()
        return hashlib.blake2s(frame + pk + a + msg).digest()[:n]
    raise ValueError(name)


def chain(name, pk, n, value, layer, tree, keypair, ch, start, steps):
    for i in range(start, start + steps):
        a = adrs(LAYOUT[name], layer, tree, 0, (keypair, ch, i))
        value = thash(name, pk, a, value, n)
    return value


def wots_leaf(name, pk, sk, n, layer, tree, keypair):
    length, w = (35, 16) if n == 16 else (53, 8)
    ends = b""
    for i in range(length):
        sk_i = thash(
            name, pk, adrs(LAYOUT[name], layer, tree, 5, (keypair, i, 0)), sk, n
        )
        ends += chain(name, pk, n, sk_i, layer, tree, keypair, i, 0, w - 1)
    a = adrs(LAYOUT[name], layer, tree, 1, (keypair, 0, 0))
    return thash(name, pk, a, ends, n, t=True)


def reference(name: str, n: int, kind: str) -> bytes:
    name = SAME.get(name, name)
    pk = bytes(range(n))
    sk = bytes(0x80 + i for i in range(n))
    data = bytes((7 * i + 1) & 0xFF for i in range(53 * n))
    a = adrs(LAYOUT[name])
    if kind == "CHAIN":
        return chain(name, pk, n, data[:n], 2, 0x1122334455667788, 5, 6, 3, 15)
    if kind == "LEAF":
        return wots_leaf(name, pk, sk, n, 4, 0x0A0B0C0D0E, 77)
    msg = {"F": data[:n], "H": data[: 2 * n], "PRF": sk, "T35": data[: 35 * n]}[kind]
    return thash(name, pk, a, msg, n, t=kind == "T35")


def main() -> None:
    failed = 0
    checked = 0
    for line in sys.stdin:
        parts = line.split()
        if (
            parts[0] in ("sizeof", "busstats", "kat")
            or "leaf" in parts
            or "FAIL" in parts
        ):
            print(line.strip())
            failed += "MISMATCH" in parts or "FAIL" in parts
            continue
        name, n, kind, got = parts[0], int(parts[1]), parts[2], parts[3]
        want = reference(name, n, kind).hex()
        checked += 1
        if got != want:
            failed += 1
            print(f"FAIL {name} n={n} {kind}: got {got} want {want}")
    print(f"{checked - failed}/{checked} vectors match")
    sys.exit(1 if failed or not checked else 0)


if __name__ == "__main__":
    main()
