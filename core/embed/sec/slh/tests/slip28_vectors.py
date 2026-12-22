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

Usage:

    slip28_vectors.py [--check-slip27 vectors.json ...] [--markdown out.md]
        > slip28_vectors.json

--check-slip27 recomputes the vectors of a SLIP 27 vectors.json whose
schemes the framework implements (their public key hashes come from other
implementations) and fails on any difference; --markdown writes the checks
and the vectors as tables (the CI summary).
"""

import argparse
import hashlib
import hmac
import json
import subprocess
import sys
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
# satoshilabs/slips#2145, on #2138's block numbers): not standardized.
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


def public_keys(requests: list[tuple[str, dict[str, bytes]]]) -> list[bytes]:
    """PK.seed || PK.root of each (scheme, input values), by the framework."""
    lines = "".join(
        s + "".join(f" {v[label].hex()}" for label in SCHEMES[s][0]) + "\n"
        for s, v in requests
    )
    out = subprocess.run(
        [str(KEYGEN)], input=lines, capture_output=True, text=True, check=True
    ).stdout.split()
    if len(out) != len(requests) or "unsupported" in out:
        sys.exit(f"slip27_keygen: {out}")
    return [bytes.fromhex(x) for x in out]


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


def markdown(checks: list[tuple[str, list]], vecs: list[dict]) -> str:
    """The checks against SLIP 27 and the vectors, as Markdown tables."""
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
    return "\n".join(rows) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="SLIP 27 / SLIP 28 test vectors")
    ap.add_argument(
        "--check-slip27", type=Path, action="append", default=[],
        help="a SLIP 27 vectors.json (repeatable)",
    )
    ap.add_argument("--markdown", type=Path, help="write the summary here")
    args = ap.parse_args()
    checks = [(p.parent.name + "/" + p.name, check_slip27(p)) for p in args.check_slip27]
    vecs = vectors(SLIP28 + EXTRA)
    if args.markdown:
        args.markdown.write_text(markdown(checks, vecs))
    print(json.dumps(vecs, indent=2))
    if any(not (a and b) for _, r in checks for _, _, a, b in r):
        sys.exit("SLIP 27 vectors differ from the framework")


if __name__ == "__main__":
    main()
