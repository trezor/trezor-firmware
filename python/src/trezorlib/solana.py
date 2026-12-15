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

from typing import TYPE_CHECKING, Any

from . import exceptions, messages
from .tools import workflow

if TYPE_CHECKING:
    from collections.abc import Callable

    from .client import Session


@workflow(capability=messages.Capability.Solana)
def get_public_key(
    session: Session,
    address_n: list[int],
    show_display: bool,
) -> bytes:
    return session.call(
        messages.SolanaGetPublicKey(address_n=address_n, show_display=show_display),
        expect=messages.SolanaPublicKey,
    ).public_key


def get_address(*args: Any, **kwargs: Any) -> str:
    return get_authenticated_address(*args, **kwargs).address


@workflow(capability=messages.Capability.Solana)
def get_authenticated_address(
    session: Session,
    address_n: list[int],
    show_display: bool,
    chunkify: bool = False,
) -> messages.SolanaAddress:
    return session.call(
        messages.SolanaGetAddress(
            address_n=address_n,
            show_display=show_display,
            chunkify=chunkify,
        ),
        expect=messages.SolanaAddress,
    )


@workflow(capability=messages.Capability.Solana)
def sign_tx(
    session: Session,
    address_n: list[int],
    serialized_tx: bytes,
    additional_info: messages.SolanaTxAdditionalInfo | None,
    payment_req: messages.PaymentRequest | None = None,
    chunkify: bool = False,
    get_recent_blockhash: Callable[[], bytes] | None = None,
) -> bytes:
    """Sign a transaction.

    If `get_recent_blockhash` is given, the device asks for a blockhash right
    before signing, after the user has reviewed the transaction, and signs the
    transaction with the returned blockhash in place of the one in `serialized_tx`.

    Do not pass `get_recent_blockhash` if the transaction uses a durable nonce or
    if other signers have already signed it. The device does not check either: the
    nonce would be replaced like a blockhash, which makes the transaction expire,
    and the existing signatures would not match the signed transaction.

    The device does not ask if the firmware does not support the replacement.
    `get_recent_blockhash` is then not called and the signature covers
    `serialized_tx` as it is.
    """
    resp = session.call(
        messages.SolanaSignTx(
            address_n=address_n,
            serialized_tx=serialized_tx,
            additional_info=additional_info,
            payment_req=payment_req,
            chunkify=chunkify,
            replace_blockhash=get_recent_blockhash is not None,
        )
    )

    if get_recent_blockhash is not None and isinstance(
        resp, messages.SolanaBlockhashRequest
    ):
        resp = session.call(messages.SolanaBlockhash(blockhash=get_recent_blockhash()))

    return messages.SolanaTxSignature.ensure_isinstance(resp).signature


@workflow(capability=messages.Capability.Solana)
def sign_message(
    session: Session,
    address_n: list[int],
    message: messages.SolanaOffchainMessageV1,
    chunkify: bool = False,
) -> messages.SolanaMessageSignature:
    return session.call(
        messages.SolanaSignMessage(
            address_n=address_n, message=message, chunkify=chunkify
        ),
        expect=messages.SolanaMessageSignature,
    )


@workflow(capability=messages.Capability.Solana)
def verify_message(
    session: Session,
    message: messages.SolanaOffchainMessageV1,
    signatures: list[bytes],
    chunkify: bool = False,
) -> bool:
    try:
        session.call(
            messages.SolanaVerifyMessage(
                message=message, signatures=signatures, chunkify=chunkify
            ),
            expect=messages.Success,
        )
        return True
    except exceptions.TrezorFailure:
        return False
