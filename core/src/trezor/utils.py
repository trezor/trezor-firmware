import gc
import sys
from trezorutils import (  # noqa: F401
    BITCOIN_ONLY,
    EMULATOR,
    HOMESCREEN_MAXSIZE,
    INTERNAL_MODEL,
    MODEL,
    MODEL_FULL_NAME,
    MODEL_USB_MANUFACTURER,
    MODEL_USB_PRODUCT,
    NOTIFY_BOOT,
    NOTIFY_DISCONNECT,
    NOTIFY_LOCK,
    NOTIFY_PIN_CHANGE,
    NOTIFY_SETTING_CHANGE,
    NOTIFY_SOFTLOCK,
    NOTIFY_SOFTUNLOCK,
    NOTIFY_UNLOCK,
    NOTIFY_UNPAIR,
    NOTIFY_WIPE,
    SCM_REVISION_XOR2,
    UI_LAYOUT,
    USE_AES_GCM,
    USE_APP_LOADING,
    USE_BACKLIGHT,
    USE_BLE,
    USE_BUTTON,
    USE_DBG_CONSOLE,
    USE_HAPTIC,
    USE_K1N1,
    USE_MCU_ATTESTATION,
    USE_MINISCRIPT,
    USE_NFC,
    USE_NRF,
    USE_OPTIGA,
    USE_POWER_MANAGER,
    USE_RGB_LED,
    USE_SD_CARD,
    USE_SERIAL_NUMBER,
    USE_TELEMETRY,
    USE_THP,
    USE_TOUCH,
    USE_TOUCH_WAKEUP,
    USE_TROPIC,
    USE_WARD,
    VERSION,
    bootloader_locked,
    check_firmware_header,
    consteq,
    firmware_hash,
    firmware_vendor,
    get_scm_revision,
    halt,
    memcpy,
    memzero,
    notify_send,
    presize_module,
    reboot,
    reboot_and_upgrade,
    reboot_to_bootloader,
    sd_hotswap_enabled,
    unit_btconly,
    unit_color,
    unit_packaging,
    unit_production_date,
    zero_unused_stack,
)

if USE_TELEMETRY:
    from trezorutils import telemetry_get  # noqa: F401

if USE_NRF:
    from trezorutils import nrf_get_version  # noqa: F401

if USE_DBG_CONSOLE:
    from trezorutils import set_log_filter  # noqa: F401

if USE_SERIAL_NUMBER:
    from trezorutils import serial_number  # noqa: F401

from typing import TYPE_CHECKING

if __debug__:
    from trezorutils import (  # noqa: F401
        LOG_STACK_USAGE,
        check_heap_fragmentation,
        clear_gc_info,
        get_gc_info,
        update_gc_info,
    )

    if LOG_STACK_USAGE:
        from trezorutils import estimate_unused_stack  # noqa: F401

    if EMULATOR:
        import os

        DISABLE_ANIMATION = os.getenv("TREZOR_DISABLE_ANIMATION") == "1"
        LOG_MEMORY = os.getenv("TREZOR_LOG_MEMORY") == "1"
    else:
        from trezorutils import DISABLE_ANIMATION

        LOG_MEMORY = 0

else:
    DISABLE_ANIMATION = False
    LOG_STACK_USAGE = False

if TYPE_CHECKING:
    from buffer_types import AnyBuffer, AnyBytes
    from collections.abc import Iterator, Sequence
    from typing import Any, Protocol, TypeVar

    from trezor.protobuf import MessageType


def unimport_begin() -> set[str]:
    return set(sys.modules)


def unimport_end(mods: set[str], collect: bool = True) -> None:
    if __debug__:
        check_heap_fragmentation()

    for mod in sys.modules:  # pylint: disable=consider-using-dict-items
        if mod not in mods:
            # remove reference from sys.modules
            del sys.modules[mod]
            # remove reference from the parent module
            i = mod.rfind(".")
            if i < 0:
                continue
            path = mod[:i]
            name = mod[i + 1 :]
            try:
                delattr(sys.modules[path], name)
            except KeyError:
                # either path is not present in sys.modules, or module is not
                # referenced from the parent package. both is fine.
                pass
    # collect removed modules
    if collect:
        gc.collect()


class unimport:
    def __init__(self) -> None:
        self.mods: set[str] | None = None
        if __debug__:
            clear_gc_info()

    def __enter__(self) -> None:
        self.mods = unimport_begin()

    def __exit__(self, exc_type: Any, _exc_value: Any, _tb: Any) -> None:
        assert self.mods is not None
        unimport_end(self.mods, collect=False)
        self.mods.clear()
        self.mods = None
        gc.collect()

        # If an exception is being handled here, `update_gc_info()` internal assertion
        #  will fail (since the exception survives `gc.collect()` call above).
        # So we prefer to skip the check, in order to preserve the exception.
        if __debug__ and exc_type is None:
            update_gc_info()


if __debug__:
    try:
        from trezorutils import enable_oom_dump

        enable_oom_dump()
    except ImportError:
        pass

    def mem_dump(filename: str) -> None:
        from micropython import mem_info

        print(f"### sysmodules ({len(sys.modules)}):")
        for mod in sys.modules:
            print("*", mod)
        if EMULATOR:
            from trezorutils import meminfo

            print("### dumping to", filename)
            meminfo(filename)
            mem_info()
        else:
            mem_info(True)


def ensure(cond: bool, msg: str | None = None) -> None:
    if not cond:
        if msg is None:
            raise AssertionError
        else:
            raise AssertionError(msg)


if TYPE_CHECKING:
    Chunkable = TypeVar("Chunkable", str, Sequence[Any])


def chunks(items: Chunkable, size: int) -> Iterator[Chunkable]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


if TYPE_CHECKING:

    class HashContext(Protocol):
        def update(self, __buf: AnyBytes) -> None: ...

        def digest(self) -> bytes: ...

    class HashContextInitable(HashContext, Protocol):
        def __init__(  # pylint: disable=super-init-not-called
            self, __data: AnyBytes | None = None
        ) -> None: ...

    class Writer(Protocol):
        def append(self, __b: int) -> None: ...

        def extend(self, __buf: AnyBytes) -> None: ...


if False:  # noqa

    class DebugHashContextWrapper:
        """
        Use this wrapper to debug hashing operations. When digest() is called,
        it will log all of the data that was provided to update().

        Example usage:
        self.h_prevouts = HashWriter(DebugHashContextWrapper(sha256()))
        """

        def __init__(self, ctx: HashContext) -> None:
            self.ctx = ctx
            self.data = ""

        def update(self, data: bytes) -> None:
            self.ctx.update(data)
            self.data += data.hex() + " "

        def digest(self) -> bytes:
            from trezor import log

            digest = self.ctx.digest()
            log.debug(
                __name__,
                "%s hash: %s, data: %s",
                self.ctx.__class__.__name__,
                digest.hex(),
                self.data,
            )
            return digest


class HashWriter:
    def __init__(self, ctx: HashContext) -> None:
        self.ctx = ctx
        self.buf = bytearray(1)  # used in append()

    def append(self, b: int) -> None:
        self.buf[0] = b
        self.ctx.update(self.buf)

    def extend(self, __buf: AnyBytes) -> None:
        self.ctx.update(__buf)

    def write(self, __buf: AnyBytes) -> None:  # alias for extend()
        self.ctx.update(__buf)

    def get_digest(self) -> bytes:
        return self.ctx.digest()


class BufferReader:
    """Seekable and readable view into a buffer."""

    def __init__(self, buffer: AnyBytes) -> None:
        if isinstance(buffer, memoryview):
            self.buffer = buffer
        else:
            self.buffer = memoryview(buffer)
        self.offset = 0

    def seek(self, offset: int) -> None:
        """Set current offset to `offset`.

        If negative, set to zero. If longer than the buffer, set to end of buffer.
        """
        offset = min(offset, len(self.buffer))
        offset = max(offset, 0)
        self.offset = offset

    def readinto(self, dst: AnyBuffer) -> int:
        """Read exactly `len(dst)` bytes into `dst`, or raise EOFError.

        Returns number of bytes read.
        """
        buffer = self.buffer
        offset = self.offset
        if len(dst) > len(buffer) - offset:
            raise EOFError
        nread = memcpy(dst, 0, buffer, offset)
        self.offset += nread
        return nread

    def read(self, length: int | None = None) -> bytes:
        """Read and return exactly `length` bytes, or raise EOFError.

        If `length` is unspecified, reads all remaining data.

        Note that this method makes a copy of the data. To avoid allocation, use
        `readinto()`. To avoid copying use `read_memoryview()`.
        """
        return bytes(self.read_memoryview(length))

    def read_memoryview(self, length: int | None = None) -> memoryview:
        """Read and return a memoryview of exactly `length` bytes, or raise
        EOFError.

        If `length` is unspecified, reads all remaining data.
        """
        if length is None:
            ret = self.buffer[self.offset :]
            self.offset = len(self.buffer)
        elif length < 0:
            raise ValueError
        elif length <= self.remaining_count():
            ret = self.buffer[self.offset : self.offset + length]
            self.offset += length
        else:
            raise EOFError
        return ret

    def remaining_count(self) -> int:
        """Return the number of bytes remaining for reading."""
        return len(self.buffer) - self.offset

    def peek(self) -> int:
        """Peek the ordinal value of the next byte to be read."""
        if self.offset >= len(self.buffer):
            raise EOFError
        return self.buffer[self.offset]

    def get(self) -> int:
        """Read exactly one byte and return its ordinal value."""
        if self.offset >= len(self.buffer):
            raise EOFError
        byte = self.buffer[self.offset]
        self.offset += 1
        return byte


def obj_eq(__self: Any, __o: Any) -> bool:
    """
    Compares object contents.
    """
    if __self.__class__ is not __o.__class__:
        return False
    assert not hasattr(__self, "__slots__")
    return __self.__dict__ == __o.__dict__


def obj_repr(self: Any) -> str:
    """
    Returns a string representation of object.
    """
    assert not hasattr(self, "__slots__")
    return f"<{self.__class__.__name__}: {self.__dict__}>"


def truncate_utf8(string: str, max_bytes: int) -> str:
    """Truncate the codepoints of a string so that its UTF-8 encoding is at most `max_bytes` in length."""
    data = string.encode()
    if len(data) <= max_bytes:
        return string

    # Find the starting position of the last codepoint in data[0 : max_bytes + 1].
    i = max_bytes
    while i >= 0 and data[i] & 0xC0 == 0x80:
        i -= 1

    return data[:i].decode()


def is_empty_iterator(i: Iterator) -> bool:
    try:
        next(i)
    except StopIteration:
        return True
    else:
        return False


def empty_bytearray(preallocate: int) -> bytearray:
    """
    Returns bytearray that won't allocate for at least `preallocate` bytes.
    Useful in case you want to avoid allocating too often.
    """
    b = bytearray(preallocate)
    b[:] = bytes()
    return b


def hexlify_if_bytes(data: str | bytes | bytearray | memoryview) -> str:
    if isinstance(data, str):
        return data
    elif isinstance(data, (bytes, bytearray, memoryview)):
        return data.hex()
    else:
        raise TypeError("Expected str, bytes, bytearray, or memoryview")


if __debug__:
    # Fields whose values must not end up in the debug log. A bare field name
    # matches in any (possibly nested) message, "Message.field" only in that one.
    _REDACTED_FIELDS = (
        "passphrase",  # PassphraseAck, ThpCreateNewSession
        "mnemonics",  # LoadDevice
        "mnemonic_secret",  # DebugLinkState
        "reset_entropy",  # DebugLinkState
        "private_key",  # HDNodeType, EvoluDelegatedIdentityKey
        "DebugLinkDecision.input",  # keyboard input, e.g. a passphrase
    )

    def dump_protobuf_lines(msg: MessageType, line_start: str = "") -> Iterator[str]:
        msg_dict = {k: v for k, v in msg.__dict__.items() if v is not None and v != []}
        if not msg_dict:
            yield line_start + msg.MESSAGE_NAME + " {}"
            return

        yield line_start + msg.MESSAGE_NAME + " {"
        for key, val in msg_dict.items():
            if val and (
                key in _REDACTED_FIELDS
                or f"{msg.MESSAGE_NAME}.{key}" in _REDACTED_FIELDS
            ):
                # empty values are kept, e.g. empty passphrase is worth seeing
                yield f"    {key}: <redacted>"
            elif type(val) is type(msg):
                sublines = dump_protobuf_lines(val, line_start=key + ": ")
                for subline in sublines:
                    yield "    " + subline
            elif val and isinstance(val, list) and type(val[0]) is type(msg):
                # non-empty list of protobuf messages
                yield f"    {key}: ["
                for subval in val:
                    sublines = dump_protobuf_lines(subval)
                    for subline in sublines:
                        yield "        " + subline
                yield "    ]"
            else:
                yield f"    {key}: {repr(val)}"

        yield "}"

    def dump_protobuf(msg: MessageType) -> str:
        return "\n".join(dump_protobuf_lines(msg))
