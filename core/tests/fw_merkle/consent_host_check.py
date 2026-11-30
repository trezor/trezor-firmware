#!/usr/bin/env python3
"""Host side of the consent-digest cross-validation.

Checks that trezorlib.firmware.pq_secure derives the same auth/proof boundary
and the same digest as the device code (vector dumped by consent_test).
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from trezorlib.firmware.pq_secure import split_boot_header  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <vector-dir>", file=sys.stderr)
        return 2
    d = Path(sys.argv[1])
    header = (d / "header.bin").read_bytes()
    manifest = (d / "manifest.bin").read_bytes()
    want = (d / "digest.bin").read_bytes()

    fails = 0

    def ck(what: str, ok: bool) -> None:
        nonlocal fails
        print(f"  {what:<56} {'ok' if ok else 'FAIL'}")
        if not ok:
            fails += 1

    auth, proof = split_boot_header(header)
    # The device stops the digest at auth_size + proof, before the unauth part.
    auth_size = int.from_bytes(header[32:36], "little")
    node_count = int.from_bytes(header[auth_size : auth_size + 4], "little")
    ck("host auth == auth_size bytes", len(auth) == auth_size)
    ck("host proof == 4 + 32*node_count bytes", len(proof) == 4 + node_count * 32)
    ck(
        "host parts are the device header's leading bytes",
        header.startswith(auth + proof),
    )
    ck("host parts exclude the signatures", len(auth + proof) < len(header))

    # RebootToBootloader carries the parts as separate fields; the digest is
    # over their concatenation with the manifest.
    got = hashlib.sha256(auth + proof + manifest).digest()
    ck("HOST DIGEST == DEVICE DIGEST", got == want)
    if got != want:
        print(f"    device: {want.hex()}\n    host:   {got.hex()}")

    print(
        f"\n  {'FAILED' if fails else 'HOST MATCHES DEVICE'} "
        f"({fails} failure{'' if fails == 1 else 's'})"
    )
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
