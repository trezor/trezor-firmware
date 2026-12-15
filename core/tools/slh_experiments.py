#!/usr/bin/env python3
# This file is part of the Trezor project.
#
# Copyright (C) SatoshiLabs and contributors
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License version 3
# as published by the Free Software Foundation.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the License along with this library.
# If not, see <https://www.gnu.org/licenses/lgpl-3.0.html>.

"""Build, flash and measure SLH framework variants on a connected device.

A variant is a firmware build with environment variables that sec/slh
reads (sec/slh/build.rs, slh_config.h):

  SLH_PROFILE_SECURE / SLH_PROFILE_NONSECURE   128s_shrincs, all_but_128f, full
  SLH_DEFINES / _SECURE / _NONSECURE           e.g. "SLH_MAX_N=20 SLH_HW_TOPS16=1"

With none set, the build is the default: the best variant measured so far
("baseline"). For each variant of a set, in order: build (xtask, the
benchmark test build), footprint (slh_footprint.py), flash (reboot to the
bootloader over debuglink, trezorctl firmware update), the benchmarks
(tests/device_tests/test_benchmark_slh.py, results saved as they arrive),
then report.md with every table (slh_tables.py). The device needs a
firmware with debuglink (-p test) to start.

    core/tools/slh_experiments.py list
    core/tools/slh_experiments.py run placement -o results/placement
    core/tools/slh_experiments.py run secmon-n20 --no-flash   # build, footprint
    core/tools/slh_experiments.py report results/placement
    core/tools/slh_experiments.py build baseline              # flash it yourself
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import typing as t
from dataclasses import dataclass, field
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slh_footprint  # noqa: E402
import slh_tables  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
TEST = "tests/device_tests/test_benchmark_slh.py"

DRAFTS_N20 = "SLH_MAX_N=20 SLH_MAX_K=18 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53"
# The 128s_shrincs profile narrowed to SLH-DSA-128s (h' 9, FORS a 12): the
# SHRINCS fallback's a = 13 no longer fits.
S128_ONLY = (
    "SLH_MAX_N=16 SLH_MAX_D=7 SLH_MAX_K=14 SLH_MAX_TREE_H=12 SLH_MAX_WOTS_LEN=35 "
    "SLH_HAVE_SHRINCS=0"
)
# Narrowed to SLH-DSA-128f (d 22, h' 3, FORS k 33 a 6).
F128_ONLY = (
    "SLH_MAX_N=16 SLH_MAX_D=22 SLH_MAX_K=33 SLH_MAX_TREE_H=6 SLH_MAX_WOTS_LEN=35 "
    "SLH_HAVE_128S=0 SLH_HAVE_SHRINCS=0 SLH_HAVE_128F=1"
)
# 128s and the SHRINCS fallback: secmon's default profile, spelled out.
S128_SHRINCS = (
    "SLH_MAX_N=16 SLH_MAX_D=7 SLH_MAX_K=14 SLH_MAX_TREE_H=13 SLH_MAX_WOTS_LEN=35"
)
# Every parameter set (n 20, d 22, k 33, heights 18, chains 53, BLAKE2 for
# Bonsai), on secmon's n = 16 profile widened.
ALL_SETS = (
    "SLH_MAX_N=20 SLH_MAX_D=22 SLH_MAX_K=33 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53 "
    "SLH_HAVE_128F=1 SLH_HAVE_DRAFTS=1 SLH_HASH_BLAKE2=1"
)
# The narrow copies of the signer the timing firmware's kernel carries
# beside the generic one, in the order core/src/apps/benchmark/slh.py
# _INSTANCES numbers them (filled in below the narrow limits).
KERNEL_INSTANCES: tuple[tuple[str, str], ...] = ()

# Narrowed to Bonsai (n 20, d 3, heights 16, FORS k 18 a 10, WOTS+C 53
# chains of w 8) with its hash, BLAKE2.
BONSAI_ONLY = (
    "SLH_MAX_N=20 SLH_MAX_D=3 SLH_MAX_K=18 SLH_MAX_TREE_H=16 SLH_MAX_WOTS_LEN=53 "
    "SLH_HAVE_128S=0 SLH_HAVE_SHRINCS=0 SLH_HAVE_DRAFTS=1 SLH_HAVE_LEAN=0 "
    "SLH_HAVE_SHRIMPS=0 SLH_HASH_BLAKE2=1"
)
# Narrowed to leanSPHINCS (n 18, d 3, heights 18, FORS k 16 a 10, 36 chains).
LEAN_ONLY = (
    "SLH_MAX_N=18 SLH_MAX_D=3 SLH_MAX_K=16 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=36 "
    "SLH_HAVE_128S=0 SLH_HAVE_SHRINCS=0 SLH_HAVE_DRAFTS=1 SLH_HAVE_BONSAI=0 "
    "SLH_HAVE_SHRIMPS=0"
)
# The SHRINCS fallback and SHRIMPS (PORS+FP k 8 a 17, one layer of 12, 32
# chains): n 16, d 5, k 10, heights 17, 35 chains.
SHRINCS_SHRIMPS = (
    "SLH_MAX_N=16 SLH_MAX_D=5 SLH_MAX_K=10 SLH_MAX_TREE_H=17 SLH_MAX_WOTS_LEN=35 "
    "SLH_HAVE_128S=0 SLH_HAVE_DRAFTS=1 SLH_HAVE_BONSAI=0 SLH_HAVE_LEAN=0"
)
# SHRINCS fallback, SHRIMPS, Bonsai, leanSPHINCS: n 20, d 5, k 18, heights
# 18, chains 53, BLAKE2 for Bonsai; and the same with SLH-DSA-128f (d 22,
# k 33).
SHRINCS_DRAFTS = (
    "SLH_MAX_N=20 SLH_MAX_D=5 SLH_MAX_K=18 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53 "
    "SLH_HAVE_128S=0 SLH_HAVE_DRAFTS=1 SLH_HASH_BLAKE2=1"
)
SHRINCS_DRAFTS_128F = (
    "SLH_MAX_N=20 SLH_MAX_D=22 SLH_MAX_K=33 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53 "
    "SLH_HAVE_128S=0 SLH_HAVE_DRAFTS=1 SLH_HASH_BLAKE2=1 SLH_HAVE_128F=1"
)
KERNEL_INSTANCES = (
    ("128s", "S128_ONLY"),
    ("128f", "F128_ONLY"),
    ("shrincs", "SHRINCS_ONLY"),
    ("128s-shrincs", "S128_SHRINCS"),
    ("bonsai", "BONSAI_ONLY"),
    ("lean", "LEAN_ONLY"),
    ("shrincs-shrimps", "SHRINCS_SHRIMPS"),
    ("shrincs-drafts", "SHRINCS_DRAFTS"),
    ("shrincs-drafts-128f", "SHRINCS_DRAFTS_128F"),
)

# Narrowed to the SHRINCS fallback (d 5, h' 9, FORS k 10 a 13): no 128s.
SHRINCS_ONLY = (
    "SLH_MAX_N=16 SLH_MAX_D=5 SLH_MAX_K=10 SLH_MAX_TREE_H=13 SLH_MAX_WOTS_LEN=35 "
    "SLH_HAVE_128S=0"
)


@dataclass
class Variant:
    what: str
    env: dict[str, str] = field(default_factory=dict)
    # Where the software backends run in this build, for the tables (""
    # where the default build runs them: the kernel where it has the set).
    world: str = ""


KERNEL_INSTANCES = tuple((n, globals()[d]) for n, d in KERNEL_INSTANCES)


def kernel_instances_spec() -> str:
    """SLH_KERNEL_INSTANCES (sec/slh/build.rs): name:defines;..."""
    return ";".join(f"{n}:{d}" for n, d in KERNEL_INSTANCES)


VARIANTS: dict[str, Variant] = {
    "baseline": Variant(
        "the default build, the best measured: secmon 128s_shrincs (n = 16 only, "
        "HASH digests in C at -O2 with the context restore and the seed block as "
        "inline assembly), kernel all_but_128f (software backends, n <= 20)"
    ),
    "asm": Variant(
        "the default build before the C digests: secmon HASH digests in assembly "
        "(slh_hw_chain_thumb2.S), the driver at -Os",
        {"SLH_DEFINES_SECURE": "SLH_HW_C=0", "SLH_HW_CFLAGS": ""},
    ),
    "kernel-n16": Variant(
        "kernel as specialised as secmon (128s_shrincs): the same code in SRAM5 "
        "and SRAM2",
        {"SLH_PROFILE_NONSECURE": "128s_shrincs"},
    ),
    "128f": Variant(
        "SLH-DSA-128f in both worlds (d <= 22, k <= 33)",
        {
            "SLH_DEFINES_SECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
            "SLH_DEFINES_NONSECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
        },
    ),
    "128f-secmon": Variant(
        "SLH-DSA-128f in secmon only (d <= 22, k <= 33; n = 16 digests as the "
        "default): the software backends and every HASH backend from SRAM2; "
        "benchmarks limited to 128f (SLH_BENCH_PARAMS) so the list fits THP",
        {
            "SLH_DEFINES_SECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
            "SLH_DEFINES": "SLH_BENCH_PARAMS=0x2",
        },
        world="secmon (SRAM2)",
    ),
    "128f-kernel": Variant(
        "SLH-DSA-128f in the kernel only (all_but_128f with d <= 22, k <= 33): "
        "the software backends from SRAM5, no HASH peripheral there; "
        "benchmarks limited to 128f",
        {
            "SLH_DEFINES_NONSECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
            "SLH_DEFINES": "SLH_BENCH_PARAMS=0x2",
        },
        world="kernel (SRAM5)",
    ),
    "128s-secmon": Variant(
        "SLH-DSA-128s only in secmon (128s_shrincs narrowed to 128s: n = 16, "
        "d <= 7, k <= 14, heights <= 12, chains <= 35; no SHRINCS fallback "
        "(a = 13), 128f, Bonsai, leanSPHINCS): the software backends and every "
        "HASH backend from SRAM2; the kernel offers no benchmark",
        {
            "SLH_DEFINES_SECURE": f"{S128_ONLY} SLH_BENCH_PARAMS=0x1",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "128s-kernel": Variant(
        "SLH-DSA-128s only in the kernel (the same limits, no SHAKE): the "
        "software backends from SRAM5, no HASH peripheral there; secmon offers "
        "no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{S128_ONLY} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x1",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "shrincs-secmon": Variant(
        "the SHRINCS fallback only in secmon (n = 16, d <= 5, k <= 10, heights "
        "<= 13, chains <= 35, SLH_HAVE_128S=0: no other set fits): the software "
        "backends and every HASH backend from SRAM2; the kernel offers no "
        "benchmark",
        {
            "SLH_DEFINES_SECURE": f"{SHRINCS_ONLY} SLH_BENCH_PARAMS=0x4",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "shrincs-kernel": Variant(
        "the SHRINCS fallback only in the kernel (the same limits, no SHAKE): "
        "the software backends from SRAM5; secmon offers no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{SHRINCS_ONLY} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x4",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "all-secmon": Variant(
        "every parameter set in secmon (n <= 20, d <= 22, k <= 33, heights <= "
        "18, chains <= 53, BLAKE2 on): the software and HASH backends from "
        "SRAM2; the kernel offers no benchmark",
        {
            "SLH_DEFINES_SECURE": ALL_SETS,
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "all-both": Variant(
        "every parameter set in both worlds, one firmware: the software "
        "backends in the kernel (SRAM5) and as <backend>@secmon in secmon "
        "(SRAM2), the HASH backends in secmon",
        {
            "SLH_DEFINES_SECURE": ALL_SETS,
            "SLH_DEFINES_NONSECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
        },
    ),
    "suite-one": Variant(
        "the suite's timing firmware: in the kernel the generic signer (every "
        "set) and a narrow copy per set (KERNEL_INSTANCES), in secmon "
        "SLH-DSA-128s alone with every backend",
        {
            "SLH_DEFINES_SECURE": S128_ONLY,
            "SLH_DEFINES_NONSECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
            "SLH_KERNEL_INSTANCES": kernel_instances_spec(),
        },
    ),
    "all-kernel": Variant(
        "every parameter set in the kernel (all_but_128f with 128f: d <= 22, "
        "k <= 33): the software backends from SRAM5; secmon offers no "
        "benchmark",
        {
            "SLH_DEFINES_NONSECURE": "SLH_MAX_D=22 SLH_MAX_K=33 SLH_HAVE_128F=1",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "bonsai-secmon": Variant(
        "Bonsai only in secmon (n = 20, d <= 3, k <= 18, heights <= 16, chains "
        "<= 53, BLAKE2 on): BLAKE2 and the SHA-2 backends (the HASH "
        "peripheral's generic n routine) from SRAM2; the kernel offers no "
        "benchmark",
        {
            "SLH_DEFINES_SECURE": f"{BONSAI_ONLY} SLH_BENCH_PARAMS=0x8",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "bonsai-kernel": Variant(
        "Bonsai only in the kernel (the same limits, no SHAKE): BLAKE2 and "
        "sha2-opt from SRAM5; secmon offers no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{BONSAI_ONLY} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x8",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "lean-secmon": Variant(
        "leanSPHINCS only in secmon (n = 18, d <= 3, k <= 16, heights <= 18, "
        "chains <= 36): the software and HASH backends from SRAM2; the kernel "
        "offers no benchmark",
        {
            "SLH_DEFINES_SECURE": f"{LEAN_ONLY} SLH_BENCH_PARAMS=0x10",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "lean-kernel": Variant(
        "leanSPHINCS only in the kernel (the same limits, no SHAKE): sha2-opt "
        "from SRAM5; secmon offers no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{LEAN_ONLY} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x10",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "shrincs-shrimps-secmon": Variant(
        "the SHRINCS fallback and SHRIMPS in secmon (n = 16, d <= 5, k <= 10, "
        "heights <= 17, chains <= 35): the software and HASH backends from "
        "SRAM2; the kernel offers no benchmark",
        {
            "SLH_DEFINES_SECURE": f"{SHRINCS_SHRIMPS} SLH_BENCH_PARAMS=0x24",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "shrincs-shrimps-kernel": Variant(
        "the SHRINCS fallback and SHRIMPS in the kernel (the same limits, no "
        "SHAKE): sha2-opt from SRAM5; secmon offers no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{SHRINCS_SHRIMPS} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x24",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "shrincs-drafts-secmon": Variant(
        "the SHRINCS fallback, SHRIMPS, Bonsai and leanSPHINCS in secmon (n <= "
        "20, d <= 5, k <= 18, heights <= 18, chains <= 53, BLAKE2 on): the "
        "software and HASH backends from SRAM2; the kernel offers no benchmark",
        {
            "SLH_DEFINES_SECURE": f"{SHRINCS_DRAFTS} SLH_BENCH_PARAMS=0x3C",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "shrincs-drafts-kernel": Variant(
        "the SHRINCS fallback, SHRIMPS, Bonsai and leanSPHINCS in the kernel "
        "(the same limits, no SHAKE); secmon offers no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{SHRINCS_DRAFTS} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x3C",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "shrincs-drafts-128f-secmon": Variant(
        "the SHRINCS fallback, SHRIMPS, Bonsai, leanSPHINCS and SLH-DSA-128f in "
        "secmon (n <= 20, d <= 22, k <= 33, heights <= 18, chains <= 53, BLAKE2 "
        "on); the kernel offers no benchmark",
        {
            "SLH_DEFINES_SECURE": f"{SHRINCS_DRAFTS_128F} SLH_BENCH_PARAMS=0x3E",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "shrincs-drafts-128f-kernel": Variant(
        "the SHRINCS fallback, SHRIMPS, Bonsai, leanSPHINCS and SLH-DSA-128f in "
        "the kernel (the same limits, no SHAKE); secmon offers no benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": f"{SHRINCS_DRAFTS_128F} SLH_HASH_KECCAK=0 "
            "SLH_BENCH_PARAMS=0x3E",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "128s-shrincs-secmon": Variant(
        "SLH-DSA-128s and the SHRINCS fallback in secmon: its default profile "
        "128s_shrincs (n = 16, d <= 7, k <= 14, heights <= 13, chains <= 35), "
        "the software backends and every HASH backend from SRAM2; the kernel "
        "offers no benchmark",
        {
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x5",
            "SLH_DEFINES_NONSECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="secmon (SRAM2)",
    ),
    "128s-shrincs-kernel": Variant(
        "SLH-DSA-128s and the SHRINCS fallback in the kernel (128s_shrincs, "
        "no SHAKE): the software backends from SRAM5; secmon offers no "
        "benchmark",
        {
            "SLH_PROFILE_NONSECURE": "128s_shrincs",
            "SLH_DEFINES_NONSECURE": "SLH_HASH_KECCAK=0 SLH_BENCH_PARAMS=0x5",
            "SLH_DEFINES_SECURE": "SLH_BENCH_PARAMS=0x0",
        },
        world="kernel (SRAM5)",
    ),
    "eshrincs-kernel": Variant(
        "E-SHRINCS limits in the kernel: EIP-8504 root key (k <= 24), w = 256",
        {"SLH_DEFINES_NONSECURE": "SLH_MAX_K=24 SLH_HAVE_EIP8504=1 SLH_WOTS_W256=1"},
    ),
    "secmon-n20": Variant(
        "secmon n <= 20: Bonsai, leanSPHINCS, SHRIMPS on the HASH peripheral "
        "(generic assembly)",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HAVE_DRAFTS=1"},
    ),
    "secmon-n20-no-tops16": Variant(
        "secmon-n20 with the n = 16 buffers sized by the profile "
        "(SLH_HW_TOPS16 = 0; on by default where n > 16)",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HAVE_DRAFTS=1 SLH_HW_TOPS16=0"},
    ),
    "secmon-n20-tops16": Variant(
        "secmon-n20 with the n = 16 buffers sized for n = 16",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HAVE_DRAFTS=1 SLH_HW_TOPS16=1"},
    ),
    "secmon-kh": Variant(
        "secmon n = 16, other limits raised (k, heights, chains)",
        {"SLH_DEFINES_SECURE": "SLH_MAX_K=18 SLH_MAX_TREE_H=18 SLH_MAX_WOTS_LEN=53"},
    ),
    "secmon-n20-sizes": Variant(
        "secmon n <= 20 sizes, no n != 16 dispatch (no drafts)",
        {"SLH_DEFINES_SECURE": f"{DRAFTS_N20} SLH_HW_ANY_N=0"},
    ),
    "secmon-dispatch": Variant(
        "secmon n = 16 with the n != 16 dispatch compiled",
        {"SLH_DEFINES_SECURE": "SLH_HW_ANY_N=1"},
    ),
    "secmon-generic-n16": Variant(
        "secmon n = 16 through the generic assembly (one routine for all n)",
        {"SLH_DEFINES_SECURE": "SLH_HW_GENERIC_N16=1"},
    ),
    "secmon-start-old": Variant(
        "secmon HASH digests started as before: two CR writes, the whole seed "
        "block loaded",
        {"SLH_DEFINES_SECURE": "SLH_HW_CR_ONCE=0 SLH_HW_SEED_ZEROS=0"},
    ),
    "secmon-cr-twice": Variant(
        "secmon HASH digests started with two CR writes instead of one",
        {"SLH_DEFINES_SECURE": "SLH_HW_CR_ONCE=0"},
    ),
    "secmon-seed-loaded": Variant(
        "secmon n = 16 seed block with its twelve zero words loaded from memory",
        {"SLH_DEFINES_SECURE": "SLH_HW_SEED_ZEROS=0"},
    ),
    "secmon-no-ctx-exact": Variant(
        "secmon without sha2-hw-ctx-exact (what building it costs the others)",
        {"SLH_DEFINES_SECURE": "SLH_HW_CTX_EXACT=0"},
    ),
    "secmon-ctx-wide-check": Variant(
        "secmon saved contexts with the wider per-key check",
        {"SLH_DEFINES_SECURE": "SLH_HW_CTX_SELFCHECK_WIDE=1"},
    ),
    "secmon-layout256": Variant(
        "the assembly digests (SLH_HW_C=0, -Os) moved by 256 B (code layout)",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C=0 SLH_HW_LAYOUT_PAD=256",
            "SLH_HW_CFLAGS": "",
        },
    ),
    "secmon-c-os": Variant(
        "secmon HASH digests in plain C (no inline assembly), -Os as the rest of "
        "the firmware",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C_ASM_RESTORE=0 SLH_HW_C_ASM_SEED=0",
            "SLH_HW_CFLAGS": "",
        },
    ),
    "secmon-c-o2": Variant(
        "secmon HASH digests in plain C (no inline assembly), the driver at -O2",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C_ASM_RESTORE=0 SLH_HW_C_ASM_SEED=0",
            "SLH_HW_CFLAGS": "-O2",
        },
    ),
    "secmon-c-o3": Variant(
        "secmon HASH digests in plain C (no inline assembly), the driver at -O3",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C_ASM_RESTORE=0 SLH_HW_C_ASM_SEED=0",
            "SLH_HW_CFLAGS": "-O3",
        },
    ),
    "secmon-c-o2-asm-restore": Variant(
        "secmon HASH digests in C at -O2, the context restore as inline assembly",
        {"SLH_DEFINES_SECURE": "SLH_HW_C_ASM_SEED=0", "SLH_HW_CFLAGS": "-O2"},
    ),
    "asm-o2": Variant(
        "the HASH digests in assembly, the driver's C around them at -O2",
        {"SLH_DEFINES_SECURE": "SLH_HW_C=0", "SLH_HW_CFLAGS": "-O2"},
    ),
    "asm-o3": Variant(
        "the HASH digests in assembly, the driver's C around them at -O3",
        {"SLH_DEFINES_SECURE": "SLH_HW_C=0", "SLH_HW_CFLAGS": "-O3"},
    ),
    "secmon-c-final-o2": Variant(
        "secmon HASH digests in C at -O2, fixed loops unrolled, the context "
        "restore as inline assembly (not the seed block)",
        {"SLH_DEFINES_SECURE": "SLH_HW_C_ASM_SEED=0", "SLH_HW_CFLAGS": "-O2"},
    ),
    "secmon-c-final2-o2": Variant(
        "secmon HASH digests in C at -O2, the context restore and the seed block "
        "as inline assembly (the default build, its settings spelled out)",
        {
            "SLH_DEFINES_SECURE": "SLH_HW_C=1 SLH_HW_C_ASM_RESTORE=1 "
            "SLH_HW_C_ASM_SEED=1",
            "SLH_HW_CFLAGS": "-O2",
        },
    ),
    "secmon-c-final-o3": Variant(
        "secmon-c-final-o2 at -O3",
        {"SLH_DEFINES_SECURE": "SLH_HW_C_ASM_SEED=0", "SLH_HW_CFLAGS": "-O3"},
    ),
    **{
        f"secmon-stack{p}": Variant(
            f"secmon signer's stack moved by {p} B (data placement)",
            {"SLH_DEFINES_SECURE": f"SLH_BENCH_STACK_PAD={p}"},
        )
        for p in (8, 16, 32)
    },
}

# Benchmark selections (globs over "<params>/<backend>/<op>").
HW16 = (
    "128s/sha2-hw-*/keygen,128s/sha2-hw-*/sign-usb-masked,"
    "128s/sha2-hw-*/sign-cached-usb-masked,shrincs/sha2-hw-*/sign-cached-usb-masked"
)
HW_DRAFTS = "bonsai/sha2-hw-*/*,lean/sha2-hw-*/*,shrimps/sha2-hw-*/*"
SW = (
    "128s/sha2-opt/sign-cached-usb-masked,128s/sha2-opt@secmon/sign-cached-usb-masked,"
    "bonsai/sha2-opt/sign-cached-usb-masked,lean/sha2-opt/sign-cached-usb-masked"
)
ALL = "*/*/*"


@dataclass
class ExperimentSet:
    what: str
    variants: tuple[str, ...]
    names: str
    repeat: int = 1
    build_args: str = ""  # added to every build of the set
    # Parameter sets: per set, a table of every backend over all builds of
    # the experiment, the first build's `reference` backend in absolute
    # values, the others against it.
    backends: tuple[str, ...] = ()
    reference: str = "sha2-opt"
    # Built (not flashed) first, for their footprint: the reference rows of
    # the footprint table.
    footprint_refs: tuple[str, ...] = ()


SETS: dict[str, ExperimentSet] = {
    "baseline": ExperimentSet(
        "every scheme, backend and operation on the default build (the tables)",
        ("baseline",),
        f"{ALL},kat/*",
    ),
    "placement": ExperimentSet(
        "SRAM5 vs SRAM2: sha2-opt in the kernel and in secmon, both built as "
        "128s_shrincs",
        ("kernel-n16",),
        "128s/sha2-opt*/*,shrincs/sha2-opt*/*",
    ),
    "support": ExperimentSet(
        "what supporting more costs: 128f, E-SHRINCS limits, secmon n <= 20",
        ("baseline", "128f", "eshrincs-kernel", "secmon-n20-tops16"),
        f"{HW16},{SW},{HW_DRAFTS},128f/*/*",
    ),
    "secmon-n20": ExperimentSet(
        "secmon n <= 20 with and without the n = 16 buffer sizing",
        ("baseline", "secmon-n20", "secmon-n20-tops16", "secmon-generic-n16"),
        f"{HW16},{HW_DRAFTS}",
        repeat=2,
    ),
    "start": ExperimentSet(
        "how a HASH digest starts: the seed block re-sent "
        "(sha2-hw-seed-replay-236c, the default), a saved context "
        "(sha2-hw-ctx) and one per first ADRS word (sha2-hw-ctx-exact) in "
        "the default build; then two CR writes, the "
        "seed block loaded whole, without sha2-hw-ctx-exact, the wider "
        "per-key check; the baseline before and after",
        (
            "baseline",
            "secmon-start-old",
            "secmon-cr-twice",
            "secmon-seed-loaded",
            "secmon-no-ctx-exact",
            "secmon-ctx-wide-check",
            "baseline",
        ),
        HW16,
        repeat=2,
    ),
    "c-vs-asm": ExperimentSet(
        "the n = 16 HASH digests in C (at -Os, -O2, -O3, with an inline-assembly "
        "context restore) against the assembly; the baseline before and after",
        (
            "asm",
            "secmon-c-os",
            "secmon-c-o2",
            "secmon-c-o3",
            "secmon-c-o2-asm-restore",
            "asm",
        ),
        HW16,
        repeat=2,
    ),
    "c-vs-asm-2": ExperimentSet(
        "C against the assembly with the driver's C at the same level: the "
        "assembly at -O2 and -O3, C at -O3, the final C at -O2 and -O3",
        (
            "asm",
            "asm-o2",
            "asm-o3",
            "secmon-c-o3",
            "secmon-c-final-o2",
            "secmon-c-final-o3",
            "asm",
        ),
        HW16,
        repeat=2,
    ),
    "stepped": ExperimentSet(
        "signing in steps against one call, with and without redrawing the "
        "progress screen after every step (HASH backends, USB interrupt masked)",
        ("baseline",),
        "128s/sha2-hw-*/sign-cached-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-progress-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-progress-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-border-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-border-usb-masked,"
        "128s/sha2-hw-*/sign-cached-stepped-border-skip-usb-masked,"
        "shrincs/sha2-hw-*/sign-cached-stepped-border-skip-usb-masked,"
        "ui/progress-paint*,"
        "*/sha2-hw-ctx/*painttime*",
        repeat=2,
        # The progress screen moves only with animations on (-p test turns
        # them off; ProgressScreen then ignores progress events).
        build_args="--disable-animation false",
    ),
    "128f": ExperimentSet(
        "SLH-DSA-SHA2-128f in secmon, then in the kernel: the fastest software "
        "(sha2-opt) and, in secmon, every HASH peripheral backend (the kernel "
        "has none, those names are absent there); keygen, sign, sign with "
        "the top tree cached, verify, signing with USB on, masked and "
        "stopped, in 23 steps (FORS, then 22 layers) with and without the "
        "progress screen (and the "
        "time in its paints), the NIST ACVP vectors and the hash KATs; SLH "
        "flash, RAM and worst stack per world against the default build",
        ("128f-secmon", "128f-kernel"),
        "128f/sha2-opt/*,128f/sha2-hw-*/*,kat/sha2-opt,kat/sha2-hw-*,"
        "ui/progress-paint*",
        repeat=2,
        backends=("128f",),
        footprint_refs=("baseline",),
        # The progress screen moves only with animations on.
        build_args="--disable-animation false",
    ),
    "128s": ExperimentSet(
        "SLH-DSA-SHA2-128s with each world limited to 128s alone, in secmon, "
        "then in the kernel: the fastest software (sha2-opt) and, in secmon, "
        "every HASH peripheral backend (none in the kernel); keygen, sign, "
        "sign with the top tree cached, verify, signing with USB on, masked "
        "and stopped, in 8 steps (FORS, then 7 layers) with and without the "
        "progress screen (and "
        "the time in its paints), the NIST ACVP vectors and the hash KATs; "
        "SLH flash, RAM and worst stack per world against the default build",
        ("128s-secmon", "128s-kernel"),
        "128s/sha2-opt/*,128s/sha2-hw-*/*,kat/sha2-opt,kat/sha2-hw-*,"
        "ui/progress-paint*",
        repeat=2,
        backends=("128s",),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "shrincs": ExperimentSet(
        "the SHRINCS stateless fallback (SHA-256) with each world limited to "
        "it alone, in secmon, then in the kernel: the fastest software "
        "(sha2-opt) and, in secmon, every HASH peripheral backend; sign, sign "
        "with the top tree cached, signing with USB on, masked and stopped, in "
        "6 steps (FORS, then 5 layers) with and without the progress screen "
        "(and the time in its "
        "paints), the SHRINCS BIP vectors and the hash KATs; SLH flash, RAM and "
        "worst stack per world against the default build",
        ("shrincs-secmon", "shrincs-kernel"),
        "shrincs/sha2-opt/*,shrincs/sha2-hw-*/*,kat/sha2-opt,kat/sha2-hw-*,"
        "ui/progress-paint*",
        repeat=2,
        backends=("shrincs",),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "128s-shrincs": ExperimentSet(
        "SLH-DSA-SHA2-128s and the SHRINCS fallback with each world limited to "
        "the two (secmon's default profile), in secmon, then in the kernel: as "
        "the sets 128s and shrincs, both in one build",
        ("128s-shrincs-secmon", "128s-shrincs-kernel"),
        "128s/sha2-opt/*,128s/sha2-hw-*/*,shrincs/sha2-opt/*,shrincs/sha2-hw-*/*,"
        "kat/sha2-opt,kat/sha2-hw-*,ui/progress-paint*",
        repeat=2,
        backends=("128s", "shrincs"),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "bonsai": ExperimentSet(
        "Bonsai with each world limited to it alone, in secmon, then in the "
        "kernel: its hash BLAKE2 (the reference), sha2-opt and, in secmon, "
        "every HASH peripheral backend; signing with the top tree cached "
        "(USB on, masked, stopped), in steps with and without the progress "
        "screen in both FORS modes, the hash KATs; SLH flash, RAM and worst "
        "stack per world against the default build",
        ("bonsai-secmon", "bonsai-kernel"),
        "bonsai/blake2/*,bonsai/sha2-opt/*,bonsai/sha2-hw-*/*,kat/blake2,"
        "kat/sha2-opt,kat/sha2-hw-*,ui/progress-paint*",
        repeat=2,
        backends=("bonsai",),
        reference="blake2",
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "leansphincs": ExperimentSet(
        "leanSPHINCS with each world limited to it alone, in secmon, then in "
        "the kernel: sha2-opt and, in secmon, every HASH peripheral backend; "
        "as the set bonsai",
        ("lean-secmon", "lean-kernel"),
        "lean/sha2-opt/*,lean/sha2-hw-*/*,kat/sha2-opt,kat/sha2-hw-*,"
        "ui/progress-paint*",
        repeat=2,
        backends=("lean",),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "shrincs-shrimps": ExperimentSet(
        "the SHRINCS fallback and SHRIMPS with each world limited to the two, "
        "in secmon, then in the kernel: sha2-opt and, in secmon, every HASH "
        "peripheral backend; the SHRINCS fallback as the set shrincs, SHRIMPS "
        "(PORS+FP, not steppable) signing with the top tree cached, USB on, "
        "masked, stopped",
        ("shrincs-shrimps-secmon", "shrincs-shrimps-kernel"),
        "shrincs/sha2-opt/*,shrincs/sha2-hw-*/*,shrimps/sha2-opt/*,"
        "shrimps/sha2-hw-*/*,kat/sha2-opt,kat/sha2-hw-*,ui/progress-paint*",
        repeat=2,
        backends=("shrincs", "shrimps"),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "shrincs-drafts": ExperimentSet(
        "the SHRINCS fallback with SHRIMPS, Bonsai and leanSPHINCS, each world "
        "limited to them, in secmon, then in the kernel",
        ("shrincs-drafts-secmon", "shrincs-drafts-kernel"),
        "shrincs/*/*,shrimps/*/*,bonsai/*/*,lean/*/*,kat/*,ui/progress-paint*",
        repeat=2,
        backends=("shrincs", "shrimps", "bonsai", "lean"),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "shrincs-drafts-128f": ExperimentSet(
        "as shrincs-drafts with SLH-DSA-128f",
        ("shrincs-drafts-128f-secmon", "shrincs-drafts-128f-kernel"),
        "shrincs/*/*,shrimps/*/*,bonsai/*/*,lean/*/*,128f/*/*,kat/*,ui/progress-paint*",
        repeat=2,
        backends=("shrincs", "shrimps", "bonsai", "lean", "128f"),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "all": ExperimentSet(
        "every parameter set in one build per world, secmon, then the kernel: "
        "the same benchmarks as the per-set builds, to see what narrowing a "
        "world to its sets changes",
        ("all-secmon", "all-kernel"),
        "*/sha2-opt/*,*/blake2/*,*/sha2-hw-*/*,kat/*,ui/progress-paint*",
        repeat=2,
        backends=("128s", "128f", "shrincs", "bonsai", "lean", "shrimps"),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "all-in-one": ExperimentSet(
        "every parameter set in both worlds of one firmware (a single flash): "
        "the same benchmarks as the set all",
        ("all-both",),
        "*/sha2-opt*/*,*/blake2*/*,*/sha2-hw-*/*,kat/*,ui/progress-paint*",
        repeat=2,
        backends=("128s", "128f", "shrincs", "bonsai", "lean", "shrimps"),
        footprint_refs=("baseline",),
        build_args="--disable-animation false",
    ),
    "default-check": ExperimentSet(
        "the default build (C digests) against the previous one (assembly, -Os)",
        ("asm", "baseline", "asm"),
        HW16,
        repeat=2,
    ),
    "c-final": ExperimentSet(
        "the C candidates against the assembly at the same level: the "
        "assembly at -O2, C at -O2 with the inline-assembly context restore, "
        "and with the seed block in inline assembly too",
        (
            "asm",
            "asm-o2",
            "secmon-c-final-o2",
            "baseline",
            "asm",
        ),
        HW16,
        repeat=2,
    ),
    "layout": ExperimentSet(
        "the n = 16 cost of a more general secmon (the n != 16 dispatch, n <= 20 "
        "sizes) against moving the assembly (code layout); the baseline before "
        "and after. (-falign-* does nothing at -Os, so alignment is not a "
        "variant.)",
        (
            "baseline",
            "secmon-dispatch",
            "secmon-n20-sizes",
            "secmon-layout256",
            "baseline",
        ),
        HW16,
        repeat=2,
    ),
    "tops16-check": ExperimentSet(
        "secmon n <= 20 without SLH_HW_TOPS16 (the default there) against the "
        "baseline, before and after",
        ("baseline", "secmon-n20-no-tops16", "baseline"),
        f"{HW16},{HW_DRAFTS}",
        repeat=2,
    ),
    "isolation": ExperimentSet(
        "what slows n = 16 in a more general secmon: limits, dispatch, layout, "
        "stack placement; the baseline before and after",
        (
            "baseline",
            "secmon-kh",
            "secmon-n20-sizes",
            "secmon-dispatch",
            "secmon-layout256",
            "secmon-stack8",
            "secmon-stack16",
            "secmon-stack32",
            "baseline",
        ),
        HW16,
        repeat=2,
    ),
}


def sh(args: t.Sequence[str], cwd: Path, env: dict[str, str] | None = None, log=None):
    e = dict(os.environ)
    for k in list(e):
        if k.startswith(
            ("SLH_PROFILE_", "SLH_DEFINES", "SLH_HW_CFLAGS", "SLH_KERNEL_INSTANCES")
        ):
            del e[k]  # only the variant's own
    e.update(env or {})
    r = subprocess.run(args, cwd=cwd, env=e, stdout=log, stderr=subprocess.STDOUT)
    if r.returncode:
        raise click.ClickException(f"{' '.join(args)} failed ({r.returncode})")


def build(
    name: str, model: str, build_args: str, out: Path, keep_maps: bool = True
) -> Path:
    v = VARIANTS[name]
    click.echo(f"[{name}] build: {v.env or 'default'}")
    with open(out / f"{name}.build.log", "w") as log:
        sh(
            ["cargo", "xtask", "build", "firmware", "-m", model, *build_args.split()],
            CORE / "embed",
            v.env,
            log,
        )
    art = CORE / "build" / "artifacts" / model.upper()
    fw = out / f"{name}.bin"
    fw.write_bytes((art / "firmware.bin").read_bytes())
    # The maps, to trace a footprint difference to its sections.
    for world in slh_footprint.WORLDS if keep_maps else ():
        if (art / f"{world}.map").exists():
            (out / f"{name}.{world}.map").write_bytes(
                (art / f"{world}.map").read_bytes()
            )
    return fw


def devices() -> str:
    r = subprocess.run(["trezorctl", "list"], capture_output=True, text=True)
    return r.stdout


def wait(pred: t.Callable[[str], bool], what: str, timeout: float = 180) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred(devices()):
            return
        time.sleep(2)
    raise click.ClickException(f"timed out waiting for {what}")


def flash(fw: Path, out: Path) -> None:
    with open(out / "flash.log", "a") as log:
        # The device leaves the bus while the test tears down, so pytest
        # often fails after the reboot worked: the bootloader appearing is
        # what counts.
        try:
            sh(
                [
                    "pytest",
                    TEST,
                    "-k",
                    "test_slh_reboot_to_bootloader",
                    "-o",
                    "addopts=",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                ],
                ROOT,
                {"SLH_BENCH_REBOOT": "1"},
                log,
            )
        except click.ClickException:
            pass
        wait(lambda d: "bootloader" in d, "the bootloader")
        for attempt in range(3):
            try:
                sh(["trezorctl", "firmware", "update", "-f", str(fw)], ROOT, None, log)
                break
            except click.ClickException:
                if attempt == 2:
                    raise
                time.sleep(10)
    wait(lambda d: bool(d.strip()) and "bootloader" not in d, "the firmware")
    time.sleep(5)


def fw_hash(fw: Path) -> str:
    """Short hash of a firmware image: the key of its cached results."""
    import hashlib

    return hashlib.sha256(fw.read_bytes()).hexdigest()[:8]


def finished(fw: Path, names: str, repeat: int, out: Path) -> bool:
    """Whether every benchmark the patterns selected on this firmware has
    its cached result (then it needs neither flashing nor running)."""
    import hashlib

    h = fw_hash(fw)
    key = hashlib.sha256(f"{names}|{repeat}".encode()).hexdigest()[:8]
    sel = out / "results" / f"{h}__selected__{key}.json"
    if not sel.exists():
        return False
    chosen = json.loads(sel.read_text())["names"]
    return all(
        (out / "results" / f"{h}__{('slh/' + n).replace('/', '_')}.json").exists()
        for n in chosen
    )


def bench(
    label: str, names: str, repeat: int, out: Path, fw: Path | None = None
) -> dict:
    """The benchmarks into <label>.json. A failed attempt (the device not
    found right after flashing, a lost link) is retried; results already
    saved are kept (test_slh_names resumes)."""
    path = out / f"{label}.json"
    for attempt in range(3):
        try:
            wait(lambda d: bool(d.strip()) and "bootloader" not in d, "the device")
            with open(out / f"{label}.bench.log", "a") as log:
                sh(
                    [
                        "pytest",
                        TEST,
                        "-k",
                        "test_slh_names",
                        "-o",
                        "addopts=",
                        "-q",
                        "-p",
                        "no:cacheprovider",
                    ],
                    ROOT,
                    {
                        "SLH_BENCH_NAMES": names,
                        "SLH_BENCH_REPEAT": str(repeat),
                        "SLH_BENCH_JSON": str(path),
                        "SLH_BENCH_CACHE_DIR": str((out / "results").resolve()),
                        "SLH_BENCH_FW_HASH": fw_hash(fw) if fw else "",
                        "PYTEST_TIMEOUT": "14400",
                    },
                    log,
                )
            break
        except click.ClickException:
            if attempt == 2:
                raise
            click.echo(f"[{label}] benchmarks failed, retrying")
            time.sleep(15)
    return json.loads(path.read_text())


def report(out: Path) -> str:
    meta = json.loads((out / "experiments.json").read_text())
    exps = []
    for label, name in meta["runs"]:
        p = out / f"{label}.json"
        if not p.exists():
            continue
        r = json.loads(p.read_text())
        fp = out / f"{name}.footprint.json"
        if fp.exists():
            r["footprint"] = json.loads(fp.read_text())
        exps.append((label, VARIANTS[name].what, r))
    s = SETS[meta["set"]]
    text = [f"# {meta['set']}: {s.what}\n", f"{meta['model']}\n"]
    if s.backends:
        names = dict(meta["runs"])
        runs = [(lbl, VARIANTS[names[lbl]].world, r) for lbl, _, r in exps]
        for params in s.backends:
            text.append(
                slh_tables.backend_table(runs, params, s.reference, meta["model"])
                + "\n"
            )
            text.append(slh_tables.stepped_table(runs, params, meta["model"]))
    fps = []
    for name in [*s.footprint_refs, *(n for _, n in meta["runs"])]:
        fp = out / f"{name}.footprint.json"
        if fp.exists() and name not in [f[0] for f in fps]:
            fps.append((name, VARIANTS[name].what, json.loads(fp.read_text())))
    if s.footprint_refs and fps:
        text.append(slh_tables.footprint_table(fps) + "\n")
    if not s.backends:  # its own tables above instead of the generic summary
        text.append(slh_tables.experiments_report(exps))
    if not s.backends:  # its own tables above, with the world of each build
        for label, _, r in exps:
            text.append(f"## {label}\n")
            text.append(slh_tables.scheme_report(r, meta["model"]))
    md = "\n".join(text)
    (out / "report.md").write_text(md)
    return md


@click.group()
def cli() -> None:
    """SLH framework variants: build, measure, report (see the module doc)."""


@cli.command("list")
def list_cmd() -> None:
    """The variants and the experiment sets."""
    click.echo("Variants:")
    for n, v in VARIANTS.items():
        click.echo(f"  {n:20s} {v.what}\n  {'':20s} {v.env or '(no variables)'}")
    click.echo("\nSets:")
    for n, s in SETS.items():
        click.echo(f"  {n:12s} {s.what}\n  {'':12s} {', '.join(s.variants)}")


@cli.command("build")
@click.argument("variant")
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option(
    "--build-args", default="--benchmark --bootloader-devel -p test", show_default=True
)
@click.option("-o", "--out", type=click.Path(file_okay=False), default="slh-build")
def build_cmd(variant: str, model: str, build_args: str, out: str) -> None:
    """Build one variant (e.g. baseline) and print its footprint."""
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    fw = build(variant, model, build_args, o)
    fp = slh_footprint.footprint(model)
    (o / f"{variant}.footprint.json").write_text(json.dumps(fp, indent=2))
    click.echo(
        f"{fw}\n{json.dumps({w: {k: v[k] for k in ('flash', 'ram', 'stack')} for w, v in fp.items()})}"
    )


@cli.command("run")
@click.argument("set_name")
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option(
    "--build-args", default="--benchmark --bootloader-devel -p test", show_default=True
)
@click.option("-o", "--out", type=click.Path(file_okay=False), default=None)
@click.option("--repeat", type=int, default=None, help="Default: the set's.")
@click.option("--no-flash", is_flag=True, help="Build and footprint only.")
@click.option(
    "--restore/--no-restore",
    default=True,
    show_default=True,
    help="Flash the baseline at the end.",
)
@click.option("--from", "start", help="Resume at this run label (earlier ones kept).")
def run_cmd(set_name, model, build_args, out, repeat, no_flash, restore, start) -> None:
    """Run an experiment set (see `list`)."""
    s = SETS[set_name]
    o = Path(out or f"slh-experiments/{set_name}")
    o.mkdir(parents=True, exist_ok=True)
    runs: list[tuple[str, str]] = []
    built: dict[str, Path] = {}
    for name in s.footprint_refs:
        if start is None or not (o / f"{name}.footprint.json").exists():
            built[name] = build(name, model, f"{build_args} {s.build_args}", o)
            fp = slh_footprint.footprint(model)
            (o / f"{name}.footprint.json").write_text(json.dumps(fp, indent=2))
    for i, name in enumerate(s.variants):
        label = name if name not in [n for _, n in runs] else f"{name}-{i}"
        runs.append((label, name))
        meta = {"set": set_name, "model": model, "runs": runs}
        (o / "experiments.json").write_text(json.dumps(meta, indent=2))
        if start is not None:
            if label != start:
                continue  # an earlier run, kept
            start = None
        if name not in built:
            built[name] = build(name, model, f"{build_args} {s.build_args}", o)
            fp = slh_footprint.footprint(model)
            (o / f"{name}.footprint.json").write_text(json.dumps(fp, indent=2))
        if no_flash:
            continue
        click.echo(f"[{label}] flash")
        flash(built[name], o)
        click.echo(f"[{label}] benchmarks: {s.names} x{repeat or s.repeat}")
        bench(label, s.names, repeat or s.repeat, o, built[name])
        report(o)
    if restore and not no_flash and s.variants[-1] != "baseline":
        fw = built.get("baseline") or build(
            "baseline", model, f"{build_args} {s.build_args}", o
        )
        flash(fw, o)
    click.echo(report(o) if not no_flash else f"built in {o}")


# The suite. Phase 1 builds every set's narrow firmware (both worlds), the
# whole-set ones and the default one for their footprint; phase 2 flashes
# one firmware, suite-one, whose kernel carries the generic signer and a
# narrow copy per set and whose secmon carries SLH-DSA-128s.
SUITE_SETS = (
    "128s",
    "128f",
    "shrincs",
    "128s-shrincs",
    "bonsai",
    "leansphincs",
    "shrincs-shrimps",
    "shrincs-drafts",
    "shrincs-drafts-128f",
    "all",
    "all-in-one",
)
SUITE_TIMING = "suite-one"
SUITE_PARAMS = ("128s", "128f", "shrincs", "bonsai", "lean", "shrimps")
SUITE_BUILD_ARGS = "--benchmark --bootloader-devel -p test --disable-animation false"


def suite_names() -> str:
    """Keygen and signing with progress (USB on and masked) on every
    backend and copy of the signer, SHRIMPS signing in one call (PORS+FP
    has no steps), the hash KATs."""
    pats = []
    for params in SUITE_PARAMS:
        pats += [
            f"{params}/*/keygen-progress*",
            f"{params}/*/sign-progress*",
            f"{params}/*/sign-cached-progress*",
        ]
    pats += ["shrimps/*/sign-cached", "shrimps/*/sign-cached-usb-masked"]
    return ",".join(pats + ["kat/*"])


def suite_report(out: Path, model: str) -> str:
    builds = json.loads((out / "suite.json").read_text())["builds"]
    fps = []
    for name in builds:
        fp = out / f"{name}.footprint.json"
        if fp.exists():
            fps.append((name, VARIANTS[name].what, json.loads(fp.read_text())))
    text = [
        "# SLH suite: footprint of every build, then keygen and signing with "
        "the progress bar\n",
        f"{model}; progress: border only, skipped while the display is busy, "
        "FORS in one step\n",
    ]
    if fps:
        text.append(slh_tables.footprint_table(fps) + "\n")
    one = out / f"{SUITE_TIMING}.footprint.json"
    copies = (
        json.loads(one.read_text()).get("kernel", {}).get("instances", {})
        if one.exists()
        else {}
    )
    if copies:
        rows = [
            "The kernel's narrow copies in the timing firmware (each beside the "
            "generic signer; stack as its narrow kernel build):\n",
            "| copy | flash | RAM | narrow kernel build |",
            "|---|---:|---:|---|",
        ]
        for n, (name, _) in enumerate(KERNEL_INSTANCES, 1):
            c = copies.get(str(n))
            if c:
                rows.append(
                    f"| {name} | {c['flash']:,} B | {c['ram']:,} B | {name}-kernel |"
                )
        text.append("\n".join(rows) + "\n")
    res = out / f"{SUITE_TIMING}.json"
    if res.exists():
        r = json.loads(res.read_text())
        text.append(
            f"## Timings ({SUITE_TIMING}: {VARIANTS[SUITE_TIMING].what})\n\n"
            "Per set: the kernel's generic signer (sha2-opt) in absolute values, "
            "its narrow copies (~<copy>), secmon (@secmon, the HASH backends: "
            "128s only) against it.\n"
        )
        for params in SUITE_PARAMS:
            text.append(
                slh_tables.backend_table(
                    [(SUITE_TIMING, "", r)],
                    params,
                    "sha2-opt",
                    model,
                    slh_tables.SUITE_COLS,
                )
                + "\n"
            )
    md = "\n".join(text)
    (out / "report.md").write_text(md)
    return md


@cli.command("suite")
@click.option("-m", "--model", default="T3W1", show_default=True)
@click.option("--build-args", default=SUITE_BUILD_ARGS, show_default=True)
@click.option("-o", "--out", type=click.Path(file_okay=False), default="slh-suite")
@click.option("--repeat", type=int, default=2, show_default=True)
@click.option(
    "--footprint-only", is_flag=True, help="Phase 1 only: builds, footprint table."
)
@click.option("--rebuild", is_flag=True, help="Build again what is already built.")
def suite_cmd(model, build_args, out, repeat, footprint_only, rebuild):
    """Phase 1: build the default firmware, every set's narrow firmware
    (SUITE_SETS) and the timing firmware, measure each one's SLH flash, RAM
    and stack, print the footprint table. Phase 2: flash the timing
    firmware (one flash) and time keygen and signing with the progress bar
    on every backend and copy of the signer; then flash the default
    firmware back. Keeps the firmware files, footprints, results and
    report.md; deletes maps and logs once done with them (a failed step
    keeps its log). Results are saved as they arrive; a rerun resumes."""
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    builds = ["baseline"]
    for name in SUITE_SETS:
        builds += [v for v in SETS[name].variants if v not in builds]
    builds.append(SUITE_TIMING)
    (o / "suite.json").write_text(json.dumps({"builds": builds}))

    def done_with(path: Path) -> None:
        path.unlink(missing_ok=True)

    # Phase 1: every build and its footprint, before the device is touched.
    for name in builds:
        fw = o / f"{name}.bin"
        if rebuild or not fw.exists() or not (o / f"{name}.footprint.json").exists():
            build(name, model, build_args, o, keep_maps=False)
            fp = slh_footprint.footprint(model)
            (o / f"{name}.footprint.json").write_text(json.dumps(fp, indent=2))
            done_with(o / f"{name}.build.log")
    click.echo(suite_report(o, model))
    if footprint_only:
        return
    # Phase 2: one flash, every timing; results cached per firmware image
    # and benchmark (<out>/results), so a rerun continues where it stopped
    # and a finished firmware is neither flashed nor run again.
    fw = o / f"{SUITE_TIMING}.bin"
    names = suite_names()
    if finished(fw, names, repeat, o):
        click.echo(f"[{SUITE_TIMING}] {fw_hash(fw)}: every result cached")
    else:
        click.echo(f"[{SUITE_TIMING}] flash ({fw_hash(fw)})")
        flash(fw, o)
        done_with(o / "flash.log")
        click.echo(f"[{SUITE_TIMING}] benchmarks: {names} x{repeat}")
        bench(SUITE_TIMING, names, repeat, o, fw)
        done_with(o / f"{SUITE_TIMING}.bench.log")
        click.echo("[baseline] flash")
        flash(o / "baseline.bin", o)
        done_with(o / "flash.log")
    click.echo(suite_report(o, model))
    click.echo(f"report: {o / 'report.md'}")


@cli.command("report")
@click.argument("out", type=click.Path(exists=True, file_okay=False))
def report_cmd(out: str) -> None:
    """Rewrite and print report.md of a run."""
    click.echo(report(Path(out)))


if __name__ == "__main__":
    cli()
