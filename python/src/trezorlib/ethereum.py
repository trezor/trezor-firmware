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

from __future__ import annotations

import re
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, AnyStr

from typing_extensions import Self

from . import exceptions, messages
from .tools import prepare_message_bytes, workflow

if TYPE_CHECKING:
    from .client import Session
    from .definitions import Source
    from .tools import Address


def int_to_big_endian(value: int) -> bytes:
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def decode_hex(value: str) -> bytes:
    if value.startswith(("0x", "0X")):
        return bytes.fromhex(value[2:])
    else:
        return bytes.fromhex(value)


def sanitize_typed_data(data: dict) -> dict:
    """Remove properties from a message object that are not defined per EIP-712."""
    REQUIRED_KEYS = ("types", "primaryType", "domain", "message")
    sanitized_data = {key: data[key] for key in REQUIRED_KEYS}
    sanitized_data["types"].setdefault("EIP712Domain", [])
    return sanitized_data


def is_array(type_name: str) -> bool:
    return type_name[-1] == "]"


def typeof_array(type_name: str) -> str:
    return type_name[: type_name.rindex("[")]


def parse_type_n(type_name: str) -> int:
    """Parse N from type<N>. Example: "uint256" -> 256."""
    match = re.search(r"\d+$", type_name)
    if match:
        return int(match.group(0))
    else:
        raise ValueError(f"Could not parse type<N> from {type_name}.")


def parse_array_n(type_name: str) -> int | None:
    """Parse N in type[<N>] where "type" can itself be an array type."""
    # sign that it is a dynamic array - we do not know <N>
    if type_name.endswith("[]"):
        return None

    start_idx = type_name.rindex("[") + 1
    return int(type_name[start_idx:-1])


def get_byte_size_for_int_type(int_type: str) -> int:
    return parse_type_n(int_type) // 8


def get_field_type(type_name: str, types: dict) -> messages.EthereumFieldType:
    data_type = None
    size = None
    entry_type = None
    struct_name = None

    if is_array(type_name):
        data_type = messages.EthereumDataType.ARRAY
        size = parse_array_n(type_name)
        member_typename = typeof_array(type_name)
        entry_type = get_field_type(member_typename, types)
        # Not supporting nested arrays currently
        if entry_type.data_type == messages.EthereumDataType.ARRAY:
            raise NotImplementedError("Nested arrays are not supported")
    elif type_name.startswith("uint"):
        data_type = messages.EthereumDataType.UINT
        size = get_byte_size_for_int_type(type_name)
    elif type_name.startswith("int"):
        data_type = messages.EthereumDataType.INT
        size = get_byte_size_for_int_type(type_name)
    elif type_name.startswith("bytes"):
        data_type = messages.EthereumDataType.BYTES
        size = None if type_name == "bytes" else parse_type_n(type_name)
    elif type_name == "string":
        data_type = messages.EthereumDataType.STRING
    elif type_name == "bool":
        data_type = messages.EthereumDataType.BOOL
    elif type_name == "address":
        data_type = messages.EthereumDataType.ADDRESS
    elif type_name in types:
        data_type = messages.EthereumDataType.STRUCT
        size = len(types[type_name])
        struct_name = type_name
    else:
        raise ValueError(f"Unsupported type name: {type_name}")

    return messages.EthereumFieldType(
        data_type=data_type,
        size=size,
        entry_type=entry_type,
        struct_name=struct_name,
    )


def encode_data(value: Any, type_name: str) -> bytes:
    if type_name.startswith("bytes"):
        return decode_hex(value)
    elif type_name == "string":
        return value.encode()
    elif type_name.startswith(("int", "uint")):
        byte_length = get_byte_size_for_int_type(type_name)
        return int(value).to_bytes(
            byte_length, "big", signed=type_name.startswith("int")
        )
    elif type_name == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"Invalid bool value - {value}")
        return int(value).to_bytes(1, "big")
    elif type_name == "address":
        return decode_hex(value)

    # We should be receiving only atomic, non-array types
    raise ValueError(f"Unsupported data type for direct field encoding: {type_name}")


# ====== Client functions ====== #


def get_address(*args: Any, **kwargs: Any) -> str:
    resp = get_authenticated_address(*args, **kwargs)
    assert resp.address is not None
    return resp.address


@workflow(capability=messages.Capability.Ethereum)
def get_authenticated_address(
    session: Session,
    n: Address,
    show_display: bool = False,
    encoded_network: bytes | None = None,
    chunkify: bool = False,
) -> messages.EthereumAddress:
    resp = session.call(
        messages.EthereumGetAddress(
            address_n=n,
            show_display=show_display,
            encoded_network=encoded_network,
            chunkify=chunkify,
        ),
        expect=messages.EthereumAddress,
    )
    return resp


@workflow(capability=messages.Capability.Ethereum)
def get_public_node(
    session: Session, n: Address, show_display: bool = False
) -> messages.EthereumPublicKey:
    return session.call(
        messages.EthereumGetPublicKey(address_n=n, show_display=show_display),
        expect=messages.EthereumPublicKey,
    )


def _answer_definition_request(
    source: Source,
    req: messages.EthereumDefinitionRequest,
) -> messages.EthereumDefinitionAck:
    """Answer a firmware `EthereumDefinitionRequest` from `source`."""
    if req.func_sig:
        encoded_display_format = source.get_eth_display_format(
            req.chain_id, req.token_address, req.func_sig
        )
        if encoded_display_format is None:
            return messages.EthereumDefinitionAck(definitions=None)
        return messages.EthereumDefinitionAck(
            definitions=messages.EthereumDefinitions(
                encoded_display_format=encoded_display_format,
            )
        )

    encoded_network = source.get_eth_network(req.chain_id)
    encoded_token = (
        source.get_eth_token(req.chain_id, req.token_address)
        if req.token_address is not None
        else None
    )
    if encoded_network is None and encoded_token is None:
        return messages.EthereumDefinitionAck(definitions=None)
    return messages.EthereumDefinitionAck(
        definitions=messages.EthereumDefinitions(
            encoded_network=encoded_network,
            encoded_token=encoded_token,
        )
    )


@dataclass
class SignTxResult:
    v: int
    r: bytes
    s: bytes
    auth7702_list: Sequence[Sequence[bytes]]  # non-empty for EIP-7702 transactions.

    def __getitem__(self, i: int) -> int | bytes:
        """Used for backwards compatiblity, to allow accessing and unpacking the signature tuple."""
        warnings.warn(
            "Ethereum signature is a dataclass (`SignTxResult`), not a tuple.",
            DeprecationWarning,
            stacklevel=2,
        )
        return (self.v, self.r, self.s)[i]

    @classmethod
    def from_response(cls, msg: messages.EthereumTxRequest) -> Self | None:
        if (
            msg.signature_v is not None
            and msg.signature_r is not None
            and msg.signature_s is not None
        ):
            # We got an EthereumTxRequest containing the signature which means we are done.
            return cls(
                v=msg.signature_v,
                r=msg.signature_r,
                s=msg.signature_s,
                auth7702_list=[i.items for i in msg.auth7702_list],
            )
        else:
            return None  # We are not done yet.


def _ethereum_sign_loop(
    session: Session,
    msg: messages.EthereumSignTx | messages.EthereumSignTxEIP1559,
    data: bytes,
    definition_source: Source | None,
) -> SignTxResult:
    """Shared request/response loop for sign_tx and sign_tx_eip1559."""
    response = session.call(msg)

    while True:
        if isinstance(response, messages.EthereumTxRequest):
            if (result := SignTxResult.from_response(response)) is not None:
                return result
            else:
                assert response.data_length is not None
                # We got an EthereumTxRequest asking for more data.
                data_length = response.data_length
                data, chunk = data[data_length:], data[:data_length]
                response = session.call(messages.EthereumTxAck(data_chunk=chunk))
        elif isinstance(response, messages.EthereumDefinitionRequest):
            # We are being asked for a function definition.
            if definition_source is not None:
                try:
                    # Response is a request for definitions.
                    ack = _answer_definition_request(definition_source, response)
                except Exception:
                    session.cancel()
                    raise
            else:
                ack = messages.EthereumDefinitionAck(
                    definitions=None,
                )
            response = session.call(ack)
        else:
            raise AssertionError("Unknown Ethereum request")


@workflow(capability=messages.Capability.Ethereum)
def sign_tx(
    session: Session,
    n: Address,
    nonce: int,
    gas_price: int,
    gas_limit: int,
    to: str,
    value: int,
    data: bytes | None = None,
    chain_id: int | None = None,
    tx_type: int | None = None,
    definitions: messages.EthereumDefinitions | None = None,
    chunkify: bool = False,
    payment_req: messages.PaymentRequest | None = None,
    supports_definition_request: bool | None = None,
    definition_source: Source | None = None,
) -> SignTxResult:
    if chain_id is None:
        raise exceptions.TrezorException("Chain ID cannot be undefined")

    msg = messages.EthereumSignTx(
        address_n=n,
        nonce=int_to_big_endian(nonce),
        gas_price=int_to_big_endian(gas_price),
        gas_limit=int_to_big_endian(gas_limit),
        value=int_to_big_endian(value),
        to=to,
        chain_id=chain_id,
        tx_type=tx_type,
        definitions=definitions,
        chunkify=chunkify,
        payment_req=payment_req,
        supports_definition_request=supports_definition_request,
    )

    if data is None:
        data = b""

    msg.data_length = len(data)
    data, chunk = data[1024:], data[:1024]
    msg.data_initial_chunk = chunk

    sig = _ethereum_sign_loop(session, msg, data, definition_source)
    # https://github.com/trezor/trezor-core/pull/311
    # Only signature bit returned. Recalculate signature_v.
    if sig.v <= 1:
        sig.v += 2 * chain_id + 35
    return sig


@workflow(capability=messages.Capability.Ethereum)
def sign_tx_eip1559(
    session: Session,
    n: Address,
    *,
    nonce: int,
    gas_limit: int,
    to: str,
    value: int,
    data: bytes = b"",
    chain_id: int,
    max_gas_fee: int,
    max_priority_fee: int,
    access_list: list[messages.EthereumAccessList] | None = None,
    definitions: messages.EthereumDefinitions | None = None,
    chunkify: bool = False,
    payment_req: messages.PaymentRequest | None = None,
    supports_definition_request: bool | None = None,
    definition_source: Source | None = None,
    auth7702: messages.EthereumAuth7702 | None = None,
) -> SignTxResult:
    length = len(data)
    data, chunk = data[1024:], data[:1024]
    msg = messages.EthereumSignTxEIP1559(
        address_n=n,
        nonce=int_to_big_endian(nonce),
        gas_limit=int_to_big_endian(gas_limit),
        value=int_to_big_endian(value),
        to=to,
        chain_id=chain_id,
        max_gas_fee=int_to_big_endian(max_gas_fee),
        max_priority_fee=int_to_big_endian(max_priority_fee),
        access_list=access_list,
        data_length=length,
        data_initial_chunk=chunk,
        definitions=definitions,
        chunkify=chunkify,
        payment_req=payment_req,
        supports_definition_request=supports_definition_request,
        auth7702=auth7702,
    )

    return _ethereum_sign_loop(session, msg, data, definition_source)


@workflow(capability=messages.Capability.Ethereum)
def sign_message(
    session: Session,
    n: Address,
    message: AnyStr,
    encoded_network: bytes | None = None,
    chunkify: bool = False,
) -> messages.EthereumMessageSignature:
    return session.call(
        messages.EthereumSignMessage(
            address_n=n,
            message=prepare_message_bytes(message),
            encoded_network=encoded_network,
            chunkify=chunkify,
        ),
        expect=messages.EthereumMessageSignature,
    )


@workflow(capability=messages.Capability.Ethereum)
def sign_typed_data(
    session: Session,
    n: Address,
    data: dict[str, Any],
    *,
    metamask_v4_compat: bool = True,
    definitions: messages.EthereumDefinitions | None = None,
    show_message_hash: bytes | None = None,
) -> messages.EthereumTypedDataSignature:
    data = sanitize_typed_data(data)
    types = data["types"]

    request = messages.EthereumSignTypedData(
        address_n=n,
        primary_type=data["primaryType"],
        metamask_v4_compat=metamask_v4_compat,
        definitions=definitions,
    )
    if show_message_hash is not None:
        request.show_message_hash = show_message_hash
    response = session.call(request)

    # Sending all the types
    while isinstance(response, messages.EthereumTypedDataStructRequest):
        struct_name = response.name

        members: list[messages.EthereumStructMember] = []
        for field in types[struct_name]:
            field_type = get_field_type(field["type"], types)
            struct_member = messages.EthereumStructMember(
                type=field_type,
                name=field["name"],
            )
            members.append(struct_member)

        request = messages.EthereumTypedDataStructAck(members=members)
        response = session.call(request)

    # Sending the whole message that should be signed
    while isinstance(response, messages.EthereumTypedDataValueRequest):
        root_index = response.member_path[0]
        # Index 0 is for the domain data, 1 is for the actual message
        if root_index == 0:
            member_typename = "EIP712Domain"
            member_data = data["domain"]
        elif root_index == 1:
            member_typename = data["primaryType"]
            member_data = data["message"]
        else:
            session.cancel()
            raise exceptions.TrezorException("Root index can only be 0 or 1")

        # It can be asking for a nested structure (the member path being [X, Y, Z, ...])
        # TODO: what to do when the value is missing (for example in recursive types)?
        for index in response.member_path[1:]:
            if isinstance(member_data, dict):
                member_def = types[member_typename][index]
                member_typename = member_def["type"]
                member_data = member_data[member_def["name"]]
            elif isinstance(member_data, list):
                member_typename = typeof_array(member_typename)
                member_data = member_data[index]

        # If we were asked for a list, first sending its length and we will be receiving
        # requests for individual elements later
        if isinstance(member_data, list):
            # Sending the length as uint16
            encoded_data = len(member_data).to_bytes(2, "big")
        else:
            encoded_data = encode_data(member_data, member_typename)

        request = messages.EthereumTypedDataValueAck(value=encoded_data)
        response = session.call(request)

    return messages.EthereumTypedDataSignature.ensure_isinstance(response)


@workflow(capability=messages.Capability.Ethereum)
def verify_message(
    session: Session,
    address: str,
    signature: bytes,
    message: AnyStr,
    chunkify: bool = False,
) -> bool:
    try:
        session.call(
            messages.EthereumVerifyMessage(
                address=address,
                signature=signature,
                message=prepare_message_bytes(message),
                chunkify=chunkify,
            ),
            expect=messages.Success,
        )
        return True
    except exceptions.TrezorFailure:
        return False


@workflow(capability=messages.Capability.Ethereum)
def sign_typed_data_hash(
    session: Session,
    n: Address,
    domain_hash: bytes,
    message_hash: bytes | None,
    encoded_network: bytes | None = None,
) -> messages.EthereumTypedDataSignature:
    return session.call(
        messages.EthereumSignTypedHash(
            address_n=n,
            domain_separator_hash=domain_hash,
            message_hash=message_hash,
            encoded_network=encoded_network,
        ),
        expect=messages.EthereumTypedDataSignature,
    )


@workflow(capability=messages.Capability.Ethereum_EIP7702)
def sign_auth_eip7702(
    session: Session,
    n: Address,
    *,
    delegate: str,
    chain_id: int,
    nonce: int,
    encoded_network: bytes | None = None,
) -> messages.EthereumAuth7702Signature:
    """Sign a standalone EIP-7702 authorization of `delegate` (all zeroes to revoke).

    `nonce` is the nonce of the authorizing account at the time the authorization is
    processed: its current nonce, unless the same account also sends the transaction.
    """
    return session.call(
        messages.EthereumSignAuth7702(
            address_n=n,
            chain_id=chain_id,
            delegate=delegate,
            nonce=nonce,
            definitions=messages.EthereumDefinitions(encoded_network=encoded_network),
        ),
        expect=messages.EthereumAuth7702Signature,
    )
