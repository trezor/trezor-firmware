# This file is part of the Trezor project.
#
# Copyright (C) 2012-2019 SatoshiLabs and contributors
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

import pytest

from . import ui_tests

if t.TYPE_CHECKING:
    from _pytest.config import Config
    from _pytest.config.argparsing import Parser
    from trezorlib.testing.pytest_plugin import UiTests

pytest_plugins = ["trezorlib.testing.pytest_plugin"]


def pytest_trezor_ui(config: Config) -> UiTests:
    return ui_tests


def pytest_addoption(parser: Parser) -> None:
    parser.addoption(
        "--app",
        action="store",
        help="Path to the application to load",
    )


@pytest.fixture(scope="function")
def instance() -> t.NoReturn:
    """Instance of the loaded modular app.

    TODO: define what the fixture represents; app tests use `instance`
    instead of `session`.
    """
    raise NotImplementedError("`instance` fixture is not implemented yet")
