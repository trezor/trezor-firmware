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

from . import ui_tests, testapp_ext

if t.TYPE_CHECKING:
    from _pytest.config import Config
    from trezorlib.testing.pytest_plugin import UiTests
    from trezorlib.mapping import ProtobufMapping

pytest_plugins = ["trezorlib.testing.pytest_plugin"]


def pytest_trezor_ui(config: Config) -> UiTests:
    return ui_tests


def pytest_trezor_extapp_mapping() -> ProtobufMapping:
    return testapp_ext.EXTAPP_MAPPING
