# Trezor One Bootloader and Firmware

_Building for Trezor Model T? See the [core](../core/build/index.md) documentation._

## Building with Docker

Ensure that you have Docker installed. You can follow [Docker's installation instructions](https://docs.docker.com/engine/installation/).

Clone this repository, then use `build-docker.sh` to build the images. The script takes a
git tag or branch name (not a bare commit hash) as its argument and builds a fresh clone of
that ref, so uncommitted local changes are not included. Use `--models T1B1` to build only
Trezor One:
```sh
git clone --recurse-submodules https://github.com/trezor/trezor-firmware.git
cd trezor-firmware
./build-docker.sh --models T1B1 legacy/v1.15.0
```

When the build is done, you will find the output in `build/legacy-T1B1-<commit>/` (universal) and
`build/legacy-T1B1-<commit>-btconly/` (Bitcoin-only), where `<commit>` is the first 8 characters
of the built commit hash (`git rev-parse --short=8 legacy/v1.15.0`):

* `bootloader/bootloader.bin`
* `firmware/firmware.bin` (also copied as `firmware/firmware-T1B1-<version>-<githash>.bin`)
  and `firmware/firmware.elf`
* `intermediate_fw/inter.bin`

The build uses `PRODUCTION=1` by default. Set `PRODUCTION=0 ./build-docker.sh ...` for a
non-production build. Other build variables (e.g. `BOOTLOADER_QA`, `DEBUG_LINK`) are not
passed into the container. For those, use a [local build](#local-development-build).

See also [Reproducible build](../common/reproducible-build.md) for verifying official images.

### Running with sudo

It is possible to run `build-docker.sh` if either your Docker is configured in rootless mode,
or if your user is a member of the `docker` group; see [Docker documentation](https://docs.docker.com/install/linux/linux-postinstall/)
for details.

If you don't satisfy the above conditions, and run `sudo ./build-docker.sh`, you might receive a `Permission denied`
error. To work around it, make sure that the directory hierarchy in `build/` directory
is world-writable - e.g., by running `chmod -R a+w build/`.

## Building older versions

For firmware versions **1.8.1** and newer, you can checkout the respective tag locally.
To build firmware 1.8.2, for example, run `git checkout legacy/v1.8.2` and then use
the instructions below.

Note that the unified Docker build was added after version 1.8.3, so it is not available
for older versions.

For firmwares older than 1.8.1, please clone the archived [trezor-mcu](https://github.com/trezor/trezor-mcu) repository and follow the instructions in its README.

## Local development build

System dependencies (including the GNU ARM Embedded toolchain) come from `nix-shell`, Python
dependencies from [uv](https://docs.astral.sh/uv/). From the repository root:

```sh
nix-shell
uv sync
source .venv/bin/activate
```

The build process is configured via environment variables:

* `EMULATOR=1` specifies that an emulator should be built, instead of the device firmware.
* `DEBUG_LINK=1` specifies that DebugLink should be available in the built image.
* `PRODUCTION=0` disables memory protection. This is necessary for installing unofficial firmware.
* `DEBUG_LOG=1` enables debug messages to be printed on device screen.
* `BITCOIN_ONLY=1` specifies Bitcoin-only version of the firmware.

To run the build process, execute the following commands:

```sh
# enter the legacy subdirectory
cd legacy
# clear build artifacts
./script/setup
# run build process with the chosen variables. For example, to build emulator with debuglink:
EMULATOR=1 DEBUG_LINK=1 ./script/cibuild
```

A device build produces:

* `legacy/bootloader/bootloader.bin`
* `legacy/firmware/trezor.bin`, also copied as `legacy/firmware/firmware-T1B1[-bitcoinonly]-<version>-<githash>[-dirty].bin`
* `legacy/intermediate_fw/trezor.bin`

A built emulator will be located in `legacy/firmware/trezor.elf`.

### Bootloader builds (production and QA)

For device builds (without `EMULATOR=1`), `script/cibuild` always builds the bootloader
together with the firmware. The firmware embeds a bootloader image from the repository
(`legacy/firmware/bootloader.dat`), not the one built in the same run. In
production and QA builds, the firmware on startup replaces a known older bootloader with the
embedded one and halts on an unknown bootloader. The replacement only happens when the firmware
is signed with keys trusted by the installed bootloader; unsigned firmware runs unprivileged and
skips it.

Run the commands below from the repository root.

#### Production bootloader

```sh
cd legacy
./script/setup
./script/cibuild
```

For a reproducible release build, use `build-docker.sh` (see [Building with Docker](#building-with-docker)).

#### QA bootloader

The QA variant is used for testing bootloader upgrades without the production keys.
`BOOTLOADER_QA=1` must be combined with `PRODUCTION=0`; any other combination fails to compile.

```sh
cd legacy
./script/setup
PRODUCTION=0 BOOTLOADER_QA=1 ./script/cibuild
```

To bundle a newly built QA bootloader, run `script/update_bootloader.py --qa`, which updates
`bootloader_qa.dat`, `bl_check_qa.txt` and the QA section of `bl_check.c`. Then rebuild the
firmware (`./script/setup` and `PRODUCTION=0 BOOTLOADER_QA=1 ./script/cibuild`) so that it
embeds the updated bootloader.

### ⚠️ Disclaimer ⚠️

The emulator is for *development purposes only*. It uses a pseudo random number generator, and thus no guarantee on its entropy is made. No security or hardening efforts are made here. It is, and will continue to be, intended for development purposes only. Security and hardening efforts are only made available on [physical Trezor hardware](https://shop.trezor.io/).

Any other usage of the emulator is discouraged. Doing so runs the risk of losing funds.

### Common errors

* **"Exception: bootloader has to be smaller than 32736 bytes"**: if you didn't modify the bootloader
  source code, simply make sure you always run `./script/setup` before runnning `./script/cibuild`

* **"error adding symbols: File in wrong format"**: This happens when building emulator after building
  the firmware, or vice-versa. Execute the following command to fix the problem:
  ```sh
  find -L vendor -name "*.o" -delete
  ```

You can launch the emulator using `./firmware/trezor.elf`. To use `trezorctl` with the emulator, use
`trezorctl -p udp` (for example, `trezorctl -p udp get_features`).

You can use `TREZOR_OLED_SCALE` environment variable to make emulator screen bigger.

## How to get fingerprint of firmware signed and distributed by SatoshiLabs?

1. Pick version of firmware binary listed on https://data.trezor.io/firmware/1/releases.json
2. Download it: `wget -O trezor.signed.bin https://data.trezor.io/firmware/1/trezor-1.9.4.bin`
3. Use `trezorctl` dry-run mode to get the firmware fingerprint:
   ```sh
   trezorctl firmware update -n -f trezor.signed.bin
   ```

Step 3 should produce the same fingerprint like your local build (for the same version tag).

## How to install custom built firmware?

**WARNING: This will erase the recovery seed stored on the device! You should never do this on Trezor that contains coins!**

Build with `PRODUCTION=0` or you will get a hard fault on your device.

Switch your device to bootloader mode, then execute:
```sh
trezorctl firmware update -f build/legacy-T1B1-<commit>/firmware/firmware.bin
```

## Combining bootloader and firmware with various `PRODUCTION` settings, signed/unsigned

This is an issue before firmware 1.11.2, historical versions need to be built according
to this table.

Not all combinations of bootloader and firmware will work. This depends on
3 variables: PRODUCTION of bootloader, PRODUCTION of firmware, whether firmware is signed

This table shows the result for bootloader 1.8.0+ and 1.9.1+:

| Bootloader PRODUCTION | Firmware PRODUCTION | Is firmware officially signed? | Result                                                                                     |
| ------------------------- | ----------------------- | ------------------------------ | ------------------------------------------------------------------------------------------ |
|  1                        |  1                      | yes                            | works, official configuration                                                              |
|  1                        |  1                      | no                             | hardfault in startup.S when setting VTOR and stack                                          |
|  0                        |  1                      | no                             | works, but don't forget to comment out `check_and_replace_bootloader`, otherwise it'll get overwritten |
|  0                        |  0                      | no                             | hard fault because startup.S doesn't set VTOR and stack right                               |
|  1                        |  0                      | no                             | works                                                                                      |

The other three possibilities with signed firmware and `PRODUCTION!=0` for bootloader/firmware don't exist.

## Parsing existing T1 binary images with ImHex

There is multi-platform hex editor [ImHex](https://github.com/WerWolv/ImHex) ([another link](https://imhex.werwolv.net/))
that allows for parsing firmware images we distribute such as those from https://github.com/trezor/data/tree/master/firmware

See `legacy/imhex/` directory in repo and `README.md` there how to use it to parse headers from existing images.

