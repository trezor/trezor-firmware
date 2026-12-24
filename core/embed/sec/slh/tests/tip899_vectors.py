#!/usr/bin/env python3
"""TRON TIP-899 test vectors (https://github.com/tronprotocol/tips/issues/899)
for SLH-DSA-SHA2-128s, the parameter set TIP-899 gives to transactions and
TVM verification: the set a wallet signs with (SLH-DSA-SHA2-128f is for
Super Representative block production and relay handshakes, not wallets).

Per vector: the 48-byte keygen seed (SK.seed || SK.prf || PK.seed), the
64-byte private key (SK.seed || SK.prf || PK.seed || PK.root, TRON's
private-key format), the 32-byte public key (PK.seed || PK.root), the TRON
address (0x41 || Keccak-256(public key)[12..32], and its Base58Check "T"
form), the message (a 32-byte signing target such as SHA-256 of a
transaction's raw data) and its signature: pure FIPS 205 with an empty
context, deterministic (opt_rand = PK.seed), as TIP-899 specifies.

Keys and signatures by ./tip899_sign (the framework's redundant signer,
checked byte for byte against the vendored sphincsplus reference and
verified); addresses here, with pycryptodome's Keccak-256. Checked against
java-tron's own test (PR 7150, SLHDSATest: NIST ACVP SLH-DSA keyGen tcId 1).

Usage: tip899_vectors.py [--sign ./tip899_sign] [--markdown out.md]
         [--lines out.txt] > tip899_vectors.json

--lines writes the input of Tip899Check.java, which CI runs against
BouncyCastle as java-tron calls it (TRON's own implementation).
"""

import argparse
import hashlib
import json
import subprocess
import sys

from Crypto.Hash import keccak

SCHEME = "SLH_DSA_SHA2_128S"  # PQScheme 3
TIP = "https://github.com/tronprotocol/tips/issues/899"

# java-tron PR 7150 (SLHDSATest.nistKeyGenVectorAndRegistryRoundTrip): NIST
# ACVP-Server SLH-DSA-keyGen-FIPS205 tcId 1, the seed and the public key.
ACVP_SEED = bytes.fromhex(
    "1010A04FBDBBE331EF54E52B4E58BCB00A7334AC5998AF386CD155D989D6246C"
    "50DB57E8F03F02B7C670E4611F07C8CF"
)
ACVP_PK = bytes.fromhex(
    "50DB57E8F03F02B7C670E4611F07C8CF3C91E93CD3E8586312337465D64B2056"
)
# A second key: the first 48 bytes of SHA-512 of a label.
SEED_2 = hashlib.sha512(b"TIP-899 SLH-DSA-SHA2-128s test key").digest()[:48]
# Signing targets (TIP-899 section 4: txid = SHA-256(Transaction.raw)).
TXID = hashlib.sha256(b"TIP-899 example transaction raw data").digest()

VECTORS = [
    ("NIST ACVP keyGen tcId 1 (java-tron's test), empty message", ACVP_SEED, b""),
    ("NIST ACVP keyGen tcId 1, 32 zero bytes", ACVP_SEED, bytes(32)),
    ("NIST ACVP keyGen tcId 1, a transaction id", ACVP_SEED, TXID),
    ("second key, a transaction id", SEED_2, TXID),
]

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58check(payload: bytes) -> str:
    data = payload + hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + out


def tron_address(public_key: bytes) -> bytes:
    k = keccak.new(digest_bits=256)
    k.update(public_key)
    return b"\x41" + k.digest()[12:]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sign", default="./tip899_sign")
    ap.add_argument("--markdown")
    # For Tip899Check.java (CI: BouncyCastle, java-tron's implementation):
    # seed, message, private key, public key, signature per line.
    ap.add_argument("--lines")
    args = ap.parse_args()

    lines = "".join(f"{seed.hex()} {msg.hex()}\n" for _, seed, msg in VECTORS)
    res = subprocess.run(
        [args.sign], input=lines, capture_output=True, text=True, check=True
    )
    out = []
    for (desc, seed, msg), row in zip(VECTORS, res.stdout.split("\n")):
        pk_hex, sig_hex = row.split()
        pk, sig = bytes.fromhex(pk_hex), bytes.fromhex(sig_hex)
        addr = tron_address(pk)
        out.append(
            {
                "description": desc,
                "scheme": SCHEME,
                "seed": seed.hex(),
                "private_key": (seed[:32] + pk).hex(),
                "public_key": pk.hex(),
                "address_hex": addr.hex(),
                "address": base58check(addr),
                "message": msg.hex(),
                "signature_sha256": hashlib.sha256(sig).hexdigest(),
                "signature": sig.hex(),
            }
        )

    checks = [
        (
            "public key of NIST ACVP keyGen tcId 1 (java-tron's SLHDSATest)",
            bytes.fromhex(out[0]["public_key"]) == ACVP_PK,
        ),
        (
            "every signature 7,856 bytes",
            all(len(v["signature"]) == 2 * 7856 for v in out),
        ),
        (
            "every address a 34-character T address",
            all(v["address"].startswith("T") and len(v["address"]) == 34 for v in out),
        ),
    ]
    json.dump({"tip": TIP, "scheme": SCHEME, "vectors": out}, sys.stdout, indent=2)
    print()
    if args.lines:
        with open(args.lines, "w") as f:
            for v in out:
                f.write(
                    " ".join(
                        v[k]
                        for k in (
                            "seed",
                            "message",
                            "private_key",
                            "public_key",
                            "signature",
                        )
                    )
                    + "\n"
                )
    if args.markdown:
        with open(args.markdown, "w") as f:
            f.write(
                "## TRON TIP-899 test vectors: SLH-DSA-SHA2-128s (transactions)\n\n"
            )
            f.write(
                f"[TIP-899]({TIP}): pure FIPS 205, empty context, deterministic "
                "(`opt_rand = PK.seed`); address `0x41 ‖ Keccak-256(public key)[12..32]`. "
                "Signatures by the framework's redundant signer, equal byte for byte to "
                "the vendored sphincsplus reference and verified.\n\n"
            )
            f.write("| check | result |\n|---|---|\n")
            for name, ok in checks:
                f.write(f"| {name} | {'ok' if ok else '**FAILED**'} |\n")
            f.write(
                "\n| vector | public key | address | message | SHA-256 of the signature |\n"
                "|---|---|---|---|---|\n"
            )
            for v in out:
                f.write(
                    f"| {v['description']} | `{v['public_key']}` | `{v['address']}` | "
                    f"`{v['message'] or '(empty)'}` | `{v['signature_sha256']}` |\n"
                )
    for name, ok in checks:
        if not ok:
            print(f"FAILED: {name}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
