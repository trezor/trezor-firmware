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
import sys
import typing as t
from pathlib import Path

import click

from .. import extapp
from . import with_session

if t.TYPE_CHECKING:
    from ..client import Session

LOG = logging.getLogger(__name__)


@click.group(name="extapp")
def cli() -> None:
    """External application commands - load and run external apps."""


def _parse_version(version: str) -> tuple[int, int, int, int]:
    parts = tuple(map(int, version.split(".")))
    if len(parts) < 1 or len(parts) > 4:
        raise ValueError(
            "Version must be in the format 'major[.minor[.patch[.build]]]'"
        )
    return t.cast(tuple[int, int, int, int], parts + (0,) * (4 - len(parts)))


@cli.command()
@click.argument(
    "tapp_file",
    type=click.Path(exists=True, file_okay=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--min-version",
    type=str,
    help="Minimum required version of the app in the format 'major.minor'.",
)
@click.option(
    "--match-fingerprint",
    is_flag=True,
    default=False,
    help="Reload the app unless the installed one has the same fingerprint (header hash). "
    "Debug firmware only: release firmware reuses an installed app with the same ID and version.",
)
@with_session()
def load(
    session: "Session",
    min_version: str | None,
    tapp_file: Path,
    match_fingerprint: bool,
) -> None:
    """Load an external application onto the device.

    TAPP_FILE is the serialized app produced by the app build. Its proof is
    expected next to it with a '.proof' suffix, and the root packets in the
    'root-packets' directory at the root of the serialized artifacts tree
    ('<root>/<app_id>/<version>/<app>.tapp').

    Example:
        trezorctl extapp load --min-version 0.1 serialized/ethereum.trezor.com/0.1.0.0/ethereum.trezor.com_0.1.0.0_sdk0.1_armv8m_abi1_T3W1_en.tapp
    """
    try:
        version = None
        if min_version is not None:
            version = _parse_version(min_version)

        instance_id = extapp.load_tapp(
            session,
            tapp_file,
            min_version=version,
            match_fingerprint=match_fingerprint,
        )
        click.echo(f"Application ready with instance ID: {instance_id}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@cli.command(name="load-builtin")
@click.argument("app_id")
@click.option(
    "--min-version",
    type=str,
    default="0",
    help="Minimum required version of the app in the format 'major.minor'.",
)
@with_session()
def load_builtin(session: "Session", app_id: str, min_version: str) -> None:
    """Start an application the device already has.

    Nothing is uploaded: the device uses the app with APP_ID it still has
    loaded from an earlier 'load', or one built into the firmware.

    Example:
        trezorctl extapp load-builtin --min-version 0.1 tron.trezor.com
    """
    try:
        instance_id = extapp.load_builtin(
            session, app_id, min_version=_parse_version(min_version)
        )
        click.echo(f"Application ready with instance ID: {instance_id}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
