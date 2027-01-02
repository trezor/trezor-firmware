# flake8: noqa: F403,F405
from common import *  # isort:skip

import unittest

from mock import patch

if not utils.BITCOIN_ONLY:
    from ethereum_common import *
    from trezor import TR
    from trezor.enums import EthereumABIType
    from trezor.enums import EthereumABIType as EABIT
    from trezor.enums import EthereumERC7730FieldFormatterType as FT
    from trezor.messages import (
        EthereumABITupleInfo,
        EthereumABIValueInfo,
        EthereumERC7730EnumEntry,
        EthereumERC7730FieldInfo,
        EthereumERC7730Path,
        EthereumERC7730PathStep,
        EthereumSignTxEIP1559,
    )
    from trezor.strings import chunkify_number
    from trezor.ui.layouts.properties import AboveThreshold

    from apps.ethereum import clear_signing as clear_signing_module
    from apps.ethereum import clear_signing_definitions
    from apps.ethereum.clear_signing import (
        ABIValue,
        AddressNameFormatter,
        AmountFormatter,
        Array,
        Atomic,
        BindingContext,
        CalldataFormatter,
        ChainIdFormatter,
        ClearSigningFailed,
        ContainerPath,
        DateFormatter,
        DirtyAddress,
        DisplayFormat,
        DurationFormatter,
        DynamicLeaf,
        EmbeddedContainer,
        EnumFormatter,
        FieldDefinition,
        FormattedValue,
        InvalidFormatDefinition,
        MustMatchViolation,
        OutOfBounds,
        PathOrConst,
        RawFormatter,
        RenderedField,
        TokenAmountFormatter,
        Tuple,
        ValueOverflow,
        _expand_calldata_field,
        _format_field_value,
        _to_bytes,
        _walk,
        find_display_format,
        make_fixed_bytes_parser,
        make_int_parser,
        make_uint_parser,
        parse_address,
        parse_bool,
        parse_bytes,
        parse_string,
        parse_uint256,
    )
    from apps.ethereum.helpers import address_from_bytes
    from apps.ethereum.tokens import UNKNOWN_TOKEN

    parse_bytes4 = make_fixed_bytes_parser(4)
    parse_bytes8 = make_fixed_bytes_parser(8)
    parse_bytes16 = make_fixed_bytes_parser(16)
    parse_bytes20 = make_fixed_bytes_parser(20)
    parse_bytes32 = make_fixed_bytes_parser(32)
    parse_int160 = make_int_parser(160)
    parse_uint24 = make_uint_parser(24)
    parse_uint160 = make_uint_parser(160)

# We use these to pad bytes we are trying to parse left and right
# so that we don't always start parsing from offset 0 which is a special case
FIVE_RANDOM_BYTES = b"\x1a\xf2\x03\x99\x10"
SEVEN_RANDOM_BYTES = b"\xb2^\xa7\x064\x05\x01"

_EVM_WORD_SIZE = 32  # in bytes


def to_bytes(v: int) -> bytes:
    return v.to_bytes(_EVM_WORD_SIZE, "big")


def pad_left(value: bytes) -> bytes:
    """Right-align a value in its word, like `address` or any numeric type."""
    return b"\x00" * (-len(value) % _EVM_WORD_SIZE) + value


def pad_right(value: bytes) -> bytes:
    """Left-align a value and pad the word out, like the body of `bytes`."""
    return value + b"\x00" * (-len(value) % _EVM_WORD_SIZE)


# `EthereumABIValueInfo` builders, to keep the descriptor trees below readable.
# Exactly one variant may be set on each node.


def make_msg(**kwargs: "Any") -> "EthereumSignTxEIP1559":
    """A transaction on chain 1 to the zero address, with `kwargs` overriding
    the defaults."""
    fields = dict(
        nonce=b"",
        max_gas_fee=b"",
        max_priority_fee=b"",
        gas_limit=b"",
        value=b"\x00",
        data_length=0,
        chain_id=1,
        to="0x0000000000000000000000000000000000000000",
        address_n=[],
        supports_definition_request=False,
    )
    fields.update(kwargs)
    return EthereumSignTxEIP1559(**fields)


def _row(field: "RenderedField") -> "tuple[str, str]":
    """(label, text) of a rendered field."""
    return field.label, field.value.text()


def p_atomic(abi_type: "EthereumABIType") -> "EthereumABIValueInfo":
    return EthereumABIValueInfo(atomic=abi_type)


def p_dynamic(abi_type: "EthereumABIType") -> "EthereumABIValueInfo":
    return EthereumABIValueInfo(dynamic=abi_type)


def p_tuple(fields: "list[EthereumABIValueInfo]") -> "EthereumABIValueInfo":
    return EthereumABIValueInfo(tuple=EthereumABITupleInfo(fields=fields))


def p_array(element: "EthereumABIValueInfo") -> "EthereumABIValueInfo":
    return EthereumABIValueInfo(array=element)


@unittest.skipUnless(not utils.BITCOIN_ONLY, "altcoin")
class TestEthereumClearSigning(unittest.TestCase):
    def test_address_parsing_valid(self):
        addr_hex = "d8da6bf26964af9d7eed9e03e53415d37aa96045"
        addr_bytes = bytes.fromhex(addr_hex)

        valid_payload = b"\x00" * 12 + addr_bytes
        data = memoryview(valid_payload)

        atomic_addr = Atomic(parse_address)
        parsed, consumed = atomic_addr.parse(data, 0)

        assert parsed == addr_bytes
        assert consumed == 32

    def test_address_parsing_invalid_padding(self):
        addr_hex = "d8da6bf26964af9d7eed9e03e53415d37aa96045"
        addr_bytes = bytes.fromhex(addr_hex)

        invalid_payload = b"\x01" + b"\x00" * 11 + addr_bytes  # dirty padding
        data = memoryview(invalid_payload)

        atomic_addr = Atomic(parse_address)

        with self.assertRaises(DirtyAddress):
            atomic_addr.parse(data, 0)

    def test_address_parsing_insufficient_data(self):
        short_data = memoryview(b"\x00" * 20)  # Only 20 bytes provided
        atomic_addr = Atomic(parse_address)

        with self.assertRaises(OutOfBounds):
            atomic_addr.parse(short_data, 0)

    def test_uint24_parsing(self):
        atomic_uint24 = Atomic(parse_uint24)

        val_int = 1_000_000  # fits in 24 bits
        data = memoryview(FIVE_RANDOM_BYTES + to_bytes(val_int) + SEVEN_RANDOM_BYTES)
        parsed, consumed = atomic_uint24.parse(data, len(FIVE_RANDOM_BYTES))
        self.assertEqual(parsed, val_int)
        self.assertEqual(consumed, 32)

        invalid_val = 2**24
        invalid_data = memoryview(
            FIVE_RANDOM_BYTES + to_bytes(invalid_val) + SEVEN_RANDOM_BYTES
        )
        with self.assertRaises(ValueOverflow):
            atomic_uint24.parse(invalid_data, len(FIVE_RANDOM_BYTES))

    def test_uint160_parsing(self):
        atomic_uint160 = Atomic(parse_uint160)

        val_int = 2**159 + 5  # fits in 160 bits
        data = memoryview(SEVEN_RANDOM_BYTES + to_bytes(val_int) + FIVE_RANDOM_BYTES)
        parsed, consumed = atomic_uint160.parse(data, len(SEVEN_RANDOM_BYTES))
        self.assertEqual(parsed, val_int)
        self.assertEqual(consumed, 32)

        invalid_val = 2**160
        invalid_data = memoryview(
            SEVEN_RANDOM_BYTES + to_bytes(invalid_val) + FIVE_RANDOM_BYTES
        )
        with self.assertRaises(ValueOverflow):
            atomic_uint160.parse(invalid_data, len(SEVEN_RANDOM_BYTES))

    def test_bool_parsing(self):
        atomic_bool = Atomic(parse_bool)

        data_true = memoryview(FIVE_RANDOM_BYTES + to_bytes(1) + SEVEN_RANDOM_BYTES)
        parsed, consumed = atomic_bool.parse(data_true, len(FIVE_RANDOM_BYTES))
        self.assertEqual(parsed, True)
        self.assertEqual(consumed, 32)

        data_false = memoryview(SEVEN_RANDOM_BYTES + to_bytes(0) + FIVE_RANDOM_BYTES)
        parsed, consumed = atomic_bool.parse(data_false, len(SEVEN_RANDOM_BYTES))
        self.assertEqual(parsed, False)
        self.assertEqual(consumed, 32)

        invalid_data = memoryview(FIVE_RANDOM_BYTES + to_bytes(2) + SEVEN_RANDOM_BYTES)
        with self.assertRaises(ValueOverflow):
            atomic_bool.parse(invalid_data, len(FIVE_RANDOM_BYTES))

    def test_uint256_max(self):
        atomic_uint256 = Atomic(parse_uint256)

        # max uint256
        max_uint = (2**256) - 1
        data = memoryview(SEVEN_RANDOM_BYTES + to_bytes(max_uint) + FIVE_RANDOM_BYTES)

        parsed, consumed = atomic_uint256.parse(data, len(SEVEN_RANDOM_BYTES))
        self.assertEqual(parsed, max_uint)
        self.assertEqual(consumed, 32)

    def test_static_struct_valid(self):
        static_struct = Tuple(
            (Atomic(parse_address), Atomic(parse_uint160), Atomic(parse_bool))
        )

        addr_bytes = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        u160_val = 2**160 - 1
        bool_val = 1

        # construct the payload
        payload = (
            b"\x00" * (32 - 20) + addr_bytes + to_bytes(u160_val) + to_bytes(bool_val)
        )
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)

        parsed, consumed = static_struct.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, (addr_bytes, u160_val, True))
        self.assertEqual(consumed, 96)

    def test_static_struct_uint160_overflow(self):
        static_struct = Tuple(
            (Atomic(parse_address), Atomic(parse_uint160), Atomic(parse_bool))
        )

        addr_bytes = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        overflow_u160 = 2**160
        bool_val = 1

        payload = (
            b"\x00" * (32 - 20)
            + addr_bytes
            + to_bytes(overflow_u160)
            + to_bytes(bool_val)
        )
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)

        with self.assertRaises(ValueOverflow):
            static_struct.parse(data, len(FIVE_RANDOM_BYTES))

    def test_dynamic_struct_valid(self):
        dynamic_struct = Tuple((Atomic(parse_address), DynamicLeaf(parse_string)))

        addr = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        # left padded with zeroes
        addr_bytes = b"\x00" * (32 - 20) + addr

        text = "Hello World!"
        assert len(text) < 32  # could also be more, but then padding would be different
        # right padded with zeroes
        text_bytes = text.encode("utf-8") + b"\x00" * (32 - len(text))

        struct_payload = (
            addr_bytes
            + to_bytes(64)  # pointer to text
            + to_bytes(len(text))  # text length
            + text_bytes
        )

        struct_pointer = (
            len(SEVEN_RANDOM_BYTES) + 32 + len(FIVE_RANDOM_BYTES)
        )  # initial offset + pointer size + actual payload offset
        struct_pointer_bytes = to_bytes(struct_pointer)

        data = memoryview(
            SEVEN_RANDOM_BYTES
            + struct_pointer_bytes
            + FIVE_RANDOM_BYTES
            + struct_payload
        )

        parsed, consumed = dynamic_struct.parse(data, len(SEVEN_RANDOM_BYTES))

        self.assertEqual(parsed, (addr, text))
        self.assertEqual(consumed, 32)  # only the initial pointer is consumed

    def test_dynamic_struct_out_of_bounds(self):
        # the `bytes` field is what makes the struct a dynamic type, and so
        # what puts its body behind the pointer this test aims out of bounds
        dynamic_struct = Tuple((DynamicLeaf(parse_bytes),))

        # pointer says struct starts at byte 1000, but data is only 32 bytes long
        payload = to_bytes(1000)
        data = memoryview(payload)

        with self.assertRaises(OutOfBounds):
            dynamic_struct.parse(data, 0)

    def test_nested_static_struct_head_accumulation(self):
        # (uint256 a, (address b, uint256 c) inner, uint256 d)
        #
        # A nested *static* struct occupies its whole body in the enclosing
        # struct's head area - 64 bytes here, not one word - so the field heads
        # have to be walked by accumulating each field's size. Reading field
        # `i` at a fixed stride of one word would find `d` at word 2 (`c`)
        # instead of word 3.
        nested_struct = Tuple(
            (
                Atomic(parse_uint256),
                Tuple((Atomic(parse_address), Atomic(parse_uint256))),
                Atomic(parse_uint256),
            )
        )

        self.assertFalse(nested_struct.is_dynamic)
        self.assertEqual(nested_struct.head_size, 128)  # 32 + 64 + 32

        addr = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        payload = (
            to_bytes(11)  # 0   a
            + pad_left(addr)  # 32  inner.b
            + to_bytes(22)  # 64  inner.c
            + to_bytes(33)  # 96  d
        )
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)

        parsed, consumed = nested_struct.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, (11, (addr, 22), 33))
        self.assertEqual(consumed, 128)

    def test_nested_dynamic_struct_offset_is_relative_to_enclosing_body(self):
        # (address a, (uint256 x, bytes y) inner)
        #
        # `inner` is dynamic (it holds a `bytes`), so its head is a pointer -
        # and that pointer is relative to the start of the *enclosing struct's
        # body*, not to the parameter block. The outer body deliberately does
        # not start at 0 here, so the two readings resolve to different words.
        nested_struct = Tuple(
            (
                Atomic(parse_address),
                Tuple((Atomic(parse_uint256), DynamicLeaf(parse_bytes))),
            )
        )

        self.assertTrue(nested_struct.is_dynamic)
        self.assertEqual(nested_struct.head_size, 32)

        addr = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        blob = b"\xca\xfe"
        data = memoryview(
            to_bytes(64)  # 0   outer head -> outer body at 64
            + to_bytes(0)  # 32  unused gap, keeps the outer body off 0
            + pad_left(addr)  # 64  outer field 0
            + to_bytes(64)  # 96  outer field 1, rel to 64 -> inner body at 128
            + to_bytes(7)  # 128 inner field 0
            + to_bytes(64)  # 160 inner field 1, rel to 128 -> bytes body at 192
            + to_bytes(len(blob))  # 192 byte length
            + pad_right(blob)  # 224 data
        )

        parsed, consumed = nested_struct.parse(data, 0)

        self.assertEqual(parsed, (addr, (7, blob)))
        self.assertEqual(consumed, 32)  # only the outer pointer is consumed

    def test_array_of_addresses_valid(self):
        address_array_parser = Array(Atomic(parse_address))

        addr1 = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        addr1_bytes = b"\x00" * (32 - 20) + addr1
        addr2 = bytes.fromhex("71c7656ec7ab88b098defb751b7401b5f6d8976f")
        addr2_bytes = b"\x00" * (32 - 20) + addr2

        array_length = len([addr1, addr2])

        array_pointer = (
            len(FIVE_RANDOM_BYTES) + 32
        )  # absolute position of body in raw_data
        payload = (
            to_bytes(array_pointer)
            + to_bytes(array_length)
            + (addr1_bytes)
            + (addr2_bytes)
        )
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)

        parsed, consumed = address_array_parser.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, [addr1, addr2])
        self.assertEqual(consumed, 32)

    def test_array_of_addresses_with_dirty_element(self):
        address_array_parser = Array(Atomic(parse_address))

        addr_valid_bytes = b"\x00" * 12 + bytes.fromhex(
            "d8da6bf26964af9d7eed9e03e53415d37aa96045"
        )
        addr_dirty_bytes = (
            b"\x01"
            + b"\x00" * 11
            + bytes.fromhex("71c7656ec7ab88b098defb751b7401b5f6d8976f")
        )

        payload = (
            to_bytes(32)  # pointer
            + to_bytes(2)  # size
            + addr_valid_bytes
            + addr_dirty_bytes
        )
        data = memoryview(payload)

        with self.assertRaises(DirtyAddress):
            address_array_parser.parse(data, 0)

    def test_array_of_dynamic_structs(self):
        array_parser = Array(
            Tuple(
                # the `string` field makes the struct a dynamic type, so the
                # array encodes its elements via offset heads
                (Atomic(parse_address), DynamicLeaf(parse_string))
            )
        )

        addr1 = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        addr2 = bytes.fromhex("71c7656ec7ab88b098defb751b7401b5f6d8976f")
        text1 = "Hello first world!"
        text2 = "Hello second world!"

        def pack_struct(addr, text):
            addr_bytes = b"\x00" * (32 - 20) + addr
            assert len(text) < 32  # just to simplify padding code below
            text_bytes = text.encode("utf-8") + b"\x00" * (32 - len(text))
            text_pointer = 64  # relative to struct start
            return (
                addr_bytes + to_bytes(text_pointer) + to_bytes(len(text)) + text_bytes
            )

        struct0_payload = pack_struct(addr1, text1)
        struct1_payload = pack_struct(addr2, text2)

        array_pointer = 32

        array_len = len([struct0_payload, struct1_payload])

        struct0_pointer = 64
        struct1_pointer = 192

        payload = (
            to_bytes(array_pointer)
            + to_bytes(array_len)
            + to_bytes(struct0_pointer)
            + to_bytes(struct1_pointer)
            + struct0_payload
            + struct1_payload
        )

        data = memoryview(payload)

        parsed, consumed = array_parser.parse(data, 0)

        self.assertEqual(parsed, [(addr1, text1), (addr2, text2)])
        self.assertEqual(consumed, 32)

    def test_array_of_static_structs(self):
        # (address,address,uint256)[]: the struct has no dynamic fields, so it
        # is a static type - array elements are encoded IN PLACE right after
        # the length word, at a stride of the struct size (96 bytes), with no
        # offset heads at all.
        array_parser = Array(
            Tuple((Atomic(parse_address), Atomic(parse_address), Atomic(parse_uint256)))
        )

        addr1 = bytes.fromhex("6666666666666666666666666666666666666666")
        addr2 = bytes.fromhex("7777777777777777777777777777777777777777")
        addr3 = bytes.fromhex("8888888888888888888888888888888888888888")
        addr4 = bytes.fromhex("9999999999999999999999999999999999999999")

        def pad_addr(addr):
            return b"\x00" * (32 - 20) + addr

        array_pointer = len(FIVE_RANDOM_BYTES) + 32  # absolute pos of array body
        payload = (
            to_bytes(array_pointer)
            + to_bytes(2)  # element count; elements follow in place
            + pad_addr(addr1)  # element 0
            + pad_addr(addr2)
            + to_bytes(6000000)
            + pad_addr(addr3)  # element 1
            + pad_addr(addr4)
            + to_bytes(1500000)
        )
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)

        parsed, consumed = array_parser.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, [(addr1, addr2, 6000000), (addr3, addr4, 1500000)])
        self.assertEqual(consumed, 32)  # only the array's own offset head

        # count claims two elements but only one is present: the heads area
        # (2 * 96 bytes) fails the bounds pre-check
        truncated = (
            to_bytes(32)  # pointer to array body (absolute pos, no prefix)
            + to_bytes(2)
            + pad_addr(addr1)
            + pad_addr(addr2)
            + to_bytes(6000000)
        )
        with self.assertRaises(OutOfBounds):
            array_parser.parse(memoryview(truncated), 0)

    def test_empty_tuple_rejected(self):
        # Zero-field structs don't exist in Solidity. A static one would have
        # head_size == 0, and inside an Array that zero stride would defeat
        # the heads bounds pre-check (array_length * 0) and let an
        # attacker-controlled length word drive an unbounded parse loop.
        with self.assertRaises(InvalidFormatDefinition):
            Tuple(())

    def test_bytes32_parsing(self):
        atomic_bytes32 = Atomic(parse_bytes32)

        b32 = bytes(range(32))
        data = memoryview(FIVE_RANDOM_BYTES + b32 + SEVEN_RANDOM_BYTES)
        parsed, consumed = atomic_bytes32.parse(data, len(FIVE_RANDOM_BYTES))
        self.assertEqual(parsed, b32)
        self.assertEqual(consumed, 32)

        with self.assertRaises(OutOfBounds):
            atomic_bytes32.parse(memoryview(b"\x00" * 20), 0)

    def test_fixed_bytes_parsing(self):
        # bytesN is left-aligned in the word: value first, zero padding after
        for parser, width in (
            (parse_bytes4, 4),
            (parse_bytes8, 8),
            (parse_bytes16, 16),
            (parse_bytes20, 20),
        ):
            atomic = Atomic(parser)

            value = bytes(range(1, width + 1))
            word = value + b"\x00" * (32 - width)
            data = memoryview(FIVE_RANDOM_BYTES + word + SEVEN_RANDOM_BYTES)
            parsed, consumed = atomic.parse(data, len(FIVE_RANDOM_BYTES))
            self.assertEqual(parsed, value)
            self.assertEqual(consumed, 32)

            # dirty right padding (a stray bit just past the value)
            dirty_word = value + b"\x01" + b"\x00" * (32 - width - 1)
            dirty_data = memoryview(FIVE_RANDOM_BYTES + dirty_word + SEVEN_RANDOM_BYTES)
            with self.assertRaises(ValueOverflow):
                atomic.parse(dirty_data, len(FIVE_RANDOM_BYTES))

            with self.assertRaises(OutOfBounds):
                atomic.parse(memoryview(b"\x00" * 20), 0)

    def test_int160_parsing(self):
        atomic_int160 = Atomic(parse_int160)

        def signed_word(v: int) -> bytes:
            return (v & ((1 << 256) - 1)).to_bytes(32, "big")

        for val in (0, 1, -1, 2**159 - 1, -(2**159), -123456789):
            data = memoryview(SEVEN_RANDOM_BYTES + signed_word(val) + FIVE_RANDOM_BYTES)
            parsed, consumed = atomic_int160.parse(data, len(SEVEN_RANDOM_BYTES))
            self.assertEqual(parsed, val)
            self.assertEqual(consumed, 32)

        # out of int160 range (both directions), including a value with
        # dirty sign-extension bits
        for invalid in (2**159, -(2**159) - 1, 2**200):
            invalid_data = memoryview(
                SEVEN_RANDOM_BYTES + signed_word(invalid) + FIVE_RANDOM_BYTES
            )
            with self.assertRaises(ValueOverflow):
                atomic_int160.parse(invalid_data, len(SEVEN_RANDOM_BYTES))

        with self.assertRaises(OutOfBounds):
            atomic_int160.parse(memoryview(b"\x00" * 20), 0)

    def test_int256_parsing(self):
        # int256 is the full word width, so every bit pattern is in range
        # (no sign-extension padding to check).
        atomic_int256 = Atomic(make_int_parser(256))

        def signed_word(v: int) -> bytes:
            return (v & ((1 << 256) - 1)).to_bytes(32, "big")

        for val in (0, 1, -1, 2**255 - 1, -(2**255), -123456789):
            data = memoryview(SEVEN_RANDOM_BYTES + signed_word(val) + FIVE_RANDOM_BYTES)
            parsed, consumed = atomic_int256.parse(data, len(SEVEN_RANDOM_BYTES))
            self.assertEqual(parsed, val)
            self.assertEqual(consumed, 32)

        with self.assertRaises(OutOfBounds):
            atomic_int256.parse(memoryview(b"\x00" * 20), 0)

    def test_array_of_arrays_of_bytes32(self):
        # bytes32[][] = [[b0, b1], [b2]]
        nested_array_parser = Array(Array(Atomic(parse_bytes32)))

        b0 = bytes(range(0, 32))
        b1 = bytes(range(32, 64))
        b2 = bytes(range(64, 96))

        # ABI layout (offsets are absolute positions within raw_data):
        #   [7]:   pointer slot → outer body at 7+32 = 39
        #   [39]:  outer length = 2
        #   [71]:  rel. offset to inner[0] from heads base (=71): 135-71 = 64
        #   [103]: rel. offset to inner[1] from heads base (=71): 231-71 = 160
        #   [135]: inner[0] length = 2
        #   [167]: inner[0][0] = b0
        #   [199]: inner[0][1] = b1
        #   [231]: inner[1] length = 1
        #   [263]: inner[1][0] = b2
        payload = (
            to_bytes(
                len(SEVEN_RANDOM_BYTES) + 32
            )  # pointer: absolute raw_data pos of outer body
            + to_bytes(2)  # outer length
            + to_bytes(64)  # rel. offset → inner[0]
            + to_bytes(160)  # rel. offset → inner[1]
            + to_bytes(2)  # inner[0] length
            + b0
            + b1
            + to_bytes(1)  # inner[1] length
            + b2
        )
        data = memoryview(SEVEN_RANDOM_BYTES + payload + FIVE_RANDOM_BYTES)

        parsed, consumed = nested_array_parser.parse(data, len(SEVEN_RANDOM_BYTES))
        self.assertEqual(parsed, [[b0, b1], [b2]])
        self.assertEqual(consumed, 32)

    def test_array_of_arrays_out_of_bounds(self):
        nested_array_parser = Array(Array(Atomic(parse_bytes32)))

        # outer array pointer points beyond the data
        payload = to_bytes(9999)
        with self.assertRaises(OutOfBounds):
            nested_array_parser.parse(memoryview(payload), 0)

        # inner array length overruns the data — test both sides of the border

        # border valid: inner[0] length = 0 → empty inner array, parses as [[]]
        # pointer = len(SEVEN_RANDOM_BYTES) + 32 = absolute raw_data pos of outer body
        payload_ok = (
            to_bytes(len(SEVEN_RANDOM_BYTES) + 32)  # pointer to outer body
            + to_bytes(1)  # outer length = 1
            + to_bytes(32)  # rel. offset to inner[0] from heads base
            + to_bytes(0)  # inner[0] length = 0 → empty
        )
        data = memoryview(SEVEN_RANDOM_BYTES + payload_ok + FIVE_RANDOM_BYTES)
        parsed, consumed = nested_array_parser.parse(data, len(SEVEN_RANDOM_BYTES))
        self.assertEqual(parsed, [[]])
        self.assertEqual(consumed, 32)

        # border invalid: inner[0] length = 1 but no element data follows
        payload_fail = (
            to_bytes(32)  # pointer to outer body (no prefix, absolute pos = 32)
            + to_bytes(1)  # outer length = 1
            + to_bytes(32)  # rel. offset to inner[0] from heads base
            + to_bytes(1)  # inner[0] length = 1 — one element claimed but no data
        )
        with self.assertRaises(OutOfBounds):
            nested_array_parser.parse(memoryview(payload_fail), 0)

    # --- Arrays of dynamic leaves (`bytes[]` / `string[]`) ---
    #
    # Each element head is an offset, relative to the start of the element
    # heads (right after the count word), to a length-prefixed body.

    def test_array_of_bytes_valid(self):
        array_parser = Array(DynamicLeaf(parse_bytes))

        e0 = b"\xde\xad\xbe\xef"
        e1 = b""  # zero-length: a length word and no data words
        e2 = bytes(range(40))  # spans two data words
        assert len(e2) > _EVM_WORD_SIZE

        # ABI layout (absolute positions within raw_data):
        #   [7]:   pointer slot -> array body at 7+32 = 39
        #   [39]:  element count = 3
        #   [71]:  heads base; e0 at rel. 96 -> 167
        #   [103]: e1 at rel. 160 -> 231
        #   [135]: e2 at rel. 192 -> 263
        #   [167]: len(e0) = 4,  [199]: e0 data (1 word)
        #   [231]: len(e1) = 0
        #   [263]: len(e2) = 40, [295]: e2 data (2 words)
        payload = (
            to_bytes(len(SEVEN_RANDOM_BYTES) + 32)
            + to_bytes(3)
            + to_bytes(96)
            + to_bytes(160)
            + to_bytes(192)
            + to_bytes(len(e0))
            + pad_right(e0)
            + to_bytes(len(e1))
            + to_bytes(len(e2))
            + pad_right(e2)
        )
        data = memoryview(SEVEN_RANDOM_BYTES + payload + FIVE_RANDOM_BYTES)

        parsed, consumed = array_parser.parse(data, len(SEVEN_RANDOM_BYTES))

        self.assertEqual(parsed, [e0, e1, e2])
        self.assertEqual(consumed, 32)

    def test_array_of_strings_valid(self):
        array_parser = Array(DynamicLeaf(parse_string))

        s0 = ""  # zero-length and first: s1's body starts one word after s0's
        s1 = "Hello"
        # multi-byte UTF-8: the length word counts bytes (53), not chars (38)
        s2 = "Příliš žluťoučký kůň úpěl ďábelské ódy"
        s2_bytes = s2.encode()
        assert len(s2_bytes) == 53

        # ABI layout (absolute positions within raw_data):
        #   [5]:   pointer slot -> array body at 5+32 = 37
        #   [37]:  element count = 3
        #   [69]:  heads base; s0 at rel. 96 -> 165
        #   [101]: s1 at rel. 128 -> 197
        #   [133]: s2 at rel. 192 -> 261
        #   [165]: len(s0) = 0
        #   [197]: len(s1) = 5,  [229]: s1 data (1 word)
        #   [261]: len(s2) = 53, [293]: s2 data (2 words)
        payload = (
            to_bytes(len(FIVE_RANDOM_BYTES) + 32)
            + to_bytes(3)
            + to_bytes(96)
            + to_bytes(128)
            + to_bytes(192)
            + to_bytes(0)
            + to_bytes(len(s1))
            + pad_right(s1.encode())
            + to_bytes(len(s2_bytes))
            + pad_right(s2_bytes)
        )
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)

        parsed, consumed = array_parser.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, [s0, s1, s2])
        self.assertEqual(consumed, 32)

    def test_array_of_dynamic_leaves_empty(self):
        for parser in (parse_bytes, parse_string):
            array_parser = Array(DynamicLeaf(parser))

            # the data ends right after the zero count word: no heads to read
            payload = to_bytes(len(SEVEN_RANDOM_BYTES) + 32) + to_bytes(0)
            data = memoryview(SEVEN_RANDOM_BYTES + payload)

            parsed, consumed = array_parser.parse(data, len(SEVEN_RANDOM_BYTES))

            self.assertEqual(parsed, [])
            self.assertEqual(consumed, 32)

    def test_array_of_dynamic_leaves_out_of_bounds(self):
        # Every case is a one-element array whose body starts at 32, so the
        # element head sits at 64 and is relative to the heads base at 64.
        def one_element(element_offset: int, tail: bytes) -> memoryview:
            return memoryview(
                to_bytes(32)  # 0   pointer -> array body at 32
                + to_bytes(1)  # 32  element count
                + to_bytes(element_offset)  # 64  element head
                + tail  # 96
            )

        blob = b"\x01" * 32

        for parser in (parse_bytes, parse_string):
            array_parser = Array(DynamicLeaf(parser))

            # border valid: the element data ends exactly at the end of the data
            parsed, _ = array_parser.parse(
                one_element(32, to_bytes(len(blob)) + blob), 0
            )
            self.assertEqual(parsed, [parser(memoryview(blob))])

            # element offset points past the end of the data
            with self.assertRaises(OutOfBounds):
                array_parser.parse(one_element(9999, to_bytes(0)), 0)

            # element offset too large for any calldata
            with self.assertRaises(OutOfBounds):
                array_parser.parse(one_element(2**256 - 1, to_bytes(0)), 0)

            # length word of the element body is truncated
            with self.assertRaises(OutOfBounds):
                array_parser.parse(one_element(32, b"\x00" * 16), 0)

            # element offset lands so that its length word straddles the end
            with self.assertRaises(OutOfBounds):
                array_parser.parse(one_element(48, to_bytes(0)), 0)

            # element length exceeds the remaining data by one byte
            with self.assertRaises(OutOfBounds):
                array_parser.parse(one_element(32, to_bytes(len(blob) + 1) + blob), 0)

            # element length too large for any calldata
            with self.assertRaises(OutOfBounds):
                array_parser.parse(one_element(32, to_bytes(2**256 - 1) + blob), 0)

    def test_array_of_dynamic_leaves_truncated_heads(self):
        array_parser = Array(DynamicLeaf(parse_bytes))

        # count claims two elements but only one head is present; the heads
        # pre-check rejects this before any element is dereferenced
        data = memoryview(
            to_bytes(32)  # 0   pointer -> array body at 32
            + to_bytes(2)  # 32  element count
            + to_bytes(32)  # 64  head of elem 0 -> 96
        )
        with self.assertRaises(OutOfBounds):
            array_parser.parse(data, 0)

    def test_array_of_dynamic_leaves_one_bad_element_fails_all(self):
        # the first element is fine, the second one overruns: the whole array
        # is rejected, not returned partially
        array_parser = Array(DynamicLeaf(parse_bytes))

        data = memoryview(
            to_bytes(32)  # 0   pointer -> array body at 32
            + to_bytes(2)  # 32  element count
            + to_bytes(64)  # 64  elem 0 at rel. 64 -> 128
            + to_bytes(128)  # 96  elem 1 at rel. 128 -> 192
            + to_bytes(1)  # 128 len(elem 0)
            + pad_right(b"\xaa")  # 160
            + to_bytes(33)  # 192 len(elem 1): claims 33 bytes, 32 follow
            + b"\xbb" * 32  # 224
        )
        with self.assertRaises(OutOfBounds):
            array_parser.parse(data, 0)

    # --- Field formatters ---

    def test_raw_formatter(self):
        fmt = RawFormatter()

        # int -> decimal, including a full-width uint256 (no float rounding / sci-notation)
        big = 2**256 - 1
        for value, expected in (
            (0, "0"),
            (291, "291"),
            (big, str(big)),
        ):
            fv = await_result(fmt.format(value, None, None, None))
            formatted = fv.text()
            self.assertEqual(formatted, expected)
            self.assertIsNone(fv.tokens[0])
            self.assertIsNone(fv.token_addresses[0])

        # string -> passed through unchanged
        formatted = await_result(fmt.format("Trezor", None, None, None)).text()
        self.assertEqual(formatted, "Trezor")

        # bytes -> hex-encoded string
        formatted = await_result(
            fmt.format(b"\x12\x34\x56\x78\x9a", None, None, None)
        ).text()
        self.assertEqual(formatted, "123456789a")

        # an unresolved value is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(None, None, None, None))

    def test_date_formatter(self):
        fmt = DateFormatter()

        # unix timestamp (seconds) -> human-readable date
        fv = await_result(fmt.format(1616051824, None, None, None))
        formatted = fv.text()
        self.assertEqual(formatted, "2021-03-18 07:17:04")
        self.assertIsNone(fv.tokens[0])
        self.assertIsNone(fv.token_addresses[0])

        formatted = await_result(fmt.format(0, None, None, None)).text()
        self.assertEqual(formatted, "1970-01-01 00:00:00")

        # an unresolved value is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(None, None, None, None))

        # a sliced word, e.g. `goodUntil.[-4:]`: big-endian seconds
        formatted = await_result(
            fmt.format((1616051824).to_bytes(4, "big"), None, None, None)
        ).text()
        self.assertEqual(formatted, "2021-03-18 07:17:04")

        # a timestamp out of the date range is shown as a note and the number
        formatted = await_result(fmt.format(2069909121600, None, None, None)).text()
        self.assertEqual(formatted, "After year 9999:\n2 069 909 121 600")
        formatted = await_result(fmt.format(2**256 - 1, None, None, None)).text()
        self.assertEqual(formatted, "After year 9999:\n" + chunkify_number(2**256 - 1))
        formatted = await_result(fmt.format(-1, None, None, None)).text()
        self.assertEqual(formatted, "Before year 1970:\n-1")
        formatted = await_result(fmt.format(-(2**159), None, None, None)).text()
        self.assertEqual(formatted, "Before year 1970:\n-" + chunkify_number(2**159))

        # non-timestamp value is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format("not-a-timestamp", None, None, None))

    def test_duration_formatter(self):
        fmt = DurationFormatter()

        # seconds -> HH:MM:ss (example from the ERC-7730 spec)
        fv = await_result(fmt.format(8250, None, None, None))
        formatted = fv.text()
        self.assertEqual(formatted, "02:17:30")
        self.assertIsNone(fv.tokens[0])
        self.assertIsNone(fv.token_addresses[0])

        formatted = await_result(fmt.format(0, None, None, None)).text()
        self.assertEqual(formatted, "00:00:00")

        # durations longer than a day keep counting hours
        formatted = await_result(
            fmt.format(100 * 3600 + 59 * 60 + 59, None, None, None)
        ).text()
        self.assertEqual(formatted, "100:59:59")

        # an unresolved value is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(None, None, None, None))

        # a sliced word, e.g. `deadline.[-4:]`: big-endian seconds
        formatted = await_result(
            fmt.format((8250).to_bytes(4, "big"), None, None, None)
        ).text()
        self.assertEqual(formatted, "02:17:30")

        # a negative duration is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(-1, None, None, None))

        # a non-numeric value is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format("not-a-duration", None, None, None))

    def test_from_proto_raw_date_dispatch(self):
        # End-to-end from a proto enum value to a rendered string. `from_proto`
        # maps the wire integer (FORMATTER_RAW=4 / FORMATTER_DATE=5) to a
        # formatter class.
        raw_info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Field",
            formatter=FT.FORMATTER_RAW,
        )
        raw_fmt = FieldDefinition.from_proto(raw_info).get_formatter()
        self.assertIsInstance(raw_fmt, RawFormatter)
        formatted = await_result(raw_fmt.format(42, None, None, None)).text()
        self.assertEqual(formatted, "42")

        date_info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Field",
            formatter=FT.FORMATTER_DATE,
        )
        date_fmt = FieldDefinition.from_proto(date_info).get_formatter()
        self.assertIsInstance(date_fmt, DateFormatter)
        formatted = await_result(date_fmt.format(1616051824, None, None, None)).text()
        self.assertEqual(formatted, "2021-03-18 07:17:04")

    # --- enum formatter ---

    def test_enum_formatter(self):
        # ERC-7730 `enum` format: an ABI-registered enum for interestRateMode
        # in Aave's supply/borrow calls.
        fmt = EnumFormatter({1: "stable", 2: "variable"})

        fv = await_result(fmt.format(1, None, None, None))
        formatted = fv.text()
        self.assertEqual(formatted, "stable")
        self.assertIsNone(fv.tokens[0])
        self.assertIsNone(fv.token_addresses[0])

        formatted = await_result(fmt.format(2, None, None, None)).text()
        self.assertEqual(formatted, "variable")

        # an unresolved value is rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(None, None, None, None))

        # a key missing from the mapping fails clear signing
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(3, None, None, None))

        # non-integer values are rejected
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format("stable", None, None, None))

        # an enum pointed at an array renders one entry per line
        formatted = await_result(
            _format_field_value(fmt, [2, 1], None, None, None)
        ).text()
        self.assertEqual(formatted, "variable\nstable")

    def test_from_proto_enum_dispatch(self):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Interest rate mode",
            formatter=FT.FORMATTER_ENUM,
            enum_values=[
                EthereumERC7730EnumEntry(key=1, value="stable"),
                EthereumERC7730EnumEntry(key=2, value="variable"),
            ],
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, EnumFormatter)
        formatted = await_result(fmt.format(2, None, None, None)).text()
        self.assertEqual(formatted, "variable")

        # an enum field without its mapping is rejected at decode time
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Interest rate mode",
            formatter=FT.FORMATTER_ENUM,
        )
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

    def test_from_proto_enum_wide_key(self):
        def enum_info(*entries):
            return EthereumERC7730FieldInfo(
                path=EthereumERC7730Path(path=[0]),
                label="Role",
                formatter=FT.FORMATTER_ENUM,
                enum_values=list(entries),
            )

        role = bytes.fromhex(
            "0f3203713f9a3f4a9748f1aee9bca713a30bc811b67a4b93434667911e0e92a5"
        )
        # shape emitted by the definitions: narrow keys, wide keys carrying
        # the reserved 0xFFFFFFFF `key`, and one trailing guard entry
        fmt = FieldDefinition.from_proto(
            enum_info(
                EthereumERC7730EnumEntry(key=0, value="Default admin"),
                EthereumERC7730EnumEntry(
                    key=0xFFFF_FFFF, wide_key=role, value="Force deallocate"
                ),
                EthereumERC7730EnumEntry(
                    key=0xFFFF_FFFF, wide_key=b"\xff\xff\xff\xff", value="Max32"
                ),
                EthereumERC7730EnumEntry(key=0xFFFF_FFFF, value=""),
            )
        ).get_formatter()
        self.assertIsInstance(fmt, EnumFormatter)

        def fmt_value(value):
            return await_result(fmt.format(value, None, None, None)).text()

        # a bytes32 slice matches its wide key
        self.assertEqual(fmt_value(role), "Force deallocate")
        self.assertEqual(fmt_value(int.from_bytes(role, "big")), "Force deallocate")
        self.assertEqual(fmt_value(b"\x00" * 32), "Default admin")
        # 0xFFFFFFFF comes from its wide_key, not from the guard
        self.assertEqual(fmt_value(0xFFFF_FFFF), "Max32")
        self.assertEqual(fmt_value(b"\x00" * 28 + b"\xff" * 4), "Max32")
        with self.assertRaises(InvalidFormatDefinition):
            fmt_value(1)

        # the guard alone does not map 0xFFFFFFFF
        fmt = FieldDefinition.from_proto(
            enum_info(
                EthereumERC7730EnumEntry(
                    key=0xFFFF_FFFF, wide_key=b"\x01\x00\x00\x00\x00", value="Big"
                ),
                EthereumERC7730EnumEntry(key=0xFFFF_FFFF, value=""),
            )
        ).get_formatter()
        self.assertEqual(fmt_value(1 << 32), "Big")
        with self.assertRaises(InvalidFormatDefinition):
            await_result(fmt.format(0xFFFF_FFFF, None, None, None))

        # a wide key equal to a narrow key is still a duplicate
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(
                enum_info(
                    EthereumERC7730EnumEntry(key=1, value="A"),
                    EthereumERC7730EnumEntry(
                        key=0xFFFF_FFFF, wide_key=b"\x00\x01", value="B"
                    ),
                )
            )
        # as are two equal wide keys
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(
                enum_info(
                    EthereumERC7730EnumEntry(key=0xFFFF_FFFF, wide_key=role, value="A"),
                    EthereumERC7730EnumEntry(key=0xFFFF_FFFF, wide_key=role, value="B"),
                )
            )
        # an enum with nothing but the guard has no mapping
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(
                enum_info(EthereumERC7730EnumEntry(key=0xFFFF_FFFF, value=""))
            )

    def test_enum_end_to_end(self):
        # Full path: calldata -> parse a `uint8` parameter -> the field renders
        # the mapped display string.
        def make_display_format():
            return DisplayFormat(
                binding_context=None,
                func_sig=b"\x00\x00\x00\x00",
                provider_name=None,
                intent="Test",
                parameter_definitions=[Atomic(make_uint_parser(8))],
                field_definitions=[
                    FieldDefinition(
                        (0,), "Rate mode", EnumFormatter({1: "stable", 2: "variable"})
                    )
                ],
            )

        parameters, fields = await_result(
            make_display_format().parse_calldata(memoryview(to_bytes(2)), None, None)
        )
        self.assertEqual(parameters, [2])
        label, fv = fields[0].label, fields[0].value
        formatted = fv.text()
        self.assertEqual(label, "Rate mode")
        self.assertEqual(formatted, "variable")
        self.assertIsNone(fv.tokens[0])
        self.assertIsNone(fv.token_addresses[0])

        # a calldata value outside the mapping fails the parse (blind signing)
        with self.assertRaises(InvalidFormatDefinition):
            await_result(
                make_display_format().parse_calldata(
                    memoryview(to_bytes(3)), None, None
                )
            )

    # --- Multi-value fields (a formatter pointed at an array) ---

    def test_multi_value_formats_each_element(self):
        # A formatter pointed at an array formats every element and joins the
        # rendered values with newlines (one value per line).
        fmt = RawFormatter()

        fv = await_result(_format_field_value(fmt, [10, 20, 30], None, None, None))
        formatted = fv.text()
        self.assertEqual(formatted, "10\n20\n30")
        self.assertEqual(fv.tokens, [None] * 3)
        self.assertEqual(fv.token_addresses, [None] * 3)

        # works for any leaf type the formatter supports
        formatted = await_result(
            _format_field_value(fmt, ["alice", "bob"], None, None, None)
        ).text()
        self.assertEqual(formatted, "alice\nbob")

    def test_multi_value_scalar_passthrough(self):
        # A non-list value is formatted directly (no newline wrapping).
        fmt = RawFormatter()
        formatted = await_result(_format_field_value(fmt, 42, None, None, None)).text()
        self.assertEqual(formatted, "42")

    def test_multi_value_empty_and_single(self):
        fmt = RawFormatter()

        # empty array renders as an empty string
        formatted = await_result(_format_field_value(fmt, [], None, None, None)).text()
        self.assertEqual(formatted, "")

        # a single-element array still renders the element (no trailing newline)
        formatted = await_result(_format_field_value(fmt, [7], None, None, None)).text()
        self.assertEqual(formatted, "7")

    def test_multi_value_nested_array_rejected(self):
        # We only render flat arrays. A nested-array element is a `list`, which
        # no formatter accepts, so it cleanly falls back (blind signing) rather
        # than being silently flattened.
        fmt = RawFormatter()
        with self.assertRaises(InvalidFormatDefinition):
            await_result(_format_field_value(fmt, [[1, 2], [3]], None, None, None))

    def test_multi_value_none_element_rejected(self):
        # An element that produces no rendering must not become a blank line.
        fmt = RawFormatter()
        with self.assertRaises(InvalidFormatDefinition):
            await_result(_format_field_value(fmt, [1, None, 3], None, None, None))

    def test_multi_value_address_array(self):
        # The same behaviour with a richer formatter: an array of addresses is
        # rendered as one checksummed (EIP-55) address per line.
        class _Defs:
            network = make_eth_network()

        fmt = AddressNameFormatter()
        addr1 = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        addr2 = bytes.fromhex("71c7656ec7ab88b098defb751b7401b5f6d8976f")

        formatted = await_result(
            _format_field_value(fmt, [addr1, addr2], None, _Defs(), None)
        ).text()
        line1, line2 = formatted.split("\n")
        self.assertEqual(
            line1.lower(), "0x" + "d8da6bf26964af9d7eed9e03e53415d37aa96045"
        )
        self.assertEqual(
            line2.lower(), "0x" + "71c7656ec7ab88b098defb751b7401b5f6d8976f"
        )

    def test_multi_value_token_amount(self):
        # Multi-value with TokenAmountFormatter: every element shares the one
        # (constant) token, rendered one amount-per-line.
        token_addr = bytes.fromhex("ae7ab96520de3a18e5e111b5eaab095312d7fe84")

        class _Defs:
            network = make_eth_network()

            def get_token(self, address):
                return make_eth_token(symbol="TST", decimals=6, address=address)

        fmt = TokenAmountFormatter(token=PathOrConst(const=token_addr))
        fv = await_result(
            _format_field_value(fmt, [1_000_000, 2_000_000], None, _Defs(), None)
        )
        formatted = fv.text()
        self.assertEqual(formatted, "1 TST\n2 TST")
        self.assertEqual([t.symbol for t in fv.tokens], ["TST", "TST"])
        self.assertEqual(fv.token_addresses, [token_addr] * 2)

    def test_multi_value_date(self):
        # Multi-value with DateFormatter: a list of timestamps -> one date per line.
        fmt = DateFormatter()
        fv = await_result(_format_field_value(fmt, [1616051824, 0], None, None, None))
        formatted = fv.text()
        self.assertEqual(formatted, "2021-03-18 07:17:04\n1970-01-01 00:00:00")
        self.assertEqual(fv.tokens, [None] * 2)
        self.assertEqual(fv.token_addresses, [None] * 2)

    def test_multi_value_end_to_end(self):
        # Full path: calldata -> parse a `uint256[]` parameter -> the field path
        # resolves to the whole array -> rendered as one value per line.
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            provider_name=None,
            intent="Test",
            parameter_definitions=[Array(Atomic(parse_uint256))],
            field_definitions=[FieldDefinition((0,), "Values", RawFormatter)],
        )

        calldata = (
            to_bytes(32)  # pointer to the array body
            + to_bytes(3)  # array length
            + to_bytes(10)
            + to_bytes(20)
            + to_bytes(30)
        )

        parameters, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), None, None)
        )

        self.assertEqual(parameters, [[10, 20, 30]])
        self.assertEqual(len(fields), 1)
        label, fv = fields[0].label, fields[0].value
        formatted = fv.text()
        self.assertEqual(label, "Values")
        self.assertEqual(formatted, "10\n20\n30")
        self.assertEqual(fv.tokens, [None] * 3)
        self.assertEqual(fv.token_addresses, [None] * 3)

    # --- constant (non-calldata) value fields ---

    def test_from_proto_const_value_path(self):
        # A `const_value` path decodes to the literal string — a value source
        # that is not walked from calldata.
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(const_value="kmgcEURC"),
            label="Share ticker",
            formatter=FT.FORMATTER_RAW,
        )
        field = FieldDefinition.from_proto(info)
        self.assertEqual(field.path, "kmgcEURC")
        self.assertIsInstance(field.get_formatter(), RawFormatter)

    def test_const_value_end_to_end(self):
        # A field bound to a constant renders the literal as-is, without touching
        # calldata (empty params, empty calldata).
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            provider_name=None,
            intent="Test",
            parameter_definitions=[],
            field_definitions=[
                FieldDefinition("kmgcEURC", "Share ticker", RawFormatter)
            ],
        )

        parameters, fields = await_result(
            display_format.parse_calldata(memoryview(b""), None, None)
        )

        self.assertEqual(parameters, [])
        self.assertEqual(len(fields), 1)
        label, fv = fields[0].label, fields[0].value
        formatted = fv.text()
        self.assertEqual(label, "Share ticker")
        self.assertEqual(formatted, "kmgcEURC")
        self.assertIsNone(fv.tokens[0])
        self.assertIsNone(fv.token_addresses[0])

    # --- conditional visibility (`ifNotIn` / `mustMatch`) ---

    def test_visibility_to_bytes(self):
        # numbers (incl. bool, negatives) as the 32-byte ABI word
        self.assertEqual(_to_bytes(0), b"\x00" * 32)
        self.assertEqual(_to_bytes(True), b"\x00" * 31 + b"\x01")
        self.assertEqual(_to_bytes(-1), b"\xff" * 32)
        # bytes as-is, strings as UTF-8
        self.assertEqual(_to_bytes(b"\xab" * 20), b"\xab" * 20)
        self.assertEqual(_to_bytes("hi"), b"hi")
        # no defined byte form
        for value in (None, [0]):
            with self.assertRaises(InvalidFormatDefinition):
                _to_bytes(value)

    def test_visibility_if_not_in(self):
        field = FieldDefinition((0,), "Expiry", RawFormatter, if_not_in=[to_bytes(0)])
        self.assertTrue(field.is_hidden(0))
        self.assertFalse(field.is_hidden(5))
        # no rule: always shown
        self.assertFalse(FieldDefinition((0,), "X", RawFormatter).is_hidden(0))

    def test_visibility_must_match(self):
        field = FieldDefinition((0,), "Token", RawFormatter, must_match=[b"\x22" * 20])
        self.assertTrue(field.is_hidden(b"\x22" * 20))
        with self.assertRaises(MustMatchViolation):
            field.is_hidden(b"\x33" * 20)
        # must abort signing, never degrade to blind signing
        self.assertFalse(issubclass(MustMatchViolation, ClearSigningFailed))

    def test_from_proto_visibility(self):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Fee",
            formatter=FT.FORMATTER_RAW,
            if_not_in=[to_bytes(0)],
        )
        self.assertTrue(FieldDefinition.from_proto(info).is_hidden(0))

        # a rule on a constant path is refused
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(const_value="kmgcEURC"),
            label="Share ticker",
            formatter=FT.FORMATTER_RAW,
            if_not_in=[b"kmgcEURC"],
        )
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

    def test_visibility_end_to_end(self):
        # f(uint256 fee, uint256 amount): "Fee" hidden when 0, "Amount" must be 7
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            provider_name=None,
            intent="Test",
            parameter_definitions=[Atomic(parse_uint256), Atomic(parse_uint256)],
            field_definitions=[
                FieldDefinition((0,), "Fee", RawFormatter, if_not_in=[to_bytes(0)]),
                FieldDefinition((1,), "Amount", RawFormatter, must_match=[to_bytes(7)]),
            ],
        )

        def labels(fee: int, amount: int) -> list[str]:
            calldata = memoryview(to_bytes(fee) + to_bytes(amount))
            _, fields = await_result(
                display_format.parse_calldata(calldata, None, None)
            )
            return [field.label for field in fields]

        self.assertEqual(labels(3, 7), ["Fee"])
        self.assertEqual(labels(0, 7), [])
        with self.assertRaises(MustMatchViolation):
            labels(3, 8)

    # --- path byte-slices (`token.[-20:]` etc.) ---

    def test_from_proto_path_slice(self):
        # The optional terminal slice decodes into a trailing step tuple.
        def decoded(**kwargs):
            info = EthereumERC7730FieldInfo(
                path=EthereumERC7730Path(**kwargs),
                label="Field",
                formatter=FT.FORMATTER_RAW,
            )
            return FieldDefinition.from_proto(info).path

        self.assertEqual(decoded(path=[0]), (0,))
        # token.[-20:]
        self.assertEqual(decoded(path=[0], slice_start=-20), (0, (-20,)))
        # params.path.[0:20]
        self.assertEqual(
            decoded(path=[1, 0], slice_start=0, slice_end=20), (1, 0, (0, 20))
        )
        # takerTraits.[:1] - start defaults to 0
        self.assertEqual(decoded(path=[2], slice_end=1), (2, (0, 1)))

    def test_packed_address_slice_end_to_end(self):
        # The 1inch `Address` pattern: a uint256 whose low 20 bytes are an
        # address and whose high bits carry flags. The parameter parses as a
        # plain uint256 (faithful to the ABI); the field's `[-20:]` slice
        # views the value as its EVM word and clips the flags (_word_bytes).
        # The second parameter is the `goodUntil.[-4:]` shape: a date packed
        # into the low bytes of a bytes32.
        class _Defs:
            network = make_eth_network()

        addr_hex = "d8da6bf26964af9d7eed9e03e53415d37aa96045"
        flags = (1 << 255) | (1 << 160)
        packed_address = flags | int.from_bytes(bytes.fromhex(addr_hex), "big")

        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            provider_name=None,
            intent="Test",
            parameter_definitions=[
                Atomic(parse_uint256),  # packed address
                Atomic(parse_bytes32),  # packed date
            ],
            field_definitions=[
                FieldDefinition((0, (-20,)), "Beneficiary", AddressNameFormatter),
                FieldDefinition((1, (-4,)), "Expires", DateFormatter),
            ],
        )

        calldata = to_bytes(packed_address) + to_bytes(1616051824)
        parameters, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), None, _Defs())
        )

        # the parsed parameter keeps the full packed value
        self.assertEqual(parameters[0], packed_address)

        label, formatted = _row(fields[0])
        self.assertEqual(label, "Beneficiary")
        self.assertEqual(formatted.lower(), "0x" + addr_hex)

        label, formatted = _row(fields[1])
        self.assertEqual(label, "Expires")
        self.assertEqual(formatted, "2021-03-18 07:17:04")

    def test_slice_of_negative_int_rejected(self):
        # Byte-slicing a signed value has no defined meaning.
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            provider_name=None,
            intent="Test",
            parameter_definitions=[Atomic(parse_int160)],
            field_definitions=[FieldDefinition((0, (-20,)), "Field", RawFormatter)],
        )
        minus_one = ((1 << 256) - 1).to_bytes(32, "big")
        with self.assertRaises(InvalidFormatDefinition):
            await_result(
                display_format.parse_calldata(memoryview(minus_one), None, None)
            )

    def test_walk_slice_range(self):
        data = b"\x01\x02\x03\x04"
        for step, expected in (
            ((0,), data),
            ((-4,), data),
            ((1,), data[1:]),
            ((-2,), data[2:]),
            ((0, 4), data),
            ((1, 3), data[1:3]),
            ((-3, -1), data[1:3]),
            ((0, -1), data[:3]),
            # empty, but within range
            ((4,), b""),
            ((2, 2), b""),
        ):
            self.assertEqual(_walk([data], (0, step)), expected)
            # arrays are sliced the same way
            self.assertEqual(_walk([list(data)], (0, step)), list(expected))

        for step in (
            (5,),  # start past the end
            (-5,),  # start before the beginning
            (0, 5),  # end past the end
            (0, -5),  # end before the beginning
            (3, 1),  # start after end
            (-1, -2),
        ):
            for value in (data, list(data)):
                with self.assertRaises(InvalidFormatDefinition):
                    _walk([value], (0, step))

        # integers are sliced as 32-byte words
        self.assertEqual(_walk([1], (0, (-32,))), to_bytes(1))
        with self.assertRaises(InvalidFormatDefinition):
            _walk([1], (0, (-33,)))

    # --- tokenAmount with a constant (literal) token address ---

    def test_from_proto_token_amount_constant_token(self):
        # Regression test for `from_proto`
        # Might use a .proto binary blob in future.
        token_addr = bytes.fromhex("ae7ab96520de3a18e5e111b5eaab095312d7fe84")  # stETH
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Amount",
            formatter=FT.FORMATTER_TOKEN_AMOUNT,
            const_token_address=token_addr,
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, TokenAmountFormatter)
        self.assertEqual(fmt.token.const, token_addr)
        self.assertIsNone(fmt.token.path)

        # `tokenPath` and `token` are mutually exclusive
        info.token_path = EthereumERC7730Path(path=[1])
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

    def test_path_or_const(self):
        # exactly one of the two is set
        with self.assertRaises(InvalidFormatDefinition):
            PathOrConst()
        with self.assertRaises(InvalidFormatDefinition):
            PathOrConst(path=(0,), const=b"\x01")

        # a constant never walks
        self.assertEqual(PathOrConst(const=5).resolve(None), 5)
        self.assertEqual(PathOrConst(path=(0,)).resolve({(0,): 7}.get), 7)
        # a path resolving to nothing does not fall back to a default
        with self.assertRaises(InvalidFormatDefinition):
            PathOrConst(path=(0,)).resolve({}.get)

    def test_token_amount_constant_token_format(self):
        # The token is resolved from `defs` by the constant address, without
        # touching the calldata - so `path_walker` is never called (passed None).
        token_addr = bytes.fromhex("ae7ab96520de3a18e5e111b5eaab095312d7fe84")  # stETH

        class _Defs:
            network = make_eth_network()

            def get_token(self, address):
                return make_eth_token(symbol="stETH", decimals=18, address=address)

        fmt = TokenAmountFormatter(token=PathOrConst(const=token_addr))
        fv = await_result(fmt.format(2 * 10**18, None, _Defs(), None))
        formatted = fv.text()
        self.assertEqual(fv.token_addresses[0], token_addr)
        self.assertEqual(fv.tokens[0].symbol, "stETH")
        self.assertIn("stETH", formatted)
        self.assertIn("2", formatted)

    # --- tokenAmount without a token (neither tokenPath nor token) ---

    ZERO_ADDRESS = b"\x00" * 20
    NATIVE_SENTINEL = b"\xee" * 20

    @staticmethod
    def _eth_defs():
        class _Defs:
            network = make_eth_network(symbol="ETH")

            def get_token(self, address):
                raise AssertionError("a tokenless amount must not look up a token")

        return _Defs()

    def test_from_proto_token_amount_without_token(self):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Minimum to Receive",
            formatter=FT.FORMATTER_TOKEN_AMOUNT,
            native_currency_address=[self.ZERO_ADDRESS, self.NATIVE_SENTINEL],
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, TokenAmountFormatter)
        self.assertIsNone(fmt.token)

    def test_token_amount_without_token_is_unknown(self):
        # Rendered as the raw integer with the unknown-token ticker, and no
        # token address, so the confirm screen cannot claim a token contract.
        fmt = TokenAmountFormatter()
        fv = await_result(fmt.format(995 * 10**15, None, self._eth_defs(), None))
        formatted = fv.text()
        self.assertEqual(formatted, "995,000,000,000,000,000 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertIsNone(fv.token_addresses[0])

    def test_token_amount_without_token_is_never_native(self):
        # Even when the descriptor lists the zero address as native currency,
        # a missing token must not be rendered as ETH.
        fmt = TokenAmountFormatter(
            native_currency_address=[self.ZERO_ADDRESS, self.NATIVE_SENTINEL]
        )
        fv = await_result(fmt.format(995 * 10**15, None, self._eth_defs(), None))
        formatted = fv.text()
        self.assertEqual(formatted, "995,000,000,000,000,000 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertIsNone(fv.token_addresses[0])

    def test_token_amount_threshold_message_has_symbol(self):
        # the symbol of the currency follows the threshold message
        token = make_eth_token(symbol="TST", decimals=6, address=b"\x01" * 20)

        class _Defs:
            network = make_eth_network(symbol="ETH")

            def get_token(self, address):
                return token if address == token.address else UNKNOWN_TOKEN

        def threshold_text(token_address):
            fmt = TokenAmountFormatter(
                token=PathOrConst(const=token_address),
                native_currency_address=[self.NATIVE_SENTINEL],
                threshold=1000,
                threshold_message="Unlimited",
            )
            fv = await_result(fmt.format(1000, None, _Defs(), lambda _p: None))
            return fv.text()

        # a known token: its symbol
        self.assertEqual(threshold_text(token.address), "Unlimited TST")
        # the native currency: the symbol of the network
        self.assertEqual(threshold_text(self.NATIVE_SENTINEL), "Unlimited ETH")

        # an unknown token: no symbol
        fmt = TokenAmountFormatter(threshold=1000, threshold_message="Unlimited")
        fv = await_result(fmt.format(1000, None, self._eth_defs(), None))
        self.assertEqual(fv.text(), "Unlimited")

    def test_token_amount_without_token_threshold(self):
        # `threshold` is compared against the raw amount, independent of
        # decimals: above it the message is shown, below it the raw value.
        fmt = TokenAmountFormatter(threshold=1000, threshold_message="Unlimited")
        fv = await_result(fmt.format(1000, None, self._eth_defs(), None))
        formatted = fv.values[0]
        self.assertIsInstance(formatted, AboveThreshold)
        self.assertEqual(formatted.message, "Unlimited")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertIsNone(fv.token_addresses[0])

        fv = await_result(fmt.format(999, None, self._eth_defs(), None))
        formatted = fv.text()
        self.assertEqual(formatted, "999 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertIsNone(fv.token_addresses[0])

    def test_token_amount_without_token_multi_value(self):
        fmt = TokenAmountFormatter()
        fv = await_result(
            _format_field_value(fmt, [1, 2], None, self._eth_defs(), None)
        )
        formatted = fv.text()
        self.assertEqual(formatted, "1 Wei UNKN\n2 Wei UNKN")
        self.assertEqual(fv.tokens, [UNKNOWN_TOKEN] * 2)
        self.assertEqual(fv.token_addresses, [None] * 2)

    def test_token_amount_explicit_zero_token_is_native(self):
        # An explicit `token: 0x000...` listed in nativeCurrencyAddress is a
        # legitimate way to denote the native currency.
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.ZERO_ADDRESS),
            native_currency_address=[self.ZERO_ADDRESS, self.NATIVE_SENTINEL],
        )
        fv = await_result(fmt.format(2 * 10**18, None, self._eth_defs(), None))
        formatted = fv.text()
        self.assertEqual(formatted, "2 ETH")
        self.assertIsNone(fv.tokens[0])
        self.assertIsNone(fv.token_addresses[0])

    # --- `calldata` fields (nested invocations) ---

    TRANSFER_SIG = b"\xa9\x05\x9c\xbb"
    RECIPIENT = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
    # stETH: not in KNOWN_ADDRESSES, so the provider / callee is displayed as
    # its checksummed address.
    CALLEE = bytes.fromhex("ae7ab96520de3a18e5e111b5eaab095312d7fe84")
    CALLEE_STR = "0xae7ab96520DE3A18E5e111B5EaAb095312D7fE84"

    @staticmethod
    def _msg(**kwargs: "Any") -> "EthereumSignTxEIP1559":
        return make_msg(**kwargs)

    @staticmethod
    def _defs():
        class _Defs:
            network = make_eth_network()

            def __init__(self):
                self.token_requests = []

            def get_token(self, address):
                self.token_requests.append(bytes(address))
                return make_eth_token(symbol="TST", decimals=6, address=address)

        return _Defs()

    def _transfer_blob(self):
        # ERC-20 transfer(RECIPIENT, 2 TST), selector included
        return self.TRANSFER_SIG + b"\x00" * 12 + self.RECIPIENT + to_bytes(2_000_000)

    def _outer_format(self, formatter):
        # wrapper(address callee, bytes data) with `data` displayed by `formatter`
        return DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Atomic(parse_address),  # callee
                DynamicLeaf(parse_bytes),  # data
            ],
            field_definitions=[FieldDefinition((1,), "Wrapped call", formatter)],
        )

    def _outer_calldata(self, blob, callee=None):
        return (
            b"\x00" * 12
            + (callee or self.CALLEE)  # left-pad the address to a 32-byte word
            + to_bytes(64)  # pointer to `data`
            + to_bytes(len(blob))
            + blob
        )

    def _expand(self, blob, formatter=None, callee=None, **parse_kwargs):
        """Run the full nested-call pipeline and return the display rows.

        Wraps `blob` (the embedded subcall's calldata) into a
        `wrapper(callee, data)` outer transaction, parses it with the outer
        display format whose one field is a calldata `formatter` (default:
        plain `CalldataFormatter` reading the callee from parameter 0), and
        returns only that expansion's rows - i.e. exactly what the subcall
        contributes to the confirm screen."""
        display_format = self._outer_format(
            formatter or CalldataFormatter(callee=PathOrConst(path=(0,)))
        )
        _, fields = await_result(
            display_format.parse_calldata(
                memoryview(self._outer_calldata(blob, callee)),
                self._msg(),
                self._defs(),
                **parse_kwargs,
            )
        )
        return fields

    def _assert_raw_fallback(self, fields, blob, callee_str=None):
        # the fallback is two rows: the callee, then the raw hex blob
        callee_str = callee_str or self.CALLEE_STR
        self.assertEqual(len(fields), 2)
        self.assertEqual(_row(fields[0]), ("Subcall to", callee_str))
        self.assertEqual(_row(fields[1]), ("Wrapped call", blob.hex()))
        for field in fields:
            self.assertIsNone(field.value.tokens[0])
            self.assertIsNone(field.value.token_addresses[0])

    def test_from_proto_calldata_formatter(self):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[1]),
            label="Wrapped call",
            formatter=FT.FORMATTER_CALLDATA,
            callee_path=EthereumERC7730Path(path=[0]),
            selector=self.TRANSFER_SIG,
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, CalldataFormatter)
        self.assertEqual(fmt.callee.path, (0,))
        self.assertEqual(fmt.selector.const, self.TRANSFER_SIG)

        # callee_path is mandatory
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[1]),
            label="Wrapped call",
            formatter=FT.FORMATTER_CALLDATA,
        )
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

        # a selector must be exactly 4 bytes
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[1]),
            label="Wrapped call",
            formatter=FT.FORMATTER_CALLDATA,
            callee_path=EthereumERC7730Path(path=[0]),
            selector=b"\xa9\x05",
        )
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

    def test_from_proto_calldata_params(self):
        spender = b"\x55" * 20
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[1]),
            label="Wrapped call",
            formatter=FT.FORMATTER_CALLDATA,
            const_callee=self.CALLEE,
            selector_path=EthereumERC7730Path(path=[2]),
            const_amount=(10**18).to_bytes(9, "big"),
            spender_path=EthereumERC7730Path(container_path=ContainerPath.From),
            chain_id_path=EthereumERC7730Path(path=[3]),
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, CalldataFormatter)
        self.assertIsNone(fmt.callee.path)
        self.assertEqual(fmt.callee.const, self.CALLEE)
        self.assertEqual(fmt.selector.path, (2,))
        self.assertIsNone(fmt.selector.const)
        self.assertIsNone(fmt.amount.path)
        self.assertEqual(fmt.amount.const, 10**18)
        self.assertEqual(fmt.spender.path, ContainerPath.From)
        self.assertIsNone(fmt.spender.const)
        self.assertEqual(fmt.chain_id.path, (3,))

        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[1]),
            label="Wrapped call",
            formatter=FT.FORMATTER_CALLDATA,
            callee_path=EthereumERC7730Path(path=[0]),
            amount_path=EthereumERC7730Path(container_path=ContainerPath.Value),
            const_spender=spender,
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertEqual(fmt.callee.path, (0,))
        self.assertEqual(fmt.amount.path, ContainerPath.Value)
        self.assertIsNone(fmt.amount.const)
        self.assertEqual(fmt.spender.const, spender)

    def test_from_proto_calldata_params_rejected(self):
        path = EthereumERC7730Path(path=[0])
        bad = [
            # `<param>Path` and `<param>` are mutually exclusive
            {"callee_path": path, "const_callee": self.CALLEE},
            {"selector_path": path, "selector": self.TRANSFER_SIG},
            {"amount_path": path, "const_amount": b"\x01"},
            {"spender_path": path, "const_spender": self.RECIPIENT},
            {"chain_id_path": path, "const_chain_id": 137},
            # constants of the wrong size
            {"const_callee": self.CALLEE[:19]},
            {"const_spender": self.RECIPIENT + b"\x00"},
            {"const_amount": b"\x01" * 33},
        ]
        for params in bad:
            if "callee_path" not in params and "const_callee" not in params:
                params["callee_path"] = path
            info = EthereumERC7730FieldInfo(
                path=EthereumERC7730Path(path=[1]),
                label="Wrapped call",
                formatter=FT.FORMATTER_CALLDATA,
                **params,
            )
            with self.assertRaises(InvalidFormatDefinition):
                FieldDefinition.from_proto(info)

    def test_calldata_nested_transfer(self):
        # End to end: the embedded blob is an ERC-20 transfer, resolved against
        # the built-in TRANSFER format - offline, no definition requests. The
        # inner token must resolve via the *callee* (`@.to` override), not the
        # outer transaction's `to`.
        blob = self._transfer_blob()
        display_format = self._outer_format(
            CalldataFormatter(callee=PathOrConst(path=(0,)))
        )
        defs = self._defs()

        _, fields = await_result(
            display_format.parse_calldata(
                memoryview(self._outer_calldata(blob)), self._msg(), defs
            )
        )

        self.assertEqual(len(fields), 4)
        # built-in TRANSFER has no provider_name -> KNOWN_ADDRESSES fallback
        self.assertEqual(_row(fields[0]), ("(Subcall) Provider", self.CALLEE_STR))
        self.assertEqual(_row(fields[1]), ("(Subcall) Intent", "Send"))
        label, formatted = _row(fields[2])
        self.assertEqual(label, "(Subcall) To")
        self.assertEqual(formatted.lower(), "0x" + self.RECIPIENT.hex())
        label, fv = fields[3].label, fields[3].value
        formatted = fv.text()
        self.assertEqual(label, "(Subcall) Amount")
        self.assertEqual(formatted, "2 TST")
        self.assertEqual(fv.tokens[0].symbol, "TST")
        self.assertEqual(fv.token_addresses[0], self.CALLEE)
        # the token was looked up by the callee address (`@.to` override)
        self.assertEqual(defs.token_requests, [self.CALLEE])

    def test_calldata_selector_param(self):
        # An explicit selector means the blob is args-only (per ERC-7730).
        blob = self._transfer_blob()[4:]  # strip the selector
        fields = self._expand(
            blob,
            CalldataFormatter(
                callee=PathOrConst(path=(0,)),
                selector=PathOrConst(const=self.TRANSFER_SIG),
            ),
        )

        self.assertEqual(len(fields), 4)
        self.assertEqual(_row(fields[1]), ("(Subcall) Intent", "Send"))

    def test_calldata_scalars_descriptor(self):
        # A richer inner call: the debug-only "Trezor Test Scalars" built-in
        # (7e577e01, bound to chain 1 / 0xdd..dd) exercises the address, native
        # amount, raw, unit and date formatters through the nested path.
        test_callee = b"\xdd" * 20
        note = b"hi"
        payload = b"\x01\x02"
        blob = (
            b"\x7e\x57\x7e\x01"
            + b"\x00" * 12
            + self.RECIPIENT  # recipient
            + to_bytes(10**18)  # nativeAmount: 1 FAKE
            + to_bytes(123456789)  # rawInt
            + to_bytes(12345)  # unitValue: 123.45 UNIT
            + to_bytes(1616051824)  # timestamp
            + b"\xab" * 32  # hashBytes32
            + to_bytes(1)  # flagBool
            + to_bytes(42)  # sizedUint
            + to_bytes(320)  # pointer to note
            + to_bytes(384)  # pointer to payload
            + to_bytes(len(note))
            + note
            + b"\x00" * (32 - len(note))
            + to_bytes(len(payload))
            + payload
        )

        fields = self._expand(blob, callee=test_callee)

        expected = [
            ("(Subcall) Provider", "Trezor Test. DO NOT USE"),
            ("(Subcall) Intent", "Trezor Test Scalars. DO NOT USE"),
            ("(Subcall) Recipient", None),  # checksummed, checked below
            ("(Subcall) Native Amount", "1 FAKE"),
            ("(Subcall) Raw Integer", "123456789"),
            ("(Subcall) Unit Value", "123.45 UNIT"),
            ("(Subcall) Date", "2021-03-18 07:17:04"),
            ("(Subcall) Raw Bytes32", "ab" * 32),
            ("(Subcall) Raw Bool", "True"),
            ("(Subcall) Raw Uint160", "42"),
            ("(Subcall) Raw String", "hi"),
            ("(Subcall) Raw Bytes", "0102"),
        ]
        self.assertEqual(len(fields), len(expected))
        for (label, value), got in zip(expected, fields):
            self.assertEqual(got.label, label)
            if value is not None:
                self.assertEqual(got.value.text(), value)
        recipient_value = fields[2].value.text()
        self.assertEqual(recipient_value.lower(), "0x" + self.RECIPIENT.hex())

    def test_calldata_no_inner_format_raw_fallback(self):
        # No built-in matches and definition requests are unsupported -> the
        # "easy case": the callee row plus the raw hex of the whole blob.
        blob = b"\xde\xad\xbe\xef" + to_bytes(5)
        fields = self._expand(blob)
        self._assert_raw_fallback(fields, blob)

    def test_calldata_short_blob_raw_fallback(self):
        # A blob too short to carry a selector cannot be looked up.
        blob = b"\xa9\x05"
        fields = self._expand(blob)
        self._assert_raw_fallback(fields, blob)

    def test_calldata_depth_capped_at_one(self):
        # Two levels end to end: the outer call embeds a call to a "middle"
        # format that itself contains a calldata field. The innermost blob is
        # a transfer that a lookup *would* resolve (TRANSFER is available),
        # but the depth cap renders it as callee + raw hex instead.
        from apps.ethereum.clear_signing_definitions import TRANSFER_DISPLAY_FORMAT

        innermost_callee = b"\x99" * 20  # not in KNOWN_ADDRESSES
        innermost_blob = self._transfer_blob()
        middle_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x12\x34\x56\x78",
            intent="Middle",
            parameter_definitions=[
                Atomic(parse_address),  # callee
                DynamicLeaf(parse_bytes),  # data
            ],
            field_definitions=[
                FieldDefinition(
                    (1,), "Inner call", CalldataFormatter(callee=PathOrConst(path=(0,)))
                )
            ],
        )
        middle_blob = b"\x12\x34\x56\x78" + self._outer_calldata(
            innermost_blob, callee=innermost_callee
        )

        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter(
            [middle_format, TRANSFER_DISPLAY_FORMAT]
        )
        try:
            fields = self._expand(middle_blob)
        finally:
            clear_signing_definitions.all_display_formats = original

        self.assertEqual(len(fields), 4)
        self.assertEqual(_row(fields[0]), ("(Subcall) Provider", self.CALLEE_STR))
        self.assertEqual(_row(fields[1]), ("(Subcall) Intent", "Middle"))
        # the middle format's calldata field degraded to callee + raw hex
        label, formatted = _row(fields[2])
        self.assertEqual(label, "(Subcall) Subcall to")
        self.assertEqual(formatted.lower(), "0x" + innermost_callee.hex())
        self.assertEqual(
            _row(fields[3]),
            ("(Subcall) Inner call", innermost_blob.hex()),
        )
        # the transfer was never resolved: no third-level formatting happened
        self.assertFalse(any("Send" == f.value.text() for f in fields))

    def test_calldata_invalid_values_rejected(self):
        msg, defs = self._msg(), self._defs()
        blob = self._transfer_blob()

        cases = [
            # field path does not resolve to bytes blob(s)
            {(0,): 5, (1,): self.CALLEE},
            {(0,): [blob, 5], (1,): self.CALLEE},  # non-bytes array element
            # callee is not a 20-byte address
            {(0,): blob, (1,): 5},
            {(0,): blob, (1,): b"\x00\x01"},
            # a callee array must match the subcall array's length
            {(0,): [blob, blob], (1,): [self.CALLEE]},
            # a single blob takes a single callee, not an array
            {(0,): blob, (1,): [self.CALLEE]},
        ]
        for values in cases:
            values[ContainerPath.ChainId] = 1
            fmt = CalldataFormatter(callee=PathOrConst(path=(1,)))
            fd = FieldDefinition((0,), "Wrapped call", fmt)
            with self.assertRaises(InvalidFormatDefinition):
                await_result(
                    _expand_calldata_field(
                        fd, fmt, lambda path: values[path], msg, defs, False
                    )
                )

    def test_calldata_container_paths_in_nested_parse(self):
        # `@.to` resolves to the override; `@.from` and `@.value` are
        # unresolvable in a subcall.
        def format_for(path):
            return DisplayFormat(
                binding_context=None,
                func_sig=b"\x00\x00\x00\x00",
                intent="Test",
                parameter_definitions=[],
                field_definitions=[FieldDefinition(path, "Field", RawFormatter)],
            )

        container = EmbeddedContainer(to=self.CALLEE, chain_id=1)
        _, fields = await_result(
            format_for(ContainerPath.To).parse_calldata(
                memoryview(b""), self._msg(), self._defs(), container
            )
        )
        self.assertEqual(fields[0].value.text(), self.CALLEE.hex())

        for path in (ContainerPath.From, ContainerPath.Value):
            with self.assertRaises(InvalidFormatDefinition):
                await_result(
                    format_for(path).parse_calldata(
                        memoryview(b""), self._msg(), self._defs(), container
                    )
                )

    def _parse_from_field(self, address_n, formatter):
        """Rows of a display format whose only field shows `@.from`."""
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[],
            field_definitions=[
                FieldDefinition(ContainerPath.From, "Sender", formatter)
            ],
        )
        _, fields = await_result(
            display_format.parse_calldata(
                memoryview(b""), self._msg(address_n=address_n), self._defs()
            )
        )
        return [_row(field) for field in fields]

    def test_container_from_standard_path(self):
        # `@.from` is shown as the account label
        self.assertEqual(
            self._parse_from_field([H_(44), H_(60), H_(0), 0, 1], AddressNameFormatter),
            [("Sender", "ETH #2")],
        )

    def test_container_from_non_standard_path(self):
        # No account label (possible with safety checks disabled): the path is
        # shown, the field must not be skipped as empty.
        for address_n, expected in (
            ([H_(44), H_(60), H_(5), 0, 7, 1], "m/44'/60'/5'/0/7/1"),
            # account out of range
            ([H_(44), H_(60), H_(101), 0, 0], "m/44'/60'/101'/0/0"),
        ):
            for formatter in (AddressNameFormatter, RawFormatter):
                self.assertEqual(
                    self._parse_from_field(address_n, formatter),
                    [("Sender", expected)],
                )

    def test_container_from_too_short_path(self):
        # neither a label nor a path to show: not clear-signable
        for address_n in ([], [H_(44)]):
            with self.assertRaises(InvalidFormatDefinition):
                self._parse_from_field(address_n, AddressNameFormatter)

    def test_unresolved_value_not_skipped(self):
        # Only an empty text is skipped, a value formatted as None is an error.
        class NoneFormatter(RawFormatter):
            async def format(self, value, msg, defs, path_walker):
                return FormattedValue(None)

        with self.assertRaises(InvalidFormatDefinition):
            self._parse_from_field([H_(44), H_(60), H_(0), 0, 0], NoneFormatter)

    def test_calldata_inner_failure_degrades_to_raw(self):
        # An inner display format exists but cannot be rendered (it references
        # `@.value`, unresolvable in a subcall) -> the subcall degrades to the
        # callee + raw hex rows instead of failing the outer transaction.
        blob = b"\x12\x34\x56\x78" + to_bytes(1)
        inner_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x12\x34\x56\x78",
            intent="Inner",
            parameter_definitions=[Atomic(parse_uint256)],
            field_definitions=[
                FieldDefinition(ContainerPath.Value, "Amount", RawFormatter)
            ],
        )

        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter([inner_format])
        try:
            fields = self._expand(blob)
        finally:
            clear_signing_definitions.all_display_formats = original

        self._assert_raw_fallback(fields, blob)

    def test_calldata_inner_token_amount_without_token(self):
        # A tokenless amount inside a subcall renders as an unknown token (no
        # token address) instead of degrading the subcall to raw hex.
        blob = b"\x12\x34\x56\x78" + to_bytes(995)
        inner_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x12\x34\x56\x78",
            intent="Inner",
            parameter_definitions=[Atomic(parse_uint256)],
            field_definitions=[
                FieldDefinition((0,), "Minimum to Receive", TokenAmountFormatter())
            ],
        )

        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter([inner_format])
        try:
            fields = self._expand(blob)
        finally:
            clear_signing_definitions.all_display_formats = original

        self.assertEqual(len(fields), 3)
        label, fv = fields[2].label, fields[2].value
        formatted = fv.text()
        self.assertEqual(label, "(Subcall) Minimum to Receive")
        self.assertEqual(formatted, "995 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertIsNone(fv.token_addresses[0])

    # --- `calldata` params: the embedded call's container values ---

    INNER_SIG = b"\x12\x34\x56\x78"
    SPENDER = bytes.fromhex("5555555555555555555555555555555555555555")
    POLYGON = 137  # a built-in network
    UNKNOWN_CHAIN_ID = 7777777777  # no built-in network

    def _expand_params(
        self,
        formatter,
        formats,
        blob=b"",
        amount=0,
        spender=b"\x00" * 20,
        selector=b"\x00" * 4,
        chain_id=1,
    ):
        """Like `_expand`, with the outer call
        `wrapper(address callee, uint256 amount, address spender,
        bytes4 selector, uint256 chainId, bytes data)` - so the `calldata`
        params have parameters (0,)..(4,) to point at - and the built-in
        display formats replaced by `formats`."""
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Atomic(parse_address),
                Atomic(parse_uint256),
                Atomic(parse_address),
                Atomic(parse_bytes4),
                Atomic(parse_uint256),
                DynamicLeaf(parse_bytes),
            ],
            field_definitions=[FieldDefinition((5,), "Wrapped call", formatter)],
        )
        calldata = (
            b"\x00" * 12
            + self.CALLEE
            + to_bytes(amount)
            + b"\x00" * 12
            + spender
            + selector
            + b"\x00" * 28
            + to_bytes(chain_id)
            + to_bytes(6 * 32)  # pointer to `data`
            + to_bytes(len(blob))
            + blob
            + b"\x00" * (-len(blob) % 32)
        )
        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter(formats)
        try:
            _, fields = await_result(
                display_format.parse_calldata(
                    memoryview(calldata), self._msg(), self._defs()
                )
            )
        finally:
            clear_signing_definitions.all_display_formats = original
        return fields

    def _container_format(self):
        """An args-only inner format displaying its call's container values."""
        return DisplayFormat(
            binding_context=None,
            func_sig=self.INNER_SIG,
            intent="Inner",
            parameter_definitions=[],
            field_definitions=[
                FieldDefinition(ContainerPath.To, "To", RawFormatter),
                FieldDefinition(ContainerPath.From, "From", AddressNameFormatter()),
                FieldDefinition(ContainerPath.Value, "Value", AmountFormatter),
                FieldDefinition(ContainerPath.ChainId, "Chain", RawFormatter),
            ],
        )

    def _assert_container_rows(self, fields):
        self.assertEqual(len(fields), 6)
        self.assertEqual(_row(fields[0]), ("(Subcall) Provider", self.CALLEE_STR))
        self.assertEqual(_row(fields[1]), ("(Subcall) Intent", "Inner"))
        self.assertEqual(_row(fields[2]), ("(Subcall) To", self.CALLEE.hex()))
        label, formatted = _row(fields[3])
        self.assertEqual(label, "(Subcall) From")
        self.assertEqual(formatted.lower(), "0x" + self.SPENDER.hex())
        self.assertEqual(_row(fields[4]), ("(Subcall) Value", "1 FAKE"))
        self.assertEqual(_row(fields[5]), ("(Subcall) Chain", "1"))

    def test_calldata_params_from_paths(self):
        # callee, amount, spender and selector walked from the outer call set
        # the inner `@.to`, `@.value`, `@.from`; the chain defaults to the
        # outer one (and gets no row of its own).
        fmt = CalldataFormatter(
            callee=PathOrConst(path=(0,)),
            amount=PathOrConst(path=(1,)),
            spender=PathOrConst(path=(2,)),
            selector=PathOrConst(path=(3,)),
        )
        fields = self._expand_params(
            fmt,
            [self._container_format()],
            amount=10**18,
            spender=self.SPENDER,
            selector=self.INNER_SIG,
        )
        self._assert_container_rows(fields)

    def test_calldata_params_constant(self):
        # the same from constants; the outer call's values are ignored
        fmt = CalldataFormatter(
            callee=PathOrConst(const=self.CALLEE),
            amount=PathOrConst(const=10**18),
            spender=PathOrConst(const=self.SPENDER),
            selector=PathOrConst(const=self.INNER_SIG),
            chain_id=PathOrConst(const=1),
        )
        fields = self._expand_params(
            fmt, [self._container_format()], amount=5, selector=b"\xff" * 4
        )
        self._assert_container_rows(fields)

    def test_calldata_params_amount_from_outer_value(self):
        # `amountPath: @.value` forwards the transaction's value
        fmt = CalldataFormatter(
            callee=PathOrConst(path=(0,)),
            amount=PathOrConst(path=ContainerPath.Value),
            spender=PathOrConst(const=self.SPENDER),
            selector=PathOrConst(const=self.INNER_SIG),
        )
        display_format = self._outer_format(fmt)
        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter(
            [self._container_format()]
        )
        try:
            _, fields = await_result(
                display_format.parse_calldata(
                    memoryview(self._outer_calldata(b"")),
                    self._msg(value=(10**18).to_bytes(8, "big")),
                    self._defs(),
                )
            )
        finally:
            clear_signing_definitions.all_display_formats = original
        self._assert_container_rows(fields)

    def _token_on_chain_format(self, chain_id):
        """An args-only inner format bound to CALLEE on `chain_id`, showing
        its `@.chainId` and a tokenless amount."""
        return DisplayFormat(
            binding_context=BindingContext([(chain_id, self.CALLEE)]),
            func_sig=self.INNER_SIG,
            intent="Inner",
            parameter_definitions=[Atomic(parse_uint256)],
            field_definitions=[
                FieldDefinition(ContainerPath.ChainId, "Chain", RawFormatter),
                FieldDefinition((0,), "Amount", TokenAmountFormatter()),
            ],
        )

    def test_calldata_other_chain(self):
        # The inner display format is looked up on the subcall's chain, its
        # fields formatted with that chain's definitions; a row names the
        # chain, and unknown tokens are tagged with it.
        fmt = CalldataFormatter(
            callee=PathOrConst(path=(0,)),
            selector=PathOrConst(const=self.INNER_SIG),
            chain_id=PathOrConst(path=(4,)),
        )
        fields = self._expand_params(
            fmt,
            [self._token_on_chain_format(self.POLYGON)],
            blob=to_bytes(995),
            chain_id=self.POLYGON,
        )

        self.assertEqual(len(fields), 5)
        self.assertEqual(_row(fields[0]), ("(Subcall) Provider", self.CALLEE_STR))
        self.assertEqual(_row(fields[1]), ("(Subcall) Intent", "Inner"))
        self.assertEqual(_row(fields[2]), ("(Subcall) Network", "Polygon"))
        self.assertEqual(_row(fields[3]), ("(Subcall) Chain", str(self.POLYGON)))
        label, fv = fields[4].label, fields[4].value
        formatted = fv.text()
        self.assertEqual(label, "(Subcall) Amount")
        self.assertEqual(formatted, "995 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertEqual(fv.other_chains[0], "Polygon")
        self.assertIsNone(fv.token_addresses[0])

        # the format bound to Polygon does not match the same call on chain 1
        blob = to_bytes(995)
        fields = self._expand_params(
            fmt, [self._token_on_chain_format(self.POLYGON)], blob=blob, chain_id=1
        )
        self._assert_raw_fallback(fields, blob)

    def test_calldata_other_chain_raw_fallback(self):
        # no inner format on an unknown chain: the chain ID is shown between
        # the callee and the raw blob
        blob = b"\xde\xad\xbe\xef"
        fmt = CalldataFormatter(
            callee=PathOrConst(path=(0,)),
            chain_id=PathOrConst(const=self.UNKNOWN_CHAIN_ID),
        )
        fields = self._expand_params(fmt, [], blob=blob)

        self.assertEqual(len(fields), 3)
        self.assertEqual(_row(fields[0]), ("Subcall to", self.CALLEE_STR))
        self.assertEqual(
            _row(fields[1]),
            ("(Subcall) Network", f"Unknown ({self.UNKNOWN_CHAIN_ID})"),
        )
        self.assertEqual(_row(fields[2]), ("Wrapped call", blob.hex()))

    def test_calldata_invalid_params_rejected(self):
        msg, defs = self._msg(), self._defs()
        fmt = CalldataFormatter(
            callee=PathOrConst(path=(1,)),
            amount=PathOrConst(path=(2,)),
            spender=PathOrConst(path=(3,)),
            selector=PathOrConst(path=(4,)),
            chain_id=PathOrConst(path=(5,)),
        )
        fd = FieldDefinition((0,), "Wrapped call", fmt)
        valid = {
            (0,): b"",
            (1,): self.CALLEE,
            (2,): 0,
            (3,): self.SPENDER,
            (4,): self.INNER_SIG,
            (5,): 1,
            ContainerPath.ChainId: 1,
        }
        cases = [
            # amount: a uint
            {(2,): -1},
            {(2,): b"\x01"},
            # spender: an address
            {(3,): self.SPENDER[:2]},
            {(3,): 5},
            # selector: 4 bytes
            {(4,): self.INNER_SIG[:2]},
            {(4,): 0x12345678},
            # chain ID: a uint64 > 0
            {(5,): 0},
            {(5,): 1 << 64},
            # a single blob takes single params, not arrays
            {(2,): [0]},
        ]
        for case in cases:
            values = dict(valid)
            values.update(case)
            with self.assertRaises(InvalidFormatDefinition):
                await_result(
                    _expand_calldata_field(
                        fd, fmt, lambda path: values[path], msg, defs, False
                    )
                )

    # --- arrays of subcalls (`bytes[] data`, e.g. a multicall) ---

    @staticmethod
    def _encode_bytes_array(blobs):
        # ABI body of a `bytes[]`: element count, one offset word per element
        # (relative to the start of the offsets block), then the
        # length-prefixed, right-padded elements.
        offsets = []
        tails = b""
        for blob in blobs:
            offsets.append(32 * len(blobs) + len(tails))
            tails += to_bytes(len(blob)) + blob + b"\x00" * (-len(blob) % 32)
        return to_bytes(len(blobs)) + b"".join(to_bytes(o) for o in offsets) + tails

    def _expand_array(self, blobs, callees=None):
        """Like `_expand`, but the wrapper is `wrapper(callee(s), bytes[] data)`:
        `data` carries one embedded subcall per element. `callees` switches the
        first parameter from a single shared address to a parallel `address[]`."""
        if callees is None:
            callee_param = Atomic(parse_address)
            calldata = b"\x00" * 12 + self.CALLEE + to_bytes(64)
        else:
            callee_param = Array(Atomic(parse_address))
            callees_body = to_bytes(len(callees)) + b"".join(
                b"\x00" * 12 + c for c in callees
            )
            calldata = to_bytes(64) + to_bytes(64 + len(callees_body)) + callees_body
        calldata += self._encode_bytes_array(blobs)

        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[callee_param, Array(DynamicLeaf(parse_bytes))],
            field_definitions=[
                FieldDefinition(
                    (1,),
                    "Wrapped call",
                    CalldataFormatter(callee=PathOrConst(path=(0,))),
                )
            ],
        )
        defs = self._defs()
        _, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), self._msg(), defs)
        )
        return fields, defs

    def test_calldata_array_of_subcalls(self):
        # Two embedded transfers sharing one callee: each expands as its own
        # subcall, rows indexed "(Subcall #1)" / "(Subcall #2)", and the token
        # resolves per subcall via the shared callee.
        blob = self._transfer_blob()
        fields, defs = self._expand_array([blob, blob])

        self.assertEqual(len(fields), 8)
        for n, group in ((1, fields[:4]), (2, fields[4:])):
            prefix = f"(Subcall #{n}) "
            self.assertEqual(_row(group[0]), (prefix + "Provider", self.CALLEE_STR))
            self.assertEqual(_row(group[1]), (prefix + "Intent", "Send"))
            label, formatted = _row(group[2])
            self.assertEqual(label, prefix + "To")
            self.assertEqual(formatted.lower(), "0x" + self.RECIPIENT.hex())
            label, fv = group[3].label, group[3].value
            formatted = fv.text()
            self.assertEqual(label, prefix + "Amount")
            self.assertEqual(formatted, "2 TST")
            self.assertEqual(fv.tokens[0].symbol, "TST")
            self.assertEqual(fv.token_addresses[0], self.CALLEE)
        self.assertEqual(defs.token_requests, [self.CALLEE, self.CALLEE])

    def test_calldata_array_parallel_callees(self):
        # `callee_path` resolves to an `address[]` parallel to the subcall
        # array: each subcall is displayed against its own callee.
        other_callee = b"\x99" * 20  # not in KNOWN_ADDRESSES
        blob = self._transfer_blob()
        fields, defs = self._expand_array(
            [blob, blob], callees=[self.CALLEE, other_callee]
        )

        self.assertEqual(len(fields), 8)
        self.assertEqual(_row(fields[0]), ("(Subcall #1) Provider", self.CALLEE_STR))
        label, provider = _row(fields[4])
        self.assertEqual(label, "(Subcall #2) Provider")
        self.assertEqual(provider.lower(), "0x" + other_callee.hex())
        # each subcall's token resolves via its own callee
        self.assertEqual(defs.token_requests, [self.CALLEE, other_callee])

    def test_calldata_array_raw_fallback(self):
        # Elements that cannot be clear-signed degrade independently, with the
        # index carried into the fallback rows' labels.
        good_blob = self._transfer_blob()
        bad_blob = b"\xde\xad\xbe\xef" + to_bytes(5)
        fields, _ = self._expand_array([bad_blob, good_blob])

        self.assertEqual(len(fields), 6)
        self.assertEqual(_row(fields[0]), ("(Subcall #1) To", self.CALLEE_STR))
        self.assertEqual(
            _row(fields[1]),
            ("(Subcall #1) Wrapped call", bad_blob.hex()),
        )
        self.assertEqual(_row(fields[2]), ("(Subcall #2) Provider", self.CALLEE_STR))

    def test_calldata_array_parallel_params(self):
        # Params resolve per subcall from arrays parallel to the subcall
        # array, or are shared by all subcalls.
        inner_format = DisplayFormat(
            binding_context=None,
            func_sig=self.INNER_SIG,
            intent="Inner",
            parameter_definitions=[],
            field_definitions=[
                FieldDefinition(ContainerPath.Value, "Value", AmountFormatter)
            ],
        )
        fmt = CalldataFormatter(
            callee=PathOrConst(path=(1,)),
            amount=PathOrConst(path=(2,)),
            selector=PathOrConst(const=self.INNER_SIG),
        )
        fd = FieldDefinition((0,), "Wrapped call", fmt)
        values = {
            (0,): [b"", b""],
            (1,): self.CALLEE,
            (2,): [10**18, 2 * 10**18],
            ContainerPath.ChainId: 1,
        }

        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter([inner_format])
        try:
            fields = await_result(
                _expand_calldata_field(
                    fd, fmt, lambda path: values[path], self._msg(), self._defs(), False
                )
            )
            self.assertEqual(len(fields), 6)
            self.assertEqual(_row(fields[2]), ("(Subcall #1) Value", "1 FAKE"))
            self.assertEqual(_row(fields[5]), ("(Subcall #2) Value", "2 FAKE"))

            # a param array must match the subcall array's length
            values[(2,)] = [10**18]
            with self.assertRaises(InvalidFormatDefinition):
                await_result(
                    _expand_calldata_field(
                        fd,
                        fmt,
                        lambda path: values[path],
                        self._msg(),
                        self._defs(),
                        False,
                    )
                )
        finally:
            clear_signing_definitions.all_display_formats = original

    def test_calldata_array_empty(self):
        # An empty subcall array legitimately contributes no rows.
        fields, defs = self._expand_array([])
        self.assertEqual(fields, [])
        self.assertEqual(defs.token_requests, [])

    # --- bundled subcalls ---

    def _show_bundle(self, ids, blobs, call_path=(1, None)):
        """Parse `wrapper(uint256[] ids, bytes[] data)`, both fields in the same
        bundle, and return the displayed rows. All subcalls are to `CALLEE`."""
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Array(Atomic(parse_uint256)),
                Array(DynamicLeaf(parse_bytes)),
            ],
            field_definitions=[
                FieldDefinition((0, None), "Id", RawFormatter, bundle_id=1),
                FieldDefinition(
                    call_path,
                    "Call",
                    CalldataFormatter(callee=PathOrConst(const=self.CALLEE)),
                    bundle_id=1,
                ),
            ],
        )
        ids_body = to_bytes(len(ids)) + b"".join(to_bytes(i) for i in ids)
        calldata = (
            to_bytes(64)  # pointer to `ids`
            + to_bytes(64 + len(ids_body))  # pointer to `data`
            + ids_body
            + self._encode_bytes_array(blobs)
        )
        # inner(uint256[] tags), not bundled
        inner_format = DisplayFormat(
            binding_context=None,
            func_sig=self.INNER_SIG,
            intent="Inner",
            parameter_definitions=[Array(Atomic(parse_uint256))],
            field_definitions=[FieldDefinition((0, None), "Tags", RawFormatter)],
        )
        with patch(
            clear_signing_definitions,
            "all_display_formats",
            lambda: iter([inner_format]),
        ):
            _, fields = await_result(
                display_format.parse_calldata(
                    memoryview(calldata), self._msg(), self._defs()
                )
            )
        return [_row(field) for field in fields]

    def _inner_blob(self, *tags):
        return (
            self.INNER_SIG
            + to_bytes(32)  # pointer to `tags`
            + to_bytes(len(tags))
            + b"".join(to_bytes(t) for t in tags)
        )

    def test_calldata_bundle(self):
        # Each id is followed by all the rows of its subcall, however many. There
        # are as many tags as subcalls, but they must not be split.
        self.assertEqual(
            self._show_bundle([7, 8], [self._inner_blob(5, 6), b"\xde\xad\xbe\xef"]),
            [
                ("Id", "7"),
                ("(Subcall #1) Provider", self.CALLEE_STR),
                ("(Subcall #1) Intent", "Inner"),
                ("(Subcall #1) Tags", "5\n6"),
                ("Id", "8"),
                ("(Subcall #2) To", self.CALLEE_STR),
                ("(Subcall #2) Call", "deadbeef"),
            ],
        )

    def test_calldata_bundle_single_subcall(self):
        # `data.[0]`: not an array, so the labels have no number
        self.assertEqual(
            self._show_bundle([7], [self._inner_blob(5, 6)], call_path=(1, 0)),
            [
                ("Id", "7"),
                ("(Subcall) Provider", self.CALLEE_STR),
                ("(Subcall) Intent", "Inner"),
                ("(Subcall) Tags", "5\n6"),
            ],
        )

    def test_calldata_bundle_length_mismatch(self):
        # must be rejected: no subcall may be silently dropped
        blob = self._inner_blob(5)
        for blobs in ([], [blob], [blob] * 3):
            with self.assertRaises(InvalidFormatDefinition):
                self._show_bundle([7, 8], blobs)

    def test_calldata_bundle_all_empty_shown(self):
        self.assertEqual(self._show_bundle([], []), [("Id", ""), ("Call", "")])

    # --- `steps` paths and `each` (`.[]`) ---

    @staticmethod
    def _decode_path(**kwargs):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(**kwargs),
            label="Field",
            formatter=FT.FORMATTER_RAW,
        )
        return FieldDefinition.from_proto(info).path

    def test_from_proto_steps_match_legacy(self):
        # Field and index steps both decode to ints, a slice step to the
        # trailing tuple: the same Path as the legacy form.
        S = EthereumERC7730PathStep
        for legacy, steps, expected in (
            ({"path": [0]}, [S(field=0)], (0,)),
            # params.path.[0] / params.path.[-1]
            ({"path": [1, 0]}, [S(field=1), S(index=0)], (1, 0)),
            ({"path": [1, -1]}, [S(field=1), S(index=-1)], (1, -1)),
            # token.[-20:]
            (
                {"path": [0], "slice_start": -20},
                [S(field=0), S(slice_start=-20)],
                (0, (-20,)),
            ),
            # params.path.[0:20]
            (
                {"path": [1, 0], "slice_start": 0, "slice_end": 20},
                [S(field=1), S(field=0), S(slice_start=0, slice_end=20)],
                (1, 0, (0, 20)),
            ),
            # takerTraits.[:1] - start defaults to 0
            (
                {"path": [2], "slice_end": 1},
                [S(field=2), S(slice_end=1)],
                (2, (0, 1)),
            ),
        ):
            self.assertEqual(self._decode_path(**legacy), expected)
            self.assertEqual(self._decode_path(steps=steps), expected)

        # `.[]` has no legacy form; it decodes to None
        self.assertEqual(
            self._decode_path(steps=[S(field=1), S(each=True), S(field=2)]),
            (1, None, 2),
        )

    def test_from_proto_steps_win_over_legacy(self):
        # The legacy form may be set next to `steps`, as a fallback for older
        # firmware. It is ignored, even where it differs.
        S = EthereumERC7730PathStep
        for legacy, steps, expected in (
            # `.[]` with a fixed index as its fallback
            (
                {"path": [5, 0, 6]},
                [S(field=5), S(each=True), S(field=6)],
                (5, None, 6),
            ),
            # nothing in common
            (
                {"path": [5, 0, 6]},
                [S(field=1), S(index=2), S(field=3)],
                (1, 2, 3),
            ),
            # legacy longer / shorter than `steps`
            ({"path": [5, 0, 6]}, [S(field=1)], (1,)),
            ({"path": [5]}, [S(field=1), S(index=-1), S(field=3)], (1, -1, 3)),
            # different slices
            (
                {"path": [0], "slice_start": 0, "slice_end": 4},
                [S(field=1), S(slice_start=-20)],
                (1, (-20,)),
            ),
            # a legacy slice is not appended to `steps` without one
            ({"path": [0], "slice_start": -20}, [S(field=1)], (1,)),
            ({"path": [0], "slice_end": 4}, [S(field=1)], (1,)),
            ({"slice_start": 0, "slice_end": 4}, [S(field=1)], (1,)),
            # a slice only in `steps`
            (
                {"path": [5, 0, 6]},
                [S(field=1), S(slice_start=0, slice_end=20)],
                (1, (0, 20)),
            ),
            # empty `steps` are the same as none: the legacy form is used
            ({"path": [5, 0, 6]}, [], (5, 0, 6)),
        ):
            self.assertEqual(self._decode_path(steps=steps, **legacy), expected)

    def test_from_proto_invalid_steps_no_legacy_fallback(self):
        # Invalid `steps` are rejected even next to a valid legacy form.
        S = EthereumERC7730PathStep
        for steps in (
            [S()],  # no kind set
            # more than one kind set
            [S(field=0, index=1)],
            [S(field=5), S(index=1, slice_start=0)],
            [S(field=5), S(each=True, field=1)],
            [S(field=5), S(each=False, index=0)],
            [S(field=5), S(each=True, slice_end=20)],
            [S(each=True), S(field=6)],  # `.[]` first
            [S(field=5), S(each=True), S(each=True)],  # too many `.[]`
            [S(field=5), S(slice_start=-20), S(field=6)],  # slice not last
        ):
            with self.assertRaises(InvalidFormatDefinition):
                self._decode_path(path=[5, 0, 6], steps=steps)

    @staticmethod
    def _encode_dynamic_array(elements):
        # ABI body of an array of dynamic (already encoded) elements: element
        # count, one offset word per element (relative to the start of the
        # offsets block), then the elements.
        offsets = []
        tails = b""
        for element in elements:
            offsets.append(32 * len(elements) + len(tails))
            tails += element
        return to_bytes(len(elements)) + b"".join(to_bytes(o) for o in offsets) + tails

    def _parse_offer_fills(self, units):
        """Parse `fn(uint256 targetUnits, OfferFill[] offerFills)` displaying
        `offerFills.[].units`, one fill per `units` value.

        `OfferFill = (Offer offer, bytes ratifierData, uint256 units)` as in
        Morpho's MidnightBundlesV1, with `Offer` cut down to
        `(address maker, uint256 tick)`."""

        def offer_fill(units):
            return (
                pad_left(self.RECIPIENT)  # offer.maker
                + to_bytes(5)  # offer.tick
                + to_bytes(4 * 32)  # offset of `ratifierData` within the struct
                + to_bytes(units)
                + to_bytes(1)  # ratifierData
                + pad_right(b"\xab")
            )

        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Atomic(parse_uint256),  # targetUnits
                Array(
                    Tuple(
                        (
                            # offer
                            Tuple((Atomic(parse_address), Atomic(parse_uint256))),
                            DynamicLeaf(parse_bytes),  # ratifierData
                            Atomic(parse_uint256),  # units
                        )
                    )
                ),
            ],
            field_definitions=[FieldDefinition((1, None, 2), "Units", RawFormatter)],
        )
        calldata = (
            to_bytes(7)  # targetUnits
            + to_bytes(64)  # pointer to `offerFills`
            + self._encode_dynamic_array([offer_fill(u) for u in units])
        )
        return await_result(
            display_format.parse_calldata(memoryview(calldata), None, None)
        )

    def test_each_step_walks_to_list(self):
        # offerFills.[].units walks to the `offerFills` array, then to `units`
        # on each fill. Only a list renders as one value per line.
        parameters, fields = self._parse_offer_fills([10, 20])

        self.assertEqual(len(parameters[1]), 2)
        self.assertEqual(len(fields), 1)
        self.assertEqual(_row(fields[0]), ("Units", "10\n20"))

    def _expand_bundle(self, calls):
        """Parse a MorphoBundlerV3 `multicall(Call[] bundle)` displaying
        `bundle.[].data` as calldata, with `calleePath` `bundle.[].to` and
        `amountPath` `bundle.[].value`, and return the rows.

        `Call = (address to, bytes data, uint256 value, bool skipRevert,
        bytes32 callbackHash)`; `calls` are (to, data, value) triples. The
        built-in formats are replaced by one for `INNER_SIG` that displays its
        call's `@.value`."""

        def call(to, data, value):
            return (
                pad_left(to)
                + to_bytes(5 * 32)  # offset of `data` within the struct
                + to_bytes(value)
                + to_bytes(0)  # skipRevert
                + b"\x00" * 32  # callbackHash
                + to_bytes(len(data))
                + pad_right(data)
            )

        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Array(
                    Tuple(
                        (
                            Atomic(parse_address),  # to
                            DynamicLeaf(parse_bytes),  # data
                            Atomic(parse_uint256),  # value
                            Atomic(parse_bool),  # skipRevert
                            Atomic(parse_bytes32),  # callbackHash
                        )
                    )
                )
            ],
            field_definitions=[
                FieldDefinition(
                    (0, None, 1),
                    "Wrapped call",
                    CalldataFormatter(
                        callee=PathOrConst(path=(0, None, 0)),
                        amount=PathOrConst(path=(0, None, 2)),
                    ),
                )
            ],
        )
        inner_format = DisplayFormat(
            binding_context=None,
            func_sig=self.INNER_SIG,
            intent="Inner",
            parameter_definitions=[],
            field_definitions=[
                FieldDefinition(ContainerPath.Value, "Value", AmountFormatter)
            ],
        )
        calldata = (
            to_bytes(32)  # pointer to `bundle`
            + self._encode_dynamic_array([call(*c) for c in calls])
        )

        original = clear_signing_definitions.all_display_formats
        clear_signing_definitions.all_display_formats = lambda: iter([inner_format])
        try:
            _, fields = await_result(
                display_format.parse_calldata(
                    memoryview(calldata), self._msg(), self._defs()
                )
            )
        finally:
            clear_signing_definitions.all_display_formats = original
        return fields

    def test_each_step_morpho_bundler_v3(self):
        # bundle.[].data expands into one subcall per Call, each against its
        # own callee (bundle.[].to) and with its own `@.value` (bundle.[].value).
        other_callee = b"\x99" * 20  # not in KNOWN_ADDRESSES
        fields = self._expand_bundle(
            [
                (self.CALLEE, self.INNER_SIG, 10**18),
                (other_callee, self.INNER_SIG, 2 * 10**18),
            ]
        )

        self.assertEqual(len(fields), 6)
        self.assertEqual(_row(fields[0]), ("(Subcall #1) Provider", self.CALLEE_STR))
        self.assertEqual(_row(fields[1]), ("(Subcall #1) Intent", "Inner"))
        self.assertEqual(_row(fields[2]), ("(Subcall #1) Value", "1 FAKE"))
        label, provider = _row(fields[3])
        self.assertEqual(label, "(Subcall #2) Provider")
        self.assertEqual(provider.lower(), "0x" + other_callee.hex())
        self.assertEqual(_row(fields[4]), ("(Subcall #2) Intent", "Inner"))
        self.assertEqual(_row(fields[5]), ("(Subcall #2) Value", "2 FAKE"))

    def test_each_step_empty_array(self):
        # `.[]` over an empty array walks to an empty list, which renders as an
        # empty string (see test_multi_value_empty_and_single): the field is
        # skipped. No subcall rows for an empty bundle either.
        parameters, fields = self._parse_offer_fills([])
        self.assertEqual(parameters, [7, []])
        self.assertEqual(fields, [])

        self.assertEqual(self._expand_bundle([]), [])

    TST1 = b"\x11" * 20
    TST2 = b"\x22" * 20
    UNKNOWN = b"\xaa" * 20
    # known tokens: address -> (symbol, decimals)
    KNOWN_TOKENS = {TST1: ("TST1", 6), TST2: ("TST2", 2)}

    def _parse_token_amounts(self, tokens, amounts, token_path, bundle_id=None):
        """Parse `fn(address[] tokens, uint256[] amounts)` displaying
        `amounts.[]` as token amounts, with the token at `token_path`. Only
        `KNOWN_TOKENS` are known, any other token is unknown."""
        known = self.KNOWN_TOKENS

        class _Defs:
            network = make_eth_network()

            def get_token(self, address):
                if address not in known:
                    return UNKNOWN_TOKEN
                symbol, decimals = known[address]
                return make_eth_token(symbol=symbol, decimals=decimals, address=address)

        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Array(Atomic(parse_address)),
                Array(Atomic(parse_uint256)),
            ],
            field_definitions=[
                FieldDefinition(
                    (1, None),
                    "Amounts",
                    TokenAmountFormatter(token=PathOrConst(path=token_path)),
                    bundle_id=bundle_id,
                )
            ],
        )
        tokens_body = to_bytes(len(tokens)) + b"".join(pad_left(t) for t in tokens)
        calldata = (
            to_bytes(64)  # pointer to `tokens`
            + to_bytes(64 + len(tokens_body))  # pointer to `amounts`
            + tokens_body
            + to_bytes(len(amounts))
            + b"".join(to_bytes(a) for a in amounts)
        )
        _, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), self._msg(), _Defs())
        )
        return fields

    def test_each_token_path_per_element(self):
        # `tokenPath: tokens.[]` next to `amounts.[]`: each amount is formatted
        # with the token at its own index; unknown ones as raw "Wei UNKN"
        # amounts. Each value keeps its own token.
        other_unknown = b"\xbb" * 20
        fields = self._parse_token_amounts(
            [self.UNKNOWN, self.TST1, other_unknown],
            [5_000_000, 1_000_000, 7],
            (0, None),
        )
        label, fv = fields[0].label, fields[0].value
        self.assertEqual(label, "Amounts")
        self.assertEqual(fv.text(), "5,000,000 Wei UNKN\n1 TST1\n7 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertEqual(fv.tokens[1].symbol, "TST1")
        self.assertTrue(fv.is_unknown_token(2))
        self.assertEqual(fv.token_addresses, [self.UNKNOWN, self.TST1, other_unknown])

    def test_each_token_path_two_known_tokens(self):
        # two different known tokens: each amount takes the symbol and the
        # decimals of its own token (TST1: 6 decimals, TST2: 2 decimals)
        fields = self._parse_token_amounts(
            [self.TST1, self.TST2], [1_500_000, 250], (0, None)
        )
        fv = fields[0].value
        self.assertEqual(fv.text(), "1.5 TST1\n2.5 TST2")
        self.assertEqual([t.symbol for t in fv.tokens], ["TST1", "TST2"])
        self.assertEqual(fv.token_addresses, [self.TST1, self.TST2])

        # same tokens, swapped: the token follows the index, not the position
        # of the first known token
        fields = self._parse_token_amounts(
            [self.TST2, self.TST1], [250, 1_500_000], (0, None)
        )
        self.assertEqual(fields[0].value.text(), "2.5 TST2\n1.5 TST1")

    def test_each_token_path_known_and_unknown(self):
        # one known token (TST1) and one unknown: the unknown amount is raw,
        # not scaled by its known neighbour's decimals
        fields = self._parse_token_amounts(
            [self.TST1, self.UNKNOWN], [1_000_000, 1_000_000], (0, None)
        )
        fv = fields[0].value
        self.assertEqual(fv.text(), "1 TST1\n1,000,000 Wei UNKN")
        self.assertEqual(fv.tokens[0].symbol, "TST1")
        self.assertTrue(fv.is_unknown_token(1))
        self.assertEqual(fv.token_addresses, [self.TST1, self.UNKNOWN])

    def test_each_token_path_length_mismatch(self):
        # the token array must be as long as the amount array
        for tokens in ([self.TST1], [self.TST1] * 3):
            with self.assertRaises(InvalidFormatDefinition):
                self._parse_token_amounts(tokens, [1, 2], (0, None))

    def test_each_value_shared_token_path(self):
        # a token path without `.[]` (here `tokens.[0]`) is shared by all the
        # amounts, whatever the length of the array it points into
        fields = self._parse_token_amounts(
            [self.TST1, self.TST2], [1_000_000, 2_000_000, 3_000_000], (0, 0)
        )
        self.assertEqual(fields[0].value.text(), "1 TST1\n2 TST1\n3 TST1")

    # --- bundled fields ---

    def test_bundle_end_to_end(self):
        # fn(uint256[] ids, uint256[] amounts), both fields in the same bundle
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[
                Array(Atomic(parse_uint256)),
                Array(Atomic(parse_uint256)),
            ],
            field_definitions=[
                FieldDefinition((0, None), "Id", RawFormatter, bundle_id=1),
                FieldDefinition((1, None), "Amount", RawFormatter, bundle_id=1),
            ],
        )
        calldata = (
            to_bytes(64)  # pointer to `ids`
            + to_bytes(160)  # pointer to `amounts`
            + to_bytes(2)  # ids: 2 elements
            + to_bytes(7)
            + to_bytes(8)
            + to_bytes(2)  # amounts: 2 elements
            + to_bytes(100)
            + to_bytes(200)
        )
        _, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), None, None)
        )
        self.assertEqual(
            [_row(field) for field in fields],
            [("Id", "7"), ("Amount", "100"), ("Id", "8"), ("Amount", "200")],
        )

    def _show(self, *columns):
        """Parse a call with one `string[]` parameter per column and return the
        displayed rows. A column is `(label, bundle_id, values)`."""
        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            intent="Test",
            parameter_definitions=[Array(DynamicLeaf(parse_string)) for _ in columns],
            field_definitions=[
                FieldDefinition((i, None), label, RawFormatter, bundle_id=bundle_id)
                for i, (label, bundle_id, _) in enumerate(columns)
            ],
        )
        parameters = [
            self._encode_dynamic_array(
                [to_bytes(len(v)) + pad_right(v.encode()) for v in values]
            )
            for _, _, values in columns
        ]
        # parameters are encoded like array elements, just without their count
        calldata = self._encode_dynamic_array(parameters)[_EVM_WORD_SIZE:]
        _, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), None, None)
        )
        return [_row(field) for field in fields]

    def test_bundle_unbundled_array_not_split(self):
        self.assertEqual(
            self._show(
                ("To", 1, ["Alice", "Bob"]),
                ("Memo", 1, ["hi", "yo"]),
                ("Tags", None, ["x", "y"]),
            ),
            [
                ("To", "Alice"),
                ("Memo", "hi"),
                ("To", "Bob"),
                ("Memo", "yo"),
                ("Tags", "x\ny"),
            ],
        )

    def test_bundle_scattered(self):
        # Each bundle is shown at the place of its first field. The bundles may
        # have different lengths, and 0 is a bundle like any other.
        self.assertEqual(
            self._show(
                ("First", None, ["start"]),
                ("To", 0, ["Alice", "Bob"]),
                ("Pet", 5, ["cat", "dog", "fish"]),
                ("Middle", None, ["middle"]),
                ("Memo", 0, ["hi", "yo"]),
                ("Name", 5, ["Tom", "Rex", "Nemo"]),
                ("Last", None, ["end"]),
            ),
            [
                ("First", "start"),
                ("To", "Alice"),
                ("Memo", "hi"),
                ("To", "Bob"),
                ("Memo", "yo"),
                ("Pet", "cat"),
                ("Name", "Tom"),
                ("Pet", "dog"),
                ("Name", "Rex"),
                ("Pet", "fish"),
                ("Name", "Nemo"),
                ("Middle", "middle"),
                ("Last", "end"),
            ],
        )

    def test_bundle_empty_item_shown(self):
        self.assertEqual(
            self._show(("To", 1, ["Alice", "Bob"]), ("Memo", 1, ["", "yo"])),
            [("To", "Alice"), ("Memo", ""), ("To", "Bob"), ("Memo", "yo")],
        )

    def test_bundle_all_empty_shown(self):
        # unlike the unbundled empty array, which is skipped
        self.assertEqual(
            self._show(("To", 1, []), ("Tags", None, []), ("Memo", 1, [])),
            [("To", ""), ("Memo", "")],
        )

    def test_bundle_length_mismatch(self):
        # must be rejected: no value may be silently dropped
        for memos in ([], ["hi"], ["hi", "yo", "hey"]):
            with self.assertRaises(InvalidFormatDefinition):
                self._show(("To", 1, ["Alice", "Bob"]), ("Memo", 1, memos))

    def test_bundle_keeps_token_of_each_amount(self):
        fields = self._parse_token_amounts(
            [self.TST1, self.UNKNOWN], [1_500_000, 5], (0, None), bundle_id=1
        )
        network = make_eth_network()
        self.assertEqual(
            [field.value.to_properties(field.label, network) for field in fields],
            [
                [("Amounts", "1.5 TST1", None)],
                [
                    ("Amounts", "5 Wei UNKN", None),
                    (
                        f"{TR.words__address} ({TR.ethereum__unknown_token})",
                        address_from_bytes(self.UNKNOWN, network),
                        None,
                    ),
                ],
            ],
        )

    def test_bundle_id_from_proto(self):
        for bundle_id in (None, 0, 5):
            info = EthereumERC7730FieldInfo(
                path=EthereumERC7730Path(path=[0]),
                label="To",
                formatter=FT.FORMATTER_RAW,
                bundle_id=bundle_id,
            )
            self.assertEqual(FieldDefinition.from_proto(info).bundle_id, bundle_id)


@unittest.skipUnless(not utils.BITCOIN_ONLY, "altcoin")
class TestABIValueFromProto(unittest.TestCase):
    """Characterization of `ABIValue.from_proto`: the wire descriptor -> parser
    tree decoder.

    `head_size` and `is_dynamic` are asserted in the two tuple cases because
    static-vs-dynamic *is* the contract there - it decides whether the value is
    encoded in place or behind an offset.
    """

    ADDR1 = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
    ADDR2 = bytes.fromhex("1111111111111111111111111111111111111111")

    # --- leaves ---

    def test_atomic_address(self):
        node = ABIValue.from_proto(p_atomic(EABIT.ABI_ADDRESS))

        data = memoryview(FIVE_RANDOM_BYTES + pad_left(self.ADDR1) + SEVEN_RANDOM_BYTES)
        parsed, consumed = node.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, self.ADDR1)
        self.assertEqual(consumed, 32)

    def test_atomic_uint160_range_checked(self):
        # A narrow uint is still one word on the wire; the unused high bytes
        # must be zero, which is what distinguishes it from ABI_UINT256.
        node = ABIValue.from_proto(p_atomic(EABIT.ABI_UINT160))

        val = 2**160 - 1
        parsed, consumed = node.parse(memoryview(to_bytes(val)), 0)
        self.assertEqual(parsed, val)
        self.assertEqual(consumed, 32)

        with self.assertRaises(ValueOverflow):
            node.parse(memoryview(to_bytes(2**160)), 0)

    def test_dynamic_bytes(self):
        node = ABIValue.from_proto(p_dynamic(EABIT.ABI_BYTES))

        blob = b"\xde\xad\xbe\xef"
        data = memoryview(
            to_bytes(32)  # 0   head: body at 32
            + to_bytes(len(blob))  # 32  byte length
            + pad_right(blob)  # 64  data
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, blob)
        self.assertEqual(consumed, 32)  # only the pointer is consumed

    def test_dynamic_string(self):
        node = ABIValue.from_proto(p_dynamic(EABIT.ABI_STRING))

        text = "Hello World!"
        data = memoryview(
            to_bytes(32)  # 0   head: body at 32
            + to_bytes(len(text))  # 32  byte length
            + pad_right(text.encode())  # 64  data
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, text)
        self.assertEqual(consumed, 32)

    # --- tuples ---

    def test_static_tuple(self):
        # (address, uint256): no dynamic field, so the whole value is encoded
        # in place and its head is its body.
        node = ABIValue.from_proto(
            p_tuple(
                [p_atomic(EABIT.ABI_ADDRESS), p_atomic(EABIT.ABI_UINT256)],
            )
        )

        self.assertFalse(node.is_dynamic)
        self.assertEqual(node.head_size, 64)

        payload = pad_left(self.ADDR1) + to_bytes(7)
        data = memoryview(FIVE_RANDOM_BYTES + payload + SEVEN_RANDOM_BYTES)
        parsed, consumed = node.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, (self.ADDR1, 7))
        self.assertEqual(consumed, 64)

    def test_dynamic_tuple(self):
        # (address, bytes): one dynamic field makes the tuple dynamic, so its
        # head is a single pointer and the `bytes` offset inside it is relative
        # to the tuple's own body start.
        node = ABIValue.from_proto(
            p_tuple(
                [p_atomic(EABIT.ABI_ADDRESS), p_dynamic(EABIT.ABI_BYTES)],
            )
        )

        self.assertTrue(node.is_dynamic)
        self.assertEqual(node.head_size, 32)

        blob = b"\xde\xad\xbe\xef"
        data = memoryview(
            to_bytes(32)  # 0   head: tuple body at 32
            + pad_left(self.ADDR1)  # 32  field 0
            + to_bytes(64)  # 64  field 1 head, rel to 32 -> 96
            + to_bytes(len(blob))  # 96  byte length
            + pad_right(blob)  # 128 data
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, (self.ADDR1, blob))
        self.assertEqual(consumed, 32)

    # --- arrays ---

    def test_array_of_atomics(self):
        node = ABIValue.from_proto(p_array(p_atomic(EABIT.ABI_UINT256)))

        data = memoryview(
            to_bytes(32)  # 0   head: body at 32
            + to_bytes(2)  # 32  element count
            + to_bytes(11)  # 64  elements, in place
            + to_bytes(22)  # 96
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [11, 22])
        self.assertEqual(consumed, 32)

    def test_array_of_dynamic_leaves(self):
        # bytes[]: a dynamic element type, so the element area holds one offset
        # per element, each relative to the start of that area.
        node = ABIValue.from_proto(p_array(p_dynamic(EABIT.ABI_BYTES)))

        first, second = b"\xaa\xbb\xcc", b"\xdd\xee"
        data = memoryview(
            to_bytes(32)  # 0   head: body at 32
            + to_bytes(2)  # 32  element count
            + to_bytes(64)  # 64  elem 0, rel to 64 -> 128
            + to_bytes(128)  # 96  elem 1, rel to 64 -> 192
            + to_bytes(len(first))  # 128
            + pad_right(first)  # 160
            + to_bytes(len(second))  # 192
            + pad_right(second)  # 224
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [first, second])
        self.assertEqual(consumed, 32)

    def test_array_of_arrays(self):
        node = ABIValue.from_proto(p_array(p_array(p_atomic(EABIT.ABI_UINT256))))

        data = memoryview(
            to_bytes(32)  # 0   head: outer body at 32
            + to_bytes(2)  # 32  outer count
            + to_bytes(64)  # 64  elem 0, rel to 64 -> 128
            + to_bytes(160)  # 96  elem 1, rel to 64 -> 224
            + to_bytes(2)  # 128 inner 0 count
            + to_bytes(1)  # 160
            + to_bytes(2)  # 192
            + to_bytes(1)  # 224 inner 1 count
            + to_bytes(3)  # 256
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [[1, 2], [3]])
        self.assertEqual(consumed, 32)

    def test_array_of_static_tuples(self):
        # A static element type is laid out in place at a stride of its own
        # size - 64 bytes here, not one word.
        node = ABIValue.from_proto(
            p_array(
                p_tuple(
                    [p_atomic(EABIT.ABI_ADDRESS), p_atomic(EABIT.ABI_UINT256)],
                )
            )
        )

        data = memoryview(
            to_bytes(32)  # 0   head: body at 32
            + to_bytes(2)  # 32  element count
            + pad_left(self.ADDR1)  # 64  elem 0
            + to_bytes(11)  # 96
            + pad_left(self.ADDR2)  # 128 elem 1
            + to_bytes(22)  # 160
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [(self.ADDR1, 11), (self.ADDR2, 22)])
        self.assertEqual(consumed, 32)

    def test_array_of_dynamic_tuples(self):
        node = ABIValue.from_proto(
            p_array(
                p_tuple(
                    [p_atomic(EABIT.ABI_ADDRESS), p_dynamic(EABIT.ABI_STRING)],
                )
            )
        )

        one, two = "one", "two two"
        data = memoryview(
            to_bytes(32)  # 0   head: body at 32
            + to_bytes(2)  # 32  element count
            + to_bytes(64)  # 64  elem 0, rel to 64 -> 128
            + to_bytes(192)  # 96  elem 1, rel to 64 -> 256
            + pad_left(self.ADDR1)  # 128 elem 0 field 0
            + to_bytes(64)  # 160 elem 0 field 1, rel to 128 -> 192
            + to_bytes(len(one))  # 192
            + pad_right(one.encode())  # 224
            + pad_left(self.ADDR2)  # 256 elem 1 field 0
            + to_bytes(64)  # 288 elem 1 field 1, rel to 256 -> 320
            + to_bytes(len(two))  # 320
            + pad_right(two.encode())  # 352
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [(self.ADDR1, one), (self.ADDR2, two)])
        self.assertEqual(consumed, 32)

    # --- non-leaf tuple fields ---

    def test_tuple_field_may_be_a_tuple(self):
        # ((uint256 b) inner): a struct as a struct member. Both are static,
        # so the whole thing is one word encoded in place.
        inner = p_tuple([p_atomic(EABIT.ABI_UINT256)])
        node = ABIValue.from_proto(p_tuple([inner]))

        self.assertFalse(node.is_dynamic)
        self.assertEqual(node.head_size, 32)

        data = memoryview(FIVE_RANDOM_BYTES + to_bytes(42) + SEVEN_RANDOM_BYTES)
        parsed, consumed = node.parse(data, len(FIVE_RANDOM_BYTES))

        self.assertEqual(parsed, ((42,),))
        self.assertEqual(consumed, 32)

    def test_tuple_field_may_be_an_array(self):
        # (uint256[] xs): the array member makes the struct dynamic, and the
        # array's own offset is relative to the struct's body start.
        inner = p_array(p_atomic(EABIT.ABI_UINT256))
        node = ABIValue.from_proto(p_tuple([inner]))

        self.assertTrue(node.is_dynamic)
        self.assertEqual(node.head_size, 32)

        data = memoryview(
            to_bytes(32)  # 0   outer head -> struct body at 32
            + to_bytes(32)  # 32  field 0 head, rel to 32 -> array body at 64
            + to_bytes(2)  # 64  element count
            + to_bytes(7)  # 96
            + to_bytes(8)  # 128
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, ([7, 8],))
        self.assertEqual(consumed, 32)

    # --- shapes from the registry ---
    #
    # The real ERC-7730 descriptor shapes this recursion exists to unblock.
    # Each is named for the contract it came from, so that if one is ever
    # dropped the reviewer can tell which provider regresses. Arrays are kept
    # short and unused dynamic members empty - the point is the tree shape, not
    # the payload.

    def test_serenita_leaf_array_inside_struct(self):
        # serenita `updateState`:
        #   (bytes32 rewardsRoot, int160 reward, uint160 unlockedMevReward,
        #    bytes32[] proof) harvestParams
        # The `bytes32[]` member is what `_get_leaf_parser` used to reject.
        # Every field of this descriptor is `visible: never` - it is dropped
        # today purely because the parameter cannot be typed.
        node = ABIValue.from_proto(
            p_tuple(
                [
                    p_atomic(EABIT.ABI_BYTES32),
                    p_atomic(EABIT.ABI_INT160),
                    p_atomic(EABIT.ABI_UINT160),
                    p_array(p_atomic(EABIT.ABI_BYTES32)),
                ],
            )
        )

        root = bytes(range(32))
        leaf0 = bytes(range(32, 64))
        leaf1 = bytes(range(64, 96))
        data = memoryview(
            to_bytes(32)  # 0   head -> struct body at 32
            + root  # 32  rewardsRoot
            + to_bytes((1 << 256) - 5)  # 64  reward = -5, two's complement
            + to_bytes(123456)  # 96  unlockedMevReward
            + to_bytes(128)  # 128 proof head, rel 32 -> 160
            + to_bytes(2)  # 160 proof count
            + leaf0  # 192
            + leaf1  # 224
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, (root, -5, 123456, [leaf0, leaf1]))
        self.assertEqual(consumed, 32)

    def test_kyberswap_struct_in_struct_end_to_end(self):
        # kyberswap `swap`, the one supported descriptor that reads *through*
        # nesting: its visible fields are `execution.desc.amount`,
        # `execution.desc.minReturnAmount` and `execution.desc.dstReceiver`,
        # with `tokenPath` pointing at `execution.desc.srcToken`. So this
        # asserts the whole chain - nested parse, then the index path walk,
        # then the rendered row.
        #
        #   execution = (callTarget, approveTarget, targetData, desc, clientData)
        #   desc      = (srcToken, dstToken, srcReceivers[], srcAmounts[],
        #                feeReceivers[], feeAmounts[], dstReceiver, amount,
        #                minReturnAmount, flags, permit)
        desc = p_tuple(
            [
                p_atomic(EABIT.ABI_ADDRESS),  # 0 srcToken
                p_atomic(EABIT.ABI_ADDRESS),  # 1 dstToken
                p_array(p_atomic(EABIT.ABI_ADDRESS)),  # 2 srcReceivers
                p_array(p_atomic(EABIT.ABI_UINT256)),  # 3 srcAmounts
                p_array(p_atomic(EABIT.ABI_ADDRESS)),  # 4 feeReceivers
                p_array(p_atomic(EABIT.ABI_UINT256)),  # 5 feeAmounts
                p_atomic(EABIT.ABI_ADDRESS),  # 6 dstReceiver
                p_atomic(EABIT.ABI_UINT256),  # 7 amount
                p_atomic(EABIT.ABI_UINT256),  # 8 minReturnAmount
                p_atomic(EABIT.ABI_UINT256),  # 9 flags
                p_dynamic(EABIT.ABI_BYTES),  # 10 permit
            ],
        )
        execution = p_tuple(
            [
                p_atomic(EABIT.ABI_ADDRESS),  # 0 callTarget
                p_atomic(EABIT.ABI_ADDRESS),  # 1 approveTarget
                p_dynamic(EABIT.ABI_BYTES),  # 2 targetData
                desc,  # 3 desc
                p_dynamic(EABIT.ABI_BYTES),  # 4 clientData
            ],
        )

        src_token = bytes.fromhex("a0b86991c6218b36c1d19d4a2e9eb0ce3606eb48")
        dst_token = bytes.fromhex("dac17f958d2ee523a2206206994597c13d831ec7")
        receiver = bytes.fromhex("d8da6bf26964af9d7eed9e03e53415d37aa96045")
        other = bytes.fromhex("1111111111111111111111111111111111111111")
        amount = 2_500_000  # 2.5 at 6 decimals

        calldata = (
            to_bytes(32)  # 0   param head -> execution body at 32
            + pad_left(other)  # 32  callTarget
            + pad_left(other)  # 64  approveTarget
            + to_bytes(160)  # 96  targetData head, rel 32 -> 192
            + to_bytes(192)  # 128 desc head, rel 32 -> 224
            + to_bytes(704)  # 160 clientData head, rel 32 -> 736
            + to_bytes(0)  # 192 targetData: empty
            + pad_left(src_token)  # 224 desc.srcToken
            + pad_left(dst_token)  # 256 desc.dstToken
            + to_bytes(352)  # 288 srcReceivers head, rel 224 -> 576
            + to_bytes(384)  # 320 srcAmounts   head, rel 224 -> 608
            + to_bytes(416)  # 352 feeReceivers head, rel 224 -> 640
            + to_bytes(448)  # 384 feeAmounts   head, rel 224 -> 672
            + pad_left(receiver)  # 416 desc.dstReceiver
            + to_bytes(amount)  # 448 desc.amount
            + to_bytes(2_400_000)  # 480 desc.minReturnAmount
            + to_bytes(0)  # 512 desc.flags
            + to_bytes(480)  # 544 permit head, rel 224 -> 704
            + to_bytes(0)  # 576 srcReceivers: empty
            + to_bytes(0)  # 608 srcAmounts: empty
            + to_bytes(0)  # 640 feeReceivers: empty
            + to_bytes(0)  # 672 feeAmounts: empty
            + to_bytes(0)  # 704 permit: empty
            + to_bytes(0)  # 736 clientData: empty
        )

        class _Defs:
            network = make_eth_network()

            def get_token(self, address):
                return make_eth_token(symbol="TST", decimals=6, address=address)

        display_format = DisplayFormat(
            binding_context=None,
            func_sig=b"\x00\x00\x00\x00",
            provider_name=None,
            intent="Swap",
            parameter_definitions=[ABIValue.from_proto(execution)],
            field_definitions=[
                FieldDefinition(
                    (0, 3, 7),
                    "Amount to Send",
                    TokenAmountFormatter(token=PathOrConst(path=(0, 3, 0))),
                ),
                FieldDefinition((0, 3, 6), "Beneficiary", AddressNameFormatter),
            ],
        )

        parameters, fields = await_result(
            display_format.parse_calldata(memoryview(calldata), None, _Defs())
        )

        # the nested struct decoded, grandchild leaves included
        self.assertEqual(parameters[0][3][0], src_token)
        self.assertEqual(parameters[0][3][7], amount)
        self.assertEqual(parameters[0][3][2], [])  # empty srcReceivers

        label, fv = fields[0].label, fields[0].value

        formatted = fv.text()
        self.assertEqual(label, "Amount to Send")
        self.assertEqual(fv.token_addresses[0], src_token)
        self.assertEqual(fv.tokens[0].symbol, "TST")
        self.assertIn("2.5", formatted)

        label, formatted = _row(fields[1])
        self.assertEqual(label, "Beneficiary")
        self.assertEqual(formatted.lower(), "0x" + receiver.hex())

    def test_okx_dag_swap_array_of_structs_with_leaf_arrays(self):
        # okx `dagSwapByOrderId`s `paths`:
        #   (address[] mixAdapters, address[] assetTo, uint256[] rawData,
        #    bytes[] extraData, uint256 fromToken)[]
        # Two nested array levels - the outer array plus the arrays inside the
        # element struct - so it sits exactly on `_MAX_NESTED_ARRAYS` and must
        # pass. Its `smartSwap*` siblings add a third level and are rejected;
        # see test_okx_smart_swap_shape_rejected.
        node = ABIValue.from_proto(
            p_array(
                p_tuple(
                    [
                        p_array(p_atomic(EABIT.ABI_ADDRESS)),
                        p_array(p_atomic(EABIT.ABI_ADDRESS)),
                        p_array(p_atomic(EABIT.ABI_UINT256)),
                        p_array(p_dynamic(EABIT.ABI_BYTES)),
                        p_atomic(EABIT.ABI_UINT256),
                    ],
                )
            )
        )

        adapter = bytes.fromhex("2222222222222222222222222222222222222222")
        data = memoryview(
            to_bytes(32)  # 0   head -> array body at 32
            + to_bytes(1)  # 32  element count
            + to_bytes(32)  # 64  elem 0, rel 64 -> struct body at 96
            + to_bytes(160)  # 96  mixAdapters head, rel 96 -> 256
            + to_bytes(224)  # 128 assetTo     head, rel 96 -> 320
            + to_bytes(256)  # 160 rawData     head, rel 96 -> 352
            + to_bytes(288)  # 192 extraData   head, rel 96 -> 384
            + to_bytes(42)  # 224 fromToken
            + to_bytes(1)  # 256 mixAdapters count
            + pad_left(adapter)  # 288
            + to_bytes(0)  # 320 assetTo: empty
            + to_bytes(0)  # 352 rawData: empty
            + to_bytes(0)  # 384 extraData: empty
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [([adapter], [], [], [], 42)])
        self.assertEqual(consumed, 32)

    def test_flare_array_of_structs_with_nested_struct(self):
        # flare `initialiseWeightBasedClaims`:
        #   (bytes32[] merkleProof,
        #    (uint24 rewardEpochId, bytes20 beneficiary, uint120 amount,
        #     uint8 claimType) body)[] _proofs
        # A struct holding both a leaf array and a nested *static* struct. The
        # static struct occupies four words inline, so the element's field
        # heads are not one word apart - this is the shape that the old fixed
        # `i * 32` stride got wrong.
        body = p_tuple(
            [
                p_atomic(EABIT.ABI_UINT24),
                p_atomic(EABIT.ABI_BYTES20),
                p_atomic(EABIT.ABI_UINT120),
                p_atomic(EABIT.ABI_UINT8),
            ],
        )
        node = ABIValue.from_proto(
            p_array(
                p_tuple(
                    [p_array(p_atomic(EABIT.ABI_BYTES32)), body],
                )
            )
        )

        beneficiary = bytes.fromhex("3333333333333333333333333333333333333333")
        proof_leaf = bytes(range(32))
        data = memoryview(
            to_bytes(32)  # 0   head -> array body at 32
            + to_bytes(1)  # 32  element count
            + to_bytes(32)  # 64  elem 0, rel 64 -> struct body at 96
            + to_bytes(160)  # 96  merkleProof head, rel 96 -> 256
            + to_bytes(7)  # 128 body.rewardEpochId
            + pad_right(beneficiary)  # 160 body.beneficiary (bytes20)
            + to_bytes(99)  # 192 body.amount
            + to_bytes(1)  # 224 body.claimType
            + to_bytes(1)  # 256 merkleProof count
            + proof_leaf  # 288
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, [([proof_leaf], (7, beneficiary, 99, 1))])
        self.assertEqual(consumed, 32)

    def test_struct_field_may_be_an_array_of_structs(self):
        # (uint256 a, (address b, uint256 c)[] xs). No supported descriptor has
        # this shape, but the recursion admits it and the static element
        # struct gives the array a 64-byte stride.
        node = ABIValue.from_proto(
            p_tuple(
                [
                    p_atomic(EABIT.ABI_UINT256),
                    p_array(
                        p_tuple(
                            [
                                p_atomic(EABIT.ABI_ADDRESS),
                                p_atomic(EABIT.ABI_UINT256),
                            ],
                        )
                    ),
                ],
            )
        )

        addr = bytes.fromhex("4444444444444444444444444444444444444444")
        data = memoryview(
            to_bytes(32)  # 0   head -> struct body at 32
            + to_bytes(5)  # 32  a
            + to_bytes(64)  # 64  xs head, rel 32 -> array body at 96
            + to_bytes(1)  # 96  element count
            + pad_left(addr)  # 128 xs[0].b   (static struct, in place)
            + to_bytes(7)  # 160 xs[0].c
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, (5, [(addr, 7)]))
        self.assertEqual(consumed, 32)

    # --- nesting caps ---
    #
    # Two caps, bounding two different resources. `_MAX_NESTED_ARRAYS` (2)
    # bounds parse *work*: a tuple parses each field once so it adds, an array
    # parses its element subtree once per element so it multiplies, and the
    # element count comes from attacker-supplied calldata. `_MAX_ABI_NESTING`
    # (8) bounds the *recursion* itself, which is as deep as the tree whatever
    # the node types. Both values are hardcoded below - they are `const()` with
    # a leading underscore, so MicroPython keeps them compile-time only and
    # they cannot be imported.

    def test_three_nested_arrays_rejected(self):
        # Rejected by `_MAX_NESTED_ARRAYS`: each nested array level multiplies
        # the parse work by an attacker-controlled element count, so the cap is
        # what keeps the worst case at the order already reachable today.
        node = p_array(p_array(p_array(p_atomic(EABIT.ABI_UINT256))))
        with self.assertRaises(InvalidFormatDefinition):
            ABIValue.from_proto(node)

    def test_three_nested_arrays_through_tuple_rejected(self):
        # The array counter follows the root-to-leaf path, not the top level:
        # burying the same three array levels under a tuple does not launder
        # them past the cap.
        node = p_tuple(
            [p_array(p_array(p_array(p_atomic(EABIT.ABI_UINT256))))],
        )
        with self.assertRaises(InvalidFormatDefinition):
            ABIValue.from_proto(node)

    def test_sibling_arrays_do_not_accumulate(self):
        # (uint256[] a, uint256[] b): two arrays in one tuple sit on separate
        # paths, so each carries one array level, not two between them. Sibling
        # arrays add work; only nesting multiplies it.
        node = ABIValue.from_proto(
            p_tuple(
                [
                    p_array(p_atomic(EABIT.ABI_UINT256)),
                    p_array(p_atomic(EABIT.ABI_UINT256)),
                ],
            )
        )

        data = memoryview(
            to_bytes(32)  # 0   outer head -> struct body at 32
            + to_bytes(64)  # 32  field 0 head, rel to 32 -> array a at 96
            + to_bytes(160)  # 64  field 1 head, rel to 32 -> array b at 192
            + to_bytes(2)  # 96  a: count
            + to_bytes(1)  # 128
            + to_bytes(2)  # 160
            + to_bytes(1)  # 192 b: count
            + to_bytes(9)  # 224
        )
        parsed, consumed = node.parse(data, 0)

        self.assertEqual(parsed, ([1, 2], [9]))
        self.assertEqual(consumed, 32)

    def test_depth_cap_boundary(self):
        # `_MAX_ABI_NESTING` is 8 and the check is `depth > cap` with the root
        # at depth 0, so 8 wrapping tuples (leaf at depth 8) is the deepest
        # accepted and 9 is one too many. Pure tuple nesting costs no parse
        # work at all - one value per field - which is exactly why the array
        # cap cannot stand in for this one.
        def nest(n: int) -> "EthereumABIValueInfo":
            node = p_atomic(EABIT.ABI_UINT256)
            for _ in range(n):
                node = p_tuple([node])
            return node

        deepest_accepted = ABIValue.from_proto(nest(8))
        self.assertFalse(deepest_accepted.is_dynamic)
        self.assertEqual(deepest_accepted.head_size, 32)

        with self.assertRaises(InvalidFormatDefinition):
            ABIValue.from_proto(nest(9))

    def test_okx_smart_swap_shape_rejected(self):
        # okx `smartSwapByOrderId`s `batches` parameter:
        #   (address[], address[], uint256[], bytes[], uint256)[][]
        # Three array levels - the two on the parameter plus the one inside the
        # element struct - so it is over the cap and the whole display format
        # is dropped. This is the deferred case: it flips to accepted once
        # unreferenced parameters are pruned, since no field ever reads it.
        element = p_tuple(
            [
                p_array(p_atomic(EABIT.ABI_ADDRESS)),  # mixAdapters
                p_array(p_atomic(EABIT.ABI_ADDRESS)),  # assetTo
                p_array(p_atomic(EABIT.ABI_UINT256)),  # rawData
                p_array(p_dynamic(EABIT.ABI_BYTES)),  # extraData
                p_atomic(EABIT.ABI_UINT256),  # fromToken
            ],
        )
        with self.assertRaises(InvalidFormatDefinition):
            ABIValue.from_proto(p_array(p_array(element)))

    # --- shapes the decoder refuses ---

    def test_no_variant_set_rejected(self):
        with self.assertRaises(InvalidFormatDefinition):
            ABIValue.from_proto(EthereumABIValueInfo())

    def test_unknown_abi_type_rejected(self):
        # 99 is not a member of EthereumABIType.
        with self.assertRaises(InvalidFormatDefinition):
            ABIValue.from_proto(p_atomic(99))


@unittest.skipUnless(not utils.BITCOIN_ONLY, "altcoin")
class TestCrossChainToken(unittest.TestCase):
    """ERC-7730 `chainId` / `chainIdPath` on `tokenAmount` and `addressName`:
    a token living on a chain other than the transaction's (cross-chain swaps)
    is resolved against that chain's definitions, never the transaction's."""

    TOKEN = bytes.fromhex("3c499c542cef5e3811e1192ce70d8cc03d5c3359")
    NATIVE = b"\xee" * 20
    TX_CHAIN_ID = 1
    POLYGON = 137  # a built-in network
    UNKNOWN_CHAIN_ID = 7777777777  # no built-in network

    def setUp(self):
        self.requests = []
        self.lookups = []

    def _msg(
        self, supports_definition_request: bool = False
    ) -> "EthereumSignTxEIP1559":
        return make_msg(
            chain_id=self.TX_CHAIN_ID,
            supports_definition_request=supports_definition_request,
        )

    def _defs(self) -> "Any":
        """The transaction chain's definitions: no token may be looked up."""

        class _Defs:
            network = make_eth_network(chain_id=1, symbol="ETH")

            def get_token(self, address: bytes) -> "EthereumTokenInfo":
                raise AssertionError(
                    "cross-chain token looked up on the transaction's chain"
                )

        return _Defs()

    def _stub_request(
        self,
        token: "EthereumTokenInfo | None" = None,
        network: "EthereumNetworkInfo | None" = None,
    ) -> "patch":
        """Answer definition requests with `token` / `network` (or nothing),
        for the duration of a `with` block."""

        async def request_definitions(
            chain_id: int, token_address: bytes, func_sig: "bytes | None"
        ) -> "tuple[Any, None]":
            self.requests.append((chain_id, bytes(token_address), func_sig))
            if token is None and network is None:
                return None, None

            class _Received:
                def get_token(_, address: bytes) -> "EthereumTokenInfo":
                    if token is not None and address == token.address:
                        return token
                    return UNKNOWN_TOKEN

            received = _Received()
            received.network = network
            return received, None

        return patch(clear_signing_module, "request_definitions", request_definitions)

    def _walker(self, values: "dict | None" = None) -> "Callable":
        """A path walker over `values`, resolving `@.chainId` to the
        transaction's chain."""
        values = dict(values or {})
        values.setdefault(ContainerPath.ChainId, self.TX_CHAIN_ID)
        return lambda path: values[path]

    def _format(
        self,
        fmt: "FieldFormatter",
        amount: "Any" = 1_000_000,
        msg: "EthereumSignTxEIP1559 | None" = None,
        walker: "Callable | None" = None,
    ) -> "FormattedValue":
        return await_result(
            fmt.format(
                amount, msg or self._msg(), self._defs(), walker or self._walker()
            )
        )

    # --- from_proto ---

    def test_from_proto_chain_params(self):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Amount",
            formatter=FT.FORMATTER_TOKEN_AMOUNT,
            token_path=EthereumERC7730Path(path=[1]),
            chain_id_path=EthereumERC7730Path(path=[2]),
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertEqual(fmt.chain_id.path, (2,))
        self.assertIsNone(fmt.chain_id.const)

        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Token",
            formatter=FT.FORMATTER_ADDRESS_NAME,
            lookup_address=True,
            const_chain_id=self.POLYGON,
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertTrue(fmt.lookup_address)
        self.assertEqual(fmt.chain_id.const, self.POLYGON)
        self.assertIsNone(fmt.chain_id.path)

        # `@.chainId` is a container path
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Amount",
            formatter=FT.FORMATTER_TOKEN_AMOUNT,
            chain_id_path=EthereumERC7730Path(container_path=ContainerPath.ChainId),
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertEqual(fmt.chain_id.path, ContainerPath.ChainId)

    def test_from_proto_chain_params_rejected(self):
        # mutually exclusive
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Amount",
            formatter=FT.FORMATTER_TOKEN_AMOUNT,
            chain_id_path=EthereumERC7730Path(path=[1]),
            const_chain_id=self.POLYGON,
        )
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

        # meaningless on a formatter that looks nothing up: reject, not ignore
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Raw",
            formatter=FT.FORMATTER_RAW,
            const_chain_id=self.POLYGON,
        )
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

        # calldata: the chain of the embedded call
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[1]),
            label="Wrapped call",
            formatter=FT.FORMATTER_CALLDATA,
            callee_path=EthereumERC7730Path(path=[0]),
            const_chain_id=self.POLYGON,
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, CalldataFormatter)
        self.assertEqual(fmt.chain_id.const, self.POLYGON)

    # --- tokenAmount ---

    def test_same_chain_uses_transaction_definitions(self):
        # A chain ID equal to the transaction's is no override at all.
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.TOKEN),
            chain_id=PathOrConst(const=self.TX_CHAIN_ID),
        )
        defs = self._defs()
        defs.get_token = lambda address: make_eth_token(
            symbol="TST", decimals=6, address=address, chain_id=self.TX_CHAIN_ID
        )
        fv = await_result(fmt.format(1_000_000, self._msg(), defs, self._walker()))
        formatted = fv.text()
        self.assertEqual(formatted, "1 TST")
        self.assertEqual(fv.tokens[0].symbol, "TST")
        self.assertEqual(fv.token_addresses[0], self.TOKEN)
        self.assertEqual(self.requests, [])

    def test_cross_chain_unknown_token_tagged_with_chain(self):
        # no definition requests: the token stays unknown, tagged with its chain
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.TOKEN),
            chain_id=PathOrConst(const=self.POLYGON),
        )
        fv = self._format(fmt, 995)
        formatted = fv.text()
        self.assertEqual(formatted, "995 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertEqual(fv.other_chains[0], "Polygon")
        self.assertEqual(fv.token_addresses[0], self.TOKEN)

    def test_cross_chain_token_requested_on_its_chain(self):
        usdc = make_eth_token(
            symbol="USDC", decimals=6, address=self.TOKEN, chain_id=self.POLYGON
        )
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.TOKEN),
            chain_id=PathOrConst(const=self.POLYGON),
        )
        with self._stub_request(token=usdc, network=make_eth_network(chain_id=137)):
            fv = self._format(
                fmt, 2_500_000, self._msg(supports_definition_request=True)
            )
        formatted = fv.text()
        self.assertEqual(formatted, "2.5 USDC")
        self.assertIs(fv.tokens[0], usdc)
        # named by the network definition received along with the token
        self.assertEqual(fv.other_chains[0], "Fake network")
        self.assertEqual(fv.token_addresses[0], self.TOKEN)
        self.assertEqual(self.requests, [(self.POLYGON, self.TOKEN, None)])

    def test_cross_chain_token_not_found_on_its_chain(self):
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.TOKEN),
            chain_id=PathOrConst(const=self.POLYGON),
        )
        with self._stub_request():
            fv = self._format(fmt, 1, self._msg(supports_definition_request=True))
        self.assertTrue(fv.is_unknown_token(0))
        self.assertEqual(fv.other_chains[0], "Polygon")

    def test_cross_chain_native_known_network(self):
        # The other chain's native currency, symbol from its built-in network.
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.NATIVE),
            native_currency_address=[self.NATIVE],
            chain_id=PathOrConst(const=self.POLYGON),
        )
        fv = self._format(fmt, 10**18)
        formatted = fv.text()
        self.assertEqual(formatted, "1 POL")
        self.assertIsNone(fv.tokens[0])
        self.assertEqual(fv.other_chains[0], "Polygon")
        self.assertIsNone(fv.token_addresses[0])
        self.assertEqual(self.requests, [])

    def test_cross_chain_native_unknown_network(self):
        # Without the network the symbol is unknown: raw value, tagged chain.
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.NATIVE),
            native_currency_address=[self.NATIVE],
            chain_id=PathOrConst(const=self.UNKNOWN_CHAIN_ID),
        )
        fv = self._format(fmt, 10**18)
        formatted = fv.text()
        self.assertEqual(formatted, "1,000,000,000,000,000,000 Wei UNKN")
        self.assertTrue(fv.is_unknown_token(0))
        self.assertEqual(fv.other_chains[0], f"Unknown ({self.UNKNOWN_CHAIN_ID})")
        self.assertIsNone(fv.token_addresses[0])

    def test_cross_chain_native_network_requested(self):
        network = make_eth_network(
            chain_id=self.UNKNOWN_CHAIN_ID, symbol="FOO", slip44=1
        )
        fmt = TokenAmountFormatter(
            token=PathOrConst(const=self.NATIVE),
            native_currency_address=[self.NATIVE],
            chain_id=PathOrConst(const=self.UNKNOWN_CHAIN_ID),
        )
        with self._stub_request(network=network):
            fv = self._format(fmt, 10**18, self._msg(supports_definition_request=True))
        formatted = fv.text()
        self.assertEqual(formatted, "1 FOO")
        self.assertIsNone(fv.tokens[0])
        self.assertEqual(fv.other_chains[0], "Fake network")
        # only the network is wanted: the required token address is sent empty
        self.assertEqual(self.requests, [(self.UNKNOWN_CHAIN_ID, b"", None)])

    def test_chain_id_path(self):
        values = {
            (0,): self.TOKEN,
            (1,): self.POLYGON,
            ContainerPath.ChainId: self.TX_CHAIN_ID,
        }
        fmt = TokenAmountFormatter(
            token=PathOrConst(path=(0,)), chain_id=PathOrConst(path=(1,))
        )
        fv = self._format(fmt, walker=lambda path: values[path])
        self.assertEqual(fv.other_chains[0], "Polygon")

        # resolving to the transaction's chain is no override
        values[(1,)] = self.TX_CHAIN_ID
        defs = self._defs()
        defs.get_token = lambda address: UNKNOWN_TOKEN
        fv = await_result(fmt.format(1, self._msg(), defs, lambda path: values[path]))
        self.assertTrue(fv.is_unknown_token(0))
        self.assertIsNone(fv.other_chains[0])

        # a chain ID must be a uint64 > 0
        for bad in (0, 1 << 64, self.TOKEN, True, None):
            values[(1,)] = bad
            with self.assertRaises(InvalidFormatDefinition):
                self._format(fmt, walker=lambda path: values[path])

    def test_no_token_cross_chain(self):
        # a tokenless amount is still tagged with the chain it lives on
        fmt = TokenAmountFormatter(chain_id=PathOrConst(const=self.POLYGON))
        fv = self._format(fmt, 7)
        formatted = fv.text()
        self.assertEqual(formatted, "7 Wei UNKN")
        self.assertEqual(fv.other_chains[0], "Polygon")
        self.assertIsNone(fv.token_addresses[0])

    # --- display format lookup ---

    def test_display_format_requested_on_the_subcall_chain(self):
        # the host is asked about the callee on its own chain, not on the
        # transaction's: that is where its format is checked against
        func_sig = bytes.fromhex("12345678")  # no built-in format
        msg = self._msg(supports_definition_request=True)
        with self._stub_request():
            display_format = await_result(
                find_display_format(
                    func_sig, self.TOKEN, msg, nested=True, chain_id=self.POLYGON
                )
            )
        self.assertIsNone(display_format)
        self.assertEqual(self.requests, [(self.POLYGON, self.TOKEN, func_sig)])

    # --- FormattedValue ---

    def test_formatted_value_text(self):
        self.assertEqual(FormattedValue("1 ETH").text(), "1 ETH")
        with self.assertRaises(InvalidFormatDefinition):
            FormattedValue(None)
        # above the threshold, the message stands for the amount
        self.assertEqual(
            FormattedValue(AboveThreshold("Unlimited")).text(), "Unlimited"
        )

    def test_formatted_value_properties(self):
        network = make_eth_network(chain_id=1, symbol="ETH")

        # a plain value is a single property
        self.assertEqual(
            FormattedValue("1 ETH").to_properties("Amount", network),
            [("Amount", "1 ETH", None)],
        )

        # a known token on another chain: its chain is named
        token = make_eth_token(symbol="USDC", address=self.TOKEN)
        fv = FormattedValue(
            "1 USDC", token=token, token_address=self.TOKEN, other_chain="Polygon"
        )
        self.assertEqual(
            fv.to_properties("Amount", network),
            [
                ("Amount", "1 USDC", None),
                (f"{TR.words__chain} (USDC)", "Polygon", None),
            ],
        )

        # an unknown token: its address is shown, and its chain
        fv = FormattedValue(
            "1",
            token=UNKNOWN_TOKEN,
            token_address=self.TOKEN,
            other_chain="Polygon",
        )
        self.assertEqual(
            fv.to_properties("Amount", network),
            [
                ("Amount", "1", None),
                (
                    f"{TR.words__address} ({TR.ethereum__unknown_token})",
                    address_from_bytes(self.TOKEN, network),
                    None,
                ),
                (
                    f"{TR.words__chain} ({TR.ethereum__unknown_token})",
                    "Polygon",
                    None,
                ),
            ],
        )

        # a threshold message is shown as the value
        fv = FormattedValue(AboveThreshold("Unlimited"))
        self.assertEqual(
            fv.to_properties("Amount", network), [("Amount", "Unlimited", None)]
        )

    # --- addressName (tokenTicker) ---

    def test_address_name_looked_up_on_its_chain(self):
        async def lookup_known_address(
            chain_id: int, address: bytes, msg: "Any" = None
        ) -> "str | None":
            self.lookups.append((chain_id, bytes(address)))
            return "USD Coin" if chain_id == self.POLYGON else None

        with patch(clear_signing_module, "lookup_known_address", lookup_known_address):
            fmt = AddressNameFormatter(
                lookup_address=True, chain_id=PathOrConst(const=self.POLYGON)
            )
            fv = self._format(fmt, self.TOKEN)
            formatted = fv.text()
            self.assertEqual(formatted, "USD Coin")
            self.assertIsNone(fv.tokens[0])
            self.assertIsNone(fv.token_addresses[0])
            self.assertEqual(self.lookups, [(self.POLYGON, self.TOKEN)])

            # unknown on the other chain: the plain address
            fmt = AddressNameFormatter(
                lookup_address=True, chain_id=PathOrConst(const=self.UNKNOWN_CHAIN_ID)
            )
            formatted = self._format(fmt, self.TOKEN).text()
            self.assertEqual(formatted.lower(), "0x" + self.TOKEN.hex())

    # --- chainId formatter ---

    def test_chain_id_formatter_dispatch(self):
        info = EthereumERC7730FieldInfo(
            path=EthereumERC7730Path(path=[0]),
            label="Destination chain",
            formatter=FT.FORMATTER_CHAIN_ID,
        )
        fmt = FieldDefinition.from_proto(info).get_formatter()
        self.assertIsInstance(fmt, ChainIdFormatter)

        # the format takes no params
        info.const_chain_id = self.POLYGON
        with self.assertRaises(InvalidFormatDefinition):
            FieldDefinition.from_proto(info)

    def test_chain_id_formatter_current_chain(self):
        # `@.chainId` is named from the transaction's definitions
        result = self._format(ChainIdFormatter(), self.TX_CHAIN_ID)
        self.assertEqual(result.text(), "Fake network")
        self.assertIsNone(result.tokens[0])
        self.assertIsNone(result.token_addresses[0])
        self.assertEqual(self.requests, [])

    def test_chain_id_formatter_other_chain(self):
        fmt = ChainIdFormatter()
        msg = self._msg(supports_definition_request=True)

        # built-in network: no request
        formatted = self._format(fmt, self.POLYGON, msg).text()
        self.assertEqual(formatted, "Polygon")
        self.assertEqual(self.requests, [])

        # unknown network, not provided by the host: "Unknown (<chain ID>)"
        with self._stub_request():
            formatted = self._format(fmt, self.UNKNOWN_CHAIN_ID, msg).text()
        self.assertEqual(formatted, f"Unknown ({self.UNKNOWN_CHAIN_ID})")
        self.assertEqual(self.requests, [(self.UNKNOWN_CHAIN_ID, b"", None)])

        # unknown network, provided by the host
        with self._stub_request(
            network=make_eth_network(
                chain_id=self.UNKNOWN_CHAIN_ID, symbol="FOO", name="Foo chain"
            )
        ):
            formatted = self._format(fmt, self.UNKNOWN_CHAIN_ID, msg).text()
        self.assertEqual(formatted, "Foo chain")

        # unknown network, host can't be asked
        formatted = self._format(fmt, self.UNKNOWN_CHAIN_ID).text()
        self.assertEqual(formatted, f"Unknown ({self.UNKNOWN_CHAIN_ID})")

    def test_chain_id_formatter_invalid(self):
        fmt = ChainIdFormatter()
        # only uint64 > 0 integers
        for bad in (None, 0, -1, 1 << 64, b"\x01", "1", True):
            with self.assertRaises(InvalidFormatDefinition):
                self._format(fmt, bad)


if __name__ == "__main__":
    unittest.main()
