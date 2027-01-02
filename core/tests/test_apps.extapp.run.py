# flake8: noqa: F403,F405
from common import *  # isort:skip

import ustruct
from trezor.wire.errors import AppError, DataError

if utils.USE_APP_LOADING:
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


if __name__ == "__main__":
    unittest.main()
