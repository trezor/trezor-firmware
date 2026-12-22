#!/usr/bin/env python3
"""Turn starknet-l1's FIPS 205 known-answer files (starkware-libs/starknet-l1,
crates/ledger_core/vectors/slh_dsa_shake_128{s,f}.txt: a subset of NIST ACVP
for SLH-DSA-SHAKE-128s and SLH-DSA-SHAKE-128f, the vectors its slh_dsa.rs is
tested with) into test_slh_acvp.c's lines, as acvp_vectors.py does for the
ACVP files:

  KEYGEN <set> <sk_seed> <sk_prf> <pk_seed> <pk>
  SIGN   <set> <sk> <opt_rand> <M'> <sig>
  VERIFY <set> <pk> <M'> <sig> <0|1>

Its records: keygen; sign-internal (the message as given) and sign-pure (M'
= 0, the context's length, the context, the message), both deterministic
(opt_rand = PK.seed); verify-internal. These files hold no vector of its
BLAKE2s instantiation: upstream publishes none (slh_blake2s_ref.py).

Usage: starknet_l1_vectors.py <dir of fetch_vectors.sh>/starknet_l1
"""

import sys
from pathlib import Path

FILES = {"slh_dsa_shake_128s.txt": "shake", "slh_dsa_shake_128f.txt": "shake-128f"}


def records(text: str) -> list[tuple[str, dict[str, str]]]:
    out: list[tuple[str, dict[str, str]]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            out.append((line.strip("[]"), {}))
        else:
            key, _, value = line.partition("=")
            out[-1][1][key.strip()] = value.strip()
    return out


def main() -> None:
    src = Path(sys.argv[1])
    lines = []
    for name, label in FILES.items():
        for kind, r in records((src / name).read_text()):
            if kind == "keygen":
                lines.append(
                    f"KEYGEN {label} {r['skSeed']} {r['skPrf']} {r['pkSeed']} {r['pk']}"
                )
            elif kind in ("sign-internal", "sign-pure"):
                m = bytes.fromhex(r["message"])
                if kind == "sign-pure":
                    ctx = bytes.fromhex(r["context"])
                    m = bytes([0, len(ctx)]) + ctx + m
                field = len(r["sk"]) // 4
                opt = r["sk"][2 * field : 3 * field]  # deterministic: PK.seed
                lines.append(
                    f"SIGN {label} {r['sk']} {opt} {m.hex() or '-'} {r['signature']}"
                )
            elif kind == "verify-internal":
                ok = {"true": 1, "false": 0}[r["testPassed"]]
                lines.append(
                    f"VERIFY {label} {r['pk']} {r['message'] or '-'} "
                    f"{r['signature']} {ok}"
                )
            else:
                sys.exit(f"{name}: record [{kind}] not understood")
    if len(lines) != 30:
        sys.exit(f"{len(lines)} records, not the 15 per set of the pinned files")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
