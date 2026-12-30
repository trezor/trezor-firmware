#!/usr/bin/env python3
"""Turn the leanSPHINCS-160 (EIP-8141) vectors (ethereum/lean-sphincs at 27c690a)
into lines for the signer's tests (rust/trezor-slh/tests/official.rs):

  KEYGEN <seed> <pk>
  SIGN   <seed> <msg> <sig>
  VERIFY <pk> <msg> <sig> <1 accepted | 0 rejected>

Sources (fetch_vectors.sh): formal/Tests/Spec.lean, the Lean specification
run on the vectors of the Python reference (the standard-profile key of the
seed 80..9f and its signature of the message a0..c7; a signature at the
last top leaf, which a signer of the standard profile cannot make), and
evm/test/LeanSphincs.t.sol (gen.py): signatures of the keys of the seeds
09..09 and 07..07, and signatures the verifier rejects. Of the rejected
calls, the ones whose ABI words carry nonzero padding are left out: they
test the EVM encoding, which this API does not have.

Usage: leansphincs160_vectors.py <dir with Spec.lean and LeanSphincs.t.sol>
"""

import re
import sys
from pathlib import Path

N, MSG_LEN = 20, 40
# gen.py: key 0 is the seed 09 * 32, key 1 the seed 07 * 32 (standard).
PY_SEEDS = {"0": bytes([9]) * 32, "1": bytes([7]) * 32}


def lean_hex(text: str, name: str) -> bytes | None:
    """The bytes of `def name : Bytes := hex "..."` or `hex ("..." ++ ...)`."""
    m = re.search(
        rf"^def {name} : Bytes := hex \(?((?:\s*\"[0-9a-f]*\"\s*(?:\+\+)?)+)\)?",
        text,
        re.M,
    )
    if not m:
        return None
    return bytes.fromhex("".join(re.findall(r'"([0-9a-f]*)"', m.group(1))))


def main(src: Path) -> None:
    lean = (src / "Spec.lean").read_text()
    seed = bytes((i + 0x80) & 0xFF for i in range(32))
    msg = bytes((i + 0xA0) & 0xFF for i in range(MSG_LEN))
    pk, sig = lean_hex(lean, "publicKey"), lean_hex(lean, "signature")
    assert pk and sig and len(sig) == 6772
    print(f"KEYGEN {seed.hex()} {pk.hex()}")
    print(f"SIGN {seed.hex()} {msg.hex()} {sig.hex()}")
    print(f"VERIFY {pk.hex()} {msg.hex()} {sig.hex()} 1")
    for key, s, ok in (
        ("highPublicKey", "highSignature", 1),
        ("rootBitPublicKey", "rootBitSignature", 0),
    ):
        k, g = lean_hex(lean, key), lean_hex(lean, s)
        assert k and g, key
        print(f"VERIFY {k.hex()} {msg.hex()} {g.hex()} {ok}")

    sol = (src / "LeanSphincs.t.sol").read_text()
    words = r"0x([0-9a-f]{64}),\s*0x([0-9a-f]{64}),\s*0x([0-9a-f]{64}),\s*0x([0-9a-f]{64}),\s*hex\"([0-9a-f]*)\""
    keys = set()
    for m in re.finditer(r'check\("(\w+)",\s*' + words, sol):
        label, P, root, m0, m1, sg = m.groups()
        k = bytes.fromhex(P)[:N] + bytes.fromhex(root)[:N]
        ms = bytes.fromhex(m0) + bytes.fromhex(m1)[:8]
        print(f"VERIFY {k.hex()} {ms.hex()} {sg} 1")
        py = re.fullmatch(r"python_key(\d)_\d", label)
        if py:
            sd = PY_SEEDS[py.group(1)]
            if sd not in keys:
                keys.add(sd)
                print(f"KEYGEN {sd.hex()} {k.hex()}")
            print(f"SIGN {sd.hex()} {ms.hex()} {sg}")
    for m in re.finditer(r"refused\(abi\.encodeCall\(v\.verify,\s*\(" + words, sol):
        P, root, m0, m1, sg = (bytes.fromhex(x) for x in m.groups())
        if any(P[N:]) or any(root[N:]) or any(m1[8:]):
            continue  # nonzero ABI padding
        print(f"VERIFY {(P[:N] + root[:N]).hex()} {(m0 + m1[:8]).hex()} {sg.hex()} 0")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
