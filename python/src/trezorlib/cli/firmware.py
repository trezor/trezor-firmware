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

import io
import os
import sys
import time
import zipfile
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, BinaryIO
from urllib.parse import urlparse

import click
import requests

from .. import device, exceptions, firmware, messages, models
from ..firmware import models as fw_models
from ..models import TrezorModel
from . import ChoiceType, with_session

if TYPE_CHECKING:
    from ..client import Session, TrezorClient
    from ..mapping import ProtobufMapping
    from ..transport import Transport
    from . import TrezorConnection

# Built from the single-source model registry: every model is selectable by its
# internal name, plus any aliases it declares. Adding a model (or alias) in
# trezorlib._modeldata makes it available here automatically.
MODEL_CHOICE = ChoiceType(
    {
        **{model.internal_name: model for model in models.ALL_MODELS},
        **{alias: model for model in models.ALL_MODELS for alias in model.aliases},
    },
    case_sensitive=False,
)


def _print_version(version: tuple[int, int, int, int]) -> None:
    major, minor, patch, build = version
    click.echo(f"Firmware version {major}.{minor}.{patch} build {build}")


def _is_bootloader_onev2(client: TrezorClient) -> bool:
    """Check if bootloader is capable of installing the Trezor One v2 firmware directly.

    This is the case from bootloader version 1.8.0, and also holds for firmware version
    1.8.0 because that installs the appropriate bootloader.
    """
    features = client.features
    version = client.version
    bootloader_onev2 = features.major_version == 1 and version >= (1, 8, 0)
    return bootloader_onev2


def _get_file_name_from_url(url: str) -> str:
    """Parse the name of the file being downloaded from the specific url."""
    full_path = urlparse(url).path
    return os.path.basename(full_path)


def _print_firmware_model(hw_model: bytes | fw_models.Model) -> None:
    try:
        model_name = fw_models.Model.from_hw_model(hw_model).name
        click.echo(f"{model_name} firmware image.")
        return
    except ValueError:
        pass

    assert isinstance(hw_model, bytes)
    if hw_model.isascii():
        model_name = hw_model.decode("ascii")
        click.echo(f"Unrecognized hardware model: {model_name}")
        return

    click.echo(f"Suspicious hardware model code: {hw_model.hex()} ({hw_model!r})")


def print_firmware_version(
    fw: firmware.FirmwareType | firmware.PqSecureBundle,
) -> None:
    """Print out the firmware version and details."""
    if isinstance(fw, firmware.LegacyFirmware):
        if fw.embedded_v2:
            click.echo("Trezor One firmware with embedded v2 image (1.8.0 or later)")
            _print_version(fw.embedded_v2.header.version)
        else:
            click.echo("Trezor One firmware image.")
    elif isinstance(fw, firmware.LegacyV2Firmware):
        click.echo("Trezor One v2 firmware (1.8.0 or later)")
        _print_version(fw.header.version)
    elif isinstance(fw, firmware.VendorFirmware):
        _print_firmware_model(fw.vendor_header.hw_model)
        vendor = fw.vendor_header.text
        vendor_version = "{}.{}".format(*fw.vendor_header.version)
        click.echo(f"Vendor header from {vendor}, version {vendor_version}")
        _print_version(fw.firmware.header.version)
    elif isinstance(fw, firmware.PqSecureBundle):
        _print_firmware_model(fw.bootloader.header.hw_model)
        modules = ", ".join(
            getattr(e.module_type, "name", str(e.module_type)).lower()
            for e in fw.firmware.manifest.entries
        )
        variant = getattr(
            fw.firmware.manifest.firmware_variant,
            "name",
            fw.firmware.manifest.firmware_variant,
        )
        click.echo(f"Merkle-tree bundle, variant {variant} ({modules})")
        _print_version(fw.firmware_version)


# The bundle variants --bitcoin-only/--universal select between; others need --variant.
PQ_VARIANT_BITCOIN_ONLY = "btc-only"
PQ_VARIANT_UNIVERSAL = "universal"


def pq_pick_variant(
    available: list[str],
    variant: str | None,
    bitcoin_only: bool | None,
    features: messages.Features,
) -> str | None:
    """Pick the bundle variant: explicit --variant, else the lone variant, else the
    same bitcoin-only decision the download path makes."""
    if variant is not None:
        return variant
    if len(available) == 1:
        return available[0]
    if bitcoin_only is None:
        bitcoin_only = _should_use_bitcoin_only(features)
    return PQ_VARIANT_BITCOIN_ONLY if bitcoin_only else PQ_VARIANT_UNIVERSAL


def check_scheme_match(features: messages.Features, wants_pq: bool, what: str) -> None:
    """Refuse an image of the wrong layout before touching the device.

    Advisory only: the device fails safe either way. An absent `firmware_scheme`
    means unknown, not CoSi (pre-field pq_secure builds exist), so defer to
    the device.
    """
    scheme = features.firmware_scheme
    if scheme is None:
        return
    if (scheme == messages.FirmwareScheme.PqSecure) == wants_pq:
        return

    where = "bootloader" if features.bootloader_mode else "firmware"
    if wants_pq:
        click.echo(
            f"This is a pq_secure {what}, but the {where} on your device uses "
            "the CoSi image layout and cannot install it."
        )
    else:
        click.echo(
            f"This is a CoSi-signed {what}, but the {where} on your device uses the "
            "pq_secure (Merkle-tree) layout and needs a bundle."
        )
    sys.exit(3)


def read_pq_bundle(
    raw: bytes,
    variant: str | None,
    bitcoin_only: bool | None,
    features: messages.Features,
) -> firmware.PqSecureBundle | None:
    """Load a pq_secure bundle from `raw` (a bundle or release archive), or None
    if it is not one."""
    if not zipfile.is_zipfile(io.BytesIO(raw)):
        return None
    try:
        # a release is narrowed to the device's own model
        model = getattr(features, "internal_model", None)
        available = firmware.PqSecureBundle.variants(io.BytesIO(raw), model=model)
        chosen = pq_pick_variant(available, variant, bitcoin_only, features)
        return firmware.PqSecureBundle.load(io.BytesIO(raw), chosen, model=model)
    except (ValueError, KeyError, firmware.FirmwareIntegrityError) as e:
        click.echo(f"Cannot read this firmware bundle: {_bundle_defect(e)}")
        sys.exit(2)


def _bundle_defect(e: Exception) -> str:
    """Phrase a bundle defect for the user; a bare KeyError reads as noise."""
    if isinstance(e, KeyError):
        return f"bundle.json has no {e} field"
    return str(e)


def validate_pq_bundle(
    bundle: firmware.PqSecureBundle,
    fingerprint: str | None = None,
    model: TrezorModel | None = None,
) -> None:
    """The pq_secure counterpart of validate_firmware(); exits on failure."""
    print_firmware_version(bundle)
    try:
        bundle.verify()
    except (ValueError, firmware.FirmwareIntegrityError) as prod_error:
        try:
            bundle.verify(dev_keys=True)
            click.echo("WARNING: Firmware for development kit only.")
        except (ValueError, firmware.FirmwareIntegrityError) as dev_error:
            # the dev-key failure names the real defect (production always
            # fails on the signature for a dev-signed release)
            click.echo(dev_error)
            if str(dev_error) != str(prod_error):
                click.echo(f"(production keys: {prod_error})")
            click.echo("Firmware validation failed, aborting.")
            sys.exit(4)

    validate_fingerprint(bundle, fingerprint)

    if model is not None:
        # Model and TrezorModel are distinct types; compare names
        image_model = bundle.model()
        if image_model is None or image_model.name != model.internal_name:
            found = image_model.name if image_model else "an unrecognized model"
            click.echo(
                f"This firmware is for {found}, but your device is "
                f"{model.internal_name}. Aborting."
            )
            sys.exit(3)
        click.echo("Firmware is appropriate for your device.")


def verify_pq_bundle(
    raw_bundle: bytes,
    variant: str | None = None,
    fingerprint: str | None = None,
    model: TrezorModel | None = None,
) -> None:
    """Verify a pq_secure bundle or release offline: every variant of every model it covers
    (or only --variant); needs no device. Exits on failure."""
    try:
        # a bundle yields one entry, so bundle and release share the loop
        models = firmware.PqSecureBundle.models(io.BytesIO(raw_bundle)) or [None]
    except (ValueError, firmware.FirmwareIntegrityError) as e:
        click.echo(f"Cannot read this firmware bundle: {e}")
        sys.exit(2)

    named = [m for m in models if m is not None]
    if model is not None and named and model.internal_name not in named:
        click.echo(
            f"This release covers {', '.join(named)}, but your device is "
            f"{model.internal_name}. Aborting."
        )
        sys.exit(3)
    # a fingerprint identifies one model's firmware_root
    if fingerprint is not None and len(named) > 1:
        click.echo(
            f"This release covers {', '.join(named)}; a fingerprint identifies "
            "one model, so check it against that model's own bundle."
        )
        sys.exit(2)

    dev_keys_used = False
    for model_name in models:
        dev_keys_used |= _verify_one_model(
            raw_bundle, model_name, variant, fingerprint, len(named) > 1
        )

    if dev_keys_used:
        click.echo("WARNING: Firmware for development kit only.")
    if model is not None:
        click.echo("Firmware is appropriate for your device.")


def _verify_one_model(
    raw_bundle: bytes,
    model_name: str | None,
    variant: str | None,
    fingerprint: str | None,
    several: bool,
) -> bool:
    """Verify every variant of one model. Returns whether dev keys were used."""
    try:
        available = firmware.PqSecureBundle.variants(
            io.BytesIO(raw_bundle), model=model_name
        )
    except (ValueError, firmware.FirmwareIntegrityError) as e:
        click.echo(f"Cannot read this firmware bundle: {e}")
        sys.exit(2)

    wanted = [variant] if variant else available
    if not wanted:
        click.echo("Bundle lists no variants to verify.")
        sys.exit(2)

    dev_keys_used = False
    for index, name in enumerate(wanted):
        try:
            bundle = firmware.PqSecureBundle.load(
                io.BytesIO(raw_bundle), name, model=model_name
            )
        except (ValueError, KeyError, firmware.FirmwareIntegrityError) as e:
            click.echo(f"Cannot read variant {name}: {_bundle_defect(e)}")
            sys.exit(2)

        if index == 0:
            # the boot header is shared by a model's variants: report it once per model
            _print_firmware_model(bundle.bootloader.header.hw_model)
            _print_version(bundle.release_version)
            if not several:
                validate_fingerprint(bundle, fingerprint)

        try:
            bundle.verify()
        except (ValueError, firmware.FirmwareIntegrityError) as prod_error:
            try:
                bundle.verify(dev_keys=True)
                dev_keys_used = True
            except (ValueError, firmware.FirmwareIntegrityError) as dev_error:
                # the dev-key failure names the real defect (production always
                # fails on the signature for a dev-signed release)
                click.echo(f"  {name}: FAILED -- {dev_error}")
                if str(dev_error) != str(prod_error):
                    click.echo(f"    (production keys: {prod_error})")
                click.echo("Firmware validation failed, aborting.")
                sys.exit(4)
        modules = ", ".join(
            getattr(e.module_type, "name", str(e.module_type)).lower()
            for e in bundle.firmware.manifest.entries
        )
        click.echo(f"  {name}: folds to firmware_root, code intact ({modules})")

    return dev_keys_used


def validate_signatures(
    fw: firmware.FirmwareType, prompt_unsigned: bool = True
) -> None:
    """Check the signatures on the firmware.

    Prints the validity status.
    In case of Trezor One v1 prompts the user (as the signature is missing).
    Exits if the validation fails.
    """
    try:
        fw.verify()
    except firmware.Unsigned:
        if not prompt_unsigned or not isinstance(
            fw, (firmware.LegacyFirmware, firmware.LegacyV2Firmware)
        ):
            click.echo("Firmware is not signed, aborting.")
            sys.exit(4)

        # allow legacy firmware without signatures
        if not click.confirm("No signatures found. Continue?", default=False):
            sys.exit(1)

        if firmware.is_onev2(fw):
            try:
                assert fw.embedded_v2 is not None
                fw.embedded_v2.verify_unsigned()
            except firmware.FirmwareIntegrityError as e:
                click.echo(e)
                click.echo("Firmware validation failed, aborting.")
                sys.exit(4)
        click.echo("Unsigned firmware looking OK.")

    except firmware.FirmwareIntegrityError as e:
        try:
            fw.verify(dev_keys=True)
            click.echo("WARNING: Firmware for development kit only.")
        except firmware.FirmwareIntegrityError:
            click.echo(e)
            click.echo("Firmware validation failed, aborting.")
            sys.exit(4)


def validate_fingerprint(
    fw: firmware.FirmwareType | firmware.PqSecureBundle,
    expected_fingerprint: str | None = None,
) -> None:
    """Determine and validate the firmware fingerprint.

    Prints the fingerprint.
    Exits if the validation fails.
    """
    fingerprint = fw.digest().hex()
    click.echo(f"Firmware fingerprint: {fingerprint}")
    if not isinstance(fw, firmware.PqSecureBundle) and firmware.is_onev2(fw):
        assert fw.embedded_v2 is not None
        fingerprint_onev2 = fw.embedded_v2.digest().hex()
        click.echo(f"Embedded v2 image fingerprint: {fingerprint_onev2}")
    if expected_fingerprint and fingerprint != expected_fingerprint:
        click.echo(f"Expected fingerprint: {expected_fingerprint}")
        click.echo("Fingerprints do not match, aborting.")
        sys.exit(5)


def check_device_match(
    fw: firmware.FirmwareType, model: TrezorModel, bootloader_onev2: bool
) -> None:
    """Validate if the device and firmware are compatible.

    Prints error message and exits if the validation fails.
    """
    if (model is not models.T1B1) != isinstance(fw, firmware.VendorFirmware):
        click.echo("Firmware does not match your device, aborting.")
        sys.exit(3)

    if (
        bootloader_onev2
        and isinstance(fw, firmware.LegacyFirmware)
        and not fw.embedded_v2
    ):
        click.echo("Firmware is too old for your device. Aborting.")
        sys.exit(3)
    elif not bootloader_onev2 and isinstance(fw, firmware.LegacyV2Firmware):
        click.echo("You need to upgrade to bootloader 1.8.0 first.")
        sys.exit(3)


def get_all_firmware_releases(
    model: TrezorModel, bitcoin_only: bool
) -> list[dict[str, Any]]:
    """Get sorted list of all releases suitable for inputted parameters"""
    url = f"https://data.trezor.io/firmware/{model.internal_name.lower()}/releases.json"
    req = requests.get(url)
    req.raise_for_status()
    releases = req.json()
    if not releases:
        raise click.ClickException("Failed to get list of releases")

    if bitcoin_only:
        releases = [r for r in releases if "url_bitcoinonly" in r]

    releases.sort(key=lambda r: r["version"], reverse=True)

    return releases


def get_url_and_fingerprint_from_release(
    release: dict,
    bitcoin_only: bool,
) -> tuple[str, str]:
    """Get appropriate url and fingerprint from release dictionary."""
    if bitcoin_only:
        url = release["url_bitcoinonly"]
        fingerprint = release["fingerprint_bitcoinonly"]
    else:
        url = release["url"]
        fingerprint = release["fingerprint"]

    url_prefix = "data/"
    if not url.startswith(url_prefix):
        click.echo(f"Unsupported URL found: {url}")
        sys.exit(1)
    final_url = "https://data.trezor.io/" + url[len(url_prefix) :]

    return final_url, fingerprint


def find_specified_firmware_version(
    model: TrezorModel,
    version: str,
    bitcoin_only: bool,
) -> tuple[str, str]:
    """Get the url from which to download the firmware and its expected fingerprint.

    If the specified version is not found, exits with a failure.
    """
    want_version = [int(x) for x in version.split(".")]
    releases = get_all_firmware_releases(model, bitcoin_only)
    for release in releases:
        if release["version"] == want_version:
            return get_url_and_fingerprint_from_release(release, bitcoin_only)

    click.echo(f"Version {version} for {model.internal_name} could not be found.")
    sys.exit(1)


def _should_use_bitcoin_only(features: messages.Features) -> bool:
    # in bootloader, decide by unit indicator
    # TODO determine by fw vendor if installed?
    if features.bootloader_mode:
        return bool(features.unit_btconly)

    # in firmware, check whether current firmware is bitcoin-only
    if messages.Capability.Bitcoin_like not in features.capabilities:
        return True

    # universal firmware by default
    return False


def find_best_firmware_version(
    client: TrezorClient,
    version: str | None,
    bitcoin_only: bool | None,
) -> tuple[str, str]:
    """Get the url from which to download the firmware and its expected fingerprint.

    When the version (X.Y.Z) is specified, checks for that specific release.
    Otherwise takes the latest one.

    If the specified version is not found, prints the closest available version
    (higher than the specified one, if existing).
    """
    features = client.features
    model = client.model

    if bitcoin_only is None:
        bitcoin_only = _should_use_bitcoin_only(features)

    def version_str(version: Iterable[int]) -> str:
        return ".".join(map(str, version))

    releases = get_all_firmware_releases(model, bitcoin_only)
    highest_version = releases[0]["version"]

    if version:
        want_version = [int(x) for x in version.split(".")]
        if len(want_version) != 3:
            click.echo("Please use the 'X.Y.Z' version format.")
        if want_version[0] != features.major_version:
            click.echo(
                f"Warning: Trezor {model.name} firmware version should be "
                f"{features.major_version}.X.Y (requested: {version})"
            )
    else:
        want_version = highest_version
        click.echo(f"Best available version: {version_str(want_version)}")

    # Identifying the release we will install
    # It may happen that the different version will need to be installed first
    confirm_different_version = False
    while True:
        # The want_version can be changed below, need to redefine it
        want_version_str = version_str(want_version)
        try:
            release = next(r for r in releases if r["version"] == want_version)
        except StopIteration:
            click.echo(f"Version {want_version_str} not found for your device.")

            # look for versions starting with the lowest
            for release in reversed(releases):
                closest_version = release["version"]
                if closest_version > want_version:
                    # stop at first that is higher than the requested
                    break
            else:
                raise click.ClickException("No versions were found!")
            # if there was no break, the newest is used
            click.echo(f"Closest available version: {version_str(closest_version)}")
            sys.exit(1)

        # It can be impossible to update from a very old version directly
        #   to the newer one, in that case update to the minimal
        #   compatible version first
        # Choosing the version key to compare based on (not) being in BL mode
        client_version = list(client.version)
        if features.bootloader_mode:
            key_to_compare = "min_bootloader_version"
        else:
            key_to_compare = "min_firmware_version"

        if key_to_compare in release and release[key_to_compare] > client_version:
            need_version = release["min_firmware_version"]
            need_version_str = version_str(need_version)
            click.echo(
                f"Version {need_version_str} is required before upgrading to {want_version_str}."
            )
            want_version = need_version
            confirm_different_version = True
        else:
            break

    if confirm_different_version:
        installing_different = f"Installing version {want_version_str} instead."
        if version is None:
            click.echo(installing_different)
        else:
            ok = click.confirm(installing_different + " Continue?", default=True)
            if not ok:
                sys.exit(1)

    return get_url_and_fingerprint_from_release(release, bitcoin_only)


def download_firmware_data(url: str) -> bytes:
    try:
        click.echo(f"Downloading from {url}")
        r = requests.get(url)
        r.raise_for_status()
        return r.content
    except requests.exceptions.HTTPError as err:
        click.echo(f"Error downloading file: {err}")
        sys.exit(3)


def validate_firmware(
    firmware_data: bytes,
    fingerprint: str | None = None,
    model: TrezorModel | None = None,
    bootloader_onev2: bool | None = None,
    verify_only: bool = False,
) -> None:
    """Validate the firmware through multiple tests.

    - parsing it properly
    - containing valid signatures and fingerprint (when chosen)
    - being compatible with the device (when chosen)
    """
    try:
        fw = firmware.parse(firmware_data)
    except Exception as e:
        click.echo(e)
        sys.exit(2)

    print_firmware_version(fw)
    if not fw.model():
        click.echo("Cannot validate firmware for unrecognized model.")
        if not verify_only:
            click.echo("(Hint: use --skip-check to skip validation.)")
        sys.exit(3)

    validate_fingerprint(fw, fingerprint)
    validate_signatures(fw, prompt_unsigned=not verify_only)

    if model is not None and bootloader_onev2 is not None:
        check_device_match(fw, model, bootloader_onev2)
        click.echo("Firmware is appropriate for your device.")


def extract_embedded_fw(
    firmware_data: bytes,
    bootloader_onev2: bool,
) -> bytes:
    """Modify the firmware data for sending into Trezor, if necessary."""
    # special handling for embedded_v2-OneV2 format:
    # for bootloader < 1.8, keep the embedding
    # for bootloader 1.8.0 and up, strip the old OneV1 header
    if (
        bootloader_onev2
        and firmware_data[:4] == b"TRZR"
        and firmware_data[256 : 256 + 4] == b"TRZF"
    ):
        click.echo("Extracting embedded_v2 firmware image.")
        return firmware_data[256:]

    return firmware_data


def upload_firmware_into_device(
    session: Session,
    firmware_data: bytes,
) -> None:
    """Perform the final act of loading the firmware into Trezor."""
    f = session.features
    try:
        if f.major_version == 1 and f.firmware_present is not False:
            # Trezor One does not send ButtonRequest
            click.echo("Please confirm the action on your Trezor device")

        click.echo("Uploading...\r", nl=False)
        with click.progressbar(
            label="Uploading", length=len(firmware_data), show_eta=False
        ) as bar:
            firmware.update(session, firmware_data, bar.update)
    except exceptions.Cancelled:
        click.echo("Update aborted on device.")
    except exceptions.TrezorException as e:
        click.echo(f"Update failed: {e}")
        sys.exit(3)


# How long to wait for the device to drop off the bus before assuming it came back.
_REBOOT_DEPART_TIMEOUT = 5.0
_PROBE_TIMEOUT = 1.0


def _answers(transport: Transport, mapping: ProtobufMapping, reconnect: bool) -> bool:
    """Whether the device answers a message right now. A Busy failure does not
    count: the nRF sends it on its own while the main MCU is not accepting
    messages, e.g. during a reboot. Without `reconnect`, a closed link counts
    as not answering."""
    from .. import protocol_v1

    try:
        if not transport.is_open():
            if not reconnect:
                return False
            transport.open()
        protocol_v1.write(transport, *mapping.encode(messages.Cancel()))
        resp = mapping.decode(
            *protocol_v1.read(transport, timeout=_PROBE_TIMEOUT, _ignore_bad_magic=True)
        )
    except exceptions.TrezorException:
        return False
    return not (
        isinstance(resp, messages.Failure) and resp.code == messages.FailureType.Busy
    )


def _wait_for_device(
    obj: TrezorConnection, mapping: ProtobufMapping, message: str
) -> None:
    """Close the connection and wait for the device to leave and come back: the
    device still answers for a moment before it reboots, so a reconnect could
    reach it instead of the rebooted one. Features cannot tell them apart when
    the device reboots from the bootloader into the bootloader again.

    Over BLE the link can outlive the reboot (the nRF keeps running), so the
    device is watched to stop and resume answering instead of enumerating."""
    from ..transport.ble import BleTransport

    transport = obj.transport
    ble = isinstance(transport, BleTransport)
    obj.close()
    click.echo(message)
    deadline = time.monotonic() + _REBOOT_DEPART_TIMEOUT
    while time.monotonic() < deadline:
        # a dropped BLE link already means it left; reconnecting here could
        # also outlast the deadline
        if not (
            _answers(transport, mapping, reconnect=False) if ble else obj.is_present()
        ):
            break
        time.sleep(0.1)
    if ble:
        while not _answers(transport, mapping, reconnect=True):
            time.sleep(0.5)
    while True:
        time.sleep(0.5)
        try:
            obj.open()
            break
        except Exception:
            # Broad on purpose: a device that is still rebooting fails to open
            # in transport-specific ways, e.g. a raw usb1.USBError from WebUSB.
            pass


def upload_pq_bundle(obj: TrezorConnection, bundle: firmware.PqSecureBundle) -> None:
    """Two-phase install: phase 1 stages the boot header (plus whatever code or
    nRF image the device requests) and reboots; phase 2 streams the firmware."""
    available = len(bundle.bootloader_code)
    if bundle.nrf is not None:
        available += len(bundle.nrf.image)
    click.echo(
        f"Phase 1: authenticating the release "
        f"({available} bytes available if the device asks for them)..."
    )
    with obj.client_context() as client:
        session = client.get_session(passphrase=None)
        mapping = client.mapping
        try:
            served = firmware.firmware_begin(
                session,
                bundle.boot_header,
                bundle.firmware.manifest_bytes,
                bundle.firmware.manifest_proof,
                code=bundle.bootloader_code,
                nrf_image=bundle.nrf.image if bundle.nrf else None,
                nrf_co_path=bundle.nrf.co_path if bundle.nrf else None,
                nrf_image_hash=bundle.nrf.image_hash if bundle.nrf else None,
            )
        except exceptions.Cancelled:
            click.echo("Update aborted on device.")
            return
        except exceptions.TrezorException as e:
            click.echo(f"Update failed: {e}")
            sys.exit(3)

    # report what the device actually pulled
    if served["code"]:
        click.echo(f"  bootloader: full update, {served['code']} bytes streamed")
    else:
        click.echo("  bootloader: header-only (its code is unchanged)")
    if bundle.nrf is None:
        pass
    elif served["nrf"]:
        click.echo(
            f"  nRF: staged, {served['nrf']} bytes streamed "
            "(pushed by the bootloader on the next boot)"
        )
    else:
        click.echo("  nRF: skipped, the device reports it already current")

    # the boardloader installs the staged header and may push the nRF first
    # (tens of seconds)
    _wait_for_device(
        obj, mapping, "Waiting for the device to install the bootloader..."
    )

    with obj.client_context() as client:
        if not client.features.bootloader_mode:
            click.echo("Device did not come back in bootloader mode, aborting.")
            sys.exit(3)
        session = client.get_session(passphrase=None)
        try:
            with click.progressbar(
                label="Phase 2: firmware",
                length=len(bundle.firmware.data),
                show_eta=False,
            ) as bar:
                firmware.update(
                    session,
                    bundle.firmware.data,
                    bar.update,
                    prev_hashes=bundle.chunk_prev_hashes(),
                )
        except exceptions.Cancelled:
            click.echo("Update aborted on device.")
        except exceptions.TrezorException as e:
            click.echo(f"Update failed: {e}")
            sys.exit(3)
        else:
            # the bootloader reboots itself on success
            click.echo("Firmware installed. The device is restarting into it.")


def update_pq(
    obj: TrezorConnection,
    raw_bundle: bytes,
    *,
    variant: str | None,
    bitcoin_only: bool | None,
    skip_check: bool,
    fingerprint: str | None,
    raw: bool,
    dry_run: bool,
) -> None:
    """Install a pq_secure release from a bundle; owns its own connection
    sequence because the device reboots midway."""
    if raw:
        click.echo(
            "--raw cannot push a firmware bundle: a pq_secure install is a "
            "two-phase flow, not a stream of image bytes."
        )
        sys.exit(1)

    with obj.client_context() as client:
        bundle = read_pq_bundle(raw_bundle, variant, bitcoin_only, client.features)
        if bundle is None:
            click.echo("Not a firmware bundle.")
            sys.exit(2)
        check_scheme_match(client.features, wants_pq=True, what="release")
        if not skip_check:
            validate_pq_bundle(bundle, fingerprint, client.model)
        if dry_run:
            click.echo("Dry run. Not uploading firmware to device.")
            return
        if not client.features.bootloader_mode:
            pq_reboot_for_install(
                client.get_session(passphrase=None), client.features, bundle
            )
            _wait_for_device(obj, client.mapping, "Waiting for bootloader...")

    upload_pq_bundle(obj, bundle)


def pq_reboot_for_install(
    session: Session,
    features: messages.Features,
    bundle: firmware.PqSecureBundle,
) -> None:
    """Reboot into the bootloader, offering the release for consent in firmware
    so the bootloader installs it without asking again; if the device declines,
    fall back to a plain bootloader entry."""
    current = (
        features.major_version,
        features.minor_version,
        features.patch_version,
        0,
    )
    if bundle.release_version > current:
        try:
            device.reboot_to_bootloader(
                session,
                boot_command=messages.BootCommand.INSTALL_UPGRADE,
                boot_header_auth=bundle.boot_header_auth(),
                boot_header_proof=bundle.boot_header_proof(),
                manifest=bundle.firmware.manifest_bytes,
                manifest_proof=bundle.firmware.manifest_proof,
            )
            return
        except exceptions.TrezorFailure as e:
            click.echo(f"Device declined to pre-authorise the install: {e}")
            click.echo("Entering the bootloader; you will confirm there instead.")
    device.reboot_to_bootloader(session)


def _is_strict_update(client: TrezorClient, firmware_data: bytes) -> bool:
    """Check if the firmware is from the same vendor and the
    firmware is newer than the currently installed firmware.
    """
    try:
        fw = firmware.parse(firmware_data)
    except Exception as e:
        click.echo(e)
        sys.exit(2)

    if not isinstance(fw, firmware.VendorFirmware):
        return False

    f = client.features
    cur_version = (f.major_version, f.minor_version, f.patch_version, 0)

    return (
        fw.vendor_header.text == f.fw_vendor
        and fw.firmware.header.version > cur_version
        and fw.vendor_header.trust.is_full_trust()
    )


def _get_firmware_header_size(firmware_data: bytes) -> int:
    """Returns size of vendor and image headers"""
    try:
        fw = firmware.parse(firmware_data)
    except Exception as e:
        click.echo(e)
        sys.exit(2)

    if isinstance(fw, firmware.VendorFirmware):
        return fw.firmware.header.header_len + fw.vendor_header.header_len

    return 0


@click.group(name="firmware")
def cli() -> None:
    """Firmware commands."""


# fmt: off
@cli.command()
@click.argument("filename", type=click.File("rb"))
@click.option("-c", "--check-device", is_flag=True, help="Validate device compatibility")
@click.option("--fingerprint", help="Expected firmware fingerprint in hex")
@click.option("--variant", help="Verify only this variant of a pq_secure bundle (default: all)")
@click.pass_obj
# fmt: on
def verify(
    obj: TrezorConnection,
    filename: BinaryIO,
    check_device: bool,
    fingerprint: str | None,
    variant: str | None,
) -> None:
    """Verify the integrity of the firmware data stored in a file.

    By default the device is not checked and does not need to be connected.
    Its validation must be specified.

    In case of validation failure exits with the appropriate exit code.
    """
    # Deciding if to take the device into account
    bootloader_onev2: bool | None
    model: TrezorModel | None
    if check_device:
        with obj.client_context() as client:
            bootloader_onev2 = _is_bootloader_onev2(client)
            model = client.model
    else:
        bootloader_onev2 = None
        model = None

    firmware_data = filename.read()
    # a pq_secure release is a zip bundle, recognised by content
    if zipfile.is_zipfile(io.BytesIO(firmware_data)):
        verify_pq_bundle(firmware_data, variant, fingerprint, model)
        return

    validate_firmware(
        firmware_data=firmware_data,
        fingerprint=fingerprint,
        bootloader_onev2=bootloader_onev2,
        model=model,
        verify_only=True,
    )


# fmt: off
@cli.command()
@click.option("-o", "--output", type=click.File("wb"), help="Output file to save firmware data to")
@click.option("-v", "--version", help="Which version to download")
@click.option("-m", "--model", type=MODEL_CHOICE, help="Which model to download firmware for")
@click.option("-s", "--skip-check", is_flag=True, help="Do not validate firmware integrity")
@click.option("--bitcoin-only/--universal", is_flag=True, default=None, help="Download bitcoin-only or universal firmware (defaults to universal)")
@click.option("--fingerprint", help="Expected firmware fingerprint in hex")
@click.pass_obj
# fmt: on
def download(
    obj: TrezorConnection,
    output: BinaryIO | None,
    model: TrezorModel | None,
    version: str | None,
    skip_check: bool,
    fingerprint: str | None,
    bitcoin_only: bool | None,
) -> None:
    """Download and save the firmware image.

    Validation is done by default, can be omitted by "-s" or "--skip-check".
    When fingerprint or output file are not set, take them from SL servers.
    """
    # When a version is specified, we do not even need the client connection
    #   (and we will not be checking device when validating)
    if model and version:
        url, fp = find_specified_firmware_version(model, version, bool(bitcoin_only))
        bootloader_onev2 = None
    else:
        with obj.client_context() as client:
            url, fp = find_best_firmware_version(
                client=client, version=version, bitcoin_only=bitcoin_only
            )
            bootloader_onev2 = _is_bootloader_onev2(client)
            if model is not None and model != client.model:
                click.echo("Warning: ignoring --model option.")
            model = client.model

    firmware_data = download_firmware_data(url)

    if not fingerprint:
        fingerprint = fp

    if not skip_check:
        validate_firmware(
            firmware_data=firmware_data,
            fingerprint=fingerprint,
            bootloader_onev2=bootloader_onev2,
            model=model,
        )

    if not output:
        output = open(_get_file_name_from_url(url), "wb")
    output.write(firmware_data)
    output.close()
    click.echo(f"Firmware saved under {output.name}.")


# fmt: off
@cli.command()
@click.option("-f", "--filename", type=click.File("rb"), help="File containing firmware data")
@click.option("-u", "--url", help="Where to get the firmware from - full link")
@click.option("-v", "--version", help="Which version to download")
@click.option("-s", "--skip-check", is_flag=True, help="Do not validate firmware integrity")
@click.option("-n", "--dry-run", is_flag=True, help="Perform all steps but do not actually upload the firmware")
@click.option("--bitcoin-only/--universal", is_flag=True, default=None, help="Download bitcoin-only or universal firmware (defaults to universal)")
@click.option("--raw", is_flag=True, help="Push raw firmware data to Trezor")
@click.option("--fingerprint", help="Expected firmware fingerprint in hex")
@click.option("--variant", help="Which variant of a pq_secure bundle to install (e.g. custom, prodtest)")
# fmt: on
@click.pass_obj
def update(
    obj: TrezorConnection,
    filename: BinaryIO | None,
    url: str | None,
    version: str | None,
    skip_check: bool,
    fingerprint: str | None,
    raw: bool,
    dry_run: bool,
    bitcoin_only: bool | None,
    variant: str | None,
) -> None:
    """Upload new firmware to device.

    You can specify a filename or URL from which the firmware can be downloaded.
    You can also explicitly specify a firmware version that you want.
    Otherwise, trezorctl will attempt to find latest available version
    from data.trezor.io.

    If you provide a fingerprint via the --fingerprint option, it will be checked
    against downloaded firmware fingerprint. Otherwise fingerprint is checked
    against data.trezor.io information, if available.

    A pq_secure (Merkle-tree) release is a zip bundle: pass it as the filename and
    pick the variant with --variant or --bitcoin-only/--universal.
    """
    # read the file before connecting: the bundle path runs its own connection sequence
    prefetched: bytes | None = None
    if filename is not None:
        prefetched = filename.read()
        if zipfile.is_zipfile(io.BytesIO(prefetched)):
            update_pq(
                obj,
                prefetched,
                variant=variant,
                bitcoin_only=bitcoin_only,
                skip_check=skip_check,
                fingerprint=fingerprint,
                raw=raw,
                dry_run=dry_run,
            )
            return

    with obj.client_context() as client:
        seedless_session = client.get_session(passphrase=None)
        if sum(bool(x) for x in (filename, url, version)) > 1:
            click.echo("You can use only one of: filename, url, version.")
            sys.exit(1)

        if filename:
            assert prefetched is not None
            firmware_data = prefetched
        else:
            if not url:
                url, fp = find_best_firmware_version(
                    client=client, version=version, bitcoin_only=bitcoin_only
                )
                if not fingerprint:
                    fingerprint = fp

            firmware_data = download_firmware_data(url)

        # mirror of the bundle check: a CoSi image on a pq_secure device
        if not raw:
            check_scheme_match(client.features, wants_pq=False, what="firmware image")

        if not raw and not skip_check:
            validate_firmware(
                firmware_data=firmware_data,
                fingerprint=fingerprint,
                bootloader_onev2=_is_bootloader_onev2(client),
                model=client.model,
            )

            if not raw:
                firmware_data = extract_embedded_fw(
                    firmware_data=firmware_data,
                    bootloader_onev2=_is_bootloader_onev2(client),
                )

        if dry_run:
            click.echo("Dry run. Not uploading firmware to device.")
            return

        if not client.features.bootloader_mode:
            if _is_strict_update(client, firmware_data):
                header_size = _get_firmware_header_size(firmware_data)
                device.reboot_to_bootloader(
                    seedless_session,
                    boot_command=messages.BootCommand.INSTALL_UPGRADE,
                    firmware_header=firmware_data[:header_size],
                )
            else:
                device.reboot_to_bootloader(seedless_session)

            _wait_for_device(obj, client.mapping, "Waiting for bootloader...")

    with obj.client_context() as client:
        if not client.features.bootloader_mode:
            click.echo("Please switch your device to bootloader mode.")
            sys.exit(1)

        upload_firmware_into_device(
            session=client.get_session(passphrase=None), firmware_data=firmware_data
        )


@cli.command()
@click.argument("hex_challenge", required=False)
@with_session(seedless=True)
def get_hash(session: Session, hex_challenge: str | None) -> str:
    """Get a hash of the installed firmware combined with the optional challenge."""
    challenge = bytes.fromhex(hex_challenge) if hex_challenge else None
    return firmware.get_hash(session, challenge).hex()
