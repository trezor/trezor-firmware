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

"""The high-trust API, which Core serves only to apps signed into ring 0 or 1;
the testapp is ring 1. `test_paths` checks which paths and curves it covers."""

import pytest

from trezorlib import extapp, tools
from trezorlib.tools import parse_path

from . import signing, testapp_ext
from .common import parametrize_using_common_fixtures
from .generated import messages as m

# All hardened, so it works on Ed25519 too.
ACCOUNT_N = parse_path("m/44h/1h/0h")

# Most bytes Core serves per request; the SDK splits longer buffers.
RANDOM_BYTES_MAX = 64


# ============================================================================
# get_private_node
# ============================================================================


@parametrize_using_common_fixtures("keys.json")
def test_get_private_node(instance: extapp.AppSession, parameters, result):
    node = testapp_ext.get_private_node(instance, parse_path(parameters["path"]))
    assert node.private_key.hex() == result["private_key"]
    # version, depth, fingerprint, child number, chain code, public key
    tpub = tools.b58check_decode(result["tpub"])
    assert node.depth == tpub[4]
    assert node.fingerprint == int.from_bytes(tpub[5:9], "big")
    assert node.child_num == int.from_bytes(tpub[9:13], "big")
    assert node.chain_code == tpub[13:45]


@pytest.mark.parametrize(
    "curve",
    [m.Curve.CurveNist256p1, m.Curve.CurveEd25519],
    ids=["nist256p1", "ed25519"],
)
def test_get_private_node_curve(instance: extapp.AppSession, curve: m.Curve):
    """The private key of the public node on the same curve."""
    node = testapp_ext.get_private_node(instance, ACCOUNT_N, curve)
    public = testapp_ext.get_public_node(instance, ACCOUNT_N, curve)
    if curve == m.Curve.CurveEd25519:
        # SLIP-10's 0x00 prefix, as in the public node
        key = signing.ed25519_key(node.private_key)
        public_key = b"\x00" + signing.ed25519_public_key(key)
    else:
        secret = int.from_bytes(node.private_key, "big")
        key = signing.ecdsa_key(m.EcdsaCurve.Nist256p1, secret)
        public_key = signing.public_key(key, True)
    assert public_key == public.public_key
    assert (node.depth, node.fingerprint, node.child_num, node.chain_code) == (
        public.depth,
        public.fingerprint,
        public.child_num,
        public.chain_code,
    )


# ============================================================================
# fill_random_buffer
# ============================================================================


@pytest.mark.parametrize("length", [1, RANDOM_BYTES_MAX, RANDOM_BYTES_MAX + 1, 4096])
def test_fill_random_buffer(instance: extapp.AppSession, length: int):
    data = testapp_ext.fill_random_buffer(instance, length)
    assert len(data) == length
    # a request's bytes that weren't filled stay zero; random ones are zero
    # with a chance of 2^-512
    for i in range(0, length - RANDOM_BYTES_MAX + 1, RANDOM_BYTES_MAX):
        assert any(data[i : i + RANDOM_BYTES_MAX])


def test_fill_random_buffer_empty(instance: extapp.AppSession):
    """An empty buffer needs no request, which Core would refuse."""
    assert testapp_ext.fill_random_buffer(instance, 0) == b""


def test_fill_random_buffer_differs(instance: extapp.AppSession):
    a = testapp_ext.fill_random_buffer(instance, 32)
    b = testapp_ext.fill_random_buffer(instance, 32)
    assert a != b
