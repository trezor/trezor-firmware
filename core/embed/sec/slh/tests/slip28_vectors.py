#!/usr/bin/env python3
"""SLIP 27 / SLIP 28 test vectors for the schemes this framework implements,
public keys by its key generation (slip27_keygen): SLH-DSA-SHA2-128s and
SLH-DSA-SHAKE-128s (in the SLIP 27 registry), and BIP 363 (SHRINCS), ZIP 274
(Bonsai), leanSPHINCS-160 and leanSPHINCS-128, which are not: their scheme
labels are provisional (PROVISIONAL); ZIP 274's are those of
satoshilabs/slips#2145, its 40-byte K the block numbers of #2138
(K / "0", K / "1", concatenated and truncated).

Input values as SLIP 27 derives them (SLIP 21 nodes, standard library
only); the public key PK.seed || PK.root by ./slip27_keygen; the vector
format of SLIP 27's vectors.json (description, path, scheme,
input_values, public_key_hash = SHA-256 of the public key).

A group of its own, not SLIP 27: the keys of Starknet L1 accounts
(starkware-libs/starknet-l1, docs/WALLET_KEY_DERIVATION.md), whose keygen
seed is HMAC-SHA512 under the key of one SLIP 21 node, at the label
"Starknet L1 account:<scheme>:<index>"; for its four schemes,
SLH-DSA-SHA2-128s and SLH-DSA-SHA2-128f, and SLH-BLAKE2s-128s and
SLH-BLAKE2s-128f on Starknet's own BLAKE2s instantiation (slip27_keygen
built with SLH_HAVE_128F and SLH_HASH_BLAKE2S).

Usage:

    slip28_vectors.py [--check-slip27 vectors.json ...]
        [--check-starknet-l1 wallet_key_derivation_vectors.json]
        [--markdown out.md] > slip28_vectors.json

--check-slip27 recomputes the vectors of a SLIP 27 vectors.json whose
schemes the framework implements (their public key hashes come from other
implementations) and fails on any difference; --check-starknet-l1 does the
same for starknet-l1's wallet key derivation vectors (fetch_vectors.sh),
every step from the mnemonic, the public keys of all four schemes;
--markdown writes the checks and the vectors as tables (the CI summary).
"""

import argparse
import hashlib
import hmac
import json
import subprocess
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYGEN = HERE / "slip27_keygen"

# BIP 39 seed of "all all all all all all all all all all all all", empty
# passphrase: the master secret of the SLIP 21 and SLIP 27 test vectors.
MASTER_SECRET = bytes.fromhex(
    "c76c4ac4f4e4a00d6b274d5c39c700bb4a7ddc04fbc6f78e85ca75007b5b495f"
    "74a9043eeb77bdd53aa6fc3a0e31462270316fa04b8c19114c8798706cd02ac8"
)

# The schemes: input labels (the standard's names) and lengths in bytes.
SCHEMES = {
    # SLIP 27 registry.
    "SLH-DSA-SHA2-128s": (["SK.seed", "SK.prf", "PK.seed"], [16] * 3),
    "SLH-DSA-SHAKE-128s": (["SK.seed", "SK.prf", "PK.seed"], [16] * 3),
    "SLH-DSA-SHA2-128f": (["SK.seed", "SK.prf", "PK.seed"], [16] * 3),
    "SLH-DSA-SHAKE-128f": (["SK.seed", "SK.prf", "PK.seed"], [16] * 3),
    # Starknet L1's BLAKE2s instantiation with the 128f parameters, as
    # satoshilabs/slips#2147 adds it to the registry: the same three inputs.
    "SLH-BLAKE2s-128f": (["SK.seed", "SK.prf", "PK.seed"], [16] * 3),
    # BIP 363 ("Key Generation Inputs"): the FXMSS structure (shape, depth)
    # selects the key, so it is part of the scheme label.
    "SHRINCS-UXMSS-31": (["sk_seed", "sk_prf", "pk_seed"], [16] * 3),
    "SHRINCS-BXMSS-8": (["sk_seed", "sk_prf", "pk_seed"], [16] * 3),
    # ZIP 274 ("Key generation"), as satoshilabs/slips#2145 adds it: K /
    # <block> (40 bytes: blocks "0" and "1") and S; the label names the mode.
    "ZPQ-B2SB-160-REGULAR": (["K", "S"], [40, 20]),
    "ZPQ-B2SB-160-HIGH-VOLUME": (["K", "S"], [40, 20]),
    # leanSPHINCS-160 (lean-sphincs Spec.lean, standard profile b = 10) and
    # leanSPHINCS-128 (EthLib): a 32-byte seed.
    "leanSPHINCS:160-v1": (["seed"], [32]),
    "leanSPHINCS-128": (["seed"], [32]),
}
# Not in the SLIP 27 registry (ZPQ-B2SB-160 is proposed in
# satoshilabs/slips#2145, on #2138's block numbers, SLH-BLAKE2s-128f in
# #2147): not standardized.
PROVISIONAL = {s for s in SCHEMES if not s.startswith("SLH-DSA-")}


# SLIP 21


def master_node(master_secret: bytes) -> bytes:
    return hmac.new(b"Symmetric key seed", master_secret, hashlib.sha512).digest()


def child_node(node: bytes, label: str) -> bytes:
    data = b"\x00" + label.encode("ascii")
    return hmac.new(node[:32], data, hashlib.sha512).digest()


def node_at(path: list[str]) -> bytes:
    node = master_node(MASTER_SECRET)
    for label in path:
        node = child_node(node, label)
    return node


# SLIP 27


def input_value(path: list[str], length: int) -> bytes:
    """Key(N)[0:length]; longer than a key: the keys of the block nodes
    "0", "1", ... below N, concatenated (SLIP 27, rationale 3)."""
    if length <= 32:
        return node_at(path)[32:][:length]
    blocks = (length + 31) // 32
    return b"".join(node_at(path + [str(i)])[32:] for i in range(blocks))[:length]


def input_values(path: list[str], scheme: str) -> dict[str, bytes]:
    assert path.count(scheme) == 1
    labels, lengths = SCHEMES[scheme]
    return {
        label: input_value(path + [label], length)
        for label, length in zip(labels, lengths)
    }


def keygen(requests: list[tuple[str, list[bytes]]]) -> list[bytes]:
    """The public key of each (scheme label, input values in slip27_keygen's
    order), by the framework."""
    lines = "".join(
        s + "".join(f" {v.hex()}" for v in values) + "\n" for s, values in requests
    )
    out = subprocess.run(
        [str(KEYGEN)], input=lines, capture_output=True, text=True, check=True
    ).stdout.split()
    if len(out) != len(requests) or "unsupported" in out:
        sys.exit(f"slip27_keygen: {out}")
    return [bytes.fromhex(x) for x in out]


def public_keys(requests: list[tuple[str, dict[str, bytes]]]) -> list[bytes]:
    """PK.seed || PK.root of each (scheme, input values), by the framework."""
    return keygen([(s, [v[label] for label in SCHEMES[s][0]]) for s, v in requests])


def vectors(cases: list[tuple[str, list[str], str]]) -> list[dict]:
    values = [input_values(path, scheme) for _, path, scheme in cases]
    pks = public_keys([(c[2], v) for c, v in zip(cases, values)])
    out = []
    for (desc, path, scheme), vals, pk in zip(cases, values, pks):
        v = {
            "description": desc,
            "path": path,
            "scheme": scheme,
            "input_values": {k: x.hex() for k, x in vals.items()},
            "public_key_hash": hashlib.sha256(pk).hexdigest(),
        }
        if scheme in PROVISIONAL:
            v["provisional"] = True
        out.append(v)
    return out


# SLIP 28: m / "SLIP-0028" / coin type / account / script type / scheme /
# key index (account-based) or change / address index (UTXO-based).
SHA2, SHAKE = "SLH-DSA-SHA2-128s", "SLH-DSA-SHAKE-128s"
SLIP28 = [
    (
        "UTXO-based: Bitcoin, account 0, P2MR, receiving address 0",
        ["SLIP-0028", "0", "0", "p2mr", SHA2, "0", "0"],
        SHA2,
    ),
    (
        "UTXO-based: Bitcoin, account 0, P2MR, receiving address 1",
        ["SLIP-0028", "0", "0", "p2mr", SHA2, "0", "1"],
        SHA2,
    ),
    (
        "UTXO-based: Bitcoin, account 0, P2MR, change address 0",
        ["SLIP-0028", "0", "0", "p2mr", SHA2, "1", "0"],
        SHA2,
    ),
    (
        "UTXO-based: Bitcoin, account 2, P2MR, change address 14",
        ["SLIP-0028", "0", "2", "p2mr", SHAKE, "1", "14"],
        SHAKE,
    ),
    (
        "UTXO-based: Bitcoin testnet, account 0, P2MR, receiving address 0",
        ["SLIP-0028", "1", "0", "p2mr", SHA2, "0", "0"],
        SHA2,
    ),
    (
        "Account-based: Ether, account 0, default script type, key index 0",
        ["SLIP-0028", "60", "0", "default", SHA2, "0"],
        SHA2,
    ),
    (
        "Account-based: Ether, account 0, default script type, key index 1",
        ["SLIP-0028", "60", "0", "default", SHA2, "1"],
        SHA2,
    ),
    (
        "Account-based: Ether, account 3, default script type, key index 0",
        ["SLIP-0028", "60", "3", "default", SHAKE, "0"],
        SHAKE,
    ),
    (
        "Integer labels: account 2147483648, address index 2147483648",
        ["SLIP-0028", "0", "2147483648", "p2mr", SHA2, "0", "2147483648"],
        SHA2,
    ),
]


# The schemes outside the SLIP 27 registry: SLIP 27's per-scheme path, and
# SLIP 28 paths on the chains their standards are for (Bitcoin, Zcash 133,
# Ether 60), script types "p2mr" and "default".
SHR_U, SHR_B = "SHRINCS-UXMSS-31", "SHRINCS-BXMSS-8"
BON_R, BON_H = "ZPQ-B2SB-160-REGULAR", "ZPQ-B2SB-160-HIGH-VOLUME"
LEANSPHINCS160, LEANSPHINCS128 = "leanSPHINCS:160-v1", "leanSPHINCS-128"
EXTRA = [(s, ["SLIP-9999", "0", s], s) for s in sorted(PROVISIONAL)] + [
    (
        "BIP 363: Bitcoin, account 0, P2MR, receiving address 0",
        ["SLIP-0028", "0", "0", "p2mr", SHR_U, "0", "0"],
        SHR_U,
    ),
    (
        "BIP 363: Bitcoin, account 0, P2MR, change address 3",
        ["SLIP-0028", "0", "0", "p2mr", SHR_B, "1", "3"],
        SHR_B,
    ),
    (
        "ZIP 274: Zcash, account 0, default script type, receiving address 0",
        ["SLIP-0028", "133", "0", "default", BON_R, "0", "0"],
        BON_R,
    ),
    (
        "ZIP 274: Zcash, account 1, default script type, receiving address 0",
        ["SLIP-0028", "133", "1", "default", BON_H, "0", "0"],
        BON_H,
    ),
    (
        "EIP-8141: Ether, account 0, default script type, key index 0",
        ["SLIP-0028", "60", "0", "default", LEANSPHINCS160, "0"],
        LEANSPHINCS160,
    ),
    (
        "EIP-8504: Ether, account 0, default script type, key index 0",
        ["SLIP-0028", "60", "0", "default", LEANSPHINCS128, "0"],
        LEANSPHINCS128,
    ),
]


# Starknet L1 accounts: not SLIP 27. starkware-libs/starknet-l1,
# docs/WALLET_KEY_DERIVATION.md: K is the key of the SLIP 21 node of the
# BIP 39 seed at the one label "Starknet L1 account:<scheme>:<index>"
# (decimal index), the keygen seed HMAC-SHA512(K, "<scheme> keygen")[0:48]
# = SK.seed || SK.prf || PK.seed for FIPS 205's slh_keygen_internal, the
# public key PK.seed || PK.root.
STARKNET_L1 = "Starknet L1 account"
# Its four schemes: the two FIPS 205 SHA-2 sets, and the same two sets on
# Starknet's own BLAKE2s instantiation (not FIPS 205; slip27_keygen built
# with SLH_HASH_BLAKE2S).
STARKNET_L1_SCHEMES = (
    "SLH-DSA-SHA2-128s",
    "SLH-DSA-SHA2-128f",
    "SLH-BLAKE2s-128s",
    "SLH-BLAKE2s-128f",
)
STARKNET_L1_INDICES = (0, 1, 2147483647)


def bip39_seed(mnemonic: str, passphrase: str) -> bytes:
    """BIP 39: PBKDF2-HMAC-SHA512 of the mnemonic, 2048 iterations."""
    nfkd = lambda x: unicodedata.normalize("NFKD", x).encode()  # noqa: E731
    return hashlib.pbkdf2_hmac(
        "sha512", nfkd(mnemonic), nfkd("mnemonic" + passphrase), 2048, 64
    )


def starknet_l1_derive(
    master_secret: bytes, scheme: str, index: int
) -> tuple[str, bytes, bytes]:
    """The account's SLIP 21 label, its node's key K and the keygen seed."""
    label = f"{STARKNET_L1}:{scheme}:{index}"
    k = child_node(master_node(master_secret), label)[32:]
    message = (scheme + " keygen").encode("ascii")
    return label, k, hmac.new(k, message, hashlib.sha512).digest()[:48]


def starknet_l1_vectors() -> list[dict]:
    """The group's vectors for the master secret of the SLIP 27 vectors:
    accounts of the two SHA-2 schemes, keys by the framework."""
    cases = [(s, i) for s in STARKNET_L1_SCHEMES for i in STARKNET_L1_INDICES]
    derived = [starknet_l1_derive(MASTER_SECRET, s, i) for s, i in cases]
    pks = keygen(
        [(s, [d[2][:16], d[2][16:32], d[2][32:]]) for (s, _), d in zip(cases, derived)]
    )
    return [
        {
            "group": STARKNET_L1,
            "description": f"{STARKNET_L1} {index} ({scheme})",
            "derivation": "starknet-l1 WALLET_KEY_DERIVATION, not SLIP 27",
            "path": [label],
            "scheme": scheme,
            "slip21_key": k.hex(),
            "keygen_seed": seed.hex(),
            "input_values": {
                "SK.seed": seed[:16].hex(),
                "SK.prf": seed[16:32].hex(),
                "PK.seed": seed[32:].hex(),
            },
            "public_key": pk.hex(),
            "public_key_hash": hashlib.sha256(pk).hexdigest(),
        }
        for (scheme, index), (label, k, seed), pk in zip(cases, derived, pks)
    ]


def check_starknet_l1(path: Path) -> list[tuple[str, int, str, bool, str]]:
    """The framework against starknet-l1's wallet_key_derivation_vectors.json:
    (scheme, index, passphrase, whether the BIP 39 seed, the label, K and
    the keygen seed all agree, the public key: same, DIFFERS, or not built)."""
    published = json.loads(path.read_text())
    rows = []
    for v in published:
        scheme, index = v["scheme"], v["account_index"]
        seed = bip39_seed(v["mnemonic"], v["passphrase"])
        label, k, kseed = starknet_l1_derive(seed, scheme, index)
        derived = (
            "0x" + seed.hex() == v["bip39_seed"]
            and "0x" + label.encode("ascii").hex() == v["slip21_label"]
            and "0x" + k.hex() == v["slip21_key"]
            and "0x" + kseed.hex() == v["keygen_seed"]
        )
        pk = "not built"
        if scheme in STARKNET_L1_SCHEMES:
            (got,) = keygen([(scheme, [kseed[:16], kseed[16:32], kseed[32:]])])
            pk = "same" if "0x" + got.hex() == v["public_key"] else "DIFFERS"
        print(
            f"Starknet L1 {scheme} account {index}"
            f"{' with a passphrase' if v['passphrase'] else ''}: derivation "
            f"{'ok' if derived else 'DIFFERS'}, public key {pk}",
            file=sys.stderr,
        )
        rows.append((scheme, index, v["passphrase"], derived, pk))
    # Every account of the four schemes is there: four each.
    for s in STARKNET_L1_SCHEMES:
        if sum(1 for r in rows if r[0] == s) != 4:
            sys.exit(f"{path}: not four accounts of {s}")
    return rows


def check_slip27(path: Path) -> list[tuple[str, str, bool, bool]]:
    """The framework against a SLIP 27 vectors.json, for the schemes it
    implements: (description, scheme, same input values, same key hash)."""
    published = [
        v for v in json.loads(path.read_text()) if v["scheme"] in SCHEMES
    ]
    ours = vectors([(v["description"], v["path"], v["scheme"]) for v in published])
    out = []
    for p, o in zip(published, ours):
        same_in = p["input_values"] == o["input_values"]
        same_pk = p["public_key_hash"] == o["public_key_hash"]
        print(
            f"SLIP 27 {p['description']} ({p['scheme']}): input values "
            f"{'ok' if same_in else 'DIFFER'}, public key hash "
            f"{'ok' if same_pk else 'DIFFERS'}",
            file=sys.stderr,
        )
        out.append((p["description"], p["scheme"], same_in, same_pk))
    return out


def markdown(
    checks: list[tuple[str, list]],
    vecs: list[dict],
    starknet: list[tuple[str, list]] = (),
    starknet_vecs: list[dict] = (),
) -> str:
    """The checks against SLIP 27 and the vectors, as Markdown tables; then
    the Starknet L1 group's."""
    rows = [
        "## SLIP 27 / SLIP 28 test vectors (keys by slh-suite)",
        "",
        "Input values derived as SLIP 27 specifies (SLIP 21 nodes of the "
        "master secret of the SLIP 27 vectors), public keys by this "
        "framework's key generation; the public key hash is the SHA-256 of "
        "the public key. Schemes marked provisional are not in the SLIP 27 "
        "registry: BIP 363 (SHRINCS, keys only: the stateful tree's root "
        "is part of the public key, stateful signing is not supported "
        "here), leanSPHINCS-160 and leanSPHINCS-128 with labels proposed "
        "here, and ZIP 274 (ZPQ-B2SB-160) as satoshilabs/slips#2145 "
        "proposes it.",
        "",
    ]
    if checks:
        rows += [
            "### The framework against published SLIP 27 vectors",
            "",
            "| vectors | scheme | input values | public key hash |",
            "|---|---|---|---|",
        ]
        for name, results in checks:
            for desc, scheme, same_in, same_pk in results:
                rows.append(
                    f"| {name}: {desc} | `{scheme}` | "
                    f"{'same' if same_in else '**DIFFER**'} | "
                    f"{'same' if same_pk else '**DIFFERS**'} |"
                )
        rows.append("")
    rows += [
        "### Vectors",
        "",
        "| description | path | scheme | input values | public key hash |",
        "|---|---|---|---|---|",
    ]
    for v in vecs:
        path = "m / " + " / ".join(f'"{x}"' for x in v["path"])
        scheme = f"`{v['scheme']}`" + (" (provisional)" if v.get("provisional") else "")
        values = "<br>".join(f"{k}: `{x}`" for k, x in v["input_values"].items())
        rows.append(
            f"| {v['description']} | `{path}` | {scheme} | {values} | "
            f"`{v['public_key_hash']}` |"
        )
    if starknet or starknet_vecs:
        rows += [
            "",
            "## Starknet L1 account keys (not SLIP 27)",
            "",
            "starkware-libs/starknet-l1, docs/WALLET_KEY_DERIVATION.md: K is "
            "the key of the SLIP 21 node at the one label `Starknet L1 "
            "account:<scheme>:<index>`, the keygen seed "
            '`HMAC-SHA512(K, "<scheme> keygen")[0:48]` = SK.seed, SK.prf, '
            "PK.seed, the public key PK.seed and PK.root by this framework's "
            "key generation (FIPS 205 `slh_keygen_internal`). Its four "
            "schemes: SLH-DSA-SHA2-128s and SLH-DSA-SHA2-128f, and "
            "SLH-BLAKE2s-128s and SLH-BLAKE2s-128f, the same two sets on "
            "Starknet's own BLAKE2s instantiation (not FIPS 205).",
            "",
        ]
    if starknet:
        rows += [
            "### The framework against starknet-l1's vectors",
            "",
            "| vectors | scheme | account | passphrase | mnemonic to keygen "
            "seed | public key |",
            "|---|---|--:|---|---|---|",
        ]
        for name, results in starknet:
            for scheme, index, passphrase, derived, pk in results:
                rows.append(
                    f"| {name} | `{scheme}` | {index} | "
                    f"{'`' + passphrase + '`' if passphrase else 'none'} | "
                    f"{'same' if derived else '**DIFFERS**'} | "
                    f"{'**DIFFERS**' if pk == 'DIFFERS' else pk} |"
                )
        rows.append("")
    if starknet_vecs:
        rows += [
            "### Vectors (the master secret of the SLIP 27 vectors)",
            "",
            "| account | SLIP 21 label | scheme | K | keygen seed | public key |",
            "|---|---|---|---|---|---|",
        ]
        for v in starknet_vecs:
            rows.append(
                f"| {v['description']} | `{v['path'][0]}` | `{v['scheme']}` | "
                f"`{v['slip21_key']}` | `{v['keygen_seed']}` | "
                f"`{v['public_key']}` |"
            )
    return "\n".join(rows) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="SLIP 27 / SLIP 28 test vectors")
    ap.add_argument(
        "--check-slip27", type=Path, action="append", default=[],
        help="a SLIP 27 vectors.json (repeatable)",
    )
    ap.add_argument(
        "--check-starknet-l1", type=Path, action="append", default=[],
        help="starknet-l1's wallet_key_derivation_vectors.json (repeatable)",
    )
    ap.add_argument("--markdown", type=Path, help="write the summary here")
    args = ap.parse_args()
    checks = [(p.parent.name + "/" + p.name, check_slip27(p)) for p in args.check_slip27]
    starknet = [(p.name, check_starknet_l1(p)) for p in args.check_starknet_l1]
    vecs = vectors(SLIP28 + EXTRA)
    starknet_vecs = starknet_l1_vectors()
    if args.markdown:
        args.markdown.write_text(markdown(checks, vecs, starknet, starknet_vecs))
    print(json.dumps(vecs + starknet_vecs, indent=2))
    if any(not (a and b) for _, r in checks for _, _, a, b in r):
        sys.exit("SLIP 27 vectors differ from the framework")
    if any(not d or pk == "DIFFERS" for _, r in starknet for *_, d, pk in r):
        sys.exit("Starknet L1 key derivation vectors differ from the framework")


if __name__ == "__main__":
    main()
