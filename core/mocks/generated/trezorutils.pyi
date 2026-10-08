from typing import *
from buffer_types import *
from trezor import utils


# upymod/modtrezorutils/modtrezorutils.c
def telemetry_get() -> tuple[int, int, int, int] | None:
    """
    Retrieves the stored telemetry data. Returns a tuple
    (min_temp_milli_c, max_temp_milli_c, battery_errors, battery_cycles)
    or None if telemetry is not available.
    """


# upymod/modtrezorutils/modtrezorutils.c
def consteq(sec: AnyBytes, pub: AnyBytes) -> bool:
    """
    Compares the private information in `sec` with public, user-provided
    information in `pub`.  Runs in constant time, corresponding to the
    length of `pub`.
    """


# upymod/modtrezorutils/modtrezorutils.c
def memcpy(
    dst: AnyBuffer,
    dst_ofs: int,
    src: AnyBytes,
    src_ofs: int,
    n: int | None = None,
) -> int:
    """
    Copies at most `n` bytes from `src` at offset `src_ofs` to
    `dst` at offset `dst_ofs`. Returns the number of actually
    copied bytes. If `n` is not specified, tries to copy
    as much as possible.
    """


# upymod/modtrezorutils/modtrezorutils.c
def memzero(
    dst: AnyBuffer,
) -> None:
    """
    Zeroes all bytes at `dst`.
    """


# upymod/modtrezorutils/modtrezorutils.c
def halt(msg: str | None = None) -> None:
    """
    Halts execution.
    """


# upymod/modtrezorutils/modtrezorutils.c
def firmware_hash(
    challenge: AnyBytes | None = None,
    callback: Callable[[int, int], None] | None = None,
) -> bytes:
    """
    Computes the Blake2s hash of the firmware with an optional challenge as
    the key.
    """


# upymod/modtrezorutils/modtrezorutils.c
def firmware_vendor() -> str:
    """
    Returns the firmware vendor string (CoSi: from the vendor header;
    Merkle tree: derived from the boot header's firmware_type).
    """


# upymod/modtrezorutils/modtrezorutils.c
def delegated_identity(rotation_index: int) -> bytes:
    """
    Returns the delegated identity key used for registration and space
    management at Quota Manager.
    """


# upymod/modtrezorutils/modtrezorutils.c
def unit_color() -> int | None:
    """
    Returns the color of the unit.
    """


# upymod/modtrezorutils/modtrezorutils.c
def unit_btconly() -> bool | None:
    """
    Returns True if the unit is BTConly.
    """


# upymod/modtrezorutils/modtrezorutils.c
def unit_packaging() -> int | None:
    """
    Returns the packaging version of the unit.
    """


# upymod/modtrezorutils/modtrezorutils.c
def unit_production_date() -> tuple[int, int, int] | None:
    """
    Returns the unit production date as (year, month, day), or None if
    unavailable.
    """
if utils.USE_SERIAL_NUMBER:
    def serial_number() -> str:
        """
        Returns unit serial number.
        """


# upymod/modtrezorutils/modtrezorutils.c
def sd_hotswap_enabled() -> bool:
    """
    Returns True if SD card hot swapping is enabled
    """


# upymod/modtrezorutils/modtrezorutils.c
def presize_module(mod: module, n: int):
    """
    Ensure the module's dict is preallocated to an expected size.

    This is used in modules like `trezor`, whose dict size depends not only
    on the symbols defined in the file itself, but also on the number of
    submodules that will be inserted into the module's namespace.
    """


# upymod/modtrezorutils/modtrezorutils.c
def zero_unused_stack() -> None:
    """
    Zero unused stack memory.
    """
if __debug__:
    def estimate_unused_stack() -> int:
        """
        Estimate unused stack size.
        """
if __debug__:
    def enable_oom_dump() -> None:
        """
        Dump GC info in case of an OOM.
        """
if __debug__:
    def clear_gc_info() -> None:
        """
        Clear GC heap stats.
        """
if __debug__:
    def get_gc_info() -> dict[str, int]:
        """
        Get GC heap stats, updated by `update_gc_info`.
        `used_{min,max}` are measured after each collection (since
        the last call), so they exclude garbage freed by that collection.
        """
if __debug__:
    def update_gc_info() -> None:
        """
        Update current GC heap statistics.
        On emulator, also assert that free heap memory doesn't decrease.
        Enabled only for frozen debug builds.
        """
if __debug__:
    def check_heap_fragmentation() -> None:
        """
        Assert known sources for heap fragmentation.
        Enabled only for frozen debug builds.
        """


# upymod/modtrezorutils/modtrezorutils.c
def reboot_and_upgrade(
    hash : AnyBytes,
) -> None:
    """
    Reboots to perform upgrade to FW with specified hash.
    """


# upymod/modtrezorutils/modtrezorutils.c
def reboot_to_bootloader() -> None:
    """
    Reboots the device and stay in bootloader.
    """


# upymod/modtrezorutils/modtrezorutils.c
def reboot() -> None:
    """
    Reboots the device.
    """
VersionTuple = Tuple[int, int, int, int]


# upymod/modtrezorutils/modtrezorutils.c
class FirmwareHeaderInfo(NamedTuple):
    release_version: VersionTuple
    firmware_version: VersionTuple
    vendor: str
    fingerprint: AnyBytes
    hash: AnyBytes


# upymod/modtrezorutils/modtrezorutils.c
def check_firmware_update(
    header: AnyBytes,
    header_proof: AnyBytes | None = None,
    manifest: AnyBytes | None = None,
    manifest_proof: AnyBytes | None = None,
) -> FirmwareHeaderInfo:
    """Parses the header of an offered firmware update and returns
    information about it.

    CoSi: `header` is the vendor header + image header, nothing else.
    Merkle tree: `header` is the boot header's authenticated part,
    `header_proof` its Merkle proof, `manifest` the firmware manifest and
    `manifest_proof` its Merkle proof; `fingerprint` is the firmware_root
    and `hash` the consent digest for `reboot_and_upgrade`.
    `release_version` is what upgrade decisions compare,
    `firmware_version` the offered variant's own version, the one to show;
    they differ only for custom and prodtest variants (CoSi: both are the
    image header version).
    """


# upymod/modtrezorutils/modtrezorutils.c
def bootloader_locked() -> bool | None:
    """
    Returns True/False if the bootloader is locked/unlocked and None if
    the feature is not supported.
    """


# upymod/modtrezorutils/modtrezorutils.c
def notify_send(event: int) -> None:
    """
    Sends a notification to host
    """


# upymod/modtrezorutils/modtrezorutils.c
def nrf_get_version() -> VersionTuple:
    """
    Reads version of nRF firmware
    """


# upymod/modtrezorutils/modtrezorutils.c
def set_log_filter(filter: str) -> None:
    """
    Sets filter string for syslog
    """


# upymod/modtrezorutils/modtrezorutils.c
def get_scm_revision(xor2: int) -> bytes:
    """
    Returns SCM revision of the firmware.
    """


# upymod/modtrezorutils/modtrezorutils.c
def meminfo(filename: str | None) -> None:
    """
    Dumps map of micropython GC arena to a file.
    The JSON file can be decoded by analyze-memory-dump.py
    """
VERSION: VersionTuple
"""Firmware version as a tuple (major, minor, patch, build)."""
USE_BLE: bool
"""Whether the hardware supports BLE."""
USE_NFC: bool
"""Whether the hardware supports NFC."""
USE_PQ_SECURE_BOOT: bool
"""Whether this build uses the Merkle-tree (pq_secure_boot) image layout."""
USE_SD_CARD: bool
"""Whether the hardware supports SD card."""
USE_SERIAL_NUMBER: bool
"""Whether the hardware support exporting its serial number."""
USE_BACKLIGHT: bool
"""Whether the hardware supports backlight brightness control."""
USE_HAPTIC: bool
"""Whether the hardware supports haptic feedback."""
USE_RGB_LED: bool
"""Whether the hardware supports RGB LED."""
USE_OPTIGA: bool
"""Whether the hardware supports Optiga secure element."""
USE_TROPIC: bool
"""Whether the hardware supports Tropic Square secure element."""
USE_MCU_ATTESTATION: bool
"""Whether the hardware supports MCU attestation signing and certificate."""
USE_TOUCH: bool
"""Whether the hardware supports touch screen."""
USE_TOUCH_WAKEUP: bool
"""Whether the hardware supports touch-based wakeup."""
USE_BUTTON: bool
"""Whether the hardware supports two-button input."""
USE_POWER_MANAGER: bool
"""Whether the hardware has a battery."""
USE_NRF: bool
"""Whether the hardware has a nRF chip."""
USE_DBG_CONSOLE: bool
"""Whether a debug console is enabled."""
USE_APP_LOADING: bool
"""Whether the firmware supports loading 3rd-party applications."""
USE_TELEMETRY: bool
"""Whether a telemetry is supported."""
USE_MINISCRIPT: bool
"""Whether Miniscript is supported."""
USE_K1N1: bool
"""Whether K1N1 is supported."""
USE_AES_GCM: bool
"""Whether the AES-GCM is supported."""
USE_WARD: bool
"""Whether WARD is supported."""
MODEL: str
"""Model name."""
MODEL_FULL_NAME: str
"""Full name including Trezor prefix."""
MODEL_USB_MANUFACTURER: str
"""USB Manufacturer name."""
MODEL_USB_PRODUCT: str
"""USB Product name."""
INTERNAL_MODEL: str
"""Internal model code."""
HOMESCREEN_MAXSIZE: int
"""Maximum size of user-uploaded homescreen in bytes."""
EMULATOR: bool
"""Whether the firmware is running in the emulator."""
BITCOIN_ONLY: bool
"""Whether the firmware is Bitcoin-only."""
UI_LAYOUT: str
"""UI layout identifier (BOLT/CAESAR/DELIZIA/ECKHART)."""
USE_THP: bool
"""Whether the firmware supports Trezor-Host Protocol (version 2)."""
BOOT_WIPE: bool
"""Whether the firmware wipes the storage on every boot (test builds)."""
NOTIFY_BOOT: int
"""Notification event: boot completed."""
NOTIFY_UNLOCK: int
"""Notification event: device unlocked from hardlock"""
NOTIFY_LOCK: int
"""Notification event: device locked to hardlock"""
NOTIFY_DISCONNECT: int
"""Notification event: user-initiated disconnect from host"""
NOTIFY_SETTING_CHANGE: int
"""Notification event: change of settings"""
NOTIFY_SOFTLOCK: int
"""Notification event: device soft-locked"""
NOTIFY_SOFTUNLOCK: int
"""Notification event: device soft-unlocked"""
NOTIFY_PIN_CHANGE: int
"""Notification event: PIN changed on the device"""
NOTIFY_WIPE: int
"""Notification event: factory reset (wipe) invoked"""
NOTIFY_UNPAIR: int
"""Notification event: BLE bonding for current connection deleted"""
SCM_REVISION_XOR2: int
"""XOR2 byte for SCM revision obfuscation."""

if __debug__:
    DISABLE_ANIMATION: bool
    """Whether the firmware should disable animations."""
    LOG_STACK_USAGE: bool
    """Whether the firmware should log estimated stack usage."""
