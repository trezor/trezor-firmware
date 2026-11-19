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

from typing import Any

import pytest

from trezorlib import btc, messages
from trezorlib.debuglink import DebugSession as Session
from trezorlib.debuglink import LayoutType, message_filters
from trezorlib.exceptions import Cancelled, TrezorFailure
from trezorlib.tools import parse_path

from ...common import is_core
from ...input_flows import (
    InputFlowConfirmAllWarnings,
    InputFlowSignMessageInfo,
    InputFlowSignMessagePagination,
    InputFlowSignVerifyMessageLong,
)

S = messages.InputScriptType


def case(
    id: str,
    *args: Any,
    models: str | None = None,
    altcoin: bool = False,
):
    marks = []
    if altcoin:
        marks.append(pytest.mark.altcoin)
    if models:
        marks.append(pytest.mark.models(models))
    return pytest.param(*args, id=id, marks=marks)


MESSAGE_NFKD = "Pr\u030ci\u0301s\u030cerne\u030c z\u030clut\u030couc\u030cky\u0301 ku\u030an\u030c u\u0301pe\u030cl d\u030ca\u0301belske\u0301 o\u0301dy za\u0301ker\u030cny\u0301 uc\u030cen\u030c be\u030cz\u030ci\u0301 pode\u0301l zo\u0301ny u\u0301lu\u030a"
MESSAGE_NFC = "P\u0159\xed\u0161ern\u011b \u017elu\u0165ou\u010dk\xfd k\u016f\u0148 \xfap\u011bl \u010f\xe1belsk\xe9 \xf3dy z\xe1ke\u0159n\xfd u\u010de\u0148 b\u011b\u017e\xed pod\xe9l z\xf3ny \xfal\u016f"
NFKD_NFC_SIGNATURE = "2046a0b46e81492f82e0412c73701b9740e6462c603575ee2d36c7d7b4c20f0f33763ca8cb3027ea8e1ce5e83fda8b6746fea8f5c82655d78fd419e7c766a5e17a"

VECTORS = (  # case name, coin_name, path, script_type, address, message, signature
    # ==== Bitcoin script types ====
    case(
        "p2pkh",
        "Bitcoin",
        "m/44h/0h/0h/0/0",
        S.SPENDADDRESS,
        False,
        "1JAd7XCBzGudGpJQSDSfpmJhiygtLQWaGL",
        "This is an example of a signed message.",
        "20fd8f2f7db5238fcdd077d5204c3e6949c261d700269cefc1d9d2dcef6b95023630ee617f6c8acf9eb40c8edd704c9ca74ea4afc393f43f35b4e8958324cbdd1c",
    ),
    case(
        "segwit-p2sh",
        "Bitcoin",
        "m/49h/0h/0h/0/0",
        S.SPENDP2SHWITNESS,
        False,
        "3L6TyTisPBmrDAj6RoKmDzNnj4eQi54gD2",
        "This is an example of a signed message.",
        "23744de4516fac5c140808015664516a32fead94de89775cec7e24dbc24fe133075ac09301c4cc8e197bea4b6481661d5b8e9bf19d8b7b8a382ecdb53c2ee0750d",
    ),
    case(
        "segwit-native",
        "Bitcoin",
        "m/84h/0h/0h/0/0",
        S.SPENDWITNESS,
        False,
        "bc1qannfxke2tfd4l7vhepehpvt05y83v3qsf6nfkk",
        "This is an example of a signed message.",
        "28b55d7600d9e9a7e2a49155ddf3cfdb8e796c207faab833010fa41fb7828889bc47cf62348a7aaa0923c0832a589fab541e8f12eb54fb711c90e2307f0f66b194",
    ),
    case(
        "p2pkh",
        "Bitcoin",
        "m/44h/0h/0h/0/0",
        S.SPENDADDRESS,
        True,
        "1JAd7XCBzGudGpJQSDSfpmJhiygtLQWaGL",
        "This is an example of a signed message.",
        "20fd8f2f7db5238fcdd077d5204c3e6949c261d700269cefc1d9d2dcef6b95023630ee617f6c8acf9eb40c8edd704c9ca74ea4afc393f43f35b4e8958324cbdd1c",
    ),
    case(
        "segwit-p2sh",
        "Bitcoin",
        "m/49h/0h/0h/0/0",
        S.SPENDP2SHWITNESS,
        True,
        "3L6TyTisPBmrDAj6RoKmDzNnj4eQi54gD2",
        "This is an example of a signed message.",
        "1f744de4516fac5c140808015664516a32fead94de89775cec7e24dbc24fe133075ac09301c4cc8e197bea4b6481661d5b8e9bf19d8b7b8a382ecdb53c2ee0750d",
    ),
    case(
        "segwit-native",
        "Bitcoin",
        "m/84h/0h/0h/0/0",
        S.SPENDWITNESS,
        True,
        "bc1qannfxke2tfd4l7vhepehpvt05y83v3qsf6nfkk",
        "This is an example of a signed message.",
        "20b55d7600d9e9a7e2a49155ddf3cfdb8e796c207faab833010fa41fb7828889bc47cf62348a7aaa0923c0832a589fab541e8f12eb54fb711c90e2307f0f66b194",
    ),
    # ==== NFKD vs NFC message - signatures must be identical ====
    case(
        "NFKD message",
        "Bitcoin",
        "m/44h/0h/0h/0/1",
        S.SPENDADDRESS,
        False,
        "1GWFxtwWmNVqotUPXLcKVL2mUKpshuJYo",
        MESSAGE_NFKD,
        NFKD_NFC_SIGNATURE,
    ),
    case(
        "NFC message",
        "Bitcoin",
        "m/44h/0h/0h/0/1",
        S.SPENDADDRESS,
        False,
        "1GWFxtwWmNVqotUPXLcKVL2mUKpshuJYo",
        MESSAGE_NFC,
        NFKD_NFC_SIGNATURE,
    ),
    # ==== T1 FW signing ====
    case(
        "t1 firmware path",
        "Bitcoin",
        "m/10026'/826421588'/2'/0'",
        S.SPENDADDRESS,
        False,
        "1FoHjQT6bAEu2FQGzTgqj4PBneoiCAk4ZN",
        b"BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
        "1f40ae58dd68480a2f39eecf4decfe79ceacde3f865502db67c083b8465b33535c0750d5377b7ac62e534f71c922cd029f659761f8ac99e859df36322c5b320eff",
        models="core",
    ),
    # ==== Testnet script types ====
    case(
        "p2pkh",
        "Testnet",
        "m/44h/1h/0h/0/0",
        S.SPENDADDRESS,
        False,
        "mvbu1Gdy8SUjTenqerxUaZyYjmveZvt33q",
        "This is an example of a signed message.",
        "2030cd7f116c0481d1936cfef48137fd23ee56aaf00787bfa08a94837466ec9909390c3efacfc56bae5782f1db4cf49ae05f242b5f62a47f871ec46bf1a3253e7f",
    ),
    case(
        "segwit-p2sh",
        "Testnet",
        "m/49h/1h/0h/0/0",
        S.SPENDP2SHWITNESS,
        False,
        "2N4Q5FhU2497BryFfUgbqkAJE87aKHUhXMp",
        "This is an example of a signed message.",
        "23ef39fd388c3425d6aaa04274dcd5c7dd4c283a411b616443474fbcde5dd966050d91bc7c57e9578f28efdd84c9a9bcba415f93c5727b5d3f2bf3de46d7084896",
    ),
    case(
        "segwit-native",
        "Testnet",
        "m/84h/1h/0h/0/0",
        S.SPENDWITNESS,
        False,
        "tb1qkvwu9g3k2pdxewfqr7syz89r3gj557l3uuf9r9",
        "This is an example of a signed message.",
        "27758b3393396ad9fe48f6ce81f63410145e7b2b69a5dfc1d48b5e6e623e91e08e3afb60bda1546f9c6f9fb5bd0a41887b784c266036dd4b4015a0abc1137daa1d",
    ),
    # ==== Altcoins ====
    case(
        "bcash",
        "Bcash",
        "m/44h/145h/0h/0/0",
        S.SPENDADDRESS,
        False,
        "bitcoincash:qr08q88p9etk89wgv05nwlrkm4l0urz4cyl36hh9sv",
        "This is an example of a signed message.",
        "1fda7733e666a4ab8ba86f3cfc3728d318ecf824a3bf99597570297aa131607c10316959136b2c500b2b478a73c563ba314c0b7b2a22065b6d9596118f246d360e",
        altcoin=True,
    ),
    case(
        "decred",
        "Decred",
        "m/44h/42h/0h/0/0",
        S.SPENDADDRESS,
        False,
        "DsZtHtXHwvNR3nWf1PqfxrEdnRJisKEyzp1",
        "This is an example of a signed message.",
        "206b1f8ba47ef9eaf87aa900e41ab1e97f67e8c09292faa4acf825228d074c4b774484046dcb1d9bbf0603045dbfb328c3e1b0c09c5ae133e89e604a67a1fc6cca",
        altcoin=True,
        models="t1b1,t2t1",
    ),
    case(
        "decred-empty",
        "Decred",
        "m/44h/42h/0h/0/0",
        S.SPENDADDRESS,
        False,
        "DsZtHtXHwvNR3nWf1PqfxrEdnRJisKEyzp1",
        "",
        "1fd2d57490b44a0361c7809768cad032d41ba1d4b7a297f935fc65ae05f71de7ea0c6c6fd265cc5154f1fa4acd7006b6a00ddd67fb7333c1594aff9120b3ba8024",
        altcoin=True,
        models="t1b1,t2t1",
    ),
)


VECTORS_LONG_MESSAGE = (
    # ==== Bitcoin with long message ====
    case(
        "p2pkh long message",
        "Bitcoin",
        "m/44h/0h/0h/0/0",
        S.SPENDADDRESS,
        False,
        "1JAd7XCBzGudGpJQSDSfpmJhiygtLQWaGL",
        "VeryLongMessage!" * 64,
        "200a46476ceb84d06ef5784828026f922c8815f57aac837b8c013007ca8a8460db63ef917dbebaebd108b1c814bbeea6db1f2b2241a958e53fe715cc86b199d9c3",
    ),
    case(
        "segwit-p2sh long message",
        "Bitcoin",
        "m/49h/0h/0h/0/0",
        S.SPENDP2SHWITNESS,
        False,
        "3L6TyTisPBmrDAj6RoKmDzNnj4eQi54gD2",
        "VeryLongMessage!" * 64,
        "236eadee380684f70749c52141c8aa7c3b6afd84d0e5f38cfa71823f3b1105a5f34e23834a5bb6f239ff28ad87f409f44e4ce6269754adc00388b19507a5d9386f",
    ),
    case(
        "segwit-native long message",
        "Bitcoin",
        "m/84h/0h/0h/0/0",
        S.SPENDWITNESS,
        False,
        "bc1qannfxke2tfd4l7vhepehpvt05y83v3qsf6nfkk",
        "VeryLongMessage!" * 64,
        "28c6f86e255eaa768c447d635d91da01631ac54af223c2c182d4fa3676cfecae4a199ad33a74fe04fb46c39432acb8d83de74da90f5f01123b3b7d8bc252bc7f71",
    ),
)


@pytest.mark.parametrize(
    "coin_name, path, script_type, no_script_type, address, message, signature", VECTORS
)
def test_signmessage(
    session: Session,
    coin_name: str,
    path: str,
    script_type: messages.InputScriptType,
    no_script_type: bool,
    address: str,
    message: str,
    signature: str,
):
    sig = btc.sign_message(
        session,
        coin_name=coin_name,
        n=parse_path(path),
        script_type=script_type,
        no_script_type=no_script_type,
        message=message,
    )
    assert sig.address == address
    assert sig.signature.hex() == signature


@pytest.mark.models("core")
@pytest.mark.parametrize(
    "coin_name, path, script_type, no_script_type, address, message, signature",
    VECTORS_LONG_MESSAGE,
)
def test_signmessage_long(
    session: Session,
    coin_name: str,
    path: str,
    script_type: messages.InputScriptType,
    no_script_type: bool,
    address: str,
    message: str,
    signature: str,
):
    with session.test_ctx as client:
        IF = InputFlowSignVerifyMessageLong(session)
        client.set_input_flow(IF.get())
        sig = btc.sign_message(
            session,
            coin_name=coin_name,
            n=parse_path(path),
            script_type=script_type,
            no_script_type=no_script_type,
            message=message,
        )
        assert sig.address == address
        assert sig.signature.hex() == signature


@pytest.mark.models("core")
@pytest.mark.parametrize(
    "coin_name, path, script_type, no_script_type, address, message, signature", VECTORS
)
def test_signmessage_info(
    session: Session,
    coin_name: str,
    path: str,
    script_type: messages.InputScriptType,
    no_script_type: bool,
    address: str,
    message: str,
    signature: str,
):
    with session.test_ctx as client, pytest.raises(Cancelled):
        IF = InputFlowSignMessageInfo(session)
        client.set_input_flow(IF.get())
        sig = btc.sign_message(
            session,
            coin_name=coin_name,
            n=parse_path(path),
            script_type=script_type,
            no_script_type=no_script_type,
            message=message,
            chunkify=True,
        )
        assert sig.address == address
        assert sig.signature.hex() == signature


MESSAGE_LENGTHS = (
    pytest.param("This is a very long message. " * 16, False, id="normal_text"),
    pytest.param("ThisIsAMessageWithoutSpaces" * 16, False, id="no_spaces"),
    pytest.param("ThisIsAMessageWithLongWords " * 16, False, id="long_words"),
    pytest.param(
        "This\nmessage\nhas\nnewlines\nafter\nevery\nsingle\nword", False, id="newlines"
    ),
    pytest.param(
        "Příšerně žluťoučký kůň úpěl ďábelské ódy. " * 16, True, id="utf_text"
    ),
    pytest.param("PříšerněŽluťoučkýKůňÚpělĎábelskéÓdy" * 16, True, id="utf_nospace"),
    pytest.param("1\n2\n3\n4\n5\n6\n7", False, id="single_line_over"),
)

MESSAGE_LENGTHS_ECKHART = (
    pytest.param("This is a very long message. " * 27, False, id="normal_text"),
    pytest.param("ThisIsAMessageWithoutSpaces" * 29, False, id="no_spaces"),
    pytest.param("ThisIsAMessageWithLongWords " * 28, False, id="long_words"),
    pytest.param(
        "This\nmessage\nhas\nnewlines\nafter\nevery\nsingle\none\nword",
        False,
        id="newlines",
    ),
    pytest.param(
        "Příšerně žluťoučký kůň úpěl ďábelské ódy. " * 19, True, id="utf_text"
    ),
    pytest.param("PříšerněŽluťoučkýKůňÚpělĎábelskéÓdy" * 23, True, id="utf_nospace"),
    pytest.param("1\n2\n3\n4\n5\n6\n7\n8\n9", False, id="single_line_over"),
)


def _pagination_test(session: Session, message: str, is_long: bool):

    with session.test_ctx as client:
        IF = (
            InputFlowSignVerifyMessageLong
            if is_long
            else InputFlowSignMessagePagination
        )(session)
        client.set_input_flow(IF.get())
        btc.sign_message(
            session,
            coin_name="Bitcoin",
            n=parse_path("m/44h/0h/0h/0/0"),
            message=message,
        )

    message_read = IF.message_read.replace(" ", "").replace("...", "")
    signed_message = message.replace("\n", "").replace(" ", "")

    if session.layout_type in (
        LayoutType.Bolt,
        LayoutType.Delizia,
        LayoutType.Eckhart,
    ):
        assert signed_message in message_read


@pytest.mark.models(
    "core",
    skip=["eckhart"],
    reason="Test with different parameters implemented for eckhart",
)
@pytest.mark.parametrize("message,is_long", MESSAGE_LENGTHS)
def test_signmessage_pagination(session: Session, message: str, is_long: bool):
    _pagination_test(session, message, is_long)


@pytest.mark.models("eckhart")
@pytest.mark.parametrize("message,is_long", MESSAGE_LENGTHS_ECKHART)
def test_signmessage_pagination_eckhart(session: Session, message: str, is_long: bool):
    _pagination_test(session, message, is_long)


@pytest.mark.models("core")
def test_signmessage_carriage_return(session: Session):
    # A carriage return is not a line break. It is shown as a char that cannot
    # be printed and the text around it stays visible. On T3T1, the return in
    # this message comes at the end of the last but one line of the first page,
    # where it used to hide the text around it.
    message = (
        "Loan agreement\n22 October 2026\nbetween me, Alice,\nand Bob and Carol.\n"
        "On 1 January 2027\nI will pay Bob 50 \rBTC, and Carol 1 BTC."
    )
    btc.sign_message(
        session,
        coin_name="Bitcoin",
        n=parse_path("m/44h/0h/0h/0/0"),
        message=message,
    )


@pytest.mark.models("t2t1", reason="Tailored to TT fonts and screen size")
def test_signmessage_pagination_trailing_newline(session: Session):
    message = "THIS\nMUST\nNOT\nBE\nPAGINATED\n"
    # The trailing newline must not cause a new paginated screen to appear.
    # The UI must be a single dialog without pagination.
    with session.test_ctx as client:
        client.set_expected_responses(
            [
                # expect address confirmation
                message_filters.ButtonRequest(code=messages.ButtonRequestType.Other),
                # expect a ButtonRequest for a single-page screen
                message_filters.ButtonRequest(pages=1),
                messages.MessageSignature,
            ]
        )
        btc.sign_message(
            session,
            coin_name="Bitcoin",
            n=parse_path("m/44h/0h/0h/0/0"),
            message=message,
        )


@pytest.mark.models("core")
def test_signmessage_codepoints(session: Session):
    # A char the font cannot print is drawn as its code point, `U+XXXX` with at
    # least four hex digits. Show code points of one to six significant digits,
    # in pairs between two printable chars, so that each code point is next to
    # both a printable char and another code point.
    codepoints = (0x1, 0x12, 0x103, 0x1004, 0x10005, 0x100006)
    pairs = zip(codepoints[::2], codepoints[1::2])
    message = " ".join(f"a{chr(first)}{chr(second)}b" for first, second in pairs)
    btc.sign_message(
        session,
        coin_name="Bitcoin",
        n=parse_path("m/44h/0h/0h/0/0"),
        message=message,
    )


def test_signmessage_path_warning(session: Session):
    message = "This is an example of a signed message."

    with session.test_ctx as client:
        client.set_expected_responses(
            [
                # expect a path warning
                message_filters.ButtonRequest(
                    code=messages.ButtonRequestType.UnknownDerivationPath
                ),
                message_filters.ButtonRequest(code=messages.ButtonRequestType.Other),
                message_filters.ButtonRequest(code=messages.ButtonRequestType.Other),
                messages.MessageSignature,
            ]
        )
        if is_core(session):
            IF = InputFlowConfirmAllWarnings(session)
            client.set_input_flow(IF.get())
        btc.sign_message(
            session,
            coin_name="Bitcoin",
            n=parse_path("m/86h/0h/0h/0/0"),
            message=message,
            script_type=messages.InputScriptType.SPENDWITNESS,
        )


MESSAGE = "This is an example of a signed message."


VECTORS_BIP48_SIGNS = (  # path, script_type
    # 0h is the legacy-multisig level; message signing is single-key, so it
    # signs as p2pkh and trezorctl sends SPENDADDRESS rather than SPENDMULTISIG
    pytest.param("m/48h/0h/0h/0h", S.SPENDADDRESS, id="account_0h-address"),
    pytest.param("m/48h/0h/0h/0h", S.SPENDP2SHWITNESS, id="account_0h-p2shsegwit"),
    pytest.param("m/48h/0h/0h/0h", S.SPENDWITNESS, id="account_0h-segwit"),
    pytest.param("m/48h/0h/0h/0h/0/0", S.SPENDADDRESS, id="leaf_0h-address"),
    # 1h is the P2SH-segwit level
    pytest.param("m/48h/0h/0h/1h", S.SPENDADDRESS, id="account_1h-address"),
    pytest.param("m/48h/0h/0h/1h", S.SPENDP2SHWITNESS, id="account_1h-p2shsegwit"),
    pytest.param("m/48h/0h/0h/1h", S.SPENDWITNESS, id="account_1h-segwit"),
    pytest.param("m/48h/0h/0h/1h/0/0", S.SPENDP2SHWITNESS, id="leaf_1h-p2shsegwit"),
    # 2h is the native-segwit level
    pytest.param("m/48h/0h/0h/2h", S.SPENDADDRESS, id="account_2h-address"),
    pytest.param("m/48h/0h/0h/2h", S.SPENDP2SHWITNESS, id="account_2h-p2shsegwit"),
    pytest.param("m/48h/0h/0h/2h", S.SPENDWITNESS, id="account_2h-segwit"),
    pytest.param("m/48h/0h/0h/2h/0/0", S.SPENDWITNESS, id="leaf_2h-segwit"),
)
VECTORS_BIP48_WARN = (  # path, script_type
    # A leaf whose script type does not match the level it hangs under is
    # below the export point, so it warns before signing
    pytest.param("m/48h/0h/0h/0h/0/0", S.SPENDP2SHWITNESS, id="leaf_0h-p2shsegwit"),
    pytest.param("m/48h/0h/0h/0h/0/0", S.SPENDWITNESS, id="leaf_0h-segwit"),
    pytest.param("m/48h/0h/0h/1h/0/0", S.SPENDADDRESS, id="leaf_1h-address"),
    pytest.param("m/48h/0h/0h/1h/0/0", S.SPENDWITNESS, id="leaf_1h-segwit"),
    pytest.param("m/48h/0h/0h/2h/0/0", S.SPENDADDRESS, id="leaf_2h-address"),
    pytest.param("m/48h/0h/0h/2h/0/0", S.SPENDP2SHWITNESS, id="leaf_2h-p2shsegwit"),
)


def _sign_message(
    session: Session,
    path: str,
    script_type: messages.InputScriptType,
    warns: bool,
):
    expected_responses = [
        (
            warns,
            message_filters.ButtonRequest(
                code=messages.ButtonRequestType.UnknownDerivationPath
            ),
        ),
        message_filters.ButtonRequest(code=messages.ButtonRequestType.Other),
        message_filters.ButtonRequest(code=messages.ButtonRequestType.Other),
        messages.MessageSignature,
    ]

    with session.test_ctx as client:
        client.set_expected_responses(expected_responses)
        if is_core(session):
            IF = InputFlowConfirmAllWarnings(session)
            client.set_input_flow(IF.get())
        sig = btc.sign_message(
            session,
            coin_name="Bitcoin",
            n=parse_path(path),
            message=MESSAGE,
            script_type=script_type,
        )

    assert sig.signature
    return sig


@pytest.mark.models("core")
@pytest.mark.parametrize("path, script_type", VECTORS_BIP48_SIGNS)
def test_signmessage_bip48_matrix_no_warning(
    session: Session,
    path: str,
    script_type: messages.InputScriptType,
):
    _sign_message(session, path, script_type, warns=False)


@pytest.mark.models("core")
@pytest.mark.parametrize("path, script_type", VECTORS_BIP48_WARN)
def test_signmessage_bip48_matrix_warning(
    session: Session,
    path: str,
    script_type: messages.InputScriptType,
):
    _sign_message(session, path, script_type, warns=True)


VECTORS_LENIENCY_SIGNS = (  # path, script_type
    # The BIP-45 cosigner node: PATTERN_BIP45 is unhardened below m/45'
    pytest.param("m/45h", S.SPENDADDRESS, id="cosigner_node-address"),
    pytest.param("m/45h", S.SPENDP2SHWITNESS, id="cosigner_node-p2shsegwit"),
    pytest.param("m/45h", S.SPENDWITNESS, id="cosigner_node-segwit"),
    pytest.param("m/45h/0/0/0", S.SPENDADDRESS, id="bip45_leaf"),
    # The Casa and Unchained-unhardened account level
    pytest.param("m/45h/0/0", S.SPENDADDRESS, id="casa_account-address"),
    pytest.param("m/45h/0/0", S.SPENDP2SHWITNESS, id="casa_account-p2shsegwit"),
    pytest.param("m/45h/0/0", S.SPENDWITNESS, id="casa_account-segwit"),
    # The Unchained hardened account level
    pytest.param("m/45h/0h/0h", S.SPENDADDRESS, id="unchained_account-address"),
    pytest.param("m/45h/0h/0h", S.SPENDP2SHWITNESS, id="unchained_account-p2shsegwit"),
    pytest.param("m/45h/0h/0h", S.SPENDWITNESS, id="unchained_account-segwit"),
    # Unchained, whose account level is hardened
    pytest.param("m/45h/0h/0h/1000000/0/0", S.SPENDADDRESS, id="unchained_leaf"),
    # An ordinary account node, where any wallet shares its xpub
    pytest.param("m/44h/0h/0h", S.SPENDADDRESS, id="bip44_account"),
    pytest.param("m/84h/0h/0h", S.SPENDWITNESS, id="bip84_account"),
    # An export point is reached under any signable script type
    pytest.param("m/44h/0h/0h", S.SPENDWITNESS, id="bip44_account-segwit"),
)
VECTORS_LENIENCY_FORBIDDEN = (  # path, script_type
    # A pattern with no hardened component has no export point, so the root
    # stays withheld
    pytest.param("m", S.SPENDADDRESS, id="root"),
    # The same holds deeper down: PATTERN_CASA_UNHARDENED is unhardened
    # throughout, so its account level is withheld even though its leaves sign
    pytest.param("m/49/0/0", S.SPENDP2SHWITNESS, id="casa_unhardened_account"),
    # Above the export point
    pytest.param("m/44h/0h", S.SPENDADDRESS, id="bip44_coin_type"),
    # Below the export point, but not a leaf: the grant is the node itself,
    # not its subtree
    pytest.param("m/44h/0h/0h/0", S.SPENDADDRESS, id="bip44_change"),
    # The export point of the right shape, but under the wrong coin_type
    pytest.param("m/44h/1h/0h", S.SPENDADDRESS, id="bip44_account-testnet"),
    # A message cannot be signed with SPENDTAPROOT, so no taproot export point
    # is granted, not even for a script type that could sign
    pytest.param("m/86h/0h/0h", S.SPENDADDRESS, id="bip86_account"),
)


@pytest.mark.models("core")
@pytest.mark.parametrize("path, script_type", VECTORS_LENIENCY_SIGNS)
def test_signmessage_leniency(
    session: Session,
    path: str,
    script_type: messages.InputScriptType,
):
    _sign_message(session, path, script_type, warns=False)


@pytest.mark.models("core")
@pytest.mark.parametrize("path, script_type", VECTORS_LENIENCY_FORBIDDEN)
def test_signmessage_forbidden(
    session: Session,
    path: str,
    script_type: messages.InputScriptType,
):
    with pytest.raises(TrezorFailure, match="Forbidden key path") as e:
        btc.sign_message(
            session,
            coin_name="Bitcoin",
            n=parse_path(path),
            message=MESSAGE,
            script_type=script_type,
        )
    assert e.value.code is messages.FailureType.DataError


@pytest.mark.models("core")
def test_signmessage_bip48_legacy_level_signs_as_p2pkh(session: Session):
    # The path alone reads as SPENDMULTISIG, but there is no multisig message
    # signature, so trezorctl sends the single-key analogue.
    from trezorlib.cli.btc import guess_script_type_from_path

    path = "m/48h/0h/0h/0h/0/0"
    assert guess_script_type_from_path(parse_path(path)) is S.SPENDMULTISIG

    sig = _sign_message(session, path, S.SPENDADDRESS, warns=False)
    assert sig.address.startswith("1")


@pytest.mark.models("core")
def test_signmessage_slip25_requires_unlock_path(session: Session):
    # The account-node grant must not reach the coinjoin account.
    with pytest.raises(TrezorFailure, match="Forbidden key path"):
        btc.sign_message(
            session,
            coin_name="Bitcoin",
            n=parse_path("m/10025h/0h/0h/1h"),
            message=MESSAGE,
            script_type=S.SPENDTAPROOT,
        )
