# ARM emulator

Firmware can run on three targets:

- **firmware**: the device.
- **host emulator** (`--emulator`): everything is native host code. Extapps
  are native host shared libraries loaded into the emulator process, with the
  full privileges of the host user.
- **ARM emulator** (`--arm-emu`, which implies `--emulator`): everything above the kernel runs
  as the ARMv8-M code of a device build, inside
  [Unicorn](https://www.unicorn-engine.org/), a CPU-only emulator, emulating a
  Cortex-M33.

In the ARM emulator, only the kernel is native: the emulator's drivers
(display, touch, USB/UDP, flash, Tropic model, ...). Each unprivileged task is
an ARM guest:

- **The coreapp** (MicroPython, the Rust UI, crypto, the app API) is the
  coreapp of an ARM firmware build, started like the kernel starts it on the
  device. Its firmware image is also written into the emulator's flash, so
  the vendor header and firmware hash are read from it as on the device.
- **Extapps** are the ARMv8-M app images that ship to devices.

A guest leaves the CPU only through `svc` syscalls. They are served by the
native kernel with the same checks as on the device: every guest pointer is
checked against the guest's own memory, and extapps may only make the
syscalls an unprivileged app may make. Anything else (another syscall, a wild
pointer, an undefined instruction) terminates the task, as on the device,
never the emulator. As on the device, a watchdog also terminates an extapp
that runs for 5 s without yielding to the kernel. It measures real time: it
never fires before 5 s, and at most about 10 ms later, or once the syscall
running at that moment returns. Emulated code runs at another speed than on
the device, so an app gets more or less done in those 5 s.

The guests run as real 32-bit Thumb-2 code, so struct layouts, alignment and
memory footprint match the device. Guest memory has the permissions the
device's MPU gives it: code is read-only, RAM is never executable. The kernel,
secmon, TrustZone and peripherals are not emulated, an app stack overflow is
not detected, and timing is not cycle-accurate.

Structs that guests pass to syscalls have 32-bit pointers and `size_t`, so the
native kernel accesses them through mirrors of their guest layout
(`sys/armguest_layout.h`). The ARM firmware build checks the mirrors against
its own layouts and fails when a kernel struct changes.

## Building

One build produces both the emulator, which provides the native kernel, and
the ARM firmware whose coreapp it runs: `firmware-emu-arm` and, next to it,
`arm-emu-coreapp.elf`. The ARM firmware takes the emulator's options, so a
`-p test-live` build has debuglink, but its MicroPython code is frozen in, as
on the device: Python changes need a rebuild. Unicorn comes from `nix-shell`.

```sh
xtask build firmware --arm-emu --apps -m T3W1 -p test-live

# an app: the device build (`-e` would build a host library)
cd sdk/apps && cargo app-tool build -p tron -m t3w1
```

Of the ARM firmware build, only the coreapp ELF is collected; the model's
device artifacts (`firmware.elf`, `kernel.elf`, ...) stay as they are. It
embeds no kernel, so neither the kernel nor secmon is built for it.

After changes to the native side only (the kernel, the drivers, the ARM
emulator itself), `--skip-arm-coreapp` rebuilds only the emulator, which keeps
running the coreapp built before.

The unit tests of the ARM emulator need Unicorn, so they have their own
feature (`make -C core test_rust` runs both):

- the guest runner: `xtask test sys --features test_arm_emu`
- the syscall handler: `xtask test io --features test_arm_emu`

## Running

```sh
./core/emu.py -ea
```

`emu.py` runs `firmware-emu-arm` when it is present (a host emulator build of
the model removes it), and passes the `arm-emu-coreapp.elf` next to it in
`TREZOR_ARM_COREAPP`; set it yourself to run another ARM firmware build's
coreapp. Run directly, the emulator falls back to the ELF next to its
executable on Linux.

The coreapp doesn't see the host's environment, so animations follow the
build (off with the `test*` presets), not `emu.py -h`.

Extapp device tests run against a running ARM emulator with `--arm-emu`
instead of `-e`: they load the app's device build, not a host library:

```sh
./core/emu.py -ea  # in one terminal
xtask apps device-test -p tron -m t3w1 --arm-emu  # in another
```
