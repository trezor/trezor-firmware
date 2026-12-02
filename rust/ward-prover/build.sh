#!/usr/bin/env bash
# Build with the firmware nightly (2026-03-16) and its wasm32-unknown-unknown stdlib.
set -euo pipefail
suite_dir=
if [[ $# -eq 1 ]]; then
    suite_dir=$(cd "$1" && pwd)
fi
cd "$(dirname "$0")"
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$(cd ../.. && pwd)=/firmware"$'\x1f'"--remap-path-prefix=$(rustc --print sysroot)=/toolchain"$'\x1f'"--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo"
target_dir=$(mktemp -d)
trap 'rm -rf "$target_dir"' EXIT
cargo build --locked --release --target-dir "$target_dir" --target wasm32-unknown-unknown
wasm="$target_dir/wasm32-unknown-unknown/release/ward_prover.wasm"
install -m 644 "$wasm" ../../python/src/trezorlib/ward_prover.wasm
if [[ -n "$suite_dir" ]]; then
    python3 - "$wasm" "$suite_dir/packages/ward-core/src/ward-prover.json" <<'PY'
import base64
import json
import sys
from pathlib import Path

encoded = base64.b64encode(Path(sys.argv[1]).read_bytes()).decode()
Path(sys.argv[2]).write_text(json.dumps({"wasm": encoded}, indent=4) + "\n")
PY
fi
