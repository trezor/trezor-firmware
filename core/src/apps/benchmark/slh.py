import utime
from trezorcrypto import slh_benchmark
from typing import TYPE_CHECKING

from trezor import ui
from trezor.messages import BenchmarkResult

if TYPE_CHECKING:
    from .benchmark import Benchmark

# Operations of slh_secure_bench (core/embed/sec/slh/inc/sec/slh_secure_bench.h).
KAT, KEYGEN, SIGN, SIGN_FULL, VERIFY, CHECK = 1, 2, 3, 4, 5, 6
OFFICIAL = 8  # official vectors: NIST ACVP (SLH-DSA), the SHRINCS BIP
# Signing in steps: begin (returns the total progress), step (the progress
# done), finish; the session stays in the secure world in between.
SIGN_BEGIN, SIGN_STEP, SIGN_FINISH = 12, 13, 14
HASH_CONTEXT_TEST = 9
SIGN_CHECKED = 10
HASH_PREEMPTION_TEST = 11
HASH_LIVENESS_TEST = 15
HASH_START_BENCH = 16
# Key generation in steps, as signing.
KEYGEN_BEGIN, KEYGEN_STEP, KEYGEN_FINISH = 17, 18, 19
_OP_MASK = 0xFF
# Flag for the signing operations: the kernel masks the USB interrupt for
# the whole call (no effect on the emulator).
USB_MASKED = 0x100
# Not passed down: the operation runs with the USB stack stopped, between
# usb_stop() and usb_start(); the result is read with "last-result".
USB_STOPPED = 0x200
# Run in secmon even where the kernel has the backend too: the same code
# from secmon's RAM (SRAM2 on T3W1) instead of the kernel's (SRAM5).
IN_SECMON = 0x400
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
# With STEPPED: as SLH_SIGN_REDUNDANT, the signature twice, compared, then
# verified (SLH_SECURE_FLAG_REDUNDANT).
REDUNDANT = 0x20000
_C_REDUNDANT = 0x10000
# Not passed down: with STEPPED, time every call apart too. The result is
# "<ms>;<begin us>;<step us>,<step us>,...;<finish us>": signing's steps
# are FORS tree 1..k then layer 1..d (bottom up), keygen's the parts of the
# top tree.
STEP_TIMES = 0x40000
# Not passed down: sign _GRIND_MESSAGES messages (the benchmark message and
# variants of it) with the cycle profile on, in secmon, top tree cached.
# The result is "<mean ms>;<message>;<message>..." with each message's
# fields in microseconds: total, digest (R grinding), few-time signature,
# then per layer (bottom up) whole, WOTS signature (WOTS+C grinding), tree.
GRIND = 0x80000
PROFILE, PROFILE_GET = 22, 23
_GRIND_MESSAGES = 20
# Hypertree layers d of each set, for the profile's per-layer fields.
_LAYERS = {"128s": 7, "128f": 22, "shrincs": 5, "bonsai": 3, "lean": 3, "shrimps": 1}
# What a world or kernel copy is built with (slh_benchmark.features).
_F_VERIFY, _F_REDUNDANT, _F_ROOTS, _F_STEPS, _F_PROBES = 1, 2, 4, 8, 16
# The kernel's narrowly parametrized copies of the signer (SLH_KERNEL_INSTANCES
# at build time, in this order: core/tools/slh_experiments.py
# KERNEL_INSTANCES), next to the generic one. In a benchmark's number, copy i
# is flag bit _INSTANCE_BIT << i and its backend gets "~<name>"; the signer
# gets i + 1 in SLH_SECURE_INSTANCE_MASK (bits 12..15).
_INSTANCES = (
    "128s",
    "128f",
    "shrincs",
    "128s-shrincs",
    "bonsai",
    "lean",
    "shrincs-shrimps",
    "shrincs-drafts",
    "shrincs-drafts-128f",
    "128s-shrincs-lean-bonsai",
    "128s-shrincs-lean-bonsai-shake-blake2",
    "shrimps-shrincs-128s-lean-bonsai-shake-blake2",
)
_INSTANCE_BIT = 0x100000


def _cflags(flags: int) -> int:
    """The signer's flags for a benchmark's flags: IN_SECMON and the
    instance number."""
    c = flags & IN_SECMON
    for i in range(len(_INSTANCES)):
        if flags & (_INSTANCE_BIT << i):
            c |= (i + 1) << 12
    return c


# The progress bar at its cheapest (measured): only the border redrawn, a
# paint skipped while the display still shows the last frame, FORS in one
# step.
_PROGRESS = STEPPED | PROGRESS | BORDER | SKIP_BUSY | FORS_ONCE
_KERNEL, _SECMON = 1, 2
LAST_RESULT = "slh/last-result"

# Hash backends and parameter sets, by their ids there. The SHA-2 backends
# all compute SLH-DSA-SHA2, "shake" computes SLH-DSA-SHAKE.
VARIANTS = (
    "sha2",
    "sha2-opt",
    "shake",
    "sha2-hw-seed-replay-236c",
    "sha2-hw-ctx",
    "blake2",
    "sha2-hw-ctx-exact",
)
# sha2-hw-ctx-exact differs from sha2-hw-ctx in how a digest starts: keygen
# and the signing times of 128s show it, so those are what it is timed on.
# The cross-checked signature is timed on sha2-hw-ctx.
_EXACT = "sha2-hw-ctx-exact"
_CHECKED = "sha2-hw-ctx"
# Backends registered for some sets only: BLAKE2 is Bonsai's hash.
_ONLY = {"blake2": ("bonsai",), _EXACT: ("128s",)}
PARAMS = ("128s", "128f", "shrincs", "bonsai", "lean", "shrimps")
_TITLES = (
    "SLH-DSA-128s",
    "SLH-DSA-128f",
    "SHRINCS fallback",
    "Bonsai",
    "leanSPHINCS",
    "SHRIMPS",
)
# Networks using each scheme, by parameter set and the hash family they
# use it with, and that hash's name ("draft of SLH-DSA variants": which
# network uses which scheme).
_NETWORKS = {
    "128s": (
        ("sha2", "Solana, BNB Chain, Polygon, Sui", "SHA-2"),
        ("shake", "Polkadot", "SHAKE"),
    ),
    "shrincs": (("sha2", "Bitcoin, Lightning, XRPL, Chia", "SHA-256"),),
    "bonsai": (("blake2", "Zcash", "BLAKE2"),),
    "lean": (("shake", "Ethereum", "Keccak/SHAKE"),),
    "shrimps": (("sha2", "Bitcoin", "SHA-256"),),
}


def _networks(variant: str, params: str) -> str:
    """The networks line of the screen: the networks using this scheme with
    this backend's hash; with another hash, "<scheme> alt. candidate"."""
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
_FIPS_PARAMS = 2
_DRAFT_OPS = {"shrincs": (SIGN, SIGN_FULL)}

# Benchmark name suffix of each timed operation.
OPS = (
    # Keygen and signing showing their progress, the cheapest way (the
    # suite: core/tools/slh_experiments.py suite).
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
    # Grinding across messages, cycle profile (GRIND).
    ("sign-cached-grind-usb-masked", SIGN | GRIND | USB_MASKED),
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
# Signing in steps (FORS sets only, not SHRIMPS's PORS+FP) is registered
# for 128s and SHRINCS on the HASH backends only: every name goes into one
# BenchmarkNames reply, which must fit THP's 8,704-byte protobuf buffer
# (trezor/wire/thp/memory_manager.py); all of them would not. A build that
# offers one or two parameter sets (SLH_BENCH_PARAMS, e.g. 128f, or 128s
# and SHRINCS) has room: those sets in steps on every backend, with the
# USB interrupt masked, in both FORS modes.
_STEPPED_PARAMS = ("128s", "shrincs")
# FORS trees k and layers d of the FORS sets: a stepped signature takes
# k + d steps, or 1 + d with FORS in one (slh_sign_step). The progress bar
# moves by the work each step did.
_STEPS = {
    "128s": (14, 7),
    "128f": (33, 22),
    "shrincs": (10, 5),
    "bonsai": (18, 3),
    "lean": (16, 3),
}
_STEPPED_VARIANTS = ("sha2-hw-seed-replay-236c", "sha2-hw-ctx")
if __debug__:
    from trezor import utils

    if utils.EMULATOR:  # no HASH backends there: the software one
        _STEPPED_VARIANTS = ("sha2-opt",)

_WHERE = {1: "kernel", 2: "secmon", 3: "emulator"}

_OP_LABELS = {
    KEYGEN: "keygen",
    SIGN_FULL: "signing",
    SIGN: "signing, top tree cached",
    SIGN_CHECKED: "signing, software cross-check",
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

    def __init__(self, variant: int, params: int, op: int, flags: int = 0) -> None:
        self.variant = variant
        self.params = params
        self.op = op
        self.flags = flags
        self.usb_stopped = bool(op & USB_STOPPED)
        self.where = _WHERE.get(slh_benchmark.where(variant, params, flags), "?")

    def screen(self) -> tuple[str, str]:
        # The operation first: the lines below it may not fit.
        what = _OP_LABELS[self.op & _OP_MASK]
        if self.op & REDUNDANT:
            what += ", redundant"
        if self.op & PROGRESS:
            # The progress screen has room for two lines under the title.
            return (
                _TITLES[self.params],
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
        return (_TITLES[self.params], "\n".join(lines))

    def _run_stepped(self, op: int) -> None:
        flags = (op & USB_MASKED) | self.flags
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
                steps = 2 * steps + 1  # two passes and the verification
        times = op & STEP_TIMES
        t = utime.ticks_us()
        total = slh_benchmark.run_value(begin | flags, *args)
        if not total:
            raise ValueError("SLH-DSA operation failed")
        if times:
            self.begin_us = utime.ticks_diff(utime.ticks_us(), t)
            self.step_us = []
        done = step = 0
        while done < total:
            t = utime.ticks_us()
            done = slh_benchmark.run_value(step_op | flags, *args)
            if not done:
                raise ValueError("SLH-DSA operation failed")
            if times:
                self.step_us.append(utime.ticks_diff(utime.ticks_us(), t))
            step += 1
            if self.layout is not None:
                # The bar by work done (FORS ~5%, each layer its share).
                t0 = utime.ticks_us()
                _paint_progress(
                    self.layout,
                    done * 1000 // total,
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
            raise ValueError("SLH-DSA operation failed")
        if times:
            self.finish_us = utime.ticks_diff(utime.ticks_us(), t)
        _last["state"] |= _HAVE_KEY if keygen else _HAVE_SIG

    def _run_grind(self, op: int) -> None:
        flags = (op & USB_MASKED) | self.flags
        args = (self.variant, self.params, self.work)
        d = _LAYERS[PARAMS[self.params]]
        fields = [0, 1, 2]
        for base in (3, 10, 17):
            fields += [base + j for j in range(d)]
        self.messages = []
        for i in range(_GRIND_MESSAGES):
            if not slh_benchmark.run_value(PROFILE | flags | (i << 24), *args):
                raise ValueError("SLH-DSA operation failed")
            # 16-cycle units, 160 MHz: tenths of a microsecond.
            self.messages.append(
                [
                    slh_benchmark.run_value(PROFILE_GET | self.flags | (f << 24), *args)
                    // 10
                    for f in fields
                ]
            )
        _last["state"] |= _HAVE_SIG

    def _run(self, op: int) -> None:
        op &= ~USB_STOPPED
        if op & GRIND:
            self._run_grind(op)
            return
        if op & STEPPED:
            self._run_stepped(op)
            return
        op &= ~(STEPPED | PROGRESS)
        if not slh_benchmark.run(op | self.flags, self.variant, self.params, self.work):
            raise ValueError("SLH-DSA operation failed")
        op &= _OP_MASK
        if op == KEYGEN:
            _last["state"] |= _HAVE_KEY
        elif op in (SIGN, SIGN_FULL, SIGN_CHECKED):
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
        # The known answers are of the benchmark message (GRIND signs others).
        if (self.op & _OP_MASK) in (SIGN, SIGN_FULL, SIGN_CHECKED) and not (
            self.op & GRIND
        ):
            self._run(CHECK)
        del self.work
        self.layout = None
        # Milliseconds to the microsecond the timer counts, without floats.
        us = duration_us // repetitions
        if self.op & PAINT_TIME:
            us = self.paint_us // repetitions
        value = f"{us // 1000}.{us % 1000:03d}"
        if self.op & GRIND:
            # The mean signature, then every message's fields.
            totals = [m[0] for m in self.messages]
            mean = sum(totals) // len(totals)
            value = f"{mean // 1000}.{mean % 1000:03d}"
            for m in self.messages:
                value += ";" + ",".join(str(x) for x in m)
            del self.messages
        elif self.op & STEP_TIMES:
            # One repetition (minimum_duration_us 0): its own steps.
            steps = ",".join(str(x) for x in self.step_us)
            value += f";{self.begin_us};{steps};{self.finish_us}"
            del self.step_us
        return BenchmarkResult(value=value, unit="ms")


def _official(variant: str, params: str) -> str | None:
    """Source of the official vectors for a set and backend, if any."""
    if params in ("128s", "128f") and variant != "blake2":
        return "ACVP"
    if params == "shrincs" and variant.startswith("sha2"):
        return "BIP"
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

    def __init__(self, variant: int, params: int, flags: int = 0) -> None:
        self.variant = variant
        self.params = params
        self.flags = flags
        self.where = _WHERE.get(slh_benchmark.where(variant, params, flags), "?")

    def screen(self) -> tuple[str, str]:
        return (
            _TITLES[self.params],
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
        for op in ops:
            if not slh_benchmark.run(
                op | self.flags, self.variant, self.params, self.work
            ):
                raise ValueError("SLH-DSA test vectors differ")
        _last["state"] |= _HAVE_KEY | _HAVE_SIG

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        del self.work
        value = (self.official + " ok") if self.official else "ok"
        return BenchmarkResult(value=value, unit="")


class SlhDsaKat:
    """Known answers of one hash backend's F, H, PRF, T, chain and WOTS leaf
    (sec/slh/bench/slh_bench_vectors.h), in the secure world."""

    minimum_duration_us = 0

    def __init__(self, variant: int, params: int, flags: int = 0) -> None:
        self.variant = variant
        self.params = params  # any set the backend runs, to reach its world
        self.flags = flags

    def screen(self) -> tuple[str, str]:
        return ("SLH-DSA", VARIANTS[self.variant] + "\nknown answers")

    def prepare(self) -> None:
        pass

    def run(self) -> None:
        if not slh_benchmark.run(KAT | self.flags, self.variant, self.params, None):
            raise ValueError("SLH-DSA known answers differ")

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


class SlhHashContextTest:
    """Compare STM32U5 HASH context restores against software SHA-256.

    With soak, every run draws new inputs (seed blocks, first words, tails,
    predecessor states); the result names the seed. Without, the inputs are
    fixed, so a run can be repeated."""

    minimum_duration_us = 0
    # test_result in core/embed/sec/slh/tests/slh_hw_context_probe.c
    WORDS = 13
    UNIT = "silicon ID/digests/routines/poison kept/lost/after INIT/seed"

    def __init__(self, flags: int, soak: bool = False) -> None:
        self.flags = flags
        self.soak = soak

    def screen(self) -> tuple[str, str]:
        detail = "HASH context soak" if self.soak else "HASH context test"
        if self.flags & USB_MASKED:
            detail += "\nUSB IRQ masked"
        return ("SLH-DSA", detail)

    def prepare(self) -> None:
        self.work = bytearray(4 * self.WORDS)

    def _read_word(self, index: int) -> int:
        offset = 4 * index
        return int.from_bytes(self.work[offset : offset + 4], "little")

    def run(self) -> None:
        variant = VARIANTS.index("sha2-hw-ctx")
        seed = 0
        if self.soak:
            from trezor.crypto import random

            seed = int.from_bytes(random.bytes(4), "little") or 1
        self.work[0:4] = seed.to_bytes(4, "little")
        if not slh_benchmark.run(HASH_CONTEXT_TEST | self.flags, variant, 0, self.work):
            raise ValueError(
                f"HASH context test failed on silicon {self._read_word(0):08x} "
                f"with seed {self._read_word(8):08x} "
                f"after {self._read_word(1)} digests and {self._read_word(9)} "
                f"routine results (method {self._read_word(2)}, "
                f"phase {self._read_word(6)}, history {self._read_word(7)}, "
                f"first word {self._read_word(3):08x}, "
                f"tail bytes {self._read_word(4)}, omitted CSR {self._read_word(5)})"
            )

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        return BenchmarkResult(
            value=f"{self._read_word(0):08x}/{self._read_word(1)}"
            f"/{self._read_word(9)}/{self._read_word(10)}/{self._read_word(11)}"
            f"/{self._read_word(12)}/{self._read_word(8):08x}",
            unit=self.UNIT,
        )


class SlhHashWords(SlhHashContextTest):
    """A HASH probe that returns its record as decimal words."""

    OP = 0
    WORDS = 0
    UNIT = ""
    TITLE = ""

    def screen(self) -> tuple[str, str]:
        detail = self.TITLE
        if self.flags & USB_MASKED:
            detail += "\nUSB IRQ masked"
        return ("SLH-DSA", detail)

    def run(self) -> None:
        variant = VARIANTS.index("sha2-hw-ctx")
        if not slh_benchmark.run(self.OP | self.flags, variant, 0, self.work):
            raise ValueError(f"{self.TITLE} failed: {self._values()}")

    def _values(self) -> str:
        return "/".join(str(self._read_word(i)) for i in range(self.WORDS))

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        return BenchmarkResult(value=self._values(), unit=self.UNIT)


class SlhHashLivenessTest(SlhHashWords):
    """Which HASH context registers a restore needs (liveness_result)."""

    OP = HASH_LIVENESS_TEST
    WORDS = 12
    UNIT = "HASH context liveness"
    TITLE = "HASH context liveness"


class SlhHashStartBench(SlhHashWords):
    """Cycles of the assembly digests, results checked (bench_result)."""

    OP = HASH_START_BENCH
    WORDS = 10
    UNIT = "HASH start cycles"
    TITLE = "HASH start benchmark"


class SlhHashPreemptionTest(SlhHashContextTest):
    def screen(self) -> tuple[str, str]:
        return ("SLH-DSA", "HASH timer preemption test")

    def prepare(self) -> None:
        self.work = bytearray(36)

    def run(self) -> None:
        variant = VARIANTS.index("sha2-hw-ctx")
        if not slh_benchmark.run(HASH_PREEMPTION_TEST, variant, 0, self.work):
            raise ValueError(f"HASH preemption results: {self._values()}")

    def _values(self) -> str:
        return "/".join(str(self._read_word(i)) for i in range(9))

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        return BenchmarkResult(value=self._values(), unit="HASH timer sweep")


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
#   slh/<params>/<backend>/<operation with its flags, hex>
#   slh/k/<backend>/<flags, hex>      the hash-level known answers
# (the indices of PARAMS and VARIANTS, the operations of OPS, IN_SECMON),
# and four entries that are not benchmarks give the host the words:
#   slh:p=128s,128f,...               the parameter sets, by number
#   slh:v=sha2,sha2-opt,...           the backends, by number
#   slh:o=2:keygen,4:sign,...         hex:name of every operation
#   slh:f=400:@secmon                 hex:suffix a flag adds to the backend
# core/tools/slh_names.py turns the list back into
# slh/128s/sha2-hw-ctx/sign-cached-usb-masked and so on, which is what the
# tools, the tests and the result files call a benchmark.
def _name(p: int, v: int, code: int) -> str:
    return "slh/%d/%d/%x" % (p, v, code)


# The operations a (parameter set, backend, flags) offers: bit i the i-th of
# OPS, then OFFICIAL and SIGN_CHECKED, the order of the slh:o= entry.
_OFFICIAL_BIT = len(OPS)
_CHECKED_BIT = len(OPS) + 1
_GROUPS: dict[tuple[int, int, int], int] = {}
# The flag bits of a benchmark's number (the rest is the operation).
_FLAG_BITS = IN_SECMON | sum(_INSTANCE_BIT << i for i in range(len(_INSTANCES)))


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
    flags = code & _FLAG_BITS
    op = code & ~_FLAG_BITS
    mask = _GROUPS.get((p, v, flags), 0)
    cf = _cflags(flags)
    if op == OFFICIAL:
        return SlhDsaKnownAnswers(v, p, cf) if mask >> _OFFICIAL_BIT & 1 else None
    if op == SIGN_CHECKED:
        return SlhDsaBenchmark(v, p, op, cf) if mask >> _CHECKED_BIT & 1 else None
    for bit, (_, o) in enumerate(OPS):
        if o == op and mask >> bit & 1:
            return SlhDsaBenchmark(v, p, op, cf)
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


def _add(
    benchmarks: dict,
    v: int,
    built: list[int],
    flags: int,
    wide: bool,
    focused: bool,
) -> None:
    """wide: the HASH backends run the drafts too (a secmon built for
    n <= 20): such a build leaves the stepped and the USB-stopped
    signatures out, which do not concern it. focused: one or two parameter
    sets offered (SLH_BENCH_PARAMS), every stepped benchmark of them is
    registered, the suite's (keygen and signing with progress) included."""
    cf = _cflags(flags)
    benchmarks["slh/k/%d/%x" % (v, flags)] = SlhDsaKat(v, built[0], cf)
    for p in built:
        params = PARAMS[p]
        feat = slh_benchmark.features(v, p, cf)
        mask = 0
        for bit, (_, op) in enumerate(OPS):
            base = op & _OP_MASK
            if op & GRIND:
                # Secmon only (its profile clock), every set.
                if slh_benchmark.where(v, p, cf) == _SECMON:
                    mask |= 1 << bit
                continue
            # The suite's and the per-step timings: every steppable set.
            suite = op & _PROGRESS == _PROGRESS or bool(op & STEP_TIMES)
            if (
                (op & STEPPED and not feat & _F_STEPS)
                or (op & REDUNDANT and not feat & _F_REDUNDANT)
                or (base == VERIFY and not feat & _F_VERIFY)
            ):
                continue  # not built in that world or copy
            if suite:
                # Keygen for every set, signing for the steppable ones as
                # far as the set signs that way.
                if base != KEYGEN and params not in _STEPS:
                    continue
                if (
                    base == SIGN_FULL
                    and p >= _FIPS_PARAMS
                    and SIGN_FULL not in _DRAFT_OPS.get(params, ())
                ):
                    continue
            elif p >= _FIPS_PARAMS and base not in _DRAFT_OPS.get(params, (SIGN,)):
                continue
            if op & STEPPED and not suite:
                if focused:
                    if params not in _STEPS or not op & USB_MASKED:
                        continue
                elif (
                    op & FORS_ONCE
                    or params not in _STEPPED_PARAMS
                    or VARIANTS[v] not in _STEPPED_VARIANTS
                    or op & PAINT_TIME
                    and VARIANTS[v] != _STEPPED_VARIANTS[-1]
                ):
                    continue  # one backend is enough
            if wide and not (focused or suite) and op & (STEPPED | USB_STOPPED):
                continue
            if (
                VARIANTS[v] == _EXACT
                and not suite
                and op not in (KEYGEN, SIGN_FULL, SIGN, SIGN | USB_MASKED)
            ):
                continue
            mask |= 1 << bit
        if params == "128s" and VARIANTS[v] == _CHECKED and feat & _F_ROOTS:
            mask |= 1 << _CHECKED_BIT
        mask |= 1 << _OFFICIAL_BIT
        # One entry for all of them (resolve() builds each when run).
        _GROUPS[(p, v, flags)] = mask
        benchmarks["slh/%d/%d/%x:%x" % (p, v, flags, mask)] = _LEGEND


TROPIC_PING = 21
# Pings per call into secmon: the call's own cost spread over them.
_TROPIC_PINGS = 10


class TropicPing:
    """L3 Pings of the Tropic chip from secmon (the only world that reaches
    it) with a message of size bytes, echoed back: the cost of moving data
    over the bus, for offloading work to the chip. ms per ping, the mean of
    1 s of them; "-usb-masked" masks the USB interrupt meanwhile."""

    def __init__(self, size: int, masked: bool) -> None:
        self.size = size
        self.flags = IN_SECMON | (USB_MASKED if masked else 0)

    def prepare(self) -> None:
        self.work = bytearray(2 * self.size)
        self.work[: self.size] = b"x" * self.size

    def run(self) -> None:
        n = slh_benchmark.run_value(
            TROPIC_PING | self.flags, _TROPIC_PINGS, self.size, self.work
        )
        if n != _TROPIC_PINGS:
            raise ValueError("Tropic ping failed")

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        ns = duration_us * 1000 // (repetitions * _TROPIC_PINGS)
        del self.work
        return BenchmarkResult(value=f"{ns // 1000000}.{ns % 1000000:06d}", unit="ms")


TROPIC_PING_SIZES = (1, 32, 128, 512, 1024, 2048, 4096)

MEM_BENCH = 24
_MEM_TESTS = {"alu": 0, "read": 1, "rmw": 2, "sha256": 3}
_MEM_AT = {"stack": 0, "work": 1}
_MEM_WORK = 4096


class SlhMemBench:
    """The same loop in secmon on different memories (experiments):
    registers only, reads or read-modify-writes of 2 KB, or SHA-256
    compressions with the schedule there; at secmon's stack (SRAM2) or the
    caller's buffer. ms per call, USB interrupt masked."""

    def __init__(self, test: str, at: str) -> None:
        self.args = (_MEM_TESTS[test], _MEM_AT[at])
        self.flags = USB_MASKED | IN_SECMON

    def prepare(self) -> None:
        self.work = bytearray(_MEM_WORK)

    def run(self) -> None:
        if not slh_benchmark.run_value(MEM_BENCH | self.flags, *self.args, self.work):
            raise ValueError("memory benchmark failed")

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        us = duration_us * 1000 // repetitions
        del self.work
        return BenchmarkResult(value=f"{us // 1000000}.{us % 1000000:06d}", unit="ms")


class SlhMemAddr:
    """Where the caller's work buffer lies (decimal), to name its SRAM."""

    def prepare(self) -> None:
        self.work = bytearray(_MEM_WORK)

    def run(self) -> None:
        self.addr = slh_benchmark.run_value(MEM_BENCH | IN_SECMON, 9, 0, self.work)

    def get_result(self, duration_us: int, repetitions: int) -> BenchmarkResult:
        del self.work
        return BenchmarkResult(value=str(self.addr), unit="address")


def add_benchmarks(benchmarks: dict) -> None:
    global _LEGEND
    """Register the benchmarks of the backends built on this device under
    their numbers (_name), the entries that name the numbers, the hash-level
    known answers and LAST_RESULT. A backend that the kernel runs and secmon
    has too is registered again with IN_SECMON (<backend>@secmon): the same
    code from secmon's RAM."""
    legend = _LEGEND = SlhLegend()
    benchmarks["slh:p=" + ",".join(PARAMS)] = legend
    benchmarks["slh:v=" + ",".join(VARIANTS)] = legend
    benchmarks[
        "slh:o="
        + ",".join("%x:%s" % (op, name) for name, op in OPS)
        + ",%x:known-answers,%x:sign-checked" % (OFFICIAL, SIGN_CHECKED)
    ] = legend
    benchmarks[
        "slh:f=%x:@secmon" % IN_SECMON
        + "".join(
            ",%x:~%s" % (_INSTANCE_BIT << i, name) for i, name in enumerate(_INSTANCES)
        )
    ] = legend
    benchmarks[LAST_RESULT] = SlhDsaLastResult()
    if slh_benchmark.run_value(MEM_BENCH | IN_SECMON, 255, 0, bytearray(2)):
        benchmarks["slh/mem/work-address"] = SlhMemAddr()
        for test in _MEM_TESTS:
            for at in _MEM_AT:
                if test == "alu" and at != "stack":
                    continue
                benchmarks[f"slh/mem/{test}-{at}"] = SlhMemBench(test, at)
    if slh_benchmark.run_value(TROPIC_PING | IN_SECMON, 0, 1, bytearray(2)):
        for size in TROPIC_PING_SIZES:
            benchmarks[f"slh/tropic/ping-{size}"] = TropicPing(size, False)
            benchmarks[f"slh/tropic/ping-{size}-usb-masked"] = TropicPing(size, True)
    wide = slh_benchmark.work_bytes(VARIANTS.index("sha2-hw-ctx"), 3) != 0
    benchmarks["slh/ui/progress-paint"] = SlhDsaProgressPaint(False)
    benchmarks["slh/ui/progress-paint-border"] = SlhDsaProgressPaint(True)
    if slh_benchmark.features(VARIANTS.index("sha2-hw-ctx"), 0) & _F_PROBES:
        benchmarks["slh/hash-context"] = SlhHashContextTest(0)
        benchmarks["slh/hash-context-usb-masked"] = SlhHashContextTest(USB_MASKED)
        benchmarks["slh/hash-context-soak"] = SlhHashContextTest(0, True)
        benchmarks["slh/hash-liveness"] = SlhHashLivenessTest(0)
        benchmarks["slh/hash-start-bench"] = SlhHashStartBench(0)
        benchmarks["slh/hash-start-bench-usb-masked"] = SlhHashStartBench(USB_MASKED)
        if slh_benchmark.run(
            HASH_PREEMPTION_TEST, VARIANTS.index("sha2-hw-ctx"), 0, None
        ):
            benchmarks["slh/hash-preemption"] = SlhHashPreemptionTest(0)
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
            if slh_benchmark.work_bytes(v, p) != 0
            and PARAMS[p] in _ONLY.get(VARIANTS[v], PARAMS)
        ]
        if not built:
            continue
        _add(benchmarks, v, built, 0, wide, focused)
        twins = [
            p
            for p in built
            if slh_benchmark.where(v, p, 0) == _KERNEL
            and slh_benchmark.where(v, p, IN_SECMON) == _SECMON
        ]
        if twins:
            _add(benchmarks, v, twins, IN_SECMON, wide, focused)
        # The kernel's narrow copies, each with the sets it was built for.
        for i in range(len(_INSTANCES)):
            cf = (i + 1) << 12
            mine = [
                p
                for p in range(len(PARAMS))
                if slh_benchmark.work_bytes(v, p, cf) != 0
                and PARAMS[p] in _ONLY.get(VARIANTS[v], PARAMS)
            ]
            if mine:
                _add(benchmarks, v, mine, _INSTANCE_BIT << i, False, False)
