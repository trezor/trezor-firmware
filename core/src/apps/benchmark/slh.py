import utime
from micropython import const
from trezorcrypto import slh_benchmark
from typing import TYPE_CHECKING

from trezor import ui
from trezor.messages import BenchmarkResult

if TYPE_CHECKING:
    from .benchmark import Benchmark

# Operations of slh_secure_bench (core/embed/sec/slh/inc/sec/slh_secure_bench.h).
KAT, KEYGEN, SIGN, SIGN_FULL, VERIFY, CHECK = 1, 2, 3, 4, 5, 6
OFFICIAL = 8  # official vectors: ACVP, BIP 363 (SHRINCS), ZIP 274, leanSPHINCS-128
# Signing in steps: begin (returns the total progress), step (the progress
# done), finish; the session stays in the secure world in between.
SIGN_BEGIN, SIGN_STEP, SIGN_FINISH = 12, 13, 14
# Key generation in steps, as signing.
KEYGEN_BEGIN, KEYGEN_STEP, KEYGEN_FINISH = 17, 18, 19
# Why a Rust variant's last operation failed (sec/slh_rust.h).
LAST_ERROR = 21
_OP_MASK = 0xFF
# Flag for the signing operations: the kernel masks the USB interrupt for
# the whole call (no effect on the emulator).
USB_MASKED = 0x100
# Not passed down: the operation runs with the USB stack stopped, between
# usb_stop() and usb_start(); the result is read with "last-result".
USB_STOPPED = 0x200
# Not passed down: sign in steps (SIGN_BEGIN ..) instead of one call, and
# with PROGRESS redraw the progress screen after every step (in the timed
# part, to measure what the updates cost).
STEPPED = 0x800
PROGRESS = 0x1000
# With PROGRESS: redraw only the progress border, not the whole screen
# (LayoutObj.paint_incremental).
BORDER = 0x2000
# With BORDER: skip a step's paint when the display has not shown the last
# frame yet (instead of waiting); the next paint catches up.
SKIP_BUSY = 0x4000
# Report the time spent in the progress paints of the run instead of the
# whole run (with PROGRESS).
PAINT_TIME = 0x8000
# With STEPPED: all of FORS in one step (SLH_STEPS_FORS_ONCE, 1 + d steps)
# instead of a step per tree (k + d); passed to the signer as
# SLH_SECURE_FLAG_FORS_ONCE.
FORS_ONCE = 0x10000
_C_FORS_ONCE = 0x200
# SLH_SECURE_FLAG_NO_CACHE: a stepped signature rebuilding every tree.
_C_NO_CACHE = 0x800
# With STEPPED: as SLH_SIGN_REDUNDANT (SLH_SECURE_FLAG_REDUNDANT), checked
# as the signer is built: the whole signature twice, compared and verified,
# or each FORS tree and layer twice (SLH_REDUNDANCY_INTERLEAVED).
REDUNDANT = 0x20000
_C_REDUNDANT = 0x10000
# Not passed down: with STEPPED, time every call apart too. The result is
# "<ms>;<begin us>;<step us>,<step us>,...;<finish us>": signing's steps
# are FORS tree 1..k then layer 1..d (bottom up), keygen's the parts of the
# top tree.
STEP_TIMES = 0x40000
# What the signer's world is built with (slh_benchmark.features).
_F_VERIFY, _F_REDUNDANT, _F_STEPS, _F_PER_STEP = 1, 2, 8, 0x20


# The progress bar at its cheapest (measured): only the border redrawn, a
# paint skipped while the display still shows the last frame, FORS in one
# step.
_PROGRESS = STEPPED | PROGRESS | BORDER | SKIP_BUSY | FORS_ONCE
LAST_RESULT = "slh/last-result"

# Hash backends and parameter sets, by their ids there. The SHA-2 backends
# all compute SLH-DSA-SHA2, "shake" computes SLH-DSA-SHAKE; "leansphincs128" and
# "leansphincs160" are leanSPHINCS as those EIPs specify it.
VARIANTS = (
    "sha2",
    "sha2-opt",
    "shake",
    "sha2-hw-reseed",
    "blake2",
    "sha2-small",
    "keccak",
    "keccak-c",
    # The Rust signer (rust/trezor-slh) next to the C one, where the build
    # has it (sec/src/slh_rust.rs): rust-sha2-hw where sha2-hw-reseed is,
    # rust-sha2 where the software SHA-2 is.
    "rust-sha2",
    "rust-blake2",
    "rust-keccak-c",
    "rust-sha2-hw",
    "rust-keccak",
    # The Rust signer on FIPS 205 SHAKE256, where built (SLH_RUST_SHAKE=1).
    "rust-shake",
    # Starknet L1's BLAKE2s instantiation, where built (SLH_HASH_BLAKE2S=1):
    # SLH-BLAKE2s-128s and SLH-BLAKE2s-128f on the C signer and the Rust
    # signer.
    "blake2s",
    "rust-blake2s",
    # Benchmark builds that compare the Keccak-f[1600] implementations
    # (SLH_KECCAK_RUNTIME=1): each Keccak variant on trezor-crypto's (-tc),
    # mldsa-native's (-mldsa), XKCP's (-xkcp) and hardware-wallet-benchmark's
    # (-eth) permutation, where the build has it.
    "keccak-tc",
    "keccak-c-tc",
    "rust-keccak-tc",
    "rust-keccak-c-tc",
    "keccak-mldsa",
    "keccak-c-mldsa",
    "rust-keccak-mldsa",
    "rust-keccak-c-mldsa",
    "keccak-xkcp",
    "keccak-c-xkcp",
    "rust-keccak-xkcp",
    "rust-keccak-c-xkcp",
    "keccak-eth",
    "keccak-c-eth",
    "rust-keccak-eth",
    "rust-keccak-c-eth",
)
# A Keccak implementation's suffix: the variant computes as its base.
_IMPLS = ("-tc", "-mldsa", "-xkcp", "-eth")


def _base(variant: str) -> str:
    """The variant without a Keccak implementation's suffix."""
    for s in _IMPLS:
        if variant.endswith(s) and "keccak" in variant:
            return variant[: -len(s)]
    return variant


# Backends of one set only: BLAKE2 is Bonsai's (ZIP 274), Keccak-256 over
# ADRS leanSPHINCS's of leanSPHINCS-128, over ADRSc that of leanSPHINCS-160;
# Starknet L1's BLAKE2s is the two FIPS 205 sets'.
_ONLY = {
    "blake2s": ("128s", "128f"),
    "blake2": ("bonsai",),
    "keccak": ("leansphincs128",),
    "keccak-c": ("leansphincs160",),
    "rust-blake2": ("bonsai",),
    "rust-keccak-c": ("leansphincs160",),
    "rust-keccak": ("leansphincs128",),
}


_ERR_OPS = (
    "-",
    "keygen",
    "sign",
    "verify",
    "sign-begin",
    "sign-step",
    "sign-finish",
    "keygen-begin",
    "keygen-step",
    "keygen-finish",
    "check",
    "kat",
    "official",
)
_ERR_WHY = (
    "refused",
    "InvalidParams",
    "BackendMismatch",
    "Unsupported",
    "BadLength",
    "BufferTooSmall",
    "Grinding",
    "RootMismatch",
    "Fault",
    "Locked",
    "NotRedundant",
    "Inactive",
    "unfinished",
    "sig differs",
    "PK.root differs",
    "rejected",
)


def _why(variant: int, params: int, work: bytearray | None) -> str:
    """Why a Rust variant's last operation failed, for the error message:
    " (rust <op> <reason> step <n> at <progress>/1000)"; "" for the C."""
    if not VARIANTS[variant].startswith("rust-"):
        return ""
    try:
        code = slh_benchmark.run_value(
            LAST_ERROR, variant, params, work if work is not None else bytearray()
        )
    except Exception:
        return ""
    if not code:
        return ""
    op = code >> 28
    return " (rust %s %s step %d at %d/1000)" % (
        _ERR_OPS[op] if op < len(_ERR_OPS) else str(op),
        _ERR_WHY[(code >> 24) & 0xF],
        (code >> 12) & 0xFFF,
        code & 0xFFF,
    )


RUST_STATS = 22
_STAT_NAMES = (
    "cyc",
    "F",
    "thash",
    "thash#",
    "T",
    "T#",
    "chain",
    "chain#",
    "wots",
    "wots#",
    "fleaf",
    "fleaf#",
    "ftree",
    "ftree#",
    "polls",
    "rng",
)


def _stats_reset(variant: int, params: int, work: bytearray) -> bool:
    """Resets the Rust HASH backend's counters; whether the build has them."""
    if not VARIANTS[variant].startswith("rust-"):
        return False
    return bool(slh_benchmark.run_value(RUST_STATS | 0xFF << 24, variant, params, work))


def _stats(op: int, variant: int, params: int, work: bytearray) -> str:
    """The counters as "<op>[name=value,...]"."""
    vals = [
        "%s=%d"
        % (n, slh_benchmark.run_value(RUST_STATS | i << 24, variant, params, work))
        for i, n in enumerate(_STAT_NAMES)
    ]
    return "%s[%s]" % (_OP_LABELS.get(op, str(op)), ",".join(vals))


def _hash(variant: str) -> str:
    """The backend's hash, whichever signer runs it (rust-*: the Rust one)
    and on whichever Keccak implementation (-tc, -mldsa, ...)."""
    variant = _base(variant)
    if variant.startswith("rust-"):
        for h in (
            "sha2-hw",
            "blake2s",
            "blake2",
            "keccak-c",
            "keccak",
            "sha2",
            "shake",
        ):
            if variant.endswith("-" + h):
                return "sha2-hw-reseed" if h == "sha2-hw" else h
    return variant


def _only(variant: str) -> tuple:
    """The sets a backend computes (BLAKE2: Bonsai's, Keccak: leanSPHINCS's)."""
    return _ONLY.get(_hash(variant), PARAMS)


# By slh_secure_params; a signer offers the sets it is built with (128f:
# SLH_HAVE_128F).
PARAMS = (
    "128s",
    "shrincs",
    "bonsai",
    "leansphincs128",
    "leansphincs160",
    "128f",
    # The trees of Bonsai and of leanSPHINCS-160 (EIP-8141) on SHA-256, in
    # builds with SLH_HAVE_SHA2HW_SETS: the SHA-2 backends only.
    "bonsai-sha2hw",
    "leansphincs160-sha2hw",
)
_TITLES = (
    "SLH-DSA-128s",
    "SHRINCS fallback",
    "Bonsai",
    "leanSPHINCS-128",
    "leanSPHINCS-160 standard",
    "SLH-DSA-128f",
    "Bonsai on SHA-256",
    "leanSPHINCS-160 on SHA-256",
)
# Networks using each scheme, by parameter set and the hash family they
# use it with, and that hash's name ("draft of SLH-DSA variants": which
# network uses which scheme).
_NETWORKS = {
    "128s": (
        ("sha2", "Solana, BNB Chain, Polygon, Sui", "SHA-2"),
        ("shake", "Polkadot", "SHAKE"),
        ("blake2s", "Starknet L1", "BLAKE2s"),
    ),
    "shrincs": (("sha2", "Bitcoin, Lightning, XRPL, Chia", "SHA-256"),),
    "bonsai": (("blake2", "Zcash", "BLAKE2"),),
    "leansphincs128": (("keccak", "Ethereum", "Keccak-256"),),
    "leansphincs160": (("keccak-c", "Ethereum", "Keccak-256"),),
    "128f": (
        ("sha2", "Starknet L1", "SHA-2"),
        ("blake2s", "Starknet L1", "BLAKE2s"),
    ),
}


def _title(variant: str, params: int) -> str:
    """The scheme's name: the set's, or SLH-BLAKE2s-128s / -128f on
    Starknet L1's BLAKE2s (not an SLH-DSA instantiation of FIPS 205)."""
    if _hash(variant) == "blake2s":
        return "SLH-BLAKE2s-" + PARAMS[params]
    return _TITLES[params]


def _networks(variant: str, params: str) -> str:
    """The networks line of the screen: the networks using this scheme with
    this backend's hash; with another hash, "<scheme> alt. candidate"."""
    variant = _hash(variant)
    family = "sha2" if variant.startswith("sha2") else variant
    entries = _NETWORKS.get(params, ())
    for fam, networks, _ in entries:
        if fam == family:
            return networks
    if entries:
        # Not the hash its networks use: an alternative candidate.
        return _TITLES[PARAMS.index(params)] + " alt. candidate"
    return "no network yet"


# The FIPS 205 sets get every operation; the SPHINCS-family drafts (cost
# models on the same signer) signing with the top tree cached, as their
# signers keep it, and the SHRINCS fallback also signing without it.
_FIPS_PARAMS = ("128s", "128f")
# Verify too for the sets signed with the top tree cached: the operation an
# instruction-counting emulator runs whole, to compare with the device.
_DRAFT_OPS = {
    "shrincs": (SIGN, SIGN_FULL),
    "bonsai": (SIGN, VERIFY),
    "leansphincs128": (SIGN, VERIFY),
    "leansphincs160": (SIGN, VERIFY),
    "bonsai-sha2hw": (SIGN, VERIFY),
    "leansphincs160-sha2hw": (SIGN, VERIFY),
}

# Benchmark name suffix of each timed operation.
OPS = (
    # Keygen and signing showing their progress, the cheapest way.
    ("keygen-progress", KEYGEN | _PROGRESS),
    ("keygen-progress-usb-masked", KEYGEN | _PROGRESS | USB_MASKED),
    ("sign-progress", SIGN_FULL | _PROGRESS),
    ("sign-progress-usb-masked", SIGN_FULL | _PROGRESS | USB_MASKED),
    ("sign-cached-progress", SIGN | _PROGRESS),
    ("sign-cached-progress-usb-masked", SIGN | _PROGRESS | USB_MASKED),
    # The same as SLH_SIGN_REDUNDANT: twice, compared, verified.
    ("sign-redundant-progress", SIGN_FULL | _PROGRESS | REDUNDANT),
    (
        "sign-redundant-progress-usb-masked",
        SIGN_FULL | _PROGRESS | REDUNDANT | USB_MASKED,
    ),
    ("sign-cached-redundant-progress", SIGN | _PROGRESS | REDUNDANT),
    (
        "sign-cached-redundant-progress-usb-masked",
        SIGN | _PROGRESS | REDUNDANT | USB_MASKED,
    ),
    # Every step timed apart (STEP_TIMES), FORS a step per tree.
    ("keygen-steptimes-usb-masked", KEYGEN | STEPPED | STEP_TIMES | USB_MASKED),
    ("sign-steptimes-usb-masked", SIGN_FULL | STEPPED | STEP_TIMES | USB_MASKED),
    (
        "sign-cached-steptimes-usb-masked",
        SIGN | STEPPED | STEP_TIMES | USB_MASKED,
    ),
    ("keygen", KEYGEN),
    ("sign", SIGN_FULL),
    ("sign-cached", SIGN),
    ("verify", VERIFY),
    ("sign-usb-masked", SIGN_FULL | USB_MASKED),
    ("sign-cached-usb-masked", SIGN | USB_MASKED),
    ("sign-usb-stopped", SIGN_FULL | USB_STOPPED),
    ("sign-cached-usb-stopped", SIGN | USB_STOPPED),
    ("sign-cached-stepped", SIGN | STEPPED),
    ("sign-cached-stepped-usb-masked", SIGN | STEPPED | USB_MASKED),
    ("sign-cached-stepped-progress", SIGN | STEPPED | PROGRESS),
    ("sign-cached-stepped-progress-usb-masked", SIGN | STEPPED | PROGRESS | USB_MASKED),
    (
        "sign-cached-stepped-border-usb-masked",
        SIGN | STEPPED | PROGRESS | BORDER | USB_MASKED,
    ),
    (
        "sign-cached-stepped-border-skip-usb-masked",
        SIGN | STEPPED | PROGRESS | BORDER | SKIP_BUSY | USB_MASKED,
    ),
    (
        "sign-cached-stepped-progress-painttime-usb-masked",
        SIGN | STEPPED | PROGRESS | PAINT_TIME | USB_MASKED,
    ),
    (
        "sign-cached-stepped-border-painttime-usb-masked",
        SIGN | STEPPED | PROGRESS | BORDER | PAINT_TIME | USB_MASKED,
    ),
    # FORS in one step: the same, USB interrupt masked.
    ("sign-cached-stepped-fors1-usb-masked", SIGN | STEPPED | FORS_ONCE | USB_MASKED),
    (
        "sign-cached-stepped-fors1-progress-usb-masked",
        SIGN | STEPPED | FORS_ONCE | PROGRESS | USB_MASKED,
    ),
    (
        "sign-cached-stepped-fors1-border-usb-masked",
        SIGN | STEPPED | FORS_ONCE | PROGRESS | BORDER | USB_MASKED,
    ),
    (
        "sign-cached-stepped-fors1-progress-painttime-usb-masked",
        SIGN | STEPPED | FORS_ONCE | PROGRESS | PAINT_TIME | USB_MASKED,
    ),
    (
        "sign-cached-stepped-fors1-border-painttime-usb-masked",
        SIGN | STEPPED | FORS_ONCE | PROGRESS | BORDER | PAINT_TIME | USB_MASKED,
    ),
)
# Signing in steps is registered for 128s and SHRINCS on the HASH backend
# only: every name goes into one BenchmarkNames reply, which must fit THP's
# 8,704-byte protobuf buffer (trezor/wire/thp/memory_manager.py); all of
# them would not. A build that offers one or two parameter sets
# (SLH_BENCH_PARAMS) has room: those sets in steps on every backend, with
# the USB interrupt masked, in both FORS modes.
_STEPPED_PARAMS = ("128s", "shrincs")
# FORS trees k and layers d of the FORS sets: a stepped signature takes
# k + d steps, or 1 + d with FORS in one (slh_sign_step). The progress bar
# moves by the work each step did.
_STEPS = {
    "128s": (14, 7),
    "shrincs": (10, 5),
    "bonsai": (18, 3),
    "leansphincs128": (24, 3),
    "leansphincs160": (17, 3),
    "128f": (33, 22),
    "bonsai-sha2hw": (18, 3),
    "leansphincs160-sha2hw": (17, 3),
}
# The world's SHA-2 backend: the HASH one, or where there is none (the
# coreapp, the emulator) the software one of the build (SLH_SMALL).
_STEPPED_VARIANTS = (
    "sha2-hw-reseed",
    "sha2-opt",
    "sha2-small",
    "rust-sha2-hw",
    "rust-sha2",
) + tuple(v for v in VARIANTS if v.endswith("-sha2-hw"))

_WHERE = {1: "kernel", 2: "secmon", 3: "emulator", 4: "coreapp"}

_OP_LABELS = {
    KEYGEN: "keygen",
    SIGN_FULL: "signing",
    SIGN: "signing, top tree cached",
    VERIFY: "verify",
}


# The work buffer (key, top-tree cache, signature) of the last backend and
# parameter set, so consecutive benchmarks of one pair skip the untimed
# keygen and signing their preparation would repeat. The key comes from a
# fixed seed, so a reused one is the same key.
_HAVE_KEY, _HAVE_SIG = 1, 2
_last = {}


def _work(variant: int, params: int) -> tuple[bytearray, int]:
    if _last.get("id") != (variant, params):
        _last.clear()  # free the previous pair's buffer first
        _last["id"] = (variant, params)
        _last["work"] = bytearray(slh_benchmark.work_bytes(variant, params))
        _last["state"] = 0
    return _last["work"], _last["state"]


# The part of the progress bar drawn before signing or keygen begins (of
# 1000), so the bar moves at once.
_FIRST_PART = const(20)


def _paint_progress(
    layout: ui.ProgressLayout,
    value: int,
    description: str,
    border: bool = False,
    skip_if_busy: bool = False,
) -> None:
    """The green progress loader of the screen naming the benchmark, at
    value (0..1000), drawn now. ProgressLayout.report() draws nothing in a
    build without animations (the -p test build the benchmarks run in)."""
    if ui.CURRENT_LAYOUT is not layout:
        layout.start()
    # The description goes with every event: an empty one would replace it.
    layout.layout.progress_event(value, description)
    if border:
        # Only the border, once both frame buffers hold the rest.
        layout.layout.paint_incremental(skip_if_busy)
    else:
        layout.layout.paint()
    layout.value = value


class SlhDsaBenchmark:
    """One SLH-DSA operation of one hash backend and parameter set, run in
    the secure world where the HASH peripheral is reachable. The key comes
    from a fixed seed and the message is fixed, so every run does the same
    work. "sign" rebuilds every tree; "sign-cached" takes the top tree's
    leaves from keygen; "-usb-masked" masks the USB interrupt meanwhile,
    "-usb-stopped" stops the USB stack meanwhile (the result is then read
    with LAST_RESULT). Signatures are checked against known answers after
    the timed part."""

    # Each request times one operation (seconds for 128s in software).
    minimum_duration_us = 0

    def __init__(self, variant: int, params: int, op: int) -> None:
        self.variant = variant
        self.params = params
        self.op = op
        self.usb_stopped = bool(op & USB_STOPPED)
        self.where = _WHERE.get(slh_benchmark.where(variant, params, 0), "?")
        self.per_step = bool(slh_benchmark.features(variant, params) & _F_PER_STEP)

    def screen(self) -> tuple[str, str]:
        # The operation first: the lines below it may not fit.
        what = _OP_LABELS[self.op & _OP_MASK]
        if self.op & REDUNDANT:
            what += ", redundant per step" if self.per_step else ", redundant"
        if self.op & PROGRESS:
            # The progress screen has room for two lines under the title.
            return (
                _title(VARIANTS[self.variant], self.params),
                what + "\n" + VARIANTS[self.variant] + ", " + self.where,
            )
        lines = [
            what,
            VARIANTS[self.variant] + ", " + self.where,
            _networks(VARIANTS[self.variant], PARAMS[self.params]),
        ]
        if self.op & STEPPED:
            lines.append(
                "in steps, progress shown" if self.op & PROGRESS else "in steps"
            )
        # Only the variants that change USB say so.
        if self.usb_stopped:
            lines.append("USB stopped")
        elif self.op & USB_MASKED:
            lines.append("USB IRQ masked")
        return (_title(VARIANTS[self.variant], self.params), "\n".join(lines))

    def _why(self) -> str:
        return _why(self.variant, self.params, self.work)

    def _run_stepped(self, op: int) -> None:
        flags = op & USB_MASKED
        args = (self.variant, self.params, self.work)
        keygen = op & _OP_MASK == KEYGEN
        once = _C_FORS_ONCE if op & FORS_ONCE else 0
        if keygen:
            begin, step_op, finish = KEYGEN_BEGIN, KEYGEN_STEP, KEYGEN_FINISH
            steps = 0  # by the top tree's size (up to 8)
        else:
            begin, step_op, finish = SIGN_BEGIN, SIGN_STEP, SIGN_FINISH
            begin |= once | (_C_NO_CACHE if op & _OP_MASK == SIGN_FULL else 0)
            k, d = _STEPS[PARAMS[self.params]]
            steps = (1 if once else k) + d
            if op & REDUNDANT:
                begin |= _C_REDUNDANT
                if not self.per_step:
                    steps = 2 * steps  # two passes, compared in the last
        times = op & STEP_TIMES
        t = utime.ticks_us()
        if self.layout is not None:
            # A first part of the bar at once: begin can take long before
            # the first step reports (leanSPHINCS grinds R there).
            t0 = utime.ticks_us()
            _paint_progress(
                self.layout, _FIRST_PART, self.description, bool(self.op & BORDER)
            )
            self.paint_us += utime.ticks_diff(utime.ticks_us(), t0)
        total = slh_benchmark.run_value(begin | flags, *args)
        if not total:
            raise ValueError("SLH-DSA operation failed" + self._why())
        if times:
            self.begin_us = utime.ticks_diff(utime.ticks_us(), t)
            self.step_us = []
        done = step = 0
        while done < total:
            t = utime.ticks_us()
            done = slh_benchmark.run_value(step_op | flags, *args)
            if not done:
                raise ValueError("SLH-DSA operation failed" + self._why())
            if times:
                self.step_us.append(utime.ticks_diff(utime.ticks_us(), t))
            step += 1
            if self.layout is not None:
                # The bar by work done (FORS ~5%, each layer its share),
                # after the first part.
                t0 = utime.ticks_us()
                _paint_progress(
                    self.layout,
                    _FIRST_PART + done * (1000 - _FIRST_PART) // total,
                    self.description,
                    bool(self.op & BORDER),
                    bool(self.op & SKIP_BUSY),
                )
                self.paint_us += utime.ticks_diff(utime.ticks_us(), t0)
        if self.layout is not None and self.op & SKIP_BUSY:
            # The last paint may have been skipped: show the full bar.
            self.layout.layout.paint_incremental(False)
        t = utime.ticks_us()
        if (steps and step != steps) or not slh_benchmark.run_value(
            finish | flags, *args
        ):
            raise ValueError("SLH-DSA operation failed" + self._why())
        if times:
            self.finish_us = utime.ticks_diff(utime.ticks_us(), t)
        _last["state"] |= _HAVE_KEY if keygen else _HAVE_SIG

    def _run(self, op: int) -> None:
        op &= ~USB_STOPPED
        if op & STEPPED:
            self._run_stepped(op)
            return
        op &= ~(STEPPED | PROGRESS)
        if not slh_benchmark.run(op, self.variant, self.params, self.work):
            raise ValueError("SLH-DSA operation failed" + self._why())
        op &= _OP_MASK
        if op == KEYGEN:
            _last["state"] |= _HAVE_KEY
        elif op in (SIGN, SIGN_FULL):
            _last["state"] |= _HAVE_SIG

    def prepare(self) -> None:
        self.work, state = _work(self.variant, self.params)
        self.layout = None
        self.paint_us = 0
        if self.op & PROGRESS:
            # Drawn here, before the timer starts; its updates are timed.
            from trezor.ui.layouts.progress import progress

            title, self.description = self.screen()
            self.layout = progress(self.description, title=title)
            _paint_progress(self.layout, 0, self.description)
        op = self.op & _OP_MASK
        if op != KEYGEN and not state & _HAVE_KEY:
            self._run(KEYGEN)
        if op == VERIFY and not state & _HAVE_SIG:
            self._run(SIGN_FULL)

    def run(self) -> None:
        self._run(self.op)

    def run_usb_stopped(self, name: str) -> BenchmarkResult:
        """Run with the USB stack stopped. The device leaves the bus, so the
        reply to this request is normally lost: the result is kept outside
        the heap for LAST_RESULT, which the host asks after reconnecting."""
        import storage.device
        import usb

        from .benchmark import run_benchmark

        slh_benchmark.stash(None)
        usb.bus.close()  # usb_stop()
        try:
            kept = name + " " + str(run_benchmark(self).value)
        except Exception:
            kept = name + " FAILED"
        finally:
            usb.bus.open(storage.device.get_device_id())  # usb_start()
        slh_benchmark.stash(kept)
        return BenchmarkResult(value="usb-stopped", unit="")

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        if (self.op & _OP_MASK) in (SIGN, SIGN_FULL):
            self._run(CHECK)
        del self.work
        self.layout = None
        # Milliseconds to the microsecond the timer counts, without floats.
        us = duration_us // repetitions
        if self.op & PAINT_TIME:
            us = self.paint_us // repetitions
        value = f"{us // 1000}.{us % 1000:03d}"
        if self.op & STEP_TIMES:
            # One repetition (minimum_duration_us 0): its own steps.
            steps = ",".join(str(x) for x in self.step_us)
            value += f";{self.begin_us};{steps};{self.finish_us}"
            del self.step_us
        return BenchmarkResult(value=value, unit="ms")


def _official(variant: str, params: str) -> str | None:
    """Source of the official vectors for a set and backend, if any."""
    variant = _hash(variant)
    if params in _FIPS_PARAMS and variant not in ("blake2", "blake2s"):
        return "ACVP"
    if params == "shrincs" and variant.startswith("sha2"):
        return "BIP 363"
    if params == "bonsai" and variant == "blake2":
        return "ZIP 274"
    if params == "leansphincs128" and variant == "keccak":
        return "EIP-8504"
    if params == "leansphincs160" and variant == "keccak-c":
        return "EIP-8141"
    return None


class SlhDsaKnownAnswers:
    """One parameter set's test vectors on one backend. Official ones where
    they exist (slh_secure_bench_official.h): an ACVP keygen and signing
    vector for SLH-DSA, the BIP's keygen and stateless signing vector for
    SHRINCS, each signature verified and a tampered one rejected. Then the
    benchmark key: keygen from the fixed seed, signing with the top tree
    cached, PK.root and SHA-256(signature) against the known answers
    (slh_secure_bench_vectors.h), and verification. "ACVP ok", "BIP ok"
    or "ok" (no official vectors: the drafts' cost models), else an
    error."""

    minimum_duration_us = 0

    def __init__(self, variant: int, params: int) -> None:
        self.variant = variant
        self.params = params
        self.where = _WHERE.get(slh_benchmark.where(variant, params, 0), "?")
        self.stats = ""

    def screen(self) -> tuple[str, str]:
        return (
            _title(VARIANTS[self.variant], self.params),
            VARIANTS[self.variant]
            + ", "
            + self.where
            + "\n"
            + _networks(VARIANTS[self.variant], PARAMS[self.params])
            + "\ntest vectors",
        )

    def prepare(self) -> None:
        self.work, _ = _work(self.variant, self.params)

    def run(self) -> None:
        self.official = _official(VARIANTS[self.variant], PARAMS[self.params])
        ops = (KEYGEN, SIGN, CHECK, VERIFY)
        if self.official:
            ops = (OFFICIAL,) + ops
        stats = []
        for op in ops:
            # Rust variants built with SLH_RUST_HW_STATS=1: the HASH backend's
            # counters per operation, in the result.
            counted = _stats_reset(self.variant, self.params, self.work)
            if not slh_benchmark.run(op, self.variant, self.params, self.work):
                raise ValueError(
                    "SLH-DSA test vectors differ"
                    + _why(self.variant, self.params, self.work)
                )
            if counted and op in (KEYGEN, SIGN, VERIFY):
                stats.append(_stats(op, self.variant, self.params, self.work))
        self.stats = " ".join(stats)
        _last["state"] |= _HAVE_KEY | _HAVE_SIG

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        del self.work
        value = (self.official + " ok") if self.official else "ok"
        if self.stats:
            value = self.stats + " " + value
        return BenchmarkResult(value=value, unit="")


class SlhDsaKat:
    """Known answers of one hash backend's F, H, PRF, T, chain and WOTS leaf
    (sec/slh/bench/slh_bench_vectors.h), in the secure world."""

    minimum_duration_us = 0

    def __init__(self, variant: int, params: int) -> None:
        self.variant = variant
        self.params = params  # any set the backend runs, to reach its world

    def screen(self) -> tuple[str, str]:
        return ("SLH-DSA", VARIANTS[self.variant] + "\nknown answers")

    def prepare(self) -> None:
        pass

    def run(self) -> None:
        if not slh_benchmark.run(KAT, self.variant, self.params, None):
            raise ValueError(
                "SLH-DSA known answers differ" + _why(self.variant, self.params, None)
            )

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        return BenchmarkResult(value="ok", unit="")


class SlhDsaProgressPaint:
    """The progress screen alone: 21 steps of the progress loader (as a 128s
    stepped signature draws them), with no signing in between, redrawing the
    whole screen or only the border. Separates what a paint costs from what
    it costs the signer afterwards (its caches refilled)."""

    minimum_duration_us = 0
    steps = 21

    def __init__(self, border: bool) -> None:
        self.border = border

    def screen(self) -> tuple[str, str]:
        how = "border only" if self.border else "whole screen"
        return ("Progress paint", how + "\nno signing")

    def prepare(self) -> None:
        from trezor.ui.layouts.progress import progress

        title, self.description = self.screen()
        self.layout = progress(self.description, title=title)
        _paint_progress(self.layout, 0, self.description)
        # The two full paints the incremental path needs before it starts.
        _paint_progress(self.layout, 1, self.description)

    def run(self) -> None:
        for step in range(1, self.steps + 1):
            _paint_progress(
                self.layout, step * 1000 // self.steps, self.description, self.border
            )

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        del self.layout
        us = duration_us // repetitions
        return BenchmarkResult(value=f"{us // 1000}.{us % 1000:03d}", unit="ms")


class SlhDsaLastResult:
    """The result of the last "-usb-stopped" benchmark, handed out once."""

    minimum_duration_us = 0

    def screen(self) -> tuple[str, str]:
        return ("SLH-DSA", "last result")

    def prepare(self) -> None:
        pass

    def run(self) -> None:
        pass

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        kept = slh_benchmark.stash(None)
        if kept is None:
            raise ValueError("No result")
        name, value = kept.rsplit(" ", 1)
        if value == "FAILED":
            raise ValueError(name + " failed")
        return BenchmarkResult(value=value, unit="ms")


# The list of benchmarks goes to the host in one BenchmarkNames reply, which
# must fit THP's 8,704-byte buffer (trezor/wire/thp/memory_manager.py).
# Spelled out for every parameter set, backend and operation the names would
# not, so a benchmark is listed by its numbers:
#   slh/<params>/<backend>/<operation, hex>
#   slh/k/<backend>/0                 the hash-level known answers
# (the indices of PARAMS and VARIANTS, the operations of OPS), and three
# entries that are not benchmarks give the host the words:
#   slh:p=128s,shrincs,...            the parameter sets, by number
#   slh:v=sha2,sha2-opt,...           the backends, by number
#   slh:o=2:keygen,4:sign,...         hex:name of every operation
# core/tools/slh_names.py turns the list back into
# slh/128s/sha2-hw-reseed/sign-cached-usb-masked and so on, which is what the
# tools, the tests and the result files call a benchmark.
def _name(p: int, v: int, code: int) -> str:
    return "slh/%d/%d/%x" % (p, v, code)


# The operations a (parameter set, backend) offers: bit i the i-th of OPS,
# then OFFICIAL, the order of the slh:o= entry.
_OFFICIAL_BIT = len(OPS)
_GROUPS: dict[tuple[int, int], int] = {}


def resolve(name: str) -> "Benchmark | None":
    """The benchmark slh/<params>/<backend>/<operation and flags, hex>, if
    this device offers it: the list names them by groups, so they are
    built on request."""
    parts = name.split("/")
    if len(parts) != 4 or parts[0] != "slh" or not parts[1].isdigit():
        return None
    try:
        p, v, code = int(parts[1]), int(parts[2]), int(parts[3], 16)
    except ValueError:
        return None
    mask = _GROUPS.get((p, v), 0)
    if code == OFFICIAL:
        return SlhDsaKnownAnswers(v, p) if mask >> _OFFICIAL_BIT & 1 else None
    for bit, (_, o) in enumerate(OPS):
        if o == code and mask >> bit & 1:
            return SlhDsaBenchmark(v, p, code)
    return None


_LEGEND: object = None


class SlhLegend:
    """An entry of the list that names the numbers in the others."""

    minimum_duration_us = 0

    def prepare(self) -> None:
        raise ValueError("Not a benchmark")

    def run(self) -> None:
        pass

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        raise ValueError("Not a benchmark")


def _add(benchmarks: dict, v: int, built: list[int], focused: bool) -> None:
    """focused: one or two parameter sets offered (SLH_BENCH_PARAMS), every
    stepped benchmark of them is registered, the suite's (keygen and
    signing with progress) included."""
    benchmarks["slh/k/%d/0" % v] = SlhDsaKat(v, built[0])
    for p in built:
        params = PARAMS[p]
        feat = slh_benchmark.features(v, p)
        mask = 0
        for bit, (_, op) in enumerate(OPS):
            base = op & _OP_MASK
            # The suite's and the per-step timings: every steppable set.
            suite = op & _PROGRESS == _PROGRESS or bool(op & STEP_TIMES)
            if (
                (op & STEPPED and not feat & _F_STEPS)
                or (op & REDUNDANT and not feat & _F_REDUNDANT)
                or (base == VERIFY and not feat & _F_VERIFY)
            ):
                continue  # not built in that world
            if suite:
                # Keygen for every set, signing for the steppable ones as
                # far as the set signs that way.
                if base != KEYGEN and params not in _STEPS:
                    continue
                if (
                    base == SIGN_FULL
                    and params not in _FIPS_PARAMS
                    and SIGN_FULL not in _DRAFT_OPS.get(params, ())
                ):
                    continue
            elif params not in _FIPS_PARAMS and base not in _DRAFT_OPS.get(
                params, (SIGN,)
            ):
                continue
            if op & STEPPED and not suite:
                if focused:
                    if params not in _STEPS or not op & USB_MASKED:
                        continue
                elif (
                    op & FORS_ONCE
                    or params not in _STEPPED_PARAMS
                    or VARIANTS[v] not in _STEPPED_VARIANTS
                ):
                    continue  # one backend is enough
            mask |= 1 << bit
        mask |= 1 << _OFFICIAL_BIT
        # One entry for all of them (resolve() builds each when run).
        _GROUPS[(p, v)] = mask
        benchmarks["slh/%d/%d/0:%x" % (p, v, mask)] = _LEGEND


def add_benchmarks(benchmarks: dict) -> None:
    global _LEGEND
    """Register the benchmarks of the backends built on this device under
    their numbers (_name), the entries that name the numbers, the hash-level
    known answers and LAST_RESULT."""
    legend = _LEGEND = SlhLegend()
    benchmarks["slh:p=" + ",".join(PARAMS)] = legend
    benchmarks["slh:v=" + ",".join(VARIANTS)] = legend
    benchmarks[
        "slh:o="
        + ",".join("%x:%s" % (op, name) for name, op in OPS)
        + ",%x:known-answers" % OFFICIAL
    ] = legend
    benchmarks[LAST_RESULT] = SlhDsaLastResult()
    benchmarks["slh/ui/progress-paint"] = SlhDsaProgressPaint(False)
    benchmarks["slh/ui/progress-paint-border"] = SlhDsaProgressPaint(True)
    # One or two parameter sets offered: every stepped benchmark of them.
    offered = [
        p
        for p in range(len(PARAMS))
        if any(slh_benchmark.work_bytes(v, p) for v in range(len(VARIANTS)))
    ]
    focused = len(offered) <= 2
    for v in range(len(VARIANTS)):
        built = [
            p
            for p in range(len(PARAMS))
            if slh_benchmark.work_bytes(v, p) != 0 and PARAMS[p] in _only(VARIANTS[v])
        ]
        if built:
            _add(benchmarks, v, built, focused)
