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

from __future__ import annotations

import asyncio
import atexit
import logging
import multiprocessing
import sys
import time
import typing as t
from dataclasses import dataclass

from .. import log
from ..log import DUMP_PACKETS
from . import Timeout, Transport, TransportException, _get_transport_prefer_full

if t.TYPE_CHECKING:
    from multiprocessing.connection import Connection
    from multiprocessing.process import BaseProcess

    from ..models import TrezorModel

try:
    from bleak import BleakAdapter, BleakClient, BleakScanner
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from bleak.exc import BleakError

    BLEAK_IMPORTED = True
except ImportError:
    BLEAK_IMPORTED = False

LOG = logging.getLogger(__name__)

TREZOR_SERVICE_UUID = "8c000001-a59b-4d58-a9ad-073df69fa1b1"
TREZOR_CHARACTERISTIC_RX = "8c000002-a59b-4d58-a9ad-073df69fa1b1"
TREZOR_CHARACTERISTIC_TX = "8c000003-a59b-4d58-a9ad-073df69fa1b1"

SCAN_INTERVAL_SECONDS = 5

CONNECT_TIMEOUT_SECONDS = 20
SHUTDOWN_TIMEOUT_SECONDS = 10
# A single GATT write; a stalled one must not block the caller forever.
WRITE_TIMEOUT_SECONDS = 5
CACHE_SCAN_SECONDS = 5

SHOULD_WRITE_WITH_RESPONSE = sys.platform == "darwin"

if sys.platform == "darwin":
    _FULL_LEN = len("ble:00000000-0000-0000-0000-000000000000")
else:
    _FULL_LEN = len("ble:00:00:00:00:00:00")


class BleTransport(Transport):
    ENABLED = BLEAK_IMPORTED
    PATH_PREFIX = "ble"
    CHUNK_SIZE = 244

    _DEBUG_TRANSPORT: str | None = None
    _ble = None
    _cached_last = 0.0
    _cached_devices: list[tuple[str, str]] = []

    def __init__(self, address: str) -> None:
        self.device = address
        super().__init__()

    def get_path(self) -> str:
        return "{}:{}".format(self.PATH_PREFIX, self.device)

    def find_debug(self) -> Transport:
        if self._DEBUG_TRANSPORT is not None:
            LOG.info(f"Overriding BLE debuglink: {self._DEBUG_TRANSPORT}")
            debug = _get_transport_prefer_full(self._DEBUG_TRANSPORT).find_debug()
            LOG.warning(
                f"Using replacement DebugLink for BLE device: {debug.get_path()}"
            )
            return debug

        raise NotImplementedError

    @classmethod
    def enumerate(
        cls, models: t.Iterable[TrezorModel] | None = None, scan: bool = True
    ) -> t.Iterable[BleTransport]:
        """List the Trezors in range and those the system is connected to.

        With `scan=False` only the connected ones are listed, which needs no
        scan and returns at once.
        """
        # TODO use manufacturer_data
        # Skip BLE enumeration unless at least one requested model is BLE-capable
        # (capability comes from the single-source model registry).
        if models and not any(model.ble_capable for model in models):
            return []
        if not scan:
            devices = cls.ble_proxy().connected()
        else:
            # cli.get_client enumerates twice (full path, then prefix search)
            # cache the scan results for a while to avoid scanning twice
            since_cached = time.monotonic() - cls._cached_last
            if since_cached > CACHE_SCAN_SECONDS:
                cls._cached_devices = cls.ble_proxy().scan()
                cls._cached_last = time.monotonic()
            devices = cls._cached_devices
        return [BleTransport(device[0]) for device in devices]

    @classmethod
    def find_by_path(cls, path: str, prefix_search: bool = False) -> "BleTransport":
        # short circuit non-prefix search
        # full-len path should probably avoid scanning and use BleakScanner.find_device_by_address
        if not prefix_search and len(path) != _FULL_LEN:
            raise TransportException(f"BLE device not found: {path}")
        # A matching Trezor the system is already connected to is found
        # without scanning; scan only when there is none.
        for scan in (False, True):
            for device in cls.enumerate(scan=scan):
                device_path = device.get_path()
                if device_path == path or (
                    prefix_search and device_path.startswith(path)
                ):
                    return device
        raise TransportException(f"BLE device not found: {path}")

    def _open(self) -> None:
        self.ble_proxy().connect(self.device)

    def _close(self) -> None:
        # would be a logical place to call self.ble_proxy().disconnect()
        # instead we rely on atexit handler to avoid reconnecting
        pass

    def is_open(self) -> bool:
        return self.ble_proxy().is_connected(self.device)

    def write_chunk(self, chunk: bytes) -> None:
        LOG.log(DUMP_PACKETS, f"sending packet: {chunk.hex()}")
        self.ble_proxy().write(self.device, chunk)

    def read_chunk(self, timeout: float | None = None) -> bytes:
        chunk = self.ble_proxy().read(self.device, timeout)
        LOG.log(DUMP_PACKETS, f"received packet: {chunk.hex()}")
        if len(chunk) not in (64, 244):
            LOG.error(f"{__name__}: unexpected chunk size: {len(chunk)}")
        return bytes(chunk)

    @classmethod
    def ble_proxy(cls) -> BleProxy:
        if cls._ble is None:
            cls._ble = BleProxy()
        return cls._ble

    def is_ready(self) -> bool:
        return self._ble is not None


class BleProxy:
    pipe: Connection[t.Any, t.Any] | None = None
    process: BaseProcess | None = None

    def __init__(self) -> None:
        if not BLEAK_IMPORTED:
            raise RuntimeError("Bleak library not available, BLE support disabled")

        if self.pipe is not None:
            return

        # Explicitly use forkserver in <3.14. Otherwise the other end of the pipe
        # leaks to the child which causes it to never see EOFError.
        ctx = multiprocessing.get_context("forkserver")
        parent_pipe, child_pipe = ctx.Pipe()
        self.pipe = parent_pipe
        self.process = ctx.Process(
            target=BleAsync, args=(child_pipe, log._STDERR_VERBOSITY), daemon=True
        )
        self.process.start()

        atexit.register(self._shutdown)

    def __getattr__(self, name: str) -> t.Callable[..., t.Any]:
        def f(*args: t.Any, **kwargs: t.Any) -> t.Any:
            assert self.pipe is not None
            self.pipe.send((name, args, kwargs))
            result = self.pipe.recv()
            if isinstance(result, TransportException):
                raise result
            if isinstance(result, BaseException):
                # errors from the BLE process (RuntimeError, BleakError, ...)
                # surface as the transport's own exception type
                raise TransportException(f"BLE {name} failed: {result}") from result
            return result

        return f

    def _shutdown(self) -> None:
        if self.pipe is not None:
            try:
                self.pipe.send(("shutdown", [], {}))
            except BrokenPipeError:
                LOG.debug(f"{__name__}: broken pipe")
            self.pipe = None
        if self.process is not None:
            self.process.join(SHUTDOWN_TIMEOUT_SECONDS)
            self.process = None


@dataclass
class Peripheral:
    device: BLEDevice
    # None for a device found connected to the system rather than by scanning
    adv_data: AdvertisementData | None = None
    client: BleakClient | None = None
    queue: asyncio.Queue | None = None
    # the client subscribed to the Trezor's notifications
    notifying: bool = False

    @property
    def address(self) -> str:
        return self.device.address


class PeripheralDisconnected(Exception):
    pass


def _services_resolved(device: BLEDevice) -> bool:
    """Whether BlueZ has finished service discovery on a connected device.

    bleak's BlueZ connect() skips Connect for a device that is already
    connected, but still sends Disconnect if the service lookup that follows
    fails or times out, which would drop a link another program holds. So a
    connected device is used only once its services are resolved. Other
    backends carry no BlueZ properties and are not filtered.
    """
    details: t.Any = device.details
    props = details.get("props") if isinstance(details, dict) else None
    if not isinstance(props, dict):
        return True
    if not props.get("ServicesResolved", False):
        LOG.debug(f"{device.address}: services not resolved yet, skipping")
        return False
    return True


async def _detach(client: BleakClient) -> None:
    """Drop this program's hold on a link without disconnecting the device.

    bleak has no public call for this. Its BlueZ client runs a monitor task
    that sends Disconnect when it is cancelled, which asyncio.run() does to
    every pending task at exit, so the monitor is ended normally here. Then
    the device watcher is removed and the client's own D-Bus connection is
    closed. Other backends have none of these and leave the link to the OS.
    """
    backend: t.Any = getattr(client, "_backend", None)

    monitor_event = getattr(backend, "_disconnect_monitor_event", None)
    if isinstance(monitor_event, asyncio.Event):
        monitor_event.set()
        backend._disconnect_monitor_event = None
        # let the monitor task see the event and finish
        await asyncio.sleep(0)

    cleanup_all: t.Callable[[], None] | None = getattr(backend, "_cleanup_all", None)
    if cleanup_all is not None:
        cleanup_all()

    release_bus: t.Callable[[], t.Awaitable[None]] | None = getattr(
        backend, "_release_bus", None
    )
    if release_bus is not None:
        await release_bus()


class BleAsync:
    class Shutdown(Exception):
        pass

    def __init__(self, pipe: Connection, log_verbosity: int | None) -> None:
        # Logging disabled in the new process, try re-setup if stderr.
        if log_verbosity is not None:
            log.enable_debug_output(log_verbosity)
        asyncio.run(self.main(pipe))

    async def main(self, pipe: Connection) -> None:
        self.devices: dict[str, Peripheral] = {}
        self.did_scan = False
        LOG.debug("async BLE process started")

        try:
            await self._main_loop(pipe)
        finally:
            for address in self.devices.keys():
                await self.disconnect(address)

    # returns after shutdown, or raises an exception
    async def _main_loop(self, pipe: Connection) -> None:
        while True:
            await ready(pipe)
            cmd, args, kwargs = pipe.recv()
            try:
                result = await getattr(self, cmd)(*args, **kwargs)
            except self.Shutdown:
                LOG.debug("async BLE exit loop")
                return
            except Timeout as e:
                await ready(pipe, write=True)
                pipe.send(e)
            except Exception as e:
                LOG.exception("Error in async BLE process:")
                await ready(pipe, write=True)
                # some exceptions get mangled, others cannot be pickled at all
                e = TransportException(f"{type(e).__name__}: {e}")
                pipe.send(e)
            else:
                await ready(pipe, write=True)
                pipe.send(result)

    # throws exception when no adapters found
    async def scan(self) -> list[tuple[str, str]]:
        LOG.debug("scanning BLE")

        # NOTE: filtering by UUIDs may not work on some systems/environments:
        #       https://github.com/trezor/trezor-suite/pull/21093
        # NOTE: filtering by UUIDs make bluez-5.87 crash
        devices = await BleakScanner.discover(
            timeout=SCAN_INTERVAL_SECONDS,
            return_adv=True,
            # service_uuids=[TREZOR_SERVICE_UUID],
        )

        # throw away non connected peripherals
        self.devices = {
            addr: periph for addr, periph in self.devices.items() if periph.client
        }
        for address, (dev, adv_data) in devices.items():
            if TREZOR_SERVICE_UUID not in adv_data.service_uuids:
                continue
            LOG.debug(
                f"scan: {dev.address}: {dev.name} rssi={adv_data.rssi} manufacturer_data={adv_data.manufacturer_data}"
            )
            if address in self.devices:
                self.devices[address].device = dev
                self.devices[address].adv_data = adv_data
            else:
                self.devices[address] = Peripheral(dev, adv_data)

        # A device the system is already connected to (another program holds
        # the link) does not advertise, so the scan cannot see it.
        await self._add_connected_devices()

        self.did_scan = True
        return [
            (periph.address, periph.device.name)
            for periph in self.devices.values()
            if periph.device.name is not None
        ]

    # Trezors the system is connected to right now, without scanning
    async def connected(self) -> list[tuple[str, str]]:
        addresses = await self._add_connected_devices()
        return [
            (periph.address, periph.device.name)
            for periph in self.devices.values()
            if periph.address in addresses and periph.device.name is not None
        ]

    # Adds the connected Trezors not known yet (known ones keep their client);
    # returns the addresses of all connected ones.
    async def _add_connected_devices(self) -> set[str]:
        addresses: set[str] = set()
        for dev in await self._connected_devices():
            addresses.add(dev.address)
            if dev.address in self.devices:
                continue
            LOG.debug(f"scan: {dev.address}: {dev.name} connected to the system")
            self.devices[dev.address] = Peripheral(dev)
        return addresses

    async def _connected_devices(self) -> list[BLEDevice]:
        try:
            adapter = await BleakAdapter.get()
            devices = await adapter.get_connected_devices([TREZOR_SERVICE_UUID])
        except (NotImplementedError, BleakError) as e:
            LOG.debug(f"cannot list devices connected to the system: {e}")
            return []
        return [dev for dev in devices if _services_resolved(dev)]

    async def connect(self, address: str) -> None:
        periph = self.devices.get(address)
        if not periph and not self.did_scan:
            await self.scan()
            periph = self.devices.get(address)

        if not periph:
            raise RuntimeError(f"Device not found: {address}")

        if periph.client:
            LOG.debug(f"Already connected to {periph.address}")
            return

        def disconnected_callback(client: BleakClient) -> None:
            LOG.error(f"Got disconnected from {periph.address}")
            if not (device := self.devices.get(address)):
                return
            if device.queue is not None:
                try:
                    # switch to Queue.shutdown() on 3.13+
                    device.queue.put_nowait(PeripheralDisconnected(periph.address))
                except Exception:
                    LOG.exception(f"Error handling {periph.address} disconnection:")
            device.queue = None
            device.client = None
            device.notifying = False

        LOG.debug(f"Connecting to {address}...")
        periph.client = BleakClient(
            periph.device,
            disconnected_callback=disconnected_callback,
            services=[TREZOR_SERVICE_UUID],
            timeout=CONNECT_TIMEOUT_SECONDS,
        )
        try:
            await periph.client.connect()

            # here we should set up the pairing agent
            # https://github.com/hbldh/bleak/pull/1100
            # or do what Suite does and try to launch some native gui
            # import subprocess
            # subprocess.Popen("gnome-control-center bluetooth", shell=True)

            # if there is no pairing agent we get (on linux)
            # bleak.exc.BleakDBusError: [org.bluez.Error.AuthenticationFailed] Authentication Failed
            try:
                await periph.client.pair()
            except BleakError:
                LOG.error(
                    "BLE pairing failed - make sure to open system pairing dialog"
                )
                raise
            except NotImplementedError:
                # expected on macOS
                if sys.platform != "darwin":
                    LOG.warning(
                        "Failed to initiate pairing. You may need to pair the device manually."
                    )

            queue = asyncio.Queue()

            async def read_callback(
                characteristic: BleakGATTCharacteristic, data: bytearray
            ) -> None:
                await queue.put(data)

            await periph.client.start_notify(TREZOR_CHARACTERISTIC_TX, read_callback)
            periph.notifying = True
            periph.queue = queue
        except Exception:
            # Release the half set up client, so that a retry connects again;
            # nothing is subscribed yet, so disconnect() only detaches it.
            await self.disconnect(address)
            raise
        LOG.info(f"Connected to {periph.client.address}")

    async def is_connected(self, address: str) -> bool:
        periph = self.devices.get(address)
        if not periph:
            return False
        return bool(periph.client)

    async def disconnect(self, address: str) -> None:
        periph = self.devices.get(address)
        if not periph or not periph.client:
            return

        try:
            # Leave the link up, as Suite does, so the next command attaches to
            # it instead of scanning and connecting again. BlueZ's Disconnect
            # would also drop it for every other program using it; only stop
            # our notifications, if connect() got as far as subscribing.
            if periph.notifying:
                await periph.client.stop_notify(TREZOR_CHARACTERISTIC_TX)
        except Exception:
            LOG.debug(f"Failed to stop notifications from {periph.address}")

        try:
            await _detach(periph.client)
            LOG.info(f"Released {periph.address}, left connected")
        except EOFError:
            LOG.debug(f"EOF when disconnecting from {periph.address}")
        except Exception:
            LOG.exception(f"Failed to disconnect from {periph.address}:")
        finally:
            periph.client = None
            periph.queue = None
            periph.notifying = False

    async def read(self, address: str, timeout: float | None) -> bytes:
        periph = self.devices[address]
        if periph.queue is None:
            raise RuntimeError("Connect to peripheral before reading")
        try:
            result = await asyncio.wait_for(periph.queue.get(), timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise Timeout(f"Timeout reading BLE packet ({timeout}s)") from err
        if isinstance(result, BaseException):
            raise result
        return result

    async def write(self, address: str, chunk: bytes) -> None:
        periph = self.devices[address]
        if periph.client is None:
            raise RuntimeError("Connect to peripheral before writing")
        try:
            await asyncio.wait_for(
                periph.client.write_gatt_char(
                    TREZOR_CHARACTERISTIC_RX, chunk, response=SHOULD_WRITE_WITH_RESPONSE
                ),
                timeout=WRITE_TIMEOUT_SECONDS,
            )
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise Timeout(
                f"Timeout writing BLE packet ({WRITE_TIMEOUT_SECONDS}s)"
            ) from err

    async def shutdown(self) -> None:
        raise self.Shutdown


async def ready(f: Connection, write: bool = False) -> None:
    """Asynchronously wait for file-like object to become ready for reading or writing."""
    fd = f.fileno()
    loop = asyncio.get_event_loop()
    event = asyncio.Event()

    if write:

        def callback() -> None:
            event.set()
            loop.remove_writer(fd)

        loop.add_writer(fd, callback)
    else:

        def callback() -> None:
            event.set()
            loop.remove_reader(fd)

        loop.add_reader(fd, callback)

    await event.wait()
