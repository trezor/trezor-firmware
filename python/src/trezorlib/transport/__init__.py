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

import logging
import typing as t
from abc import ABCMeta, abstractmethod

import typing_extensions as tx

from ..exceptions import TrezorException

if t.TYPE_CHECKING:
    from ..models import TrezorModel

    T = t.TypeVar("T", bound="Transport")


LOG = logging.getLogger(__name__)

UDEV_RULES_STR = """
Do you have udev rules installed?
https://github.com/trezor/trezor-common/blob/master/udev/51-trezor.rules
""".strip()


MessagePayload = tuple[int, bytes]


class TransportException(TrezorException):
    pass


class DeviceIsBusy(TransportException):
    pass


class Timeout(TransportException):
    pass


class Transport(metaclass=ABCMeta):
    PATH_PREFIX: t.ClassVar[str]
    CHUNK_SIZE: t.ClassVar[int | None]
    ENABLED: t.ClassVar[bool]

    _opened: int = 0

    @classmethod
    def enumerate(
        cls, models: t.Iterable[TrezorModel] | None = None
    ) -> t.Iterable[tx.Self]:
        raise NotImplementedError

    @classmethod
    def find_by_path(cls, path: str, prefix_search: bool = False) -> tx.Self:
        for device in cls.enumerate():
            if device.get_path() == path:
                return device

            if prefix_search and device.get_path().startswith(path):
                return device

        raise TransportException(f"{cls.PATH_PREFIX} device not found: {path}")

    def __str__(self) -> str:
        return f"{self.__class__.__name__}({self.get_path()})"

    @abstractmethod
    def get_path(self) -> str:
        raise NotImplementedError

    # find_debug is allowed to return a different type than Self
    def find_debug(self) -> Transport:
        raise NotImplementedError

    def open(self, reopen: bool = False) -> None:
        if self._opened == 0:
            # the natural case: open a closed transport
            LOG.info(f"Opening transport: {self}")
            self._open()
            self._opened = 1
            return

        if reopen:
            # transport is already open, we want to close and reestablish
            # the connection at the same open-height
            LOG.info(f"Closing transport and reopening: {self}")
            self._close()
            self._open()
            return

        # finally, someone's calling open() when they're already open
        # via a context manager.
        LOG.warning(f"Transport {self} is already open")

    def close(self) -> None:
        if self._opened > 1:
            LOG.warning(
                f"Transport {self} is open via a context manager. Closing unconditionally."
            )
        LOG.info(f"Closing transport: {self}")
        self._close()
        self._opened = 0

    def __enter__(self) -> Transport:
        if self._opened == 0:
            self.open()  # resets self._opened to 1
        else:
            self._opened += 1
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: t.Any,
    ) -> None:
        if self._opened > 0:
            self._opened -= 1
            if self._opened == 0:
                self.close()

    @abstractmethod
    def is_open(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def _open(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def _close(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def write_chunk(self, chunk: bytes, /) -> None:
        raise NotImplementedError

    @abstractmethod
    def read_chunk(self, *, timeout: float | None = None) -> bytes:
        raise NotImplementedError

    def _discard_stale_packets(self) -> None:
        max_stale_packets = 500
        for _ in range(max_stale_packets):
            try:
                chunk = self.read_chunk(timeout=0.1)
            except Timeout:
                return
            LOG.debug(f"stale packet: {chunk.hex()}")

    def _ensure_thp_supported(self) -> None:
        pass

    def is_ready(self) -> bool:
        return self.is_open()


def all_transports() -> t.Iterable[type[Transport]]:
    from .ble import BleTransport
    from .bridge import BridgeTransport
    from .hid import HidTransport
    from .udp import UdpTransport
    from .webusb import WebUsbTransport

    transports: tuple[type[Transport], ...] = (
        HidTransport,
        UdpTransport,
        WebUsbTransport,
        BleTransport,
        BridgeTransport,
    )
    return [t for t in transports if t.ENABLED]


def enumerate_devices(
    models: t.Iterable[TrezorModel] | None = None, scan: bool = True
) -> t.Sequence[Transport]:
    """List the devices on all enabled transports.

    With `scan=False` BLE lists only the devices the system is connected to,
    without scanning.
    """
    from .ble import BleTransport

    devices: list[Transport] = []
    for transport in all_transports():
        name = transport.__name__
        try:
            if issubclass(transport, BleTransport):
                found = list(transport.enumerate(models, scan=scan))
            else:
                found = list(transport.enumerate(models))
            LOG.info(f"Enumerating {name}: found {len(found)} devices")
            devices.extend(found)
        except NotImplementedError:
            LOG.error(f"{name} does not implement device enumeration")
        except Exception as e:
            excname = e.__class__.__name__
            LOG.error(f"Failed to enumerate {name}. {excname}: {e}")
    return devices


def get_transport(path: str | None = None, prefix_search: bool = False) -> Transport:
    if path is None:
        # Prefer a device found without a BLE scan (USB, UDP, a BLE link the
        # system holds); scan only when there is none.
        devices = enumerate_devices(scan=False) or enumerate_devices()
        if not devices:
            raise TransportException("No Trezor device found")
        return devices[0]

    # Find whether B is prefix of A (transport name is part of the path)
    # or A is prefix of B (path is a prefix, or a name, of transport).
    # This naively expects that no two transports have a common prefix.
    def match_prefix(a: str, b: str) -> bool:
        return a.startswith(b) or b.startswith(a)

    LOG.info(
        "looking for device by {}: {}".format(
            "prefix" if prefix_search else "full path", path
        )
    )
    transports = [t for t in all_transports() if match_prefix(path, t.PATH_PREFIX)]
    if transports:
        return transports[0].find_by_path(path, prefix_search=prefix_search)

    raise TransportException(f"Could not find device by path: {path}")


# to be used for handling TREZOR_PATH
# warning: may enumerate transports twice
def _get_transport_prefer_full(path: str | None = None) -> Transport:
    try:
        # look for transport without prefix search
        return get_transport(path, prefix_search=False)
    except Exception:
        # most likely not found. try again below.
        pass

    # do not enumerate again if there is no path
    if path is None:
        raise TransportException("No Trezor device found")

    # look for transport with prefix search
    return get_transport(path, prefix_search=True)
