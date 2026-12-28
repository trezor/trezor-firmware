# pyOCD user script: nRF54LS05B RRAM programming without a flash algorithm.
#
# pyOCD has no target for the nRF54LS05B. The builtin "nrf54l" target (nRF54L15) gets us
# connected (it fixes up the missing ROM table), but its flash algo uses the L15 RRAMC address
# and fails on the LS05B. RRAM is memory-mapped and writable by plain AHB accesses once
# RRAMC.CONFIG.WEN is set, so this script replaces the L15 flash regions with a single 508 KB
# RRAM region driven by a tiny host-side Flash class.
#
# Usage:
#   pyocd flash -t nrf54l --script pyocd_nrf54ls05b.py -O auto_unlock=false app.hex
#   west flash -r pyocd     (board.cmake passes these options)
#
# MCUboot only boots the Trezor-signed image, so sign first and flash the merged hex:
#   scripts/build_sign_flash.sh -s
#   west flash -r pyocd --domain trezor-ble --hex-file build/zephyr.merged.signed_trz.hex
#
# The region stays a FlashRegion (not a RamRegion) on purpose: pyOCD uses software breakpoints
# in writable RAM regions, and those don't work in RRAM. As a flash region, gdb gets HW breakpoints.

import time

from pyocd.core.memory_map import FlashRegion, MemoryType
from pyocd.flash.flash import Flash

RRAMC = 0x4004E000
RRAMC_READY = RRAMC + 0x400
RRAMC_CONFIG = RRAMC + 0x500  # bit0 WEN, bits 8.. WRITEBUFSIZE (0 = unbuffered)
RRAM_SIZE = 0x7F000  # 508 KB
SECTOR = 0x1000


class RramFlash(Flash):
    """Programs nRF54L RRAM with direct memory writes (no algo is loaded to target RAM)."""

    def __init__(self, target):
        super().__init__(target, None)
        self.is_valid = True

    def _wait_ready(self, timeout=1.0):
        end = time.monotonic() + timeout
        while not (self.target.read32(RRAMC_READY) & 1):
            if time.monotonic() > end:
                raise RuntimeError("RRAMC READY timeout")

    def _set_wen(self, on):
        self.target.write32(RRAMC_CONFIG, 1 if on else 0)
        self._wait_ready()

    @property
    def is_erase_all_supported(self):
        return True

    def init(self, operation, address=None, clock=0, reset=False):
        current = getattr(self.target.session.context_state, "current_flash_algo", None)
        if current is not None and current is not self:
            current.cleanup()
        if not self._did_prepare_target:
            if reset:
                self.target.reset_and_halt()
            else:
                self.target.halt()
            self._did_prepare_target = True
            self.target.session.context_state.current_flash_algo = self
        if operation != self.Operation.VERIFY:
            self._set_wen(True)
        self._active_operation = operation

    def uninit(self):
        if self._active_operation is None:
            return
        self._wait_ready()
        self._set_wen(False)
        self._active_operation = None

    def _fill(self, start, length):
        words = [0xFFFFFFFF] * (SECTOR // 4)
        for addr in range(start, start + length, SECTOR):
            n = min(SECTOR, start + length - addr)
            self.target.write_memory_block32(addr, words[: n // 4])
            self._wait_ready()

    def erase_all(self):
        # Erases the whole RRAM, including the settings/storage partition.
        self._fill(0, RRAM_SIZE)

    def erase_sector(self, address):
        self._fill(address & ~(SECTOR - 1), SECTOR)

    def program_page(self, address, bytes):
        data = list(bytes)
        assert address % 4 == 0
        data += [0xFF] * (-len(data) % 4)
        words = [
            int.from_bytes(bytearray(data[i : i + 4]), "little")
            for i in range(0, len(data), 4)
        ]
        self.target.write_memory_block32(address, words)
        self._wait_ready()

    def start_program_page_with_buffer(self, buffer_number, address):
        raise NotImplementedError

    def compute_crcs(self, sectors):
        raise NotImplementedError


def will_init_target(target, init_sequence):
    mm = target.memory_map
    for region in list(mm.iter_matching_regions(type=MemoryType.FLASH)):
        mm.remove_region(region)
    mm.add_region(
        FlashRegion(
            name="rram",
            start=0x0,
            length=RRAM_SIZE,
            blocksize=SECTOR,
            is_boot_memory=True,
            flash_class=RramFlash,
        )
    )
