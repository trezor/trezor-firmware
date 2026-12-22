#!/usr/bin/env python3
"""Turn EthLib's leanSPHINCS-128 vectors (tests/cryptography/sphincs: key_gen, sign,
verify, one data.yaml per case) into lines for test_leansphincs128.c, "-" for an
empty field, "null" where the API refuses the input:

  KEYGEN <name> <seed> <public key|null>
  SIGN   <name> <seed> <message> <signature|null>
  VERIFY <name> <public key> <message> <signature> <true|false|null>

Usage: leansphincs128_vectors.py <dir> > leansphincs128_vectors.txt
"""

import sys
from pathlib import Path


def fields(path: Path) -> dict[str, str]:
    """The flat key: value pairs of a data.yaml (hex as '0x..')."""
    out = {}
    for line in path.read_text().splitlines():
        key, _, value = line.strip().partition(":")
        value = value.strip().strip("'")
        if value:
            out[key] = value[2:] if value.startswith("0x") else value
    return out


def h(x: str) -> str:
    return x if x else "-"


def main() -> None:
    root = Path(sys.argv[1])
    for kind, keys in (
        ("key_gen", ("seed",)),
        ("sign", ("seed", "message")),
        ("verify", ("public_key", "message", "signature")),
    ):
        for case in sorted((root / kind).iterdir()):
            f = fields(case / "data.yaml")
            tag = {"key_gen": "KEYGEN", "sign": "SIGN", "verify": "VERIFY"}[kind]
            print(tag, case.name, *(h(f.get(k, "")) for k in keys), f["output"])


if __name__ == "__main__":
    main()
