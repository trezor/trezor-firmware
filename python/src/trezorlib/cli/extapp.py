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

import typing as t

import click

from .. import extapp
from . import with_session

if t.TYPE_CHECKING:
    from ..client import Session


@click.group(name="extapp")
def cli() -> None:
    """External app commands."""


@cli.command()
@with_session(seedless=True)
def env_info(session: Session) -> dict[str, t.Any]:
    """Show the environment external apps run in on the device."""
    res = extapp.get_env_info(session)
    return {
        "abi_platform": res.abi_platform.name,
        "abi_version": res.abi_version,
        "sdk_versions": [f"{v.major}.{v.minor}" for v in res.sdk_versions],
    }
