#!/usr/bin/env bash
# Builds a size-probe configuration and lists its flash by module and
# function: `./sizes.sh <config> [modules|funcs|all]`. Configurations:
#   small, fast-z      the firmware's (defines, the HASH backend, opt z)
#   smallft, bare-smallft   small with hw-unroll and hw-fors-tree (the default)
#   bare-small, bare-fast-z   the same without any countermeasure
#   bonsai-small, bonsai-fast-z, eip8141-small   the same with the scheme
#   sw-small, sw-fast-z, sw-bare-small   the same on the software SHA-2
#   feat-small, feat-fast     the crate's default features (opt z / 3)
# EXTRA="SLH_...=..." adds defines. The ELF is kept as target/probes/<config>.elf.
set -euo pipefail
cd "$(dirname "$0")"
cfg=${1:?config}
what=${2:-modules}
T=thumbv8m.main-none-eabihf
SMALL="SLH_COUNT_REFUSALS=1 SLH_SMALL=1 SLH_RUST_EXTERN=1 SLH_RUST_TRIM=1"
FAST="SLH_COUNT_REFUSALS=1 SLH_SMALL=0 SLH_RUST_EXTERN=1 SLH_RUST_TRIM=1 SLH_RUST_HOT=1 SLH_RUST_HW_UNROLL=1"
# smallft: small with the HASH backend's unrolled register writes and its
# FORS-tree walk (the firmware's default variant; its assembly WOTS routine
# is the glue's).
FT="SLH_RUST_HW_UNROLL=1 SLH_RUST_HW_FORS_TREE=1"
OFF="SLH_HAVE_VERIFY=0 SLH_HAVE_REDUNDANT=0 SLH_FAULT_HARDENING=0 SLH_COUNT_REFUSALS=0 SLH_SHUFFLE_FORS=0 SLH_SHUFFLE_WOTS=0 SLH_SHUFFLE_LEAVES=0 SLH_SHUFFLE_CHAINS=0 SLH_PROGRESS_BY_WORK=0"
# A scheme on top (the HASH backend stays for SHA-2), its limits as the
# firmware's matrix sets them.
BONSAI="SLH_HAVE_BONSAI=1 SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=53"
EIP8141="SLH_HAVE_EIP8141=1 SLH_HASH_KECCAK=1 SLH_MAX_N=20 SLH_MAX_K=17 SLH_MAX_TREE_H=20 SLH_MAX_WOTS_LEN=40"
opt=z
feats="--no-default-features --features defines,hw"
case "$cfg" in
  small) defs="$SMALL" ;;
  fast-z) defs="$FAST" ;;
  smallft) defs="$SMALL $FT" ;;
  bare-smallft) defs="$SMALL $FT $OFF" ;;
  bare-small) defs="$SMALL $OFF" ;;
  bare-fast-z) defs="$FAST $OFF" ;;
  sw-small) defs="$SMALL"; feats="--no-default-features --features defines" ;;
  sw-fast-z) defs="$FAST"; feats="--no-default-features --features defines" ;;
  sw-bare-small) defs="$SMALL $OFF"; feats="--no-default-features --features defines" ;;
  bonsai-small) defs="$SMALL $BONSAI" ;;
  bonsai-fast-z) defs="$FAST $BONSAI" ;;
  eip8141-small) defs="$SMALL $EIP8141" ;;
  feat-small) defs=""; feats="--features small" ;;
  feat-fast) defs=""; feats=""; opt=3 ;;
  *) echo "unknown config $cfg" >&2; exit 2 ;;
esac
defs="$defs ${EXTRA:-}"
# As the firmware builds it (core/embed: panic = "immediate-abort", core
# rebuilt, the Cortex-M33).
SLH_DEFINES_SECURE="$defs" CARGO_PROFILE_RELEASE_OPT_LEVEL=$opt \
  RUSTFLAGS="-C target-cpu=cortex-m33" \
  cargo build -q --release --target $T $feats -Zbuild-std=core \
  -Zpanic-immediate-abort --config 'profile.release.panic="immediate-abort"'
mkdir -p target/probes
elf=target/probes/$cfg.elf
cp target/$T/release/trezor-slh-size-probe "$elf"
arm-none-eabi-size "$elf" | tail -1 | awk -v c="$cfg" '{print "== " c ": text " $1 " data " $2}'
arm-none-eabi-nm --size-sort -S -C "$elf" | python3 -c '
import re, sys
from collections import defaultdict
what = sys.argv[1]
mods = defaultdict(int); funcs = []
for line in sys.stdin:
    a = line.rstrip("\n").split(" ", 3)
    if len(a) < 4 or a[2] in "bB": continue
    size, name = int(a[1], 16), a[3]
    m = re.search(r"trezor_slh::((?:hash::)?\w+)", name)
    if m: mod = m.group(1)
    elif "trezor_slh_size_probe" in name or name == "_start": mod = "(probe)"
    elif name.startswith(("core::", "<core::", "compiler_builtins", "__aeabi", "mem")) or "compiler_builtins" in name: mod = "(builtins)"
    else: mod = "(other)"
    if mod in ("Key", "Error"): mod = "lib"
    mods[mod] += size; funcs.append((mod, size, name))
if what in ("modules", "all"):
    for m, s in sorted(mods.items(), key=lambda x: -x[1]): print("%7d %s" % (s, m))
    print("%7d total symbols" % sum(mods.values()))
if what in ("funcs", "all"):
    for mod, s, n in sorted(funcs, key=lambda x: (x[0], -x[1])): print("%6d %-18s %s" % (s, mod, n[:150]))
' "$what"
