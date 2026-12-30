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

"""Names of the SLH-DSA benchmarks.

A --benchmark firmware lists all its benchmarks in one message of limited
size, so it lists the SLH-DSA ones by number, "slh/0/4/103", and adds entries
that name the numbers, "slh:p=128s,shrincs,..." (core/src/apps/benchmark/slh.py).
readable() gives the names people, the tools and the result files use,
"slh/128s/rust-sha2-hw/sign-cached-usb-masked", with what to send for each.
"""

from __future__ import annotations

import typing as t

PREFIX = "slh/"
LEGEND = "slh:"


def _flags(code: int, flags: t.Sequence[tuple[int, str]]) -> tuple[int, str]:
    """The code without its flags, and what they add to the backend."""
    suffix = ""
    for bit, text in flags:
        if code & bit:
            code &= ~bit
            suffix += text
    return code, suffix


def readable(listed: t.Iterable[str]) -> dict[str, str]:
    """Readable name -> listed name of every benchmark in `listed`, the
    entries that only name the numbers left out. A name that is not numbered
    stands for itself, so a list of readable names passes through."""
    listed = list(listed)
    legend: dict[str, list[str]] = {}
    for name in listed:
        if name.startswith(LEGEND):
            key, _, value = name[len(LEGEND) :].partition("=")
            legend[key] = value.split(",")
    params = legend.get("p", [])
    variants = legend.get("v", [])
    ops = dict(item.split(":", 1) for item in legend.get("o", []))
    flags = [
        (int(bit, 16), text)
        for bit, text in (item.split(":", 1) for item in legend.get("f", []))
    ]

    order = [item.split(":", 1) for item in legend.get("o", [])]

    def group(name: str) -> dict[str, str]:
        """slh/<p>/<v>/<flags>:<mask>: one benchmark per mask bit, the
        i-th operation of the slh:o= entry."""
        head, _, mask_hex = name.rpartition(":")
        parts = head.split("/")
        try:
            fl, mask = int(parts[3], 16), int(mask_hex, 16)
        except (ValueError, IndexError):
            return {}
        out = {}
        for bit, (code, _) in enumerate(order):
            if mask >> bit & 1:
                listed = "slh/%s/%s/%x" % (parts[1], parts[2], int(code, 16) | fl)
                out[one(listed)] = listed
        return out

    def one(name: str) -> str:
        parts = name.split("/")
        if len(parts) != 4 or parts[0] != "slh":
            return name
        try:
            code, suffix = _flags(int(parts[3], 16), flags)
            backend = variants[int(parts[2])] + suffix
            if parts[1] == "k":
                return f"{PREFIX}kat/{backend}"
            return f"{PREFIX}{params[int(parts[1])]}/{backend}/{ops[format(code, 'x')]}"
        except (ValueError, IndexError, KeyError):
            return name

    out: dict[str, str] = {}
    for name in listed:
        if name.startswith(LEGEND):
            continue
        if name.startswith(PREFIX) and ":" in name:
            out.update(group(name))
        else:
            out[one(name)] = name
    return out
