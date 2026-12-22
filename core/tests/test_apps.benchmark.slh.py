# flake8: noqa: F403,F405
from common import *  # isort:skip

try:
    from trezorcrypto import slh_benchmark
except ImportError:
    slh_benchmark = None

if slh_benchmark:
    from apps.benchmark.slh import (
        CHECK,
        KAT,
        KEYGEN,
        PARAMS,
        SIGN,
        SIGN_FULL,
        VARIANTS,
        VERIFY,
    )

# Key (SK.seed, SK.prf, PK.seed, PK.root) + top-tree cache + signature.
WORK_BYTES = {
    "128s": 64 + 512 * 16 + 7856,
    "shrincs": 64 + 512 * 16 + 5776,
    "bonsai": 80 + 512 * 20 + 7812,
    "leansphincs128": 96 + 1024 * 16 + 7740,
    "leansphincs160": 104 + 1024 * 20 + 6772,
    "128f": 64 + 8 * 16 + 17088,
}
# Sets a build has only with their switch (SLH-DSA-128f: SLH_HAVE_128F).
OPTIONAL = ("128f",)
# The sets with a hash of their own, and their backend (slh_backend_fits).
OWN = {"bonsai": "blake2", "leansphincs128": "keccak", "leansphincs160": "keccak-c"}


def fits(variant: str, params: str) -> bool:
    if variant.endswith("blake2s"):
        # Starknet L1's BLAKE2s: the two FIPS 205 sets.
        return params in ("128s", "128f")
    if params in OWN:
        return OWN[params] == variant
    return variant not in OWN.values()


@unittest.skipUnless(slh_benchmark, "requires a --benchmark build")
class TestSlhBenchmark(unittest.TestCase):
    def test_work_bytes(self):
        for v, variant in enumerate(VARIANTS):
            for p, params in enumerate(PARAMS):
                size = slh_benchmark.work_bytes(v, p)
                if variant.startswith("sha2-hw") or variant == "sha2":
                    # The emulator has no HASH peripheral; plain sha2 is
                    # only the host tests' reference.
                    self.assertEqual(size, 0, variant)
                elif variant.endswith("blake2s") and size == 0:
                    pass  # a build without the backend (SLH_HASH_BLAKE2S)
                elif size != 0 or params not in OPTIONAL:
                    want = WORK_BYTES[params] if fits(variant, params) else 0
                    self.assertEqual(size, want, (variant, params))
        self.assertEqual(slh_benchmark.work_bytes(len(VARIANTS), 0), 0)
        self.assertEqual(slh_benchmark.work_bytes(0, len(PARAMS)), 0)

    def test_kat(self):
        for v, variant in enumerate(VARIANTS):
            if slh_benchmark.work_bytes(v, 0):
                self.assertTrue(slh_benchmark.run(KAT, v, 0, None), variant)

    def test_sign_verify(self):
        p = PARAMS.index("shrincs")
        for v, variant in enumerate(VARIANTS):
            if not slh_benchmark.work_bytes(v, p):
                continue
            work = bytearray(slh_benchmark.work_bytes(v, p))
            # Nothing runs on a short buffer.
            self.assertFalse(slh_benchmark.run(KEYGEN, v, p, work[:-1]), variant)
            self.assertTrue(slh_benchmark.run(KEYGEN, v, p, work), variant)
            self.assertTrue(slh_benchmark.run(SIGN_FULL, v, p, work), variant)
            self.assertTrue(slh_benchmark.run(CHECK, v, p, work), variant)
            full = bytes(work)
            # The cached top tree only saves work.
            self.assertTrue(slh_benchmark.run(SIGN, v, p, work), variant)
            self.assertEqual(bytes(work), full, variant)
            self.assertTrue(slh_benchmark.run(VERIFY, v, p, work), variant)
            work[-100] ^= 1
            self.assertFalse(slh_benchmark.run(VERIFY, v, p, work), variant)
            self.assertFalse(slh_benchmark.run(CHECK, v, p, work), variant)


if __name__ == "__main__":
    unittest.main()
