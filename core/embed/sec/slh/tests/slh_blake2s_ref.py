#!/usr/bin/env python3
"""SLH-BLAKE2s-128s and SLH-BLAKE2s-128f, the reference of the host tests.

Starknet L1's BLAKE2s instantiation of SLH-DSA (starkware-libs/starknet-l1,
crates/ledger_core/src/slh_blake2s.rs over slh_dsa.rs and hash.rs, commit
2ce1e4db2db7880f32a9bf4b95373f51a0bcedd0), written after that code function
by function, on hashlib's BLAKE2s. Starknet's own construction, not a FIPS
205 instantiation; upstream publishes no vectors for it, so this file is
what the two signers are compared with:

  slh_blake2s_ref.py            the vectors, as tests/data/blake2s_ref.txt
                                of rust/trezor-slh (make blake2s_ref)
  slh_blake2s_ref.py pk <seed>  the public key of a 48-byte keygen seed
                                SK.seed || SK.prf || PK.seed, for both sets

The signing interface is upstream's sign_internal: the message as given
(no context framing), opt_rand as given (PK.seed for a deterministic
signature).
"""

import hashlib
import sys

N = 16
LEN1, LEN2, W = 32, 3, 16
LEN = LEN1 + LEN2
WOTS_HASH, WOTS_PK, TREE, FORS_TREE, FORS_ROOTS, WOTS_PRF, FORS_PRF = range(7)

# name: (h, d, a, k, m)
SETS = {"128s": (63, 7, 12, 14, 30), "128f": (66, 22, 6, 33, 34)}


def ledger_hash(tag: str, data: bytes) -> bytes:
    """hash.rs: BLAKE2s-256 of the tag's length (4 bytes LE), the tag, data."""
    t = tag.encode()
    return hashlib.blake2s(len(t).to_bytes(4, "little") + t + data).digest()


def adrs_bytes(a: list[int]) -> bytes:
    """slh_blake2s.rs adrs_words: [layer, tree, type, keypair, chain or
    height, hash or index] as five little-endian words."""
    layer, tree, kind, keypair, chain, index = a
    words = (
        layer | kind << 16,
        tree & 0xFFFFFFFF,
        tree >> 32,
        keypair | chain << 16,
        index,
    )
    return b"".join(w.to_bytes(4, "little") for w in words)


def tweak(tag: str, pk_seed: bytes, a: list[int], data: bytes) -> bytes:
    return ledger_hash(tag, pk_seed + adrs_bytes(a) + data)[:N]


def prf(pk_seed: bytes, sk_seed: bytes, a: list[int]) -> bytes:
    return tweak("SLH-P/v0", pk_seed, a, sk_seed)


def f(pk_seed: bytes, a: list[int], value: bytes) -> bytes:
    return tweak("SLH-F/v0", pk_seed, a, value)


def h(pk_seed: bytes, a: list[int], left: bytes, right: bytes) -> bytes:
    return tweak("SLH-H/v0", pk_seed, a, left + right)


def t(pk_seed: bytes, a: list[int], values: bytes) -> bytes:
    return tweak("SLH-T/v0", pk_seed, a, values)


def prf_msg(sk_prf: bytes, opt_rand: bytes, msg: bytes) -> bytes:
    return ledger_hash("SLH-R/v0", sk_prf + opt_rand + msg)[:N]


def h_msg(r: bytes, pk_seed: bytes, pk_root: bytes, msg: bytes, m: int) -> bytes:
    digest = ledger_hash("SLH-D/v0", r + pk_seed + pk_root + msg)
    if m <= 32:
        return digest[:m]
    seed = r + pk_seed + digest
    out = b""
    counter = 0
    while len(out) < m:
        out += ledger_hash("SLH-M/v0", seed + counter.to_bytes(4, "big"))
        counter += 1
    return out[:m]


def base_2b(data: bytes, b: int, count: int) -> list[int]:
    bits = int.from_bytes(data, "big")
    total = 8 * len(data)
    return [(bits >> (total - b * (i + 1))) & ((1 << b) - 1) for i in range(count)]


def wots_digits(msg: bytes) -> list[int]:
    digits = base_2b(msg, 4, LEN1)
    checksum = sum(W - 1 - d for d in digits) << 4
    return digits + base_2b(checksum.to_bytes(2, "big"), 4, LEN2)


def chain(value: bytes, start: int, steps: int, pk_seed: bytes, a: list[int]) -> bytes:
    for i in range(start, start + steps):
        a[5] = i
        value = f(pk_seed, a, value)
    return value


def wots_secret(sk_seed: bytes, pk_seed: bytes, a: list[int], i: int) -> bytes:
    return prf(pk_seed, sk_seed, [a[0], a[1], WOTS_PRF, a[3], i, 0])


def wots_compress(ends: bytes, pk_seed: bytes, a: list[int]) -> bytes:
    return t(pk_seed, [a[0], a[1], WOTS_PK, a[3], 0, 0], ends)


def wots_pk_gen(sk_seed: bytes, pk_seed: bytes, a: list[int]) -> bytes:
    ends = b""
    for i in range(LEN):
        a[4] = i
        ends += chain(wots_secret(sk_seed, pk_seed, a, i), 0, W - 1, pk_seed, a)
    return wots_compress(ends, pk_seed, a)


def wots_sign(msg: bytes, sk_seed: bytes, pk_seed: bytes, a: list[int]) -> bytes:
    sig = b""
    for i, digit in enumerate(wots_digits(msg)):
        a[4] = i
        sig += chain(wots_secret(sk_seed, pk_seed, a, i), 0, digit, pk_seed, a)
    return sig


def wots_pk_from_sig(sig: bytes, msg: bytes, pk_seed: bytes, a: list[int]) -> bytes:
    ends = b""
    for i, digit in enumerate(wots_digits(msg)):
        a[4] = i
        ends += chain(sig[i * N : (i + 1) * N], digit, W - 1 - digit, pk_seed, a)
    return wots_compress(ends, pk_seed, a)


def xmss_node(sk_seed: bytes, index: int, height: int, pk_seed: bytes, a: list[int]):
    if height == 0:
        a[2:] = [WOTS_HASH, index, 0, 0]
        return wots_pk_gen(sk_seed, pk_seed, a)
    left = xmss_node(sk_seed, 2 * index, height - 1, pk_seed, a)
    right = xmss_node(sk_seed, 2 * index + 1, height - 1, pk_seed, a)
    a[2:] = [TREE, 0, height, index]
    return h(pk_seed, a, left, right)


def xmss_sign(hp: int, msg: bytes, sk_seed: bytes, leaf: int, pk_seed: bytes, a):
    a[2:] = [WOTS_HASH, leaf, 0, 0]
    sig = wots_sign(msg, sk_seed, pk_seed, a)
    for height in range(hp):
        sig += xmss_node(sk_seed, (leaf >> height) ^ 1, height, pk_seed, a)
    return sig


def climb(leaf: int, node: bytes, auth: bytes, pk_seed: bytes, a: list[int]) -> bytes:
    """The root from a node and its authentication path; a[5] is the node's
    index at a[4] (xmss_pkFromSig and fors_pkFromSig, the same loop)."""
    for height in range(len(auth) // N):
        sibling = auth[height * N : (height + 1) * N]
        a[4] = height + 1
        if (leaf >> height) % 2 == 0:
            a[5] //= 2
            node = h(pk_seed, a, node, sibling)
        else:
            a[5] = (a[5] - 1) // 2
            node = h(pk_seed, a, sibling, node)
    return node


def xmss_pk_from_sig(leaf: int, sig: bytes, msg: bytes, pk_seed: bytes, a) -> bytes:
    a[2:] = [WOTS_HASH, leaf, 0, 0]
    node = wots_pk_from_sig(sig[: LEN * N], msg, pk_seed, a)
    a[2:] = [TREE, 0, 0, leaf]
    return climb(leaf, node, sig[LEN * N :], pk_seed, a)


def layer_position(hp: int, tree: int, leaf: int, layer: int) -> tuple[int, int]:
    if layer == 0:
        return tree, leaf
    shift = hp * (layer - 1)
    return tree >> (shift + hp), (tree >> shift) & ((1 << hp) - 1)


def fors_sk_gen(sk_seed: bytes, pk_seed: bytes, a: list[int], index: int) -> bytes:
    return prf(pk_seed, sk_seed, [a[0], a[1], FORS_PRF, a[3], 0, index])


def fors_node(sk_seed: bytes, index: int, height: int, pk_seed: bytes, a) -> bytes:
    if height == 0:
        secret = fors_sk_gen(sk_seed, pk_seed, a, index)
        a[4:] = [0, index]
        return f(pk_seed, a, secret)
    left = fors_node(sk_seed, 2 * index, height - 1, pk_seed, a)
    right = fors_node(sk_seed, 2 * index + 1, height - 1, pk_seed, a)
    a[4:] = [height, index]
    return h(pk_seed, a, left, right)


def fors_sign(fa: int, k: int, md: bytes, sk_seed: bytes, pk_seed: bytes, a) -> bytes:
    sig = b""
    for tree, leaf in enumerate(base_2b(md, fa, k)):
        sig += fors_sk_gen(sk_seed, pk_seed, a, (tree << fa) + leaf)
        for height in range(fa):
            index = (tree << (fa - height)) + ((leaf >> height) ^ 1)
            sig += fors_node(sk_seed, index, height, pk_seed, a)
    return sig


def fors_pk_from_sig(fa: int, k: int, sig: bytes, md: bytes, pk_seed: bytes, a):
    roots = b""
    size = (1 + fa) * N
    for tree, leaf in enumerate(base_2b(md, fa, k)):
        part = sig[tree * size : (tree + 1) * size]
        a[4:] = [0, (tree << fa) + leaf]
        node = f(pk_seed, a, part[:N])
        roots += climb(leaf, node, part[N:], pk_seed, a)
    return t(pk_seed, [a[0], a[1], FORS_ROOTS, a[3], 0, 0], roots)


def split_digest(name: str, digest: bytes) -> tuple[bytes, int, int]:
    hh, d, fa, k, _ = SETS[name]
    hp = hh // d
    md_bytes = (k * fa + 7) // 8
    tree_bytes = (hh - hp + 7) // 8
    md = digest[:md_bytes]
    tree = int.from_bytes(digest[md_bytes : md_bytes + tree_bytes], "big")
    leaf = int.from_bytes(digest[md_bytes + tree_bytes :], "big")
    return md, tree & ((1 << (hh - hp)) - 1), leaf & ((1 << hp) - 1)


def keygen(name: str, sk_seed: bytes, pk_seed: bytes) -> bytes:
    """keygen_internal: PK.root."""
    hh, d, _, _, _ = SETS[name]
    return xmss_node(sk_seed, 0, hh // d, pk_seed, [d - 1, 0, 0, 0, 0, 0])


def sign(name, msg, sk_seed, sk_prf, pk_seed, pk_root, opt_rand) -> bytes:
    """sign_internal."""
    hh, d, fa, k, m = SETS[name]
    hp = hh // d
    r = prf_msg(sk_prf, opt_rand, msg)
    md, tree, leaf = split_digest(name, h_msg(r, pk_seed, pk_root, msg, m))
    a = [0, tree, FORS_TREE, leaf, 0, 0]
    fors = fors_sign(fa, k, md, sk_seed, pk_seed, a)
    root = fors_pk_from_sig(fa, k, fors, md, pk_seed, a)
    sig = r + fors
    for layer in range(d):
        layer_tree, layer_leaf = layer_position(hp, tree, leaf, layer)
        a = [layer, layer_tree, 0, 0, 0, 0]
        xmss = xmss_sign(hp, root, sk_seed, layer_leaf, pk_seed, a)
        sig += xmss
        root = xmss_pk_from_sig(layer_leaf, xmss, root, pk_seed, a)
    assert root == pk_root
    return sig


def verify(name, msg, sig, pk_seed, pk_root) -> bool:
    """verify_internal."""
    hh, d, fa, k, m = SETS[name]
    hp = hh // d
    fors_len = k * (1 + fa) * N
    xmss_len = (LEN + hp) * N
    if len(sig) != N + fors_len + d * xmss_len:
        return False
    r, fors, ht = sig[:N], sig[N : N + fors_len], sig[N + fors_len :]
    md, tree, leaf = split_digest(name, h_msg(r, pk_seed, pk_root, msg, m))
    a = [0, tree, FORS_TREE, leaf, 0, 0]
    node = fors_pk_from_sig(fa, k, fors, md, pk_seed, a)
    for layer in range(d):
        layer_tree, layer_leaf = layer_position(hp, tree, leaf, layer)
        a = [layer, layer_tree, 0, 0, 0, 0]
        xmss = ht[layer * xmss_len : (layer + 1) * xmss_len]
        node = xmss_pk_from_sig(layer_leaf, xmss, node, pk_seed, a)
    return node == pk_root


# The address and the fills of upstream's slh_blake2s_test.rs: layer 3, tree
# 0x00123456789abcde, key pair 0x1ff, chain or height 7, hash or index
# 0xdeadbeef. Its type there is TREE for every function; the signers choose
# PRF by the address type, so PRF is checked under both PRF types instead.
def sample(kind: int) -> list[int]:
    return [3, 0x00123456789ABCDE, kind, 0x1FF, 7, 0xDEADBEEF]


def fill(byte: int) -> bytes:
    return bytes([byte]) * N


def pattern(length: int, salt: int) -> bytes:
    return bytes((i * 31 + salt) & 0xFF for i in range(length))


# The benchmark's key and message (bench/slh_secure_bench.c: the seed
# bytes 13 i + 5, deterministic): its known answers for the family
# (bench/slh_secure_bench_vectors.h) are these.
BENCH_SEED = bytes((13 * i + 5) & 0xFF for i in range(48))
BENCH_MSG = b"SLH-DSA benchmark message"

# set, SK.seed, SK.prf, PK.seed, opt_rand (None: PK.seed), message. The
# first of each set is upstream's round-trip test (keys of 1, 2, 3 and 4, 5,
# 6, b"message", opt_rand = PK.seed); the second signs with upstream's
# PRF_msg test inputs (SK.prf 0x66.., opt_rand 0x77.., b"message"), so its R
# is that test's value; then no message, one over several blocks, and the
# benchmark's.
SIGNATURES = (
    ("128s", fill(1), fill(2), fill(3), None, b"message"),
    ("128s", fill(0x55), fill(0x66), fill(0x11), fill(0x77), b"message"),
    ("128f", fill(4), fill(5), fill(6), None, b"message"),
    ("128f", fill(0x55), fill(0x66), fill(0x11), fill(0x77), b"message"),
    ("128f", fill(4), fill(5), fill(6), fill(0x77), b""),
    ("128f", bytes(range(16)), bytes(range(16, 32)), bytes(range(32, 48)), None)
    + (pattern(300, 5),),
    ("128s", BENCH_SEED[:16], BENCH_SEED[16:32], BENCH_SEED[32:], None, BENCH_MSG),
    ("128f", BENCH_SEED[:16], BENCH_SEED[16:32], BENCH_SEED[32:], None, BENCH_MSG),
)


def vectors() -> list[str]:
    pk = fill(0x11)
    left, right = fill(0x33), fill(0x44)
    out = [
        "# slh_blake2s_ref.py: SLH-BLAKE2s (Starknet L1's BLAKE2s instantiation",
        "# of SLH-DSA) from hashlib's BLAKE2s. HASH: the functions on the",
        "# inputs of upstream's slh_blake2s_test.rs (PRF under the two PRF",
        "# address types). SIG: set, SK.seed, SK.prf, PK.seed, opt_rand, the",
        "# message, PK.root and the SHA-256 of the signature (sign_internal:",
        "# no context framing).",
        "HASH ADRS " + adrs_bytes(sample(TREE)).hex(),
        "HASH F " + f(pk, sample(TREE), fill(0x22)).hex(),
        "HASH H " + h(pk, sample(TREE), left, right).hex(),
        "HASH T " + t(pk, sample(TREE), left + right + left).hex(),
        "HASH PRF_WOTS " + prf(pk, fill(0x55), sample(WOTS_PRF)).hex(),
        "HASH PRF_FORS " + prf(pk, fill(0x55), sample(FORS_PRF)).hex(),
        "HASH PRF_MSG " + prf_msg(fill(0x66), fill(0x77), b"message").hex(),
    ]
    for name, sk_seed, sk_prf, pk_seed, opt, msg in SIGNATURES:
        opt = pk_seed if opt is None else opt
        root = keygen(name, sk_seed, pk_seed)
        sig = sign(name, msg, sk_seed, sk_prf, pk_seed, root, opt)
        assert verify(name, msg, sig, pk_seed, root)
        bad = bytearray(sig)
        bad[len(bad) // 2] ^= 1
        assert not verify(name, msg, bytes(bad), pk_seed, root)
        fields = (sk_seed, sk_prf, pk_seed, opt, msg, root)
        out.append(
            f"SIG {name} "
            + " ".join(x.hex() or "-" for x in fields)
            + " "
            + hashlib.sha256(sig).hexdigest()
        )
    return out


def main() -> None:
    if len(sys.argv) > 2 and sys.argv[1] == "pk":
        seed = bytes.fromhex(sys.argv[2])
        for name in SETS:
            root = keygen(name, seed[:N], seed[2 * N :])
            print(name, (seed[2 * N :] + root).hex())
        return
    print("\n".join(vectors()))


if __name__ == "__main__":
    main()
