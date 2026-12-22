#!/usr/bin/env python3
"""Turn NIST ACVP SLH-DSA vectors (usnistgov/ACVP-Server, gen-val/json-files/
SLH-DSA-{keyGen,sigGen,sigVer}-FIPS205/internalProjection.json) for the 128s
and 128f sets into lines for test_slh_acvp.c, with FIPS 205's M' built here:

  KEYGEN <set> <sk_seed> <sk_prf> <pk_seed> <pk>
  SIGN   <set> <sk> <opt_rand> <M'> <sig>
  VERIFY <set> <pk> <M'> <sig> <0|1>
"""

import json
import sys
from pathlib import Path

from Crypto.Hash import (
    SHA3_224,
    SHA3_256,
    SHA3_384,
    SHA3_512,
    SHA224,
    SHA256,
    SHA384,
    SHA512,
    SHAKE128,
    SHAKE256,
)

SETS = {
    "SLH-DSA-SHA2-128s": "sha2",
    "SLH-DSA-SHAKE-128s": "shake",
    "SLH-DSA-SHA2-128f": "sha2-128f",
    "SLH-DSA-SHAKE-128f": "shake-128f",
}
PH = {
    "SHA2-224": ("4", lambda m: SHA224.new(m).digest()),
    "SHA2-256": ("1", lambda m: SHA256.new(m).digest()),
    "SHA2-384": ("2", lambda m: SHA384.new(m).digest()),
    "SHA2-512": ("3", lambda m: SHA512.new(m).digest()),
    "SHA2-512/224": ("5", lambda m: SHA512.new(m, truncate="224").digest()),
    "SHA2-512/256": ("6", lambda m: SHA512.new(m, truncate="256").digest()),
    "SHA3-224": ("7", lambda m: SHA3_224.new(m).digest()),
    "SHA3-256": ("8", lambda m: SHA3_256.new(m).digest()),
    "SHA3-384": ("9", lambda m: SHA3_384.new(m).digest()),
    "SHA3-512": ("a", lambda m: SHA3_512.new(m).digest()),
    "SHAKE-128": ("b", lambda m: SHAKE128.new(m).read(32)),
    "SHAKE-256": ("c", lambda m: SHAKE256.new(m).read(64)),
}


def m_prime(group: dict, test: dict) -> bytes:
    msg = bytes.fromhex(test["message"])
    if group["signatureInterface"] == "internal":
        return msg
    ctx = bytes.fromhex(test.get("context", ""))
    if group["preHash"] == "pure":
        return bytes([0, len(ctx)]) + ctx + msg
    nibble, ph = PH[test["hashAlg"]]
    # DER of 2.16.840.1.101.3.4.2.x
    oid = bytes.fromhex("06096086480165030402" + "0" + nibble)
    return bytes([1, len(ctx)]) + ctx + oid + ph(msg)


def main() -> None:
    src = Path(sys.argv[1])
    out = []
    for g in json.loads((src / "keyGen.json").read_text())["testGroups"]:
        name = SETS.get(g["parameterSet"])
        for t in g["tests"] if name else ():
            out.append(
                f"KEYGEN {name} {t['skSeed']} {t['skPrf']} {t['pkSeed']} {t['pk']}"
            )
    for g in json.loads((src / "sigGen.json").read_text())["testGroups"]:
        name = SETS.get(g["parameterSet"])
        for t in g["tests"] if name else ():
            # Deterministic signing uses PK.seed, the third of the four
            # n-byte fields of sk.
            field = len(t["sk"]) // 4
            opt = t.get("additionalRandomness") or t["sk"][2 * field : 3 * field]
            out.append(
                f"SIGN {name} {t['sk']} {opt} {m_prime(g, t).hex() or '-'} "
                f"{t['signature']}"
            )
    for g in json.loads((src / "sigVer.json").read_text())["testGroups"]:
        name = SETS.get(g["parameterSet"])
        for t in g["tests"] if name else ():
            out.append(
                f"VERIFY {name} {t['pk']} {m_prime(g, t).hex() or '-'} "
                f"{t['signature']} {int(t['testPassed'])}"
            )
    print("\n".join(out))


if __name__ == "__main__":
    main()
