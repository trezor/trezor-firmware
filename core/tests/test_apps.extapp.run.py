# flake8: noqa: F403,F405
from common import *  # isort:skip

import ustruct
from trezor.wire.errors import AppError, DataError

if utils.USE_APP_LOADING:
    from apps.common.paths import PathSchema
    from apps.extapp import run

_HANDLE = 7
_INSTANCE_ID = 42


class FakeImage:
    def __init__(self, exits=False, task_id_fails=False, paths=(), slip44=1):
        self.exits = exits
        self.task_id_fails = task_id_fails
        self.paths = paths
        self._slip44 = slip44
        self.running = False

    def allowed_curves(self):
        return iter(())

    def allowed_paths(self):
        return iter(self.paths)

    def slip44(self):
        return self._slip44

    def run(self):
        # an app that exits or crashes before its first yield
        self.running = not self.exits
        return 1

    def is_running(self):
        return self.running

    def task_id(self):
        if self.task_id_fails:
            raise RuntimeError("image is stopped")
        return 1

    def stop(self):
        self.running = False


class FakeContext:
    def __init__(self, cached):
        self.cached = cached

    def cache_get(self, key):
        return self.cached


class FakeApp:
    def __init__(self, test):
        self.test = test

    def image_by_handle(self, handle):
        return self.test.image


class FakeRequest:
    def __init__(self, instance_id=_INSTANCE_ID, message_id=0):
        self.instance_id = instance_id
        self.message_id = message_id


@unittest.skipUnless(utils.USE_APP_LOADING, "built without app loading")
class TestStartApp(unittest.TestCase):
    def setUp(self):
        self.saved = run.context, run.app, run._ipc_cleanup
        self.cleanups = 0
        self.image = FakeImage()
        run.context = FakeContext(ustruct.pack("<II", _HANDLE, _INSTANCE_ID))
        run.app = FakeApp(self)

        def ipc_cleanup():
            self.cleanups += 1

        run._ipc_cleanup = ipc_cleanup

    def tearDown(self):
        run.context, run.app, run._ipc_cleanup = self.saved

    def start(self, request=None):
        return await_result(run._start_app(request or FakeRequest()))

    def assert_startup_failure(self):
        with self.assertRaises(AppError) as e:
            self.start()
        # the cause is only logged
        self.assertEqual(e.value.message, AppError().message)
        self.assertFalse(self.image.running)
        # once before the start, once after the failure
        self.assertEqual(self.cleanups, 2)

    def test_starts(self):
        session = self.start()
        self.assertIs(session.image, self.image)
        self.assertEqual(session.instance_id, _INSTANCE_ID)

    def test_coin_type_is_manifest_slip44(self):
        self.image = FakeImage(paths=["m/44'/coin_type'/account'/0/0"], slip44=195)
        schema = self.start().schemas[0]
        self.assertTrue(schema.match([H_(44), H_(195), H_(0), 0, 0]))
        # not the testnet ID
        self.assertFalse(schema.match([H_(44), H_(1), H_(0), 0, 0]))

    def test_hardened_slip44_not_started(self):
        self.image = FakeImage(slip44=H_(195))
        with self.assertRaises(DataError):
            self.start()
        self.assertFalse(self.image.running)
        self.assertEqual(self.cleanups, 1)

    def test_exit_during_startup(self):
        self.image = FakeImage(exits=True)
        self.assert_startup_failure()

    def test_crash_during_session_setup(self):
        self.image = FakeImage(task_id_fails=True)
        self.assert_startup_failure()

    def test_invalid_message_id(self):
        with self.assertRaises(DataError):
            self.start(FakeRequest(message_id=0x10000))
        self.assertEqual(self.cleanups, 0)

    def test_no_loaded_app(self):
        run.context = FakeContext(None)
        with self.assertRaises(DataError):
            self.start()

    def test_wrong_instance_id(self):
        with self.assertRaises(DataError):
            self.start(FakeRequest(instance_id=_INSTANCE_ID + 1))
        self.assertFalse(self.image.running)

    def test_starts_with_allowed_paths(self):
        self.image = FakeImage(paths=["m/44'/195'/account'/0/address_index"])
        session = self.start()
        self.assertEqual(len(session.schemas), 1)

    def test_forbidden_path_not_started(self):
        self.image = FakeImage(
            paths=["m/44'/195'/account'/0/0", "m/44'/195'/account'/**"]
        )
        with self.assertRaises(DataError):
            self.start()
        self.assertFalse(self.image.running)
        self.assertEqual(self.cleanups, 1)

    def test_blacklisted_slip44_not_started(self):
        for slip44 in (0, 60):
            self.image = FakeImage(slip44=slip44)
            with self.assertRaises(DataError):
                self.start()
            self.assertFalse(self.image.running)

    def test_blacklisted_path_not_started(self):
        self.image = FakeImage(paths=["m/44'/[1,60]'/account'"])
        with self.assertRaises(DataError):
            self.start()
        self.assertFalse(self.image.running)

    def test_invalid_path_not_started(self):
        self.image = FakeImage(paths=["44'/195'/0'"])
        with self.assertRaises(DataError):
            self.start()
        self.assertFalse(self.image.running)


@unittest.skipUnless(utils.USE_APP_LOADING, "built without app loading")
class TestCheckSchema(unittest.TestCase):
    def check(self, pattern):
        run._check_schema(PathSchema.parse(pattern, 1))

    def test_allowed(self):
        for pattern in (
            "m/44'/195'/account'/change/address_index",
            "m/44'/coin_type'/0'",
            "m/44'/[1,60]'/[0-9]'/0/0",
            # 10 values in each of the first two, an account range in the third
            "m/[0,1,2,3,4,5,6,7,8,9]'/0-9'/0-100'",
            "m/1'/2'/3'/0-1000000",
        ):
            self.check(pattern)

    def test_too_short(self):
        for pattern in ("m/44'", "m/44'/195'"):
            with self.assertRaises(ValueError):
                self.check(pattern)

    def test_trailing_wildcard(self):
        for pattern in (
            "m/44'/195'/0'/*",
            "m/44'/195'/0'/*'",
            "m/44'/195'/0'/**",
            "m/44'/195'/**",
        ):
            with self.assertRaises(ValueError):
                self.check(pattern)

    def test_not_hardened(self):
        for pattern in ("m/44/195'/0'", "m/44'/195/0'", "m/44'/195'/0"):
            with self.assertRaises(ValueError):
                self.check(pattern)

    def test_too_broad(self):
        for pattern in (
            "m/0-10'/195'/0'",
            "m/44'/[0,1,2,3,4,5,6,7,8,9,10]'/0'",
            "m/44'/0-2147483647'/0'",
            "m/44'/195'/0-101'",
            # an inverted range allows no values
            "m/44'/9-0'/0'",
        ):
            with self.assertRaises(ValueError):
                self.check(pattern)


@unittest.skipUnless(utils.USE_APP_LOADING, "built without app loading")
class TestCheckBlacklist(unittest.TestCase):
    def check(self, pattern):
        run._check_blacklist(PathSchema.parse(pattern, 1))

    def test_allowed(self):
        for pattern in (
            "m/44'/195'/account'/0/address_index",
            "m/44'/coin_type'/0'",
            # Bitcoin's purposes with another coin, other purposes with Bitcoin
            "m/84'/1'/0'",
            "m/[49,84,86]'/2'/0'",
            "m/48'/1'/0'/2'",
            "m/43'/0'/0'",
            "m/10024'/0'/0'",
        ):
            self.check(pattern)

    def test_blacklisted(self):
        for pattern in (
            "m/44'/0'/account'/0/0",
            "m/44'/60'/0'",
            "m/45'/0'/0'",
            "m/45'/1'/0'",
            "m/48'/0'/0'/2'",
            "m/49'/0'/0'",
            "m/84'/0'/0'",
            "m/86'/0'/0'",
            "m/10025'/1'/0'",
            "m/3'/1'/0'",
            # a set or a range that includes a blacklisted value
            "m/44'/[1,60]'/0'",
            "m/[43,44,45]'/2'/0'",
            "m/[1,2,3]'/1'/0'",
            "m/80-89'/0-9'/0'",
            "m/44'/55-64'/0'",
        ):
            with self.assertRaises(ValueError):
                self.check(pattern)


if __name__ == "__main__":
    unittest.main()
