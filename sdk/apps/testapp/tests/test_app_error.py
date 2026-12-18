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

import hashlib
import io
from functools import partial

import pytest

from trezorlib import device, exceptions, messages, protobuf, extapp
from trezorlib.debuglink import DebugSession as Session
from trezorlib.tools import parse_path

from . import testapp_ext
from .generated import messages as m
from .testapp_ext import (
    DEFAULT_BIP32_PATH,
    SdkError,
    assert_fails,
    raises,
    EXTAPP_MAPPING,
)

_, VALID_MESSAGE_BYTES = EXTAPP_MAPPING.encode(
    m.Hash(algorithm=m.HashAlgorithm.Sha256, chunks=[b"abc"])
)


def _message_id(msg: type[protobuf.MessageType]) -> int:
    """Get the message ID for a protobuf class."""
    assert msg.MESSAGE_WIRE_TYPE is not None
    return msg.MESSAGE_WIRE_TYPE


@pytest.mark.parametrize(
    "level",
    [
        messages.SafetyCheckLevel.PromptTemporarily,
        messages.SafetyCheckLevel.PromptAlways,
    ],
    ids=["prompt_temporarily", "prompt_always"],
)
def test_lowered_safety_checks(
    session: Session, instance: extapp.AppSession, level: messages.SafetyCheckLevel
):
    """Apps run with lowered safety checks too, but they can't see the level,
    so Core keeps their paths strict."""
    device.apply_settings(session, safety_checks=level)
    try:
        digest = testapp_ext.hash(instance, m.HashAlgorithm.Sha256, [b"abc"])
        assert digest == hashlib.sha256(b"abc").digest()

        # a mainnet path, outside the manifest
        address_n = parse_path("m/44h/0h/0h/0/0")
        for what, call in {
            "get_public_node": testapp_ext.get_public_node,
            "get_private_node": testapp_ext.get_private_node,
        }.items():
            assert_fails(
                what,
                partial(call, instance, address_n),
                SdkError.ServiceError,
            )
    finally:
        device.apply_settings(session, safety_checks=messages.SafetyCheckLevel.Strict)


def test_malformed_request(session: Session, instance: extapp.AppSession):
    """A request that doesn't decode is the host's error, not a crash."""
    request = messages.ExtAppMessage(
        instance_id=instance.instance_id,
        message_id=_message_id(m.Hash),
        # a varint longer than 10 bytes
        data=b"\xff" * 11,
    )
    with raises(SdkError.InvalidMessage):
        session.call(request, expect=messages.ExtAppResponse)


@pytest.mark.parametrize(
    "message_id",
    [_message_id(m.Digest), 0xFFFF],
    ids=["response_type", "unknown"],
)
def test_unknown_request(instance: extapp.AppSession, message_id: int):
    """The app answers a message id it doesn't handle with its own `Failure`:
    the host's mistake, neither a crash nor a Core failure."""
    message = messages.ExtAppMessage(
        instance_id=instance.instance_id,
        message_id=message_id,
        data=VALID_MESSAGE_BYTES,
    )
    response = instance.session.call(message, expect=messages.ExtAppResponse)
    failure_data = EXTAPP_MAPPING.decode(response.message_id, response.data)
    assert isinstance(failure_data, m.Failure)
    assert failure_data.code == m.FailureType.UnexpectedMessage
    assert failure_data.message == "Unexpected message"


def test_crashed_app_reports_app_error(instance: extapp.AppSession):
    """A crashed app reaches the host as a detail-less `AppError`."""
    with pytest.raises(exceptions.TrezorFailure) as e:
        testapp_ext.crash(instance)
    assert e.value.code == messages.FailureType.AppError
    # the app's own error text stays in the log
    assert e.value.message == "Application error"


def test_restarted_after_crash(instance: extapp.AppSession):
    """Core starts the app anew for every request, also after a crash."""
    with pytest.raises(exceptions.TrezorFailure):
        testapp_ext.crash(instance)
    digest = testapp_ext.hash(instance, m.HashAlgorithm.Sha256, [b"abc"])
    assert digest == hashlib.sha256(b"abc").digest()


def test_wrong_instance_id(instance: extapp.AppSession):
    instance.instance_id ^= 1
    with pytest.raises(exceptions.InvalidAppInstanceError):
        testapp_ext.hash(instance, m.HashAlgorithm.Sha256, [b"abc"])


def test_message_id_out_of_range(instance: extapp.AppSession):
    """App message ids are 16 bits."""
    message = messages.ExtAppMessage(
        instance_id=instance.instance_id,
        message_id=0x10000 | _message_id(m.Hash),
        data=VALID_MESSAGE_BYTES,
    )
    with pytest.raises(exceptions.TrezorFailure) as e:
        instance.session.call(message, expect=messages.ExtAppResponse)
    assert e.value.code == messages.FailureType.DataError
    assert e.value.message == "Invalid message ID"


def test_unrepresentable_argument(instance: extapp.AppSession):
    """The testapp refuses a parameter the SDK function's types can't hold, or
    one its heap can't, before calling the function: this checks the testapp,
    not the SDK."""
    calls = {
        "digest of 31 bytes": partial(
            testapp_ext.ecdsa_sign_digest,
            instance,
            parse_path(DEFAULT_BIP32_PATH),
            b"\x01" * 31,
        ),
        # the testapp's own limit, so the buffer fits in its heap
        "random buffer over 4 KiB": partial(
            testapp_ext.fill_random_buffer, instance, 4097
        ),
    }
    for what, call in calls.items():
        assert_fails(what, call, SdkError.InvalidArgument)
