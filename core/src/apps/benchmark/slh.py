from trezorcrypto import slh_benchmark

from trezor.messages import BenchmarkResult

# Operations of slh_secure_bench (core/embed/sec/slh/inc/sec/slh_secure_bench.h).
KAT, KEYGEN, SIGN, SIGN_FULL, VERIFY, CHECK = 1, 2, 3, 4, 5, 6
OFFICIAL = 8  # official vectors: NIST ACVP (SLH-DSA), the SHRINCS BIP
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
_KERNEL, _SECMON = 1, 2
LAST_RESULT = "crypto/slh-dsa/last-result"

# Hash backends and parameter sets, by their ids there. The SHA-2 backends
# all compute SLH-DSA-SHA2, "shake" computes SLH-DSA-SHAKE.
VARIANTS = ("sha2", "sha2-opt", "shake", "sha2-hw-opt5", "sha2-hw-ctx", "blake2")
# Backends registered for some sets only: BLAKE2 is Bonsai's hash.
_ONLY = {"blake2": ("bonsai",)}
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
    ("keygen", KEYGEN),
    ("sign", SIGN_FULL),
    ("sign-cached", SIGN),
    ("verify", VERIFY),
    ("sign-usb-masked", SIGN_FULL | USB_MASKED),
    ("sign-cached-usb-masked", SIGN | USB_MASKED),
    ("sign-usb-stopped", SIGN_FULL | USB_STOPPED),
    ("sign-cached-usb-stopped", SIGN | USB_STOPPED),
)

_WHERE = {1: "kernel", 2: "secmon", 3: "emulator"}

_OP_LABELS = {
    KEYGEN: "keygen",
    SIGN_FULL: "sign",
    SIGN: "sign, top tree cached",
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
        lines = [
            VARIANTS[self.variant] + ", " + self.where,
            _networks(VARIANTS[self.variant], PARAMS[self.params]),
            _OP_LABELS[self.op & _OP_MASK],
        ]
        # Only the variants that change USB say so.
        if self.usb_stopped:
            lines.append("USB stopped")
        elif self.op & USB_MASKED:
            lines.append("USB IRQ masked")
        return (_TITLES[self.params], "\n".join(lines))

    def _run(self, op: int) -> None:
        op &= ~USB_STOPPED
        if not slh_benchmark.run(op | self.flags, self.variant, self.params, self.work):
            raise ValueError("SLH-DSA operation failed")
        op &= _OP_MASK
        if op == KEYGEN:
            _last["state"] |= _HAVE_KEY
        elif op in (SIGN, SIGN_FULL):
            _last["state"] |= _HAVE_SIG

    def prepare(self) -> None:
        self.work, state = _work(self.variant, self.params)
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
        # Milliseconds to the microsecond the timer counts, without floats.
        us = duration_us // repetitions
        return BenchmarkResult(value=f"{us // 1000}.{us % 1000:03d}", unit="ms")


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


def _add(benchmarks: dict, v: int, built: list[int], suffix: str, flags: int) -> None:
    variant = VARIANTS[v] + suffix
    benchmarks["crypto/slh-dsa/kat/" + variant] = SlhDsaKat(v, built[0], flags)
    for p in built:
        params = PARAMS[p]
        for name, op in OPS:
            if p >= _FIPS_PARAMS and (op & _OP_MASK) not in _DRAFT_OPS.get(
                params, (SIGN,)
            ):
                continue
            key = "crypto/slh-dsa/" + params + "/" + variant + "/" + name
            benchmarks[key] = SlhDsaBenchmark(v, p, op, flags)
        key = "crypto/slh-dsa/" + params + "/" + variant + "/known-answers"
        benchmarks[key] = SlhDsaKnownAnswers(v, p, flags)


def add_benchmarks(benchmarks: dict) -> None:
    """Register crypto/slh-dsa/<params>/<backend>/<op> and
    crypto/slh-dsa/kat/<backend> for the backends built on this device, and
    LAST_RESULT. A backend that the kernel runs and secmon has too also gets
    <backend>@secmon: the same code from secmon's RAM."""
    benchmarks[LAST_RESULT] = SlhDsaLastResult()
    for v in range(len(VARIANTS)):
        built = [
            p
            for p in range(len(PARAMS))
            if slh_benchmark.work_bytes(v, p) != 0
            and PARAMS[p] in _ONLY.get(VARIANTS[v], PARAMS)
        ]
        if not built:
            continue
        _add(benchmarks, v, built, "", 0)
        twins = [
            p
            for p in built
            if slh_benchmark.where(v, p, 0) == _KERNEL
            and slh_benchmark.where(v, p, IN_SECMON) == _SECMON
        ]
        if twins:
            _add(benchmarks, v, twins, "@secmon", IN_SECMON)
