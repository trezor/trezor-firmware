import io
from typing import TYPE_CHECKING, Any

from trezorlib import exceptions, protobuf
from trezorlib.messages import ExtAppMessage, ExtAppResponse, Failure
from trezorlib.protobuf import load_message

from .generated import messages as tron_messages

if TYPE_CHECKING:
    from trezorlib.client import Session
    from trezorlib.tools import Address

    TronMessageType = (
        tron_messages.TronTransferContract
        | tron_messages.TronTriggerSmartContract
        | tron_messages.TronFreezeBalanceV2Contract
        | tron_messages.TronUnfreezeBalanceV2Contract
        | tron_messages.TronWithdrawUnfreeze
        | tron_messages.TronWithdrawBalance
        | tron_messages.TronVoteWitnessContract
        | tron_messages.TronDelegateResourceContract
        | tron_messages.TronUnDelegateResourceContract
    )


def message_id(msg: type[protobuf.MessageType] | protobuf.MessageType) -> int:
    """Return app-specific numeric message ID for a message class or instance."""
    if isinstance(msg, type):
        name = msg.__name__
    else:
        name = msg.__class__.__name__

    try:
        return int(tron_messages.MessageType[name])
    except KeyError as e:
        raise ValueError(f"Unknown message type: {name}") from e


def message_type(msg_id: int) -> type[protobuf.MessageType]:
    """Convert message ID (int) to message class type."""
    try:
        enum_name = tron_messages.MessageType(msg_id).name
        return getattr(tron_messages, enum_name)
    except ValueError as e:
        raise ValueError(f"Unknown message ID: {msg_id}") from e


def call_ext(
    session: "Session",
    instance_id: int,
    *,
    msg_data: protobuf.MessageType,
    expect: list[type[protobuf.MessageType]],
    timeout: float | None = None,
) -> Any:
    """Call a method on this session, process and return the response."""

    # Serialize to bytes
    buf = io.BytesIO()
    protobuf.dump_message(buf, msg_data)

    msg = ExtAppMessage(
        instance_id=instance_id,
        message_id=message_id(msg_data),
        data=buf.getvalue(),
    )
    if session.is_invalid:
        raise exceptions.InvalidSessionError(session.id)
    with session:
        resp = session.client._call(
            session, msg, expect=ExtAppResponse, timeout=timeout
        )
        buf = io.BytesIO(resp.data)

        assert isinstance(expect, list)
        assert len(expect) > 0

        expect_ids = [message_id(cls) for cls in expect]
        try:
            # Find the index of the matching message ID
            idx = expect_ids.index(resp.message_id)

            return protobuf.load_message(buf, expect[idx])
        except Exception:
            raise exceptions.TrezorFailure(
                failure=Failure(message="Unexpected response type")
            )


DEFAULT_BIP32_PATH = "m/44h/195h/0h/0/0"


def from_raw_data(
    raw_data: bytes,
) -> tuple[tron_messages.TronSignTx, "TronMessageType"]:
    raw_tx = load_message(io.BytesIO(raw_data), tron_messages.TronRawTransaction)
    tx = tron_messages.TronSignTx(
        ref_block_bytes=raw_tx.ref_block_bytes,
        ref_block_hash=raw_tx.ref_block_hash,
        expiration=raw_tx.expiration,
        timestamp=raw_tx.timestamp,
        fee_limit=raw_tx.fee_limit,
        data=raw_tx.data,
    )

    if len(raw_tx.contract) != 1:
        raise ValueError("Only single contract transactions are supported.")

    contract_type = raw_tx.contract[0].type
    parameter_value = raw_tx.contract[0].parameter.value

    if contract_type == tron_messages.TronRawContractType.TransferContract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronTransferContract,
        )
        contract = tron_messages.TronTransferContract(
            to_address=raw_contract.to_address,
            owner_address=raw_contract.owner_address,
            amount=raw_contract.amount,
        )
    elif contract_type == tron_messages.TronRawContractType.TriggerSmartContract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronTriggerSmartContract,
        )
        contract = tron_messages.TronTriggerSmartContract(
            owner_address=raw_contract.owner_address,
            contract_address=raw_contract.contract_address,
            data=raw_contract.data,
            call_value=raw_contract.call_value,
        )
    elif contract_type == tron_messages.TronRawContractType.FreezeBalanceV2Contract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronFreezeBalanceV2Contract,
        )
        contract = tron_messages.TronFreezeBalanceV2Contract(
            owner_address=raw_contract.owner_address,
            balance=raw_contract.balance,
            resource=raw_contract.resource,
        )
    elif contract_type == tron_messages.TronRawContractType.UnfreezeBalanceV2Contract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronUnfreezeBalanceV2Contract,
        )
        contract = tron_messages.TronUnfreezeBalanceV2Contract(
            owner_address=raw_contract.owner_address,
            balance=raw_contract.balance,
            resource=raw_contract.resource,
        )
    elif (
        contract_type
        == tron_messages.TronRawContractType.WithdrawExpireUnfreezeContract
    ):
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronWithdrawUnfreeze,
        )
        contract = tron_messages.TronWithdrawUnfreeze(
            owner_address=raw_contract.owner_address,
        )
    elif contract_type == tron_messages.TronRawContractType.WithdrawBalanceContract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronWithdrawBalance,
        )
        contract = tron_messages.TronWithdrawBalance(
            owner_address=raw_contract.owner_address,
        )
    elif contract_type == tron_messages.TronRawContractType.VoteWitnessContract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronVoteWitnessContract,
        )
        contract = tron_messages.TronVoteWitnessContract(
            owner_address=raw_contract.owner_address, votes=raw_contract.votes
        )
    elif contract_type == tron_messages.TronRawContractType.DelegateResourceContract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronDelegateResourceContract,
        )
        contract = tron_messages.TronDelegateResourceContract(
            owner_address=raw_contract.owner_address,
            receiver_address=raw_contract.receiver_address,
            balance=raw_contract.balance,
            resource=raw_contract.resource,
            lock_period=raw_contract.lock_period,
            lock=raw_contract.lock,
        )
    elif contract_type == tron_messages.TronRawContractType.UnDelegateResourceContract:
        raw_contract = load_message(
            io.BytesIO(parameter_value),
            tron_messages.TronUnDelegateResourceContract,
        )
        contract = tron_messages.TronUnDelegateResourceContract(
            owner_address=raw_contract.owner_address,
            receiver_address=raw_contract.receiver_address,
            balance=raw_contract.balance,
            resource=raw_contract.resource,
        )
    else:
        raise ValueError(f"Unsupported contract type: {contract_type}")

    return tx, contract


# ====== Client functions ====== #


def get_address(*args: Any, **kwargs: Any) -> str:
    return get_authenticated_address(*args, **kwargs).address


def get_authenticated_address(
    session: "Session",
    instance_id: int,
    address_n: "Address",
    show_display: bool = False,
    chunkify: bool = False,
) -> tron_messages.TronAddress:
    return call_ext(
        session,
        instance_id,
        msg_data=tron_messages.TronGetAddress(
            address_n=address_n, show_display=show_display, chunkify=chunkify
        ),
        expect=[tron_messages.TronAddress],
    )


def sign_tx(
    session: "Session",
    instance_id: int,
    tx: tron_messages.TronSignTx,
    contract: "TronMessageType",
    address_n: "Address",
    chunkify: bool = False,
) -> tron_messages.TronSignature:
    tx.address_n = address_n
    tx.chunkify = chunkify

    print("Tron: calling sign_tx with tx:", tx)

    resp = call_ext(
        session, instance_id, msg_data=tx, expect=[tron_messages.TronContractRequest]
    )

    print("Tron: got contract request:", resp)
    print("Tron: sending contract:", contract, "with type:", type(contract))

    resp = call_ext(
        session,
        instance_id,
        msg_data=contract,
        expect=[tron_messages.TronSignature],
    )
    print("Tron: got signature:", resp)
    return resp
