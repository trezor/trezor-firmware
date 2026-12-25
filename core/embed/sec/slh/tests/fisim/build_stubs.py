#!/usr/bin/env python3
"""Compile stubs.c with secmon's slh_signer.c flags; extract each stub's bytes.

Usage: build_stubs.py <secmon.cc.json> <out_dir> [--rust]
Writes <out_dir>/<name>.bin for unit_stub, digest_stub, hmac_stub, rng_fill_stub,
reject_stub, accept_stub (the final step's campaign) and
checks that none of them carries a relocation (they must be position
independent, since they are copied over other functions). --rust: the Rust
signer's stubs instead (rust_stubs.c with slh_rust_prims.c's flags):
unit_stub, sha256_stub (over sha256_Transform), rng_fill_stub.
"""
import json
import pathlib
import subprocess
import sys

import os
import shutil

# arm-none-eabi-* from PATH (nix-shell), or ARM_TOOLCHAIN=<dir with the binaries>/
TOOLCHAIN = os.environ.get("ARM_TOOLCHAIN") or str(pathlib.Path(shutil.which("arm-none-eabi-gcc") or "").parent) + "/"
RUST = "--rust" in sys.argv[3:]
STUBS = ["unit_stub", "sha256_stub", "rng_fill_stub"] if RUST else ["unit_stub", "digest_stub", "hmac_stub", "rng_fill_stub", "reject_stub", "accept_stub"]
SOURCE, FLAGS_OF = ("rust_stubs.c", "sec/slh/slh_rust_prims.c") if RUST else ("stubs.c", "sec/slh/slh_signer.c")

cc_json, out_dir = sys.argv[1], pathlib.Path(sys.argv[2]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)
here = pathlib.Path(__file__).resolve().parent

entry = next(e for e in json.load(open(cc_json)) if e["file"].endswith(FLAGS_OF))
args = entry.get("arguments") or entry["command"].split()
flags = []
skip = False
for a in args[1:]:
    if skip:
        skip = False
        continue
    if a in ("-o", "-c"):
        skip = a == "-o"
        continue
    if a.endswith(FLAGS_OF.rsplit("/", 1)[1]) or a.startswith("-fstack-protector") or a == "-Werror":
        continue
    flags.append(a)
obj = out_dir / "stubs.o"
cmd = [TOOLCHAIN + "arm-none-eabi-gcc", *flags, "-fno-stack-protector", "-fPIC",
       "-I", str(pathlib.Path(entry["directory"])),  # for "slh/slh_core.h"
       "-c", str(here / SOURCE), "-o", str(obj)]
subprocess.run(cmd, cwd=entry["directory"], check=True)

relocs = subprocess.run([TOOLCHAIN + "arm-none-eabi-readelf", "-r", str(obj)],
                        capture_output=True, text=True, check=True).stdout
for name in STUBS:
    if f".rel.text.{name}" in relocs:
        sys.exit(f"{name} has relocations, not position independent:\n{relocs}")
    out = out_dir / f"{name}.bin"
    subprocess.run([TOOLCHAIN + "arm-none-eabi-objcopy", "-O", "binary",
                    f"--only-section=.text.{name}", str(obj), str(out)], check=True)
    print(f"{name}: {out.stat().st_size} bytes")
