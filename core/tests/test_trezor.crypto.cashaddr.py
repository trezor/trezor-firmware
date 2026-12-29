# Copyright (c) 2017 Pieter Wuille
# Copyright (c) 2018 Pavol Rusnak
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.

"""Reference tests for cashaddr adresses"""

# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor.crypto import base58, cashaddr

VALID_CHECKSUM = [
    "prefix:x64nx6hz",
    "p:gpf8m4h7",
    "bitcoincash:qpzry9x8gf2tvdw0s3jn54khce6mua7lcw20ayyn",
    "bchtest:testnetaddress4d6njnut",
    "bchreg:555555555555555555555555555555555555555555555udxmlmrz",
]

INVALID_ADDRESS = [
    "prefix:x32nx6hz",
    "prEfix:x64nx6hz",
    "prefix:x64nx6Hz",
    "pref1x:6m8cxv73",
    "prefix:x64nx6hz",
    "prefix:",
    ":u9wsx07j",
    "bchreg:555555555555555555x55555555555555555555555555udxmlmrz",
    "bchreg:555555555555555555555555555555551555555555555udxmlmrz",
    "pre:fix:x32nx6hz",
    "prefixx64nx6hz",
    "",
    ":",
    "p",
    "p:",
    "p:g",
    "p:gp",
    "p:gpf",
    "p:gpf8",
    "p:gpf8m",
    "p:gpf8m4",
    "p:gpf8m4h",
    "p:gpf8m4h7",
    "rpzrrzpr:",
    "rqiqkqiqr:",
    "c:qvdy2z3",
    "ecash:q9mcgrsqm",
]

VALID_ADDRESS = [
    (
        "1BpEi6DfDAUFd7GtittLSdBeYJvcoaVggu",
        "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a",
    ),
    (
        "1KXrWXciRDZUpQwQmuM1DbwsKDLYAYsVLR",
        "bitcoincash:qr95sy3j9xwd2ap32xkykttr4cvcu7as4y0qverfuy",
    ),
    (
        "16w1D5WRVKJuZUsSRzdLp9w3YGcgoxDXb",
        "bitcoincash:qqq3728yw0y47sqn6l2na30mcw6zm78dzqre909m2r",
    ),
    (
        "3CWFddi6m4ndiGyKqzYvsFYagqDLPVMTzC",
        "bitcoincash:ppm2qsznhks23z7629mms6s4cwef74vcwvn0h829pq",
    ),
    (
        "3LDsS579y7sruadqu11beEJoTjdFiFCdX4",
        "bitcoincash:pr95sy3j9xwd2ap32xkykttr4cvcu7as4yc93ky28e",
    ),
    (
        "31nwvkZwyPdgzjBJZXfDmSWsC4ZLKpYyUw",
        "bitcoincash:pqq3728yw0y47sqn6l2na30mcw6zm78dzq5ucqzc37",
    ),
]


VALID_VERSION_ADDRESS = [
    (
        cashaddr.ADDRESS_TYPE_P2SH | cashaddr.ADDRESS_SIZE_256,
        bytes.fromhex(
            "da9d02205498da9325f244a8d733dc5efa887267dac9252d9496e45a3e0ef90e"
        ),
        "bitcoincash:p0df6q3q2jvd4ye97fz234enm3004zrjvldvjffdjjtwgk37pmusufhw4dt5l",
    ),
    (
        cashaddr.ADDRESS_TYPE_P2KH_TOKENS,
        bytes.fromhex("fc916f213a3d7f1369313d5fa30f6168f9446a2d"),
        "bitcoincash:zr7fzmep8g7h7ymfxy74lgc0v950j3r295z4y4gq0v",
    ),
    (
        cashaddr.ADDRESS_TYPE_P2SH_TOKENS,
        bytes.fromhex("34e9cec317896e818619ab7dc99d2305216ff4af"),
        "bitcoincash:rq6wnnkrz7ykaqvxrx4hmjvayvzjzml54u5est5xzm",
    ),
    (
        cashaddr.ADDRESS_TYPE_P2SH_TOKENS | cashaddr.ADDRESS_SIZE_256,
        bytes.fromhex(
            "da9d02205498da9325f244a8d733dc5efa887267dac9252d9496e45a3e0ef90e"
        ),
        "bitcoincash:r0df6q3q2jvd4ye97fz234enm3004zrjvldvjffdjjtwgk37pmusumyj552d5",
    ),
]

INVALID_VERSION_OR_SIZE = [
    # reserved bit 7 set
    "bitcoincash:sq6wnnkrz7ykaqvxrx4hmjvayvzjzml54u45tuk6gq",  # 0x80, 20 B
    "bitcoincash:30df6q3q2jvd4ye97fz234enm3004zrjvldvjffdjjtwgk37pmusu5zca6rr4",  # 0x8b, 32 B
    # +/-1 byte payload length mismatch with declared size bits
    "bitcoincash:qq6wnnkrz7ykaqvxrx4hmjvayvzjzml5wza39epa",  # 0x00, 19 B
    "bitcoincash:qq6wnnkrz7ykaqvxrx4hmjvayvzjzml54uqq8a0kaj3f",  # 0x00, 21 B
    "bitcoincash:p0df6q3q2jvd4ye97fz234enm3004zrjvldvjffdjjtwgk37pmuszwu6ceqj",  # 0x0b, 31 B
    "bitcoincash:p0df6q3q2jvd4ye97fz234enm3004zrjvldvjffdjjtwgk37pmusuqq9pj63zes",  # 0x0b, 33 B
]


class TestCryptoCashAddr(unittest.TestCase):
    def test_valid_checksum(self):
        for test in VALID_CHECKSUM:
            prefix, addr = test.split(":")
            decoded = cashaddr._b32decode(addr.lower())
            self.assertEqual(
                cashaddr.cashaddr_polymod(cashaddr.prefix_expand(prefix) + decoded),
                0,
            )

    def test_invalid_checksum(self):
        for test in VALID_CHECKSUM:
            test += "xxx"
            prefix, addr = test.split(":")
            decoded = cashaddr._b32decode(addr.lower())
            self.assertNotEqual(
                cashaddr.cashaddr_polymod(cashaddr.prefix_expand(prefix) + decoded),
                0,
            )
            with self.assertRaises(ValueError):
                cashaddr.decode(prefix, addr)

    def test_invalid_address(self):
        for test in INVALID_ADDRESS:
            if ":" in test:
                prefix, addr = test.split(":", 1)
            else:
                prefix, addr = "", test
            with self.assertRaises(ValueError):
                cashaddr.decode(prefix, addr)

    def test_valid_address(self):
        # b58 -> cashaddr
        for b58, ca in VALID_ADDRESS:
            data = base58.decode_check(b58)
            version = data[0]
            if version == 5:
                version = 8
            enc = cashaddr.encode("bitcoincash", version, data[1:])
            self.assertEqual(ca, enc)
        # cashaddr -> base58
        for b58, ca in VALID_ADDRESS:
            prefix, addr = ca.split(":")
            version, data = cashaddr.decode(prefix, addr)
            if version == 8:
                version = 5
            enc = base58.encode_check(bytes([version]) + data)
            self.assertEqual(b58, enc)

    def test_valid_version_address(self):
        for expected_version, expected_data, ca in VALID_VERSION_ADDRESS:
            prefix, addr = ca.split(":")
            version, data = cashaddr.decode(prefix, addr)
            self.assertEqual(version, expected_version)
            self.assertEqual(data, expected_data)
            self.assertEqual(cashaddr.encode(prefix, version, data), ca)

    def test_invalid_version_or_size(self):
        for ca in INVALID_VERSION_OR_SIZE:
            prefix, addr = ca.split(":")
            decoded = cashaddr._b32decode(addr.lower())
            # Valid checksum, rejected on reserved bit or payload length mismatch.
            self.assertEqual(
                cashaddr.cashaddr_polymod(cashaddr.prefix_expand(prefix) + decoded),
                0,
            )
            with self.assertRaises(ValueError):
                cashaddr.decode(prefix, addr)


if __name__ == "__main__":
    unittest.main()
