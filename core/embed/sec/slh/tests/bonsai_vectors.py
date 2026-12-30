#!/usr/bin/env python3
"""Turn the ZIP 274 reference vectors (valargroup/bonsai vectors/kat.json)
into lines for the signer's tests (rust/trezor-slh/tests/official.rs), "-"
for an empty field:

  PARAM  <parameter block> <its BLAKE2b>
  KEY    <name> <mode 0|1> <secret> <S> <SK.seed> <SK.prf> <public key>
  SIGN   <name> <mode> <secret> <S> <message> <context> <signature>
  VERIFY <name> <0|1> <public key> <message> <context> <signature>

Usage: bonsai_vectors.py kat.json > bonsai_kat.txt
"""

import json
import sys

MODES = {"regular": 0, "custody": 1}


def h(x: str) -> str:
    return x if x else "-"


def main() -> None:
    kat = json.load(open(sys.argv[1]))
    print("PARAM", kat["parameter_block"], kat["parameter_block_blake2b"])
    for c in kat["cases"]:
        name = c["name"]
        if "secret" in c:
            mode = MODES[c["mode"]]
            print(
                "KEY",
                name,
                mode,
                c["secret"],
                c["pk_seed"],
                c["derived_sk_seed"],
                c["derived_sk_prf"],
                c["public_key"],
            )
            print(
                "SIGN",
                name,
                mode,
                c["secret"],
                c["pk_seed"],
                h(c["message"]),
                h(c["context"]),
                c["signature"],
            )
        print(
            "VERIFY",
            name,
            1 if c["valid"] else 0,
            h(c["public_key"]),
            h(c["message"]),
            h(c["context"]),
            h(c["signature"]),
        )


if __name__ == "__main__":
    main()
