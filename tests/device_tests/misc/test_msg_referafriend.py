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

import pytest

from trezorlib import misc
from trezorlib.debuglink import TrezorTestContext as Client
from trezorlib.testing import translations as TR
from trezorlib.tools import parse_path

from ...common import MNEMONIC12


@pytest.mark.setup_client(mnemonic=MNEMONIC12)
@pytest.mark.models("core")
def test_encrypt(client: Client):
    def input_flow():
        assert (yield).name == "cipher_key_value"
        layout = client.debug.read_layout()
        assert TR.misc__title_refer_a_friend.lower() in layout.title().lower()
        assert layout.text_content().strip() == TR.misc__join_refer_a_friend
        client.debug.swipe_up()
        client.debug.press_yes()

    session = client.get_session()
    with session.test_ctx as client:
        client.set_input_flow(input_flow())
        res = misc.encrypt_keyvalue(
            session,
            parse_path("m/10015h/0h"),
            "Join Refer a Friend?",
            bytes(16),
        )
    # The key string is part of the derivation, so the output must stay stable.
    assert res.hex() == "9a5bbc15a9117e8b797ff4d7d01c5f00"
