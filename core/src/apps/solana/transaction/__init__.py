from micropython import const
from typing import TYPE_CHECKING

from trezor.crypto import base58
from trezor.utils import BufferReader
from trezor.wire import DataError

from apps.common.readers import read_uint16_le, read_uint32_le, read_uint64_le

from ..constants import (
    BLOCKHASH_SIZE,
    MICROLAMPORTS_PER_LAMPORT,
    SOLANA_BASE_FEE_LAMPORTS,
    SOLANA_BUILTIN_INSTRUCTION_COMPUTE_UNIT_LIMIT,
    SOLANA_BUILTIN_PROGRAM_IDS,
    SOLANA_DEFAULT_INSTRUCTION_COMPUTE_UNIT_LIMIT,
    SOLANA_MAX_COMPUTE_UNIT_LIMIT,
)
from ..types import AddressType, is_address_reference
from .instruction import Instruction
from .instructions import (
    COMPUTE_BUDGET_PROGRAM_ID,
    COMPUTE_BUDGET_PROGRAM_ID_INS_SET_COMPUTE_UNIT_LIMIT,
    COMPUTE_BUDGET_PROGRAM_ID_INS_SET_COMPUTE_UNIT_PRICE,
    get_instruction,
    get_instruction_id_length,
)
from .parse import parse_block_hash, parse_pubkey, parse_var_int

if TYPE_CHECKING:
    from buffer_types import AnyBytes

    from ..types import Account, Address, AddressReference, RawInstruction


# Config mask bits of v1 transactions, the config values follow in this order:
# https://github.com/anza-xyz/solana-sdk/blob/891412dceb0a7d3d4116ac295eef519882138090/message/src/versions/v1/config.rs
_CONFIG_PRIORITY_FEE = const(0b0_0011)  # u64, both bits must be set
_CONFIG_COMPUTE_UNIT_LIMIT = const(0b0_0100)  # u32
_CONFIG_LOADED_ACCOUNTS_DATA_SIZE_LIMIT = const(0b0_1000)  # u32
_CONFIG_HEAP_SIZE = const(0b1_0000)  # u32
_CONFIG_KNOWN_BITS = const(
    _CONFIG_PRIORITY_FEE
    | _CONFIG_COMPUTE_UNIT_LIMIT
    | _CONFIG_LOADED_ACCOUNTS_DATA_SIZE_LIMIT
    | _CONFIG_HEAP_SIZE
)

# Program id index (u8), number of account indexes (u8), and data length (u16).
_V1_INSTRUCTION_HEADER_SIZE = const(4)


class Fee:
    def __init__(
        self,
        base: int,
        priority: int,
        rent: int,
    ) -> None:
        self.base = base
        self.priority = priority
        self.rent = rent
        self.total = base + priority + rent


class Transaction:
    blind_signing = False
    required_signers_count = 0

    version: int | None = None

    addresses: list[Address]

    blockhash: bytes
    # Offset of the blockhash in the serialized transaction.
    blockhash_offset: int

    raw_instructions: list[RawInstruction]
    instructions: list[Instruction]

    address_lookup_tables_rw_addresses: list[AddressReference]
    address_lookup_tables_ro_addresses: list[AddressReference]

    # Priority fee in lamports set in the config of v1 transactions.
    config_priority_fee: int

    def __init__(self, serialized_tx: AnyBytes) -> None:
        self._parse_transaction(serialized_tx)
        self._create_instructions()
        self._check_compute_budget_instructions()
        self._determine_if_blind_signing()

    def _parse_transaction(self, serialized_tx: AnyBytes) -> None:
        serialized_tx_reader = BufferReader(serialized_tx)
        self._parse_header(serialized_tx_reader)

        if self.version == 1:
            self._parse_body_v1(serialized_tx_reader)
        else:
            self._parse_body_legacy_v0(serialized_tx_reader)

        if serialized_tx_reader.remaining_count() != 0:
            raise DataError("Invalid transaction")

    def _parse_header(self, serialized_tx_reader: BufferReader) -> None:
        if serialized_tx_reader.peek() & 0b10000000:
            self.version = serialized_tx_reader.get() & 0b01111111
            # only versions 0 and 1 are supported
            if self.version > 1:
                raise DataError("Unsupported transaction version")

        self.required_signers_count: int = serialized_tx_reader.get()
        self.num_signature_read_only_addresses: int = serialized_tx_reader.get()
        self.num_read_only_addresses: int = serialized_tx_reader.get()

    def _parse_body_legacy_v0(self, serialized_tx_reader: BufferReader) -> None:
        """Parses the rest of legacy and v0 transactions."""
        num_of_addresses = parse_var_int(serialized_tx_reader)
        self._parse_addresses(serialized_tx_reader, num_of_addresses)

        self._parse_blockhash(serialized_tx_reader)

        self._parse_instructions_legacy_v0(serialized_tx_reader)

        self._parse_address_lookup_tables(serialized_tx_reader)

    def _parse_body_v1(self, serialized_tx_reader: BufferReader) -> None:
        config_mask = read_uint32_le(serialized_tx_reader)

        self._parse_blockhash(serialized_tx_reader)

        num_of_instructions = serialized_tx_reader.get()
        num_of_addresses = serialized_tx_reader.get()
        self._parse_addresses(serialized_tx_reader, num_of_addresses)

        self._parse_config(serialized_tx_reader, config_mask)

        self._parse_instructions_v1(serialized_tx_reader, num_of_instructions)

        # v1 has no address lookup tables.
        self.address_lookup_tables_rw_addresses = []
        self.address_lookup_tables_ro_addresses = []

    def _parse_blockhash(self, serialized_tx_reader: BufferReader) -> None:
        self.blockhash_offset = serialized_tx_reader.offset
        self.blockhash = parse_block_hash(serialized_tx_reader)

    def _parse_addresses(
        self, serialized_tx_reader: BufferReader, num_of_addresses: int
    ) -> None:
        if self.num_signature_read_only_addresses >= self.required_signers_count:
            raise DataError("At least one writable signer required")
        if (
            num_of_addresses
            < self.required_signers_count + self.num_read_only_addresses
        ):
            raise DataError("Not enough addresses")

        addresses: list[Address] = []
        for i in range(num_of_addresses):
            if i < self.required_signers_count - self.num_signature_read_only_addresses:
                type = AddressType.AddressSig
            elif i < self.required_signers_count:
                type = AddressType.AddressSigReadOnly
            elif i < num_of_addresses - self.num_read_only_addresses:
                type = AddressType.AddressRw
            else:
                type = AddressType.AddressReadOnly

            address = parse_pubkey(serialized_tx_reader)

            addresses.append((address, type))

        self.addresses = addresses

    def _parse_config(
        self, serialized_tx_reader: BufferReader, config_mask: int
    ) -> None:
        # Masks rejected by solana-sdk.
        if config_mask | _CONFIG_KNOWN_BITS != _CONFIG_KNOWN_BITS:
            raise DataError("Unsupported transaction config")

        priority_fee_bits = config_mask & _CONFIG_PRIORITY_FEE
        if priority_fee_bits not in (0, _CONFIG_PRIORITY_FEE):
            raise DataError("Invalid transaction config")
        if priority_fee_bits:
            self.config_priority_fee = read_uint64_le(serialized_tx_reader)
        else:
            self.config_priority_fee = 0

        # The remaining values are resource limits that affect neither the fee
        # nor the accounts, so they are not shown.
        for bit in (
            _CONFIG_COMPUTE_UNIT_LIMIT,
            _CONFIG_LOADED_ACCOUNTS_DATA_SIZE_LIMIT,
            _CONFIG_HEAP_SIZE,
        ):
            if config_mask & bit:
                read_uint32_le(serialized_tx_reader)

    def _parse_instructions_legacy_v0(self, serialized_tx_reader: BufferReader) -> None:
        num_of_instructions = parse_var_int(serialized_tx_reader)

        self.raw_instructions = []

        for _ in range(num_of_instructions):
            program_index = serialized_tx_reader.get()

            num_of_accounts = parse_var_int(serialized_tx_reader)
            accounts = serialized_tx_reader.read_memoryview(num_of_accounts)

            data_length = parse_var_int(serialized_tx_reader)
            data = serialized_tx_reader.read_memoryview(data_length)

            self.raw_instructions.append((program_index, list(accounts), data))

    def _parse_instructions_v1(
        self, serialized_tx_reader: BufferReader, num_of_instructions: int
    ) -> None:
        # All instruction headers come first, followed by all the payloads.
        headers_reader = BufferReader(
            serialized_tx_reader.read_memoryview(
                _V1_INSTRUCTION_HEADER_SIZE * num_of_instructions
            )
        )

        self.raw_instructions = []

        for _ in range(num_of_instructions):
            program_index = headers_reader.get()
            num_of_accounts = headers_reader.get()
            data_length = read_uint16_le(headers_reader)

            accounts = serialized_tx_reader.read_memoryview(num_of_accounts)
            data = serialized_tx_reader.read_memoryview(data_length)

            self.raw_instructions.append((program_index, list(accounts), data))

    def _parse_address_lookup_tables(self, serialized_tx: BufferReader) -> None:
        self.address_lookup_tables_rw_addresses = []
        self.address_lookup_tables_ro_addresses = []

        if self.version is None:
            return

        address_lookup_tables_count = parse_var_int(serialized_tx)
        for _ in range(address_lookup_tables_count):
            account = parse_pubkey(serialized_tx)

            table_rw_indexes_count = parse_var_int(serialized_tx)
            for _ in range(table_rw_indexes_count):
                index = serialized_tx.get()
                self.address_lookup_tables_rw_addresses.append(
                    (account, index, AddressType.AddressRw)
                )

            table_ro_indexes_count = parse_var_int(serialized_tx)
            for _ in range(table_ro_indexes_count):
                index = serialized_tx.get()
                self.address_lookup_tables_ro_addresses.append(
                    (account, index, AddressType.AddressReadOnly)
                )

    def _create_instructions(self) -> None:
        # Instructions reference accounts by index in this combined list.
        combined_accounts = (
            self.addresses
            + self.address_lookup_tables_rw_addresses
            + self.address_lookup_tables_ro_addresses
        )

        self.instructions = []
        for program_index, accounts, instruction_data in self.raw_instructions:
            program_id = base58.encode(self.addresses[program_index][0])

            instruction_id_length = get_instruction_id_length(program_id)
            if 0 < instruction_id_length <= len(instruction_data):
                instruction_id = int.from_bytes(
                    instruction_data[:instruction_id_length], "little"
                )
                instruction_data = instruction_data[instruction_id_length:]
            else:
                # The program has no instruction ids, or the data is too short
                # to contain one. The latter is shown as an unsupported instruction.
                instruction_id = None

            instruction_accounts = [
                combined_accounts[account_index] for account_index in accounts
            ]
            instruction = get_instruction(
                program_id,
                instruction_id,
                instruction_accounts,
                instruction_data,
            )

            self.instructions.append(instruction)

    def _check_compute_budget_instructions(self) -> None:
        # Duplicates are rejected by the runtime:
        # https://github.com/anza-xyz/agave/blob/a203300045b405f86c9c84308b2eae76af69ac3b/compute-budget-instruction/src/compute_budget_instruction_details.rs#L155-L189
        seen_instruction_ids = []
        for instruction in self.instructions:
            if instruction.program_id != COMPUTE_BUDGET_PROGRAM_ID:
                continue
            if instruction.instruction_id in seen_instruction_ids:
                raise DataError("Duplicate compute budget instruction")
            seen_instruction_ids.append(instruction.instruction_id)

    def _determine_if_blind_signing(self) -> None:
        for instruction in self.instructions:
            if (
                not instruction.is_program_supported
                or not instruction.is_instruction_supported
            ):
                self.blind_signing = True
                break

    def get_visible_instructions(self) -> list[Instruction]:
        return [
            instruction
            for instruction in self.instructions
            if not instruction.is_ui_hidden
        ]

    def calculate_fee(self) -> Fee | None:
        number_of_signers = 0
        for address in self.addresses:
            # Writable or ReadOnly signers.
            if address[1] in (AddressType.AddressSig, AddressType.AddressSigReadOnly):
                number_of_signers += 1

        base_fee = SOLANA_BASE_FEE_LAMPORTS * number_of_signers

        priority_fee = self._calculate_priority_fee()
        rent = self.calculate_rent()
        if rent is None:
            return None
        return Fee(
            base=base_fee,
            priority=priority_fee,
            rent=rent,
        )

    def _calculate_priority_fee(self) -> int:
        """Returns the priority fee in lamports."""
        if self.version == 1:
            # v1 ignores ComputeBudget instructions in favor of the config.
            return self.config_priority_fee

        unit_price = 0
        unit_limit = None
        # Used when the unit limit is not set explicitly.
        default_unit_limit = 0

        for instruction in self.instructions:
            if instruction.program_id == COMPUTE_BUDGET_PROGRAM_ID:
                # Duplicates are rejected in _check_compute_budget_instructions().
                if (
                    instruction.instruction_id
                    == COMPUTE_BUDGET_PROGRAM_ID_INS_SET_COMPUTE_UNIT_LIMIT
                ):
                    unit_limit = instruction.units
                elif (
                    instruction.instruction_id
                    == COMPUTE_BUDGET_PROGRAM_ID_INS_SET_COMPUTE_UNIT_PRICE
                ):
                    unit_price = instruction.lamports

            if instruction.program_id in SOLANA_BUILTIN_PROGRAM_IDS:
                default_unit_limit += SOLANA_BUILTIN_INSTRUCTION_COMPUTE_UNIT_LIMIT
            else:
                default_unit_limit += SOLANA_DEFAULT_INSTRUCTION_COMPUTE_UNIT_LIMIT

        if unit_limit is None:
            unit_limit = default_unit_limit
        unit_limit = min(unit_limit, SOLANA_MAX_COMPUTE_UNIT_LIMIT)

        priority_fee = unit_price * unit_limit  # in microlamports
        return (
            priority_fee + MICROLAMPORTS_PER_LAMPORT - 1
        ) // MICROLAMPORTS_PER_LAMPORT

    def get_account_address(self, account: Account) -> bytes | None:
        if not is_address_reference(account):
            return account[0]
        else:
            # AddressReference points to an Address Lookup Table account, whose contents are unavailable here:
            # https://github.com/trezor/trezor-firmware/issues/5369#issuecomment-3083683085
            # https://docs.anza.xyz/proposals/versioned-transactions#limitations
            return None

    def calculate_rent(self) -> int | None:
        """
        Returns max rent exemption in lamports.

        To estimate rent exemption from a transaction we need to go over the instructions.
        When new accounts are created, space must be allocated for them, rent exemption value depends on that space.

        There are a handful of instruction that allocate space:
        - System program create account instruction (the space data parameter)
        - System program create account with seed instruction (the space data parameter)
        - System program allocate instruction (the space data parameter)
        - System program allocate with seed instruction (the space data parameter)
        - Associated token account program create instruction (165 bytes for Token, 170-195 for Token22)
        - Associated token account program create idempotent instruction (165 bytes for Token, 170-195 for Token22, might not allocate)

        Associated token account program allocates space based on used extensions which must be enabled in the same transaction.
        Currently, the token22 extensions aren't supported, so the max value of 195 bytes is assumed.
        The min Token22 account size is the base Token account size plus some overhead.
        The max Token22 account size is derived from the program source code:
        https://github.com/solana-program/token-2022/blob/d9cfcf32cf5fbb3ee32f9f873d3fe3c94356e981/program/src/extension/mod.rs#L1299
        Note that Token/Token22 programs don't allocate space by themselves, they only use preallocated accounts.
        """
        from ..constants import (
            SOLANA_ACCOUNT_OVERHEAD_SIZE,
            SOLANA_RENT_EXEMPTION_YEARS,
            SOLANA_RENT_LAMPORTS_PER_BYTE_YEAR,
            SOLANA_TOKEN22_MAX_ACCOUNT_SIZE,
            SOLANA_TOKEN_ACCOUNT_SIZE,
        )
        from ..transaction.instructions import (
            _TOKEN_2022_PROGRAM_ID,
            _TOKEN_PROGRAM_ID,
            is_atap_account_creation,
            is_system_program_account_creation,
        )

        allocation = 0
        for instruction in self.instructions:
            if is_system_program_account_creation(instruction):
                allocation += (
                    instruction.parsed_data["space"] + SOLANA_ACCOUNT_OVERHEAD_SIZE
                )
            elif is_atap_account_creation(instruction):
                spl_token_account = self.get_account_address(
                    instruction.parsed_accounts["spl_token"]
                )
                if spl_token_account == base58.decode(_TOKEN_PROGRAM_ID):
                    allocation += (
                        SOLANA_TOKEN_ACCOUNT_SIZE + SOLANA_ACCOUNT_OVERHEAD_SIZE
                    )
                elif spl_token_account == base58.decode(_TOKEN_2022_PROGRAM_ID):
                    allocation += (
                        SOLANA_TOKEN22_MAX_ACCOUNT_SIZE + SOLANA_ACCOUNT_OVERHEAD_SIZE
                    )
                else:
                    return None

        rent_exemption = (
            allocation
            * SOLANA_RENT_LAMPORTS_PER_BYTE_YEAR
            * SOLANA_RENT_EXEMPTION_YEARS
        )

        return rent_exemption


def replace_blockhash(
    serialized_tx: AnyBytes, blockhash_offset: int, blockhash: AnyBytes
) -> AnyBytes:
    """
    Returns a copy of the serialized transaction with the blockhash at the given
    offset replaced.
    """
    from trezor.utils import memcpy

    if len(blockhash) != BLOCKHASH_SIZE:
        raise DataError("Invalid blockhash")

    serialized_tx = bytearray(serialized_tx)
    memcpy(serialized_tx, blockhash_offset, blockhash, 0)
    return serialized_tx
