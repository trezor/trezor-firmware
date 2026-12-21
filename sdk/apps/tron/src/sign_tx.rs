use crate::ProstCodec;
use crate::sc_constants::{
    SC_ARGUMENT_ADDRESS_BYTES, SC_ARGUMENT_BYTES, SC_FUNC_SIG_APPROVE, SC_FUNC_SIG_BYTES,
    SC_FUNC_SIG_TRANSFER,
};
use crate::{
    alloc_types::{String, Vec, vec},
    common::get_pubkey_hash,
    common::{COIN, SLIP44_ID, ecdsa_sign_digest, get_encoded_address},
    consts::{TYPE_URL_TEMPLATE, token_by_address},
    layout::{
        confirm_claim, confirm_delegate_resource, confirm_freeze_operations,
        confirm_known_trc20_smart_contract, confirm_note, confirm_tron_voting,
        confirm_trx_transfer, confirm_undelegate_resource, confirm_unknown_smart_contract,
    },
    paths::{Bip32Path, PATTERNS_ADDRESS},
    proto::{
        messages::MessageType,
        tron::{
            TronContractRequest, TronDelegateResourceContract, TronFreezeBalanceV2Contract,
            TronRawTransaction, TronResourceCode, TronSignTx, TronSignature, TronTransferContract,
            TronTriggerSmartContract, TronUnDelegateResourceContract,
            TronUnfreezeBalanceV2Contract, TronVoteWitnessContract, TronWithdrawBalance,
            TronWithdrawUnfreeze,
            tron_raw_transaction::{
                TronRawContract,
                tron_raw_contract::{TronRawContractType, TronRawParameter},
            },
        },
    },
    uformat,
};
use prost::Message;
use trezor_app_sdk::{Error, Result, ResultExt, WireEncode, wire_call};
use trezor_app_sdk::{
    crypto,
    crypto::{HasherExt as _, HashingAlgorithm},
    ui::{self, Field},
};

// Maximum chain_id which returns the full signature_v (which must fit into an uint32).
// chain_ids larger than this will only return one bit and the caller must recalculate
// the full value: v = 2 * chain_id + 35 + v_bit
const MAX_CHAIN_ID: u64 = (0xFFFF_FFFF - 36) / 2;

const INT64_MAX: u64 = i64::MAX as u64;

// https://github.com/tronprotocol/java-tron/blob/1691fddbd4f8df35df31713cc7772273d7d03360/actuator/src/main/java/org/tron/core/actuator/DelegateResourceActuator.java#L149
const MINIMUM_DELEGATION_BALANCE: u64 = 1_000_000; // 1 TRX in SUN
// Network parameter value getMaxDelegateLockPeriod = 864000 (30D) via api.trongrid.io/wallet/getchainparameters
// But we're leaving room for future changes since network will reject invalid values anyway.
// 1 block per 3 seconds = 20 blocks per minute.
const MAX_LOCK_PERIOD_BLOCKS: u64 = 365 * 24 * 60 * 20;
// Network defined. Not a protobuf default (proto3 doesn't support [default = 81400] and Tron uses proto3).
// 3 days. TRON's default lock period when lock is true but period unspecified.
const DEFAULT_LOCK_PERIOD_BLOCKS: u64 = 86400;

pub fn sign_tx(msg: TronSignTx) -> Result<TronSignature> {
    let dp = Bip32Path::from_slice(&msg.address_n);

    validate_tx_fields(&msg).c()?;

    let (contract_type, contract_bytes) = request_contract().c()?;
    let account_name = dp.get_account_name(COIN, &PATTERNS_ADDRESS, SLIP44_ID);
    let account_str = dp.format_path();

    let mut signer_address = [0u8; 21];
    signer_address[0] = 0x41;
    signer_address[1..].copy_from_slice(&get_pubkey_hash(&dp).c()?);

    let fee_limit = msg.fee_limit;
    let raw_contract = process_contract(
        contract_type,
        contract_bytes,
        fee_limit,
        (account_name.as_deref(), account_str.as_str()),
        &get_encoded_address(&signer_address).c()?,
    )
    .c()?;

    let raw_tx = TronRawTransaction {
        ref_block_bytes: msg.ref_block_bytes,
        ref_block_hash: msg.ref_block_hash,
        expiration: msg.expiration,
        data: msg.data,
        contract: vec![raw_contract],
        timestamp: msg.timestamp,
        fee_limit: msg.fee_limit,
    };
    let raw_tx_serialized = raw_tx.encode_to_vec();

    let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
    hasher.update(raw_tx_serialized.as_slice());
    let w_hash: [u8; 32] = hasher.finalize().as_ref().try_into().unwrap();

    // https://tronprotocol.github.io/documentation-en/mechanism-algorithm/account/#algorithm
    let sig = ecdsa_sign_digest(&msg.address_n, &w_hash, crypto::CanonicalSig::Ethereum).c()?;

    // r || s || v, v = 27 + recovery id as for an uncompressed key
    let mut signature = Vec::with_capacity(65);
    signature.extend_from_slice(&sig.signature);
    signature.push(27 + sig.recovery_id);

    // The last screen of the flow; it offers no way back out.
    ui::done("signed", tr!("send__transaction_signed"));

    Ok(TronSignature { signature })
}

fn validate_tx_fields(msg: &TronSignTx) -> Result<()> {
    const _MAX_DATA_LENGTH: usize = 256;
    const _MAX_FEE_LIMIT: u64 = 15_000_000_000; // TRON: Maximum Fee limit in SUN.

    //  https://developers.tron.network/docs/set-feelimit
    if msg.fee_limit > _MAX_FEE_LIMIT {
        return Err(Error::DataError("Tron: fees too high"));
    }

    // It is not necessary for it to be UTF-8 encoded but all applications using it use it as a Note to be attached with the transaction.
    let data = &msg.data;
    if !data.is_empty() {
        if data.len() > _MAX_DATA_LENGTH {
            return Err(Error::DataError("Tron: data field too long"));
        }

        confirm_note(String::from_utf8_lossy(data).as_ref()).c()?;
    }

    Ok(())
}

fn process_contract(
    contract_type: TronRawContractType,
    contract_bytes: Vec<u8>,
    fee_limit: u64,
    account_details: (Option<&str>, &str),
    signer_address: &str,
) -> Result<TronRawContract> {
    // re-encoded, so the signature covers only the fields shown; proto3 omits defaults as TRON does
    let value = match contract_type {
        TronRawContractType::TransferContract => {
            let c = TronTransferContract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode TransferContract"))
                .c()?;
            if c.amount > INT64_MAX {
                return Err(Error::DataError("Tron: invalid transfer amount"));
            }
            confirm_trx_transfer(&c, account_details)?;
            c.encode_to_vec()
        }
        TronRawContractType::TriggerSmartContract => {
            let c = TronTriggerSmartContract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode TriggerSmartContract"))
                .c()?;
            process_smart_contract(&c, fee_limit)?;
            c.encode_to_vec()
        }

        TronRawContractType::FreezeBalanceV2Contract => {
            let c = TronFreezeBalanceV2Contract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode FreezeBalanceV2Contract"))
                .c()?;

            confirm_freeze_operations(
                &c.owner_address,
                c.balance,
                resource(c.resource)?,
                tr!("ethereum__staking_stake"),
            )
            .c()?;
            c.encode_to_vec()
        }

        TronRawContractType::UnfreezeBalanceV2Contract => {
            let c = TronUnfreezeBalanceV2Contract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode UnfreezeBalanceV2Contract"))
                .c()?;

            confirm_freeze_operations(
                &c.owner_address,
                c.balance,
                resource(c.resource)?,
                tr!("ethereum__staking_unstake"),
            )
            .c()?;
            c.encode_to_vec()
        }

        TronRawContractType::WithdrawExpireUnfreezeContract => {
            let c = TronWithdrawUnfreeze::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode WithdrawUnfreeze"))
                .c()?;
            let owner_address = get_encoded_address(&c.owner_address).c()?;
            let is_different_owner = owner_address != signer_address;

            confirm_claim(
                if is_different_owner {
                    Some(&owner_address)
                } else {
                    None
                },
                account_details,
                tr!("tron__claim_unfrozen_balance"),
            )
            .c()?;
            c.encode_to_vec()
        }

        TronRawContractType::WithdrawBalanceContract => {
            let c = TronWithdrawBalance::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode WithdrawBalance"))
                .c()?;
            let owner_address = get_encoded_address(&c.owner_address).c()?;
            let is_different_owner = owner_address != signer_address;
            confirm_claim(
                if is_different_owner {
                    Some(&owner_address)
                } else {
                    None
                },
                account_details,
                tr!("tron__claim_voting_rewards"),
            )
            .c()?;
            c.encode_to_vec()
        }

        TronRawContractType::DelegateResourceContract => {
            let c = TronDelegateResourceContract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode DelegateResourceContract"))
                .c()?;

            let mut lock_period = None;
            // Contract specific validation
            if c.lock {
                let period = match c.lock_period {
                    0 => DEFAULT_LOCK_PERIOD_BLOCKS,
                    period => period,
                };
                if period > MAX_LOCK_PERIOD_BLOCKS {
                    return Err(Error::DataError("Tron: Invalid lock period (Max 365d)"));
                }
                lock_period = Some(period);
            } else if c.lock_period != 0 {
                // Tron technically allows this (rejects the lock, encodes the value) but we would
                // rather the host not send inconsistent values.
                return Err(Error::DataError(
                    "Tron: lock_period should not be set when lock is false",
                ));
            }
            if c.balance < MINIMUM_DELEGATION_BALANCE {
                return Err(Error::DataError("Tron: Amount too low (Min 1 TRX)"));
            }

            confirm_delegate_resource(
                &c.receiver_address,
                c.balance,
                resource(c.resource)?,
                lock_period,
            )
            .c()?;

            c.encode_to_vec()
        }

        TronRawContractType::UnDelegateResourceContract => {
            let c = TronUnDelegateResourceContract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode UnDelegateResourceContract"))
                .c()?;

            confirm_undelegate_resource(&c.receiver_address, c.balance, resource(c.resource)?)
                .c()?;
            c.encode_to_vec()
        }

        TronRawContractType::VoteWitnessContract => {
            let c = TronVoteWitnessContract::decode(contract_bytes.as_slice())
                .map_err(|_| Error::DataError("Tron: failed to decode VoteWitnessContract"))
                .c()?;
            if c.votes.len() > 9 {
                return Err(Error::DataError("Tron: too many votes"));
            }
            confirm_votes(&c).c()?;
            c.encode_to_vec()
        }
        // never requested, see `request_contract`
        TronRawContractType::AccountCreateContract => return Err(Error::InvalidMessage),
    };

    Ok(TronRawContract {
        r#type: contract_type as i32,
        parameter: Some(TronRawParameter {
            type_url: uformat!("{}{}", TYPE_URL_TEMPLATE, contract_type.as_str_name()),
            value,
        }),
    })
}

/// `resource` if it is a known `TronResourceCode`: an unknown one would show as Bandwidth.
fn resource(resource: i32) -> Result<i32> {
    TronResourceCode::try_from(resource)
        .map(|_| resource)
        .map_err(|_| Error::DataError("Tron: invalid resource"))
}

pub(crate) fn request_contract() -> Result<(TronRawContractType, Vec<u8>)> {
    let req_bytes = ProstCodec::encode(&TronContractRequest {});
    let (id, data) = wire_call(MessageType::TronContractRequest as u16, &req_bytes).c()?;

    let contract_type = match (id as i32).try_into() {
        Ok(MessageType::TronTransferContract) => TronRawContractType::TransferContract,
        Ok(MessageType::TronVoteWitnessContract) => TronRawContractType::VoteWitnessContract,
        Ok(MessageType::TronTriggerSmartContract) => TronRawContractType::TriggerSmartContract,
        Ok(MessageType::TronFreezeBalanceV2Contract) => {
            TronRawContractType::FreezeBalanceV2Contract
        }
        Ok(MessageType::TronUnfreezeBalanceV2Contract) => {
            TronRawContractType::UnfreezeBalanceV2Contract
        }
        Ok(MessageType::TronWithdrawUnfreeze) => {
            TronRawContractType::WithdrawExpireUnfreezeContract
        }
        Ok(MessageType::TronWithdrawBalance) => TronRawContractType::WithdrawBalanceContract,
        Ok(MessageType::TronDelegateResourceContract) => {
            TronRawContractType::DelegateResourceContract
        }
        Ok(MessageType::TronUnDelegateResourceContract) => {
            TronRawContractType::UnDelegateResourceContract
        }
        _ => return Err(Error::InvalidMessage),
    };

    Ok((contract_type, data.as_ref().to_vec()))
}

fn process_smart_contract(contract: &TronTriggerSmartContract, fee_limit: u64) -> Result<()> {
    let mut trx_value = None;
    let call_value = contract.call_value;
    if call_value != 0 {
        if call_value > INT64_MAX {
            return Err(Error::DataError("Tron: invalid call value"));
        }
        trx_value = Some(call_value);
    }
    if !process_known_trc20_contract(contract, fee_limit, trx_value).c()? {
        confirm_unknown_smart_contract(contract, fee_limit, trx_value).c()?;
    }
    Ok(())
}

/// Returns false when the contract is unrecoginsed. i.e. not (Transfer and known TRC-20)
fn process_known_trc20_contract(
    contract: &TronTriggerSmartContract,
    fee_limit: u64,
    trx_value: Option<u64>,
) -> Result<bool> {
    let Some((token_decimals, token_symbol)) = token_by_address(&contract.contract_address) else {
        return Ok(false);
    };
    if contract.data.len() != (SC_ARGUMENT_BYTES * 2 + SC_FUNC_SIG_BYTES) {
        return Ok(false);
    }

    let (func_sig, rest) = contract.data.split_at(SC_FUNC_SIG_BYTES);
    if func_sig != SC_FUNC_SIG_APPROVE && func_sig != SC_FUNC_SIG_TRANSFER {
        return Ok(false);
    }

    let (address_arg, rest) = rest.split_at(SC_ARGUMENT_BYTES);
    if !address_arg[..SC_ARGUMENT_BYTES - SC_ARGUMENT_ADDRESS_BYTES]
        .iter()
        .all(|&byte| byte == 0)
    {
        // invalid address padding in contract data
        return Ok(false);
    }

    // TRON truncates the mandatory prefix \x41 from addresses in data
    let recipient = [
        &[0x41],
        &address_arg[SC_ARGUMENT_BYTES - SC_ARGUMENT_ADDRESS_BYTES..],
    ]
    .concat();

    let (amount_arg, _) = rest.split_at(SC_ARGUMENT_BYTES);

    confirm_known_trc20_smart_contract(
        func_sig == SC_FUNC_SIG_APPROVE,
        &recipient,
        amount_arg,
        fee_limit,
        token_decimals,
        token_symbol,
        trx_value,
    )
    .c()?;

    Ok(true)
}

fn confirm_votes(contract: &TronVoteWitnessContract) -> Result<()> {
    let mut addresses = Vec::with_capacity(contract.votes.len());
    let mut counts = Vec::with_capacity(contract.votes.len());
    for vote in &contract.votes {
        addresses.push(get_encoded_address(&vote.address)?);
        counts.push(uformat!("{}", vote.count));
    }

    let mut voting_list = Vec::with_capacity(contract.votes.len() * 2);
    for (address, count) in addresses.iter().zip(counts.iter()) {
        voting_list.push(Field::address(tr!("words__address"), address));
        voting_list.push(Field::text(tr!("words__votes"), count));
    }

    confirm_tron_voting(&voting_list).c()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resource_rejects_unknown_values() {
        assert_eq!(resource(TronResourceCode::Energy as i32).unwrap(), 1);
        // TRON_POWER: would show as Bandwidth
        assert!(resource(2).is_err());
    }

    #[test]
    fn contracts_omit_default_values() {
        let freeze = TronFreezeBalanceV2Contract {
            owner_address: vec![0x41],
            balance: 1,
            resource: TronResourceCode::Bandwidth as i32,
        };
        // no `resource`, as TRON encodes it
        assert_eq!(freeze.encode_to_vec(), [0x0a, 0x01, 0x41, 0x10, 0x01]);

        let delegate = TronDelegateResourceContract {
            owner_address: vec![0x41],
            resource: TronResourceCode::Energy as i32,
            balance: 1,
            receiver_address: vec![0x42],
            lock: false,
            lock_period: 0,
        };
        // no `lock` and `lock_period`
        assert_eq!(
            delegate.encode_to_vec(),
            [0x0a, 0x01, 0x41, 0x10, 0x01, 0x18, 0x01, 0x22, 0x01, 0x42]
        );
    }

    #[test]
    fn reencoding_drops_unknown_fields() {
        let contract = TronTriggerSmartContract {
            owner_address: vec![0x41],
            contract_address: vec![0x42],
            call_value: 0,
            data: vec![0xa9],
        };
        let shown = contract.encode_to_vec();
        // TRON's `call_token_value = 5`, which Trezor's proto lacks
        let sent = [shown.as_slice(), &[0x28, 0x07]].concat();
        let decoded = TronTriggerSmartContract::decode(sent.as_slice()).unwrap();
        assert_eq!(decoded.encode_to_vec(), shown);
    }
}
