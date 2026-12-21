//! Signs a transaction the host sends in TRON's own encoding.
//!
//! The app signs the bytes it was given, and the network acts on everything
//! in them. So nothing in them may get past the app:
//! - [`decode_exact`] refuses bytes that hold more than the app's definitions
//!   describe, or hold it in another way.
//! - Every decoded message is taken apart with a pattern that names all its
//!   fields, each of which is then shown, checked, or waived with `_`. A field
//!   added to the definitions doesn't compile until it has a place here.
//! - The screens take an [`Address`], an unsigned amount and a
//!   [`ResourceCode`], which the decoded bytes and integers only become
//!   through a check: [`Address::try_from`], [`non_negative`], [`resource`].
#![deny(unused_variables)]

use alloc::{string::String, vec::Vec};

use crate::sc_constants::{
    SC_ARGUMENT_ADDRESS_BYTES, SC_ARGUMENT_BYTES, SC_FUNC_SIG_APPROVE, SC_FUNC_SIG_BYTES,
    SC_FUNC_SIG_TRANSFER,
};
use crate::{
    common::{Address, derive_address, ecdsa_sign_digest},
    consts::{TYPE_URL_TEMPLATE, token_by_address},
    layout::{
        confirm_claim, confirm_delegate_resource, confirm_freeze_operations,
        confirm_known_trc20_smart_contract, confirm_note, confirm_trx_transfer,
        confirm_undelegate_resource, confirm_unknown_smart_contract, confirm_voting,
    },
    paths::{account_name, format_path},
    proto::{
        protocol::{
            Any, Contract, DelegateResourceContract, FreezeBalanceV2Contract, Raw, ResourceCode,
            TransferContract, TriggerSmartContract, UnDelegateResourceContract,
            UnfreezeBalanceV2Contract, VoteWitnessContract, WithdrawBalanceContract,
            WithdrawExpireUnfreezeContract, contract::ContractType, vote_witness_contract::Vote,
        },
        tron::{TronSignTx, TronSignature},
    },
};
use prost::Message;
use trezor_app_sdk::{Error, Result, ResultExt};
use trezor_app_sdk::{
    crypto,
    crypto::{HasherExt as _, HashingAlgorithm},
    ui,
};

const MAX_DATA_LENGTH: usize = 256;
// https://developers.tron.network/docs/set-feelimit
const MAX_FEE_LIMIT: u64 = 15_000_000_000; // TRON: Maximum Fee limit in SUN.
const MAX_VOTES: usize = 9;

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
    let TronSignTx {
        address_n,
        raw_data,
    } = msg;

    let Raw {
        // The reference block and the times bound when the transaction is
        // valid; they are signed as the host set them.
        ref_block_bytes: _,
        ref_block_hash: _,
        expiration: _,
        timestamp: _,
        data,
        contract,
        fee_limit,
    } = decode_exact(&raw_data).c()?;
    let (contract_type, parameter) = only_contract(contract).c()?;

    let fee_limit = non_negative(fee_limit).c()?;
    if fee_limit > MAX_FEE_LIMIT {
        return Err(Error::DataError("fees too high"));
    }

    // It is not necessary for it to be UTF-8 encoded but all applications using it use it as a Note to be attached with the transaction.
    if !data.is_empty() {
        if data.len() > MAX_DATA_LENGTH {
            return Err(Error::DataError("data field too long"));
        }

        confirm_note(String::from_utf8_lossy(&data).as_ref()).c()?;
    }

    let account_name = account_name(&address_n);
    let account_str = format_path(&address_n);

    let signer_address = derive_address(&address_n).c()?;

    process_contract(
        contract_type,
        &parameter,
        fee_limit,
        (account_name.as_deref(), account_str.as_str()),
        &signer_address,
    )
    .c()?;

    // the transaction ID
    let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
    hasher.update(raw_data.as_slice());
    let w_hash: [u8; 32] = hasher.finalize().as_ref().try_into().unwrap();

    // https://tronprotocol.github.io/documentation-en/mechanism-algorithm/account/#algorithm
    let sig = ecdsa_sign_digest(&address_n, &w_hash, crypto::CanonicalSig::Ethereum).c()?;

    // r || s || v, v = 27 + recovery id as for an uncompressed key
    let mut signature = Vec::with_capacity(65);
    signature.extend_from_slice(&sig.signature);
    signature.push(27 + sig.recovery_id);

    // The last screen of the flow; it offers no way back out.
    ui::done("signed", tr!("send__transaction_signed"));

    Ok(TronSignature { signature })
}

/// Decodes `bytes` as a `T`, accepting only the bytes that `T` encodes to.
///
/// On its own prost skips fields `T` doesn't have (TRON's `Permission_id`,
/// say, which the network would act on), keeps the last value of a field
/// given twice and cuts integers down to the field's width. None of that is
/// in what `T` encodes to, so the comparison refuses it all.
fn decode_exact<T: Message + Default>(bytes: &[u8]) -> Result<T> {
    let message = T::decode(bytes).map_err(|_| Error::DataError("malformed transaction"))?;
    if message.encode_to_vec() != bytes {
        return Err(Error::DataError("unsupported field or encoding"));
    }
    Ok(message)
}

/// The type of the transaction's contract and its encoded parameter. There
/// has to be one contract, and its `type` and the parameter's `type_url`
/// have to name the same supported one.
fn only_contract(contracts: Vec<Contract>) -> Result<(ContractType, Vec<u8>)> {
    let Ok(
        [
            Contract {
                r#type: code,
                parameter: Some(Any { type_url, value }),
            },
        ],
    ) = <[Contract; 1]>::try_from(contracts)
    else {
        return Err(Error::DataError("expected one contract"));
    };

    let contract_type =
        ContractType::try_from(code).map_err(|_| Error::DataError("unsupported contract"))?;
    if type_url.strip_prefix(TYPE_URL_TEMPLATE) != Some(contract_type.as_str_name()) {
        return Err(Error::DataError("contract type and type_url differ"));
    }
    Ok((contract_type, value))
}

/// An amount, a count or a period. TRON encodes them as `int64`, but none of
/// them can be negative.
fn non_negative(value: i64) -> Result<u64> {
    u64::try_from(value).map_err(|_| Error::DataError("negative value"))
}

/// The resource with the given code. Not through a generated getter, which
/// turns a code it doesn't know into Bandwidth.
fn resource(code: i32) -> Result<ResourceCode> {
    ResourceCode::try_from(code).map_err(|_| Error::DataError("invalid resource"))
}

/// Shows the contract for confirmation.
///
/// Where a contract's `owner_address` is waived, the account it acts for is
/// neither shown nor compared with the signing one.
fn process_contract(
    contract_type: ContractType,
    parameter: &[u8],
    fee_limit: u64,
    account_details: (Option<&str>, &str),
    signer_address: &Address,
) -> Result<()> {
    match contract_type {
        ContractType::TransferContract => {
            let TransferContract {
                owner_address: _,
                to_address,
                amount,
            } = decode_exact(parameter).c()?;

            confirm_trx_transfer(
                &Address::try_from(to_address).c()?,
                non_negative(amount).c()?,
                account_details,
            )
        }

        ContractType::TriggerSmartContract => {
            let TriggerSmartContract {
                owner_address: _,
                contract_address,
                call_value,
                data,
            } = decode_exact(parameter).c()?;

            process_smart_contract(
                &Address::try_from(contract_address).c()?,
                &data,
                non_negative(call_value).c()?,
                fee_limit,
            )
        }

        ContractType::FreezeBalanceV2Contract => {
            let FreezeBalanceV2Contract {
                owner_address,
                frozen_balance,
                resource: code,
            } = decode_exact(parameter).c()?;

            confirm_freeze_operations(
                &Address::try_from(owner_address).c()?,
                non_negative(frozen_balance).c()?,
                resource(code).c()?,
                tr!("ethereum__staking_stake"),
            )
            .c()
        }

        ContractType::UnfreezeBalanceV2Contract => {
            let UnfreezeBalanceV2Contract {
                owner_address,
                unfreeze_balance,
                resource: code,
            } = decode_exact(parameter).c()?;

            confirm_freeze_operations(
                &Address::try_from(owner_address).c()?,
                non_negative(unfreeze_balance).c()?,
                resource(code).c()?,
                tr!("ethereum__staking_unstake"),
            )
            .c()
        }

        ContractType::WithdrawExpireUnfreezeContract => {
            let WithdrawExpireUnfreezeContract { owner_address } = decode_exact(parameter).c()?;
            let owner_address = Address::try_from(owner_address).c()?;

            confirm_claim(
                (owner_address != *signer_address).then_some(&owner_address),
                account_details,
                tr!("tron__claim_unfrozen_balance"),
            )
            .c()
        }

        ContractType::WithdrawBalanceContract => {
            let WithdrawBalanceContract { owner_address } = decode_exact(parameter).c()?;
            let owner_address = Address::try_from(owner_address).c()?;

            confirm_claim(
                (owner_address != *signer_address).then_some(&owner_address),
                account_details,
                tr!("tron__claim_voting_rewards"),
            )
            .c()
        }

        ContractType::DelegateResourceContract => {
            let DelegateResourceContract {
                owner_address: _,
                resource: code,
                balance,
                receiver_address,
                lock,
                lock_period,
            } = decode_exact(parameter).c()?;
            let balance = non_negative(balance).c()?;
            let raw_lock_period = non_negative(lock_period).c()?;

            let mut lock_period = None;
            // Contract specific validation
            if lock {
                let period = match raw_lock_period {
                    0 => DEFAULT_LOCK_PERIOD_BLOCKS,
                    period => period,
                };
                if period > MAX_LOCK_PERIOD_BLOCKS {
                    return Err(Error::DataError("Invalid lock period (Max 365d)"));
                }
                lock_period = Some(period);
            } else if raw_lock_period != 0 {
                // Tron technically allows this (rejects the lock, encodes the value) but we would
                // rather the host not send inconsistent values.
                return Err(Error::DataError(
                    "lock_period should not be set when lock is false",
                ));
            }
            if balance < MINIMUM_DELEGATION_BALANCE {
                return Err(Error::DataError("Amount too low (Min 1 TRX)"));
            }

            confirm_delegate_resource(
                &Address::try_from(receiver_address).c()?,
                balance,
                resource(code).c()?,
                lock_period,
            )
            .c()
        }

        ContractType::UnDelegateResourceContract => {
            let UnDelegateResourceContract {
                owner_address: _,
                resource: code,
                balance,
                receiver_address,
            } = decode_exact(parameter).c()?;

            confirm_undelegate_resource(
                &Address::try_from(receiver_address).c()?,
                non_negative(balance).c()?,
                resource(code).c()?,
            )
            .c()
        }

        ContractType::VoteWitnessContract => {
            let VoteWitnessContract {
                owner_address: _,
                votes,
            } = decode_exact(parameter).c()?;
            if votes.len() > MAX_VOTES {
                return Err(Error::DataError("too many votes"));
            }
            let votes = votes
                .into_iter()
                .map(
                    |Vote {
                         vote_address,
                         vote_count,
                     }| {
                        Ok((Address::try_from(vote_address)?, non_negative(vote_count)?))
                    },
                )
                .collect::<Result<Vec<_>>>()
                .c()?;

            confirm_voting(&votes).c()
        }

        // what a contract without a `type` decodes as
        ContractType::AccountCreateContract => Err(Error::DataError("unsupported contract")),
    }
}

fn process_smart_contract(
    contract_address: &Address,
    data: &[u8],
    call_value: u64,
    fee_limit: u64,
) -> Result<()> {
    let trx_value = (call_value != 0).then_some(call_value);
    if !process_known_trc20_contract(contract_address, data, fee_limit, trx_value).c()? {
        confirm_unknown_smart_contract(contract_address, data, fee_limit, trx_value).c()?;
    }
    Ok(())
}

/// Returns false when the contract is unrecoginsed. i.e. not (Transfer and known TRC-20)
fn process_known_trc20_contract(
    contract_address: &Address,
    data: &[u8],
    fee_limit: u64,
    trx_value: Option<u64>,
) -> Result<bool> {
    let Some(token) = token_by_address(contract_address.as_bytes()) else {
        return Ok(false);
    };
    if data.len() != (SC_ARGUMENT_BYTES * 2 + SC_FUNC_SIG_BYTES) {
        return Ok(false);
    }

    let (func_sig, rest) = data.split_at(SC_FUNC_SIG_BYTES);
    if func_sig != SC_FUNC_SIG_APPROVE && func_sig != SC_FUNC_SIG_TRANSFER {
        return Ok(false);
    }

    let (address_arg, rest) = rest.split_at(SC_ARGUMENT_BYTES);
    let Some((padding, hash)) = address_arg.split_last_chunk::<SC_ARGUMENT_ADDRESS_BYTES>() else {
        return Ok(false);
    };
    if !padding.iter().all(|&byte| byte == 0) {
        // invalid address padding in contract data
        return Ok(false);
    }

    // TRON truncates the mandatory prefix \x41 from addresses in data
    let recipient = Address::from_hash(hash);

    let (amount_arg, _) = rest.split_at(SC_ARGUMENT_BYTES);

    confirm_known_trc20_smart_contract(
        func_sig == SC_FUNC_SIG_APPROVE,
        &recipient,
        amount_arg,
        fee_limit,
        token.decimals,
        token.symbol,
        trx_value,
    )
    .c()?;

    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloc::{string::ToString, vec};

    fn trigger() -> Vec<u8> {
        TriggerSmartContract {
            owner_address: vec![0x41; 21],
            contract_address: vec![0x41; 21],
            call_value: 0,
            data: vec![0xa9],
        }
        .encode_to_vec()
    }

    fn contract(contract_type: ContractType, name: &str) -> Contract {
        Contract {
            r#type: contract_type as i32,
            parameter: Some(Any {
                type_url: [TYPE_URL_TEMPLATE, name].concat(),
                value: vec![1],
            }),
        }
    }

    #[test]
    fn decode_exact_accepts_what_it_encodes() {
        assert!(decode_exact::<TriggerSmartContract>(&trigger()).is_ok());
    }

    #[test]
    fn decode_exact_refuses_what_prost_lets_through() {
        let trigger = trigger();
        // the two addresses, where `call_value` would follow, and `data`
        let (addresses, data) = trigger.split_at(46);
        let with_call_value = |value: &[u8]| [addresses, &[0x18], value, data].concat();
        // TRON's `call_token_value = 5`, a TRC-10 transfer the app wouldn't show
        let with_token_value = [trigger.as_slice(), &[0x28, 0x07]].concat();

        for (what, bytes) in [
            ("unknown field", with_token_value),
            ("field given twice", [addresses, data, data].concat()),
            ("default value", with_call_value(&[0x00])),
            ("padded varint", with_call_value(&[0x81, 0x00])),
            ("field order", [data, addresses].concat()),
        ] {
            assert!(
                TriggerSmartContract::decode(bytes.as_slice()).is_ok(),
                "{what}"
            );
            assert!(
                decode_exact::<TriggerSmartContract>(&bytes).is_err(),
                "{what}"
            );
        }
    }

    #[test]
    fn only_contract_takes_one_matching_contract() {
        let transfer = || contract(ContractType::TransferContract, "TransferContract");
        assert!(matches!(
            only_contract(vec![transfer()]),
            Ok((ContractType::TransferContract, value)) if value == [1]
        ));

        let mut unknown_type = transfer();
        // TRON's TransferAssetContract
        unknown_type.r#type = 2;
        let mut no_parameter = transfer();
        no_parameter.parameter = None;
        let mut other_prefix = transfer();
        other_prefix.parameter.as_mut().unwrap().type_url = "protocol.TransferContract".to_string();
        let other_name = contract(ContractType::TransferContract, "VoteWitnessContract");

        for (what, contracts) in [
            ("no contract", vec![]),
            ("two contracts", vec![transfer(), transfer()]),
            ("unknown type", vec![unknown_type]),
            ("no parameter", vec![no_parameter]),
            ("other prefix", vec![other_prefix]),
            ("name of another contract", vec![other_name]),
        ] {
            assert!(only_contract(contracts).is_err(), "{what}");
        }
    }

    #[test]
    fn values_are_refused_outside_their_range() {
        assert_eq!(non_negative(i64::MAX).unwrap(), i64::MAX as u64);
        assert!(non_negative(-1).is_err());

        assert_eq!(resource(1).unwrap(), ResourceCode::Energy);
        // TRON_POWER: the generated getter makes it Bandwidth
        assert!(resource(2).is_err());
        let freeze = FreezeBalanceV2Contract {
            resource: 2,
            ..Default::default()
        };
        assert_eq!(freeze.resource(), ResourceCode::Bandwidth);
    }
}
