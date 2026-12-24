#!/usr/bin/env bash
# Downloads hardware-wallet-benchmark's Keccak into this directory for
# benchmark builds (ORIGIN.md: no licence, not in the repository), checking
# each file's SHA-256. Does nothing for a file already there and correct.
set -euo pipefail
cd "$(dirname "$0")"
REV=6b92def295e1e4b1d17a5131702601dd59b3a63d
URL="https://raw.githubusercontent.com/TomWambsgans/hardware-wallet-benchmark/$REV/ledger-app/src/crypto"
while read -r sum file; do
  if [ -f "$file" ] && echo "$sum  $file" | sha256sum -c --quiet - 2>/dev/null; then
    continue
  fi
  curl -sSfL -o "$file.part" "$URL/$file"
  echo "$sum  $file.part" | sha256sum -c --quiet -
  mv "$file.part" "$file"
done <<'SUMS'
4c02952121414f0f854889a5e7dea9eb432e92fdda475fc3befec0f25b0f2377 keccak.c
5bceacff37d4f079eb942f2e4807655bb66ffe1748a6c571df10da6e8350587c keccak.h
6343254c389d69b1b73a40af7fde2e62d2514767286a9b9970fc03be66b33859 keccak_thumb2.S
SUMS
