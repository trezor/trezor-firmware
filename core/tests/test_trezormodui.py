# flake8: noqa: F403,F405
from common import *  # isort:skip

from trezor import utils

if utils.USE_APP_LOADING:
    import trezormodui
    from trezormodui import (
        ADDRESS,
        AMOUNT,
        NOTE,
        REQUEST_DONE,
        REQUEST_REVIEW,
        REQUEST_VERIFY_ADDRESS,
        REQUEST_VERIFY_PUBKEY,
        STRONG,
        TEXT,
        TEXT_SOURCE,
        WARNING,
        deserialize_progress_message,
        deserialize_ui_message,
        encode_chunk_request,
        encode_ui_result,
    )

# An app's requests and core's answers as they cross IPC: rkyv archives of the
# SDK's own types (`TrezorUiEnumV1`, `ProgressV1`, `TrezorUiResultV1`,
# `UiChunkRequest`), exactly the bytes the firmware's half on the app's task
# writes and core reads. Each constant is printed, under the same name, by
# `print_decoder_fixtures` in the SDK's `src/traits/ui/tests_wire_fixtures.rs`,
# which also shows the values that went in. Never edit them by hand; when a wire
# type changes, print them anew from `sdk/crates/trezor-app-sdk` and paste:
#   cargo test --features test --lib traits::ui::tests_wire_fixtures \
#     -- --ignored --nocapture

# A review with one fact of each kind, a "Fee details" extra and a strong answer.
REVIEW = bytes.fromhex(
    "73656e6453656e645265736f75726365456e65726779416d6f756e74312e3554"
    "5258546f5452374e48716a654d657373616765436865636b206974556e6b6e6f"
    "776e000000000000c0ffffff08000000c0ffffff060000000000000000000000"
    "000000000000000001000000aaffffff06000000a8ffffff03000000a3ffffff"
    "0300000000000000000000000200000092ffffff020000008cffffff08000000"
    "000000000000000000000000000000000300000078ffffff0700000001040000"
    "0000000000000000000000000000000000000000040000005bffffff08000000"
    "000000000000000000000000000000000000000000000000050000003fffffff"
    "0700000000000000000000000000000000000000000000000000000046656520"
    "64657461696c73466565302e3100000000000000f3ffffff03000000eeffffff"
    "0300000000000000000000000000000000000000c8ffffff0b000000d4ffffff"
    "010000000000000098feffff0400000094feffff04000000ccfeffff06000000"
    "d4ffffff01000000010000000000000000000000000000000000000000000000"
    "0000000000000000"
)

# A review whose one fact is of the kind reserved for later.
REVIEW_RESERVED_FIELD = bytes.fromhex(
    "73656e6453656e64ff0000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000d0ffffff04000000ccffffff04000000"
    "c8ffffff01000000e4ffffff0000000000000000000000000000000000000000"
    "00000000000000000000000000000000"
)

# An address with its account and path, and a public key without them.
VERIFY_ADDRESS = bytes.fromhex(
    "616464726573735452374e48716a654163636f756e7420316d2f3434682f3139"
    "35682f306800000001000000d4ffffff07000000d3ffffff0800000001000000"
    "cfffffff0900000001000000ccffffff0d000000000000000000000000000000"
    "000000000000000000000000"
)
VERIFY_PUBKEY = bytes.fromhex(
    "7075626b65797870756236616263000002000000ecffffff06000000eaffffff"
    "0800000000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000"
)

DONE = bytes.fromhex(
    "646f6e655369676e6564000003000000f0ffffff04000000ecffffff06000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000"
)

# A request of the kind reserved for later.
RESERVED_REQUEST = bytes.fromhex(
    "ff00000000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "00000000"
)

# "Signing", 3 of 8.
PROGRESS = bytes.fromhex("5369676e696e6700f8ffffff070000000300000008000000")

# Core's answers.
RESULT_CONFIRMED = bytes.fromhex("00")
RESULT_CANCELLED = bytes.fromhex("01")
RESULT_SHOW_DETAILS = bytes.fromhex("02")
# 768 bytes of the fourth field, from byte 767.
CHUNK_REQUEST = bytes.fromhex("03000000ff02000000030000")


@unittest.skipUnless(utils.USE_APP_LOADING, "built without app loading")
class TestRequests(unittest.TestCase):
    """What core reads from an app's request: plain values, the kinds in core's
    own numbering."""

    def test_a_review_reads_every_kind_of_fact(self):
        kind, step, title, fields, extras, answer = deserialize_ui_message(data=REVIEW)
        self.assertEqual((kind, step, title), (REQUEST_REVIEW, "send", "Send"))
        self.assertEqual(
            fields,
            [
                (TEXT, "Resource", "Energy", None),
                (AMOUNT, "Amount", "1.5", "TRX"),
                (ADDRESS, "To", "TR7NHqje", None),
                (TEXT_SOURCE, "Message", 1025, None),  # its length, not its text
                (NOTE, None, "Check it", None),
                (WARNING, None, "Unknown", None),
            ],
        )
        self.assertEqual(extras, [("Fee details", [(TEXT, "Fee", "0.1", None)])])
        self.assertEqual(answer, STRONG)

    def test_a_verification_reads_its_account_and_path_if_any(self):
        self.assertEqual(
            deserialize_ui_message(data=VERIFY_ADDRESS),
            (
                REQUEST_VERIFY_ADDRESS,
                "address",
                "TR7NHqje",
                "Account 1",
                "m/44h/195h/0h",
            ),
        )
        self.assertEqual(
            deserialize_ui_message(data=VERIFY_PUBKEY),
            (REQUEST_VERIFY_PUBKEY, "pubkey", "xpub6abc", None, None),
        )

    def test_done(self):
        self.assertEqual(
            deserialize_ui_message(data=DONE), (REQUEST_DONE, "done", "Signed")
        )

    def test_a_kind_reserved_for_later_is_refused(self):
        for data in (RESERVED_REQUEST, REVIEW_RESERVED_FIELD):
            with self.assertRaises(ValueError):
                deserialize_ui_message(data=data)

    def test_bytes_that_are_not_a_request_are_refused(self):
        # rkyv writes the strings first and the request itself last. The step,
        # "send", is the first thing written: replace it with bytes that are
        # not UTF-8.
        not_utf8 = b"\xff\xfe\xfd\xfc" + REVIEW[4:]
        # In the request at the end: the list of fields as a relative offset
        # and a length (6), and the list of extras as an offset and a length
        # (1) followed by the answer (1, strong). Patch the fields' length past
        # the buffer, and the answer to a number that names none.
        fields = b"\xcc\xfe\xff\xff\x06\x00\x00\x00"
        answer = b"\xd4\xff\xff\xff\x01\x00\x00\x00\x01"
        too_many = REVIEW.replace(fields, fields[:4] + b"\xff\x00\x00\x00")
        unknown_answer = REVIEW.replace(answer, answer[:8] + b"\x09")
        self.assertNotEqual(too_many, REVIEW)
        self.assertNotEqual(unknown_answer, REVIEW)
        for data in (b"", REVIEW[:-8], not_utf8, too_many, unknown_answer, PROGRESS):
            with self.assertRaises(ValueError):
                deserialize_ui_message(data=data)
        with self.assertRaises(TypeError):
            deserialize_ui_message(data=123)

    def test_progress_reads_the_whole_state_of_the_bar(self):
        self.assertEqual(deserialize_progress_message(data=PROGRESS), ("Signing", 3, 8))
        with self.assertRaises(ValueError):
            deserialize_progress_message(data=PROGRESS[:-4])


@unittest.skipUnless(utils.USE_APP_LOADING, "built without app loading")
class TestAnswers(unittest.TestCase):
    """What core sends back, as the app reads it."""

    def test_decisions(self):
        for result, data in (
            (trezormodui.RESULT_CONFIRMED, RESULT_CONFIRMED),
            (trezormodui.RESULT_CANCELLED, RESULT_CANCELLED),
            (trezormodui.RESULT_SHOW_DETAILS, RESULT_SHOW_DETAILS),
        ):
            self.assertEqual(encode_ui_result(result=result), data)
        with self.assertRaises(ValueError):
            encode_ui_result(result=3)

    def test_a_chunk_request(self):
        self.assertEqual(
            encode_chunk_request(field=3, offset=767, length=768), CHUNK_REQUEST
        )


if __name__ == "__main__":
    unittest.main()
