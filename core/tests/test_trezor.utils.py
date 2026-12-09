# flake8: noqa: F403,F405
from common import *  # isort:skip


class TestUtils(unittest.TestCase):
    def test_chunks(self):
        c = list(utils.chunks(range(100), 7))
        for i in range(15):
            # need to check start, stop, step attrs until https://github.com/micropython/micropython/issues/2600 is resolved
            self.assertEqual(c[i].start, i * 7)
            self.assertEqual(c[i].stop, 100 if (i == 14) else (i + 1) * 7)
            self.assertEqual(c[i].step, 1)

    def test_truncate_utf8(self):
        self.assertEqual(utils.truncate_utf8("", 3), "")
        self.assertEqual(utils.truncate_utf8("a", 3), "a")
        self.assertEqual(utils.truncate_utf8("ab", 3), "ab")
        self.assertEqual(utils.truncate_utf8("abc", 3), "abc")
        self.assertEqual(utils.truncate_utf8("abcd", 3), "abc")
        self.assertEqual(utils.truncate_utf8("abcde", 3), "abc")
        self.assertEqual(utils.truncate_utf8("a\u0123", 3), "a\u0123")  # b'a\xc4\xa3'
        self.assertEqual(utils.truncate_utf8("a\u1234", 3), "a")  # b'a\xe1\x88\xb4'
        self.assertEqual(utils.truncate_utf8("ab\u0123", 3), "ab")  # b'ab\xc4\xa3'
        self.assertEqual(utils.truncate_utf8("ab\u1234", 3), "ab")  # b'ab\xe1\x88\xb4'
        self.assertEqual(utils.truncate_utf8("abc\u0123", 3), "abc")  # b'abc\xc4\xa3'
        self.assertEqual(
            utils.truncate_utf8("abc\u1234", 3), "abc"
        )  # b'abc\xe1\x88\xb4'
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 0), ""
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 1), ""
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 2), ""
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 3), "\u1234"
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 4), "\u1234"
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 5), "\u1234"
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 6), "\u1234\u5678"
        )  # b'\xe1\x88\xb4\xe5\x99\xb8
        self.assertEqual(
            utils.truncate_utf8("\u1234\u5678", 7), "\u1234\u5678"
        )  # b'\xe1\x88\xb4\xe5\x99\xb8

        # test ASCII
        self.assertEqual(utils.truncate_utf8("123", 4), "123")
        self.assertEqual(utils.truncate_utf8("123", 3), "123")
        self.assertEqual(utils.truncate_utf8("123", 2), "12")
        self.assertEqual(utils.truncate_utf8("123", 1), "1")
        self.assertEqual(utils.truncate_utf8("123", 0), "")

        # test non-ASCII
        self.assertEqual(utils.truncate_utf8("➀➁➂", 10), "➀➁➂")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 9), "➀➁➂")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 8), "➀➁")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 7), "➀➁")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 6), "➀➁")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 5), "➀")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 4), "➀")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 3), "➀")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 2), "")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 1), "")
        self.assertEqual(utils.truncate_utf8("➀➁➂", 0), "")

    def test_firmware_hash(self):
        if utils.INTERNAL_MODEL in (  # pylint: disable=internal-model-tuple-comparison
            "D002",
            "T3W1",
        ):
            self.assertEqual(
                utils.firmware_hash(),
                b"od\xd6\x0f)\xda\xdd#\xf08<Q\xa0\xc5\x95\xb4\xa4\xd7\xda\x95*\x1f<z\x03\xde\x14\x9f\x1fz9L",
            )
            self.assertEqual(
                utils.firmware_hash(b"0123456789abcdef"),
                b"\x9f\xb2q\xf1q\xcb\x9bj\x91[\xac\x9bb\xad\x80\xd21\x9fR\xdb\xaeu\x01\xdd\xb1\xd7\xdbC\xfd\xfa\xe8o",
            )
        else:
            self.assertEqual(
                utils.firmware_hash(),
                b"\xd2\xdb\x90\xa7jV6\xa7\x00N\xc3\xb4\x8eq\xa9U\xe0\xcb\xb2\xcbZo\xd7\xae\x9f\xbe\xf8F\xbc\x16l\x8c",
            )
            self.assertEqual(
                utils.firmware_hash(b"0123456789abcdef"),
                b"\xa0\x93@\x98\xa6\x80\xdb\x07m\xdf~\xe2'E\xf1\x19\xd8\xfd\xa4`\x10H\xf0_\xdbf\xa6N\xdd\xc0\xcf\xed",
            )

    def test_memzero(self):
        data = bytearray(range(10))
        utils.memzero(memoryview(data)[3:7])
        self.assertEqual(data, bytearray([0, 1, 2, 0, 0, 0, 0, 7, 8, 9]))
        utils.memzero(data)
        self.assertEqual(data, bytearray(10))

    def test_consteq(self):
        self.assertTrue(utils.consteq(b"", b""))
        self.assertFalse(utils.consteq(b"", b"\x42"))
        self.assertFalse(utils.consteq(b"\x42", b""))
        self.assertFalse(utils.consteq(b"hell", b"hello"))
        self.assertFalse(utils.consteq(b"hello", b"ello"))
        long1 = b"x" * 999 + b"y"
        long2 = b"x" * 1000
        self.assertFalse(utils.consteq(bytearray(long1), long2))
        self.assertFalse(utils.consteq(long1, bytearray(long2)))
        self.assertTrue(utils.consteq(long1, bytearray(long1)))
        self.assertTrue(utils.consteq(bytearray(long1), long1))
        self.assertFalse(utils.consteq(b"", long1))
        self.assertTrue(utils.consteq(memoryview(b"hello"), b"hello"))
        self.assertTrue(utils.consteq(b"hello", memoryview(b"hello")))

    def test_dump_protobuf_redacts_secrets(self):
        from trezor.messages import (
            DebugLinkDecision,
            DebugLinkState,
            HDNodeType,
            LoadDevice,
            PassphraseAck,
            TxAckInputWrapper,
            TxInput,
        )

        dump = utils.dump_protobuf(PassphraseAck(passphrase="hunter2"))
        self.assertNotIn("hunter2", dump)
        self.assertIn("passphrase: <redacted>", dump)

        # empty passphrase is not a secret and is useful for debugging
        dump = utils.dump_protobuf(PassphraseAck(passphrase=""))
        self.assertIn("passphrase: ''", dump)

        dump = utils.dump_protobuf(DebugLinkDecision(input="hunter2"))
        self.assertNotIn("hunter2", dump)
        self.assertIn("input: <redacted>", dump)

        # "DebugLinkDecision.input" must not match fields named input elsewhere
        tx_input = TxInput(prev_hash=b"\xee" * 32, prev_index=7, amount=12345)
        dump = utils.dump_protobuf(TxAckInputWrapper(input=tx_input))
        self.assertNotIn("<redacted>", dump)
        self.assertIn("input: TxInput {", dump)
        self.assertIn("amount: 12345", dump)

        dump = utils.dump_protobuf(
            LoadDevice(mnemonics=["all all all", "abandon abandon"], label="foo")
        )
        self.assertNotIn("all all", dump)
        self.assertNotIn("abandon", dump)
        self.assertIn("mnemonics: <redacted>", dump)
        self.assertIn("label: 'foo'", dump)

        # nested messages are redacted too
        node = HDNodeType(
            depth=0,
            fingerprint=0,
            child_num=0,
            chain_code=b"\xcc" * 32,
            private_key=b"\xaa" * 32,
            public_key=b"\x02" * 33,
        )
        dump = utils.dump_protobuf(
            DebugLinkState(
                mnemonic_secret=b"\xbb" * 16,
                reset_entropy=b"\xdd" * 32,
                node=node,
            )
        )
        self.assertNotIn("aaaa", dump)
        self.assertNotIn("bbbb", dump)
        self.assertNotIn("dddd", dump)
        self.assertNotIn("\\xaa", dump)
        self.assertNotIn("\\xbb", dump)
        self.assertNotIn("\\xdd", dump)
        self.assertIn("mnemonic_secret: <redacted>", dump)
        self.assertIn("reset_entropy: <redacted>", dump)
        self.assertIn("private_key: <redacted>", dump)
        self.assertIn("\\xcc", dump)  # chain_code is not redacted


if __name__ == "__main__":
    unittest.main()
