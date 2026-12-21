use crate::{
    alloc_types::{String, Vec},
    common::get_encoded_address,
    helpers::{
        SUN, TRX, chunkify_number, format_blocks_as_time, format_energy_amount,
        format_token_amount, format_trx_amount,
    },
    proto::tron::{
        TronResourceCode, TronTransferContract, TronTriggerSmartContract,
        tron_vote_witness_contract::TronVote,
    },
    strutil::hex_encode,
    uformat,
};
use primitive_types::U256;
use trezor_app_sdk::{
    Error, Result, ResultExt,
    ui::{self, Extra, Field},
};

/// The facts behind the "Account info" extra: the account's name when it has one,
/// and its derivation path.
fn account_facts<'a>(name: Option<&'a str>, path: &'a str) -> Vec<Field<'a>> {
    let mut facts = Vec::with_capacity(2);
    if let Some(name) = name {
        facts.push(Field::text(tr!("words__account"), name));
    }
    facts.push(Field::text(tr!("address_details__derivation_path"), path));
    facts
}

/// A note attached to a transaction: free-form text supplied by the sender.
pub fn confirm_note(note: &str) -> Result<()> {
    let facts = [Field::note(note)];
    ui::review("note", tr!("words__note"), &facts).confirm().c()
}

pub fn confirm_freeze_operations(
    owner_address: &[u8],
    balance: u64,
    resource: TronResourceCode,
    title: &str,
) -> Result<()> {
    let address = get_encoded_address(owner_address).c()?;
    let owner = [Field::address(tr!("tron__owner_address"), &address)];
    ui::review("freeze/owner", title, &owner).confirm().c()?;

    let amount = format_trx_amount(balance);
    let summary = [
        Field::amount(tr!("words__amount"), &amount, TRX),
        Field::text(tr!("words__resource"), resource_name(resource)),
    ];
    ui::review("freeze", tr!("words__title_summary"), &summary)
        .confirm_strong()
        .c()
}

fn resource_name(resource: TronResourceCode) -> &'static str {
    match resource {
        TronResourceCode::Bandwidth => "Bandwidth",
        TronResourceCode::Energy => "Energy",
    }
}

pub fn confirm_delegate_resource(
    receiver_address: &[u8],
    balance: u64,
    resource: TronResourceCode,
    lock_period: Option<u64>,
) -> Result<()> {
    let title = tr!("tron__delegate_resource");
    let address = get_encoded_address(receiver_address).c()?;

    let recipient = [Field::address(tr!("words__recipient"), &address)];
    ui::review("delegate/recipient", title, &recipient)
        .confirm()
        .c()?;

    let amount = format_trx_amount(balance);
    let summary = [
        Field::amount(tr!("words__amount"), &amount, TRX),
        Field::text(tr!("words__resource"), resource_name(resource)),
    ];
    let review = ui::review("delegate/resource", title, &summary);
    match lock_period {
        None => review.confirm_strong().c(),
        Some(lock_period) => {
            review.confirm().c()?;

            let time = format_blocks_as_time(lock_period);
            let blocks = chunkify_number(lock_period);
            let lock = [
                Field::text(tr!("tron__lockperiod_time"), &time),
                Field::text(tr!("tron__lockperiod_blocks"), &blocks),
            ];
            ui::review("delegate/lock_period", tr!("tron__lock_period"), &lock)
                .confirm_strong()
                .c()
        }
    }
}

pub fn confirm_undelegate_resource(
    receiver_address: &[u8],
    balance: u64,
    resource: TronResourceCode,
) -> Result<()> {
    let title = tr!("tron__undelegate_resource");
    let address = get_encoded_address(receiver_address).c()?;

    let receiver = [Field::address(tr!("words__from_title"), &address)];
    ui::review("undelegate/from_address", title, &receiver)
        .confirm()
        .c()?;

    let amount = format_trx_amount(balance);
    let summary = [
        Field::amount(tr!("words__amount"), &amount, TRX),
        Field::text(tr!("words__resource"), resource_name(resource)),
    ];
    ui::review("undelegate/resource", title, &summary)
        .confirm_strong()
        .c()
}

pub fn confirm_claim(
    owner_address: Option<&str>,
    account_details: (Option<&str>, &str),
    intro_question: &str,
) -> Result<()> {
    let title = tr!("ethereum__staking_claim");

    // When the owner address differs from the signing address, confirm it first
    // (with a warning) so the final screen is the claim itself.
    if let Some(owner_address) = owner_address {
        // The warning first: each fact is a screen, and the last one confirms.
        let owner = [
            Field::warning(tr!("address__warning_not_yours")),
            Field::address(tr!("tron__owner_address"), owner_address),
        ];
        ui::review("claim/owner", title, &owner).confirm().c()?;
    }

    let account = account_facts(account_details.0, account_details.1);
    let question = [Field::note(intro_question)];

    ui::review("claim", title, &question)
        .extras(&[Extra::new(tr!("address_details__account_info"), &account)])
        .confirm_strong()
        .c()
}

pub fn confirm_trx_transfer(
    contract: &TronTransferContract,
    account_details: (Option<&str>, &str),
) -> Result<()> {
    let address = get_encoded_address(&contract.to_address).c()?;
    let account = account_facts(account_details.0, account_details.1);
    let recipient = [Field::address(tr!("words__recipient"), &address)];

    ui::review("send", tr!("words__send"), &recipient)
        .extras(&[Extra::new(tr!("address_details__account_info"), &account)])
        .confirm()
        .c()?;

    let amount = format_trx_amount(contract.amount);
    ui::summary("summary", tr!("words__send"))
        .amount(tr!("words__amount"), &amount, TRX)
        .account(tr!("address_details__account_info"), &account)
        .confirm_strong()
        .c()
}

/// A formatted amount and its ticker.
struct Amount<'a> {
    value: &'a str,
    ticker: &'a str,
}

/// The summary of a contract call: the TRX sent along, if any, and the fee limit.
fn confirm_fee_summary(
    step: &str,
    title: &str,
    native_amount: Option<&str>,
    fee: &str,
) -> Result<()> {
    let mut summary = ui::summary(step, title);
    if let Some(native_amount) = native_amount {
        summary = summary.amount(tr!("words__amount"), native_amount, TRX);
    }
    summary
        .fee(tr!("words__fee_limit"), fee, SUN)
        .confirm_strong()
        .c()
}

fn confirm_tron_transfer(
    recipient_addr: &str,
    Amount {
        value: amount_str,
        ticker,
    }: Amount,
    maximum_fee: &str,
    native_amount_str: Option<&str>,
) -> Result<()> {
    let title = tr!("words__send");

    let recipient = [Field::address(tr!("words__recipient"), recipient_addr)];
    ui::review("transfer", title, &recipient).confirm().c()?;

    let amount = [
        Field::amount(tr!("words__amount"), amount_str, ticker),
        Field::text(tr!("words__chain"), "Tron"),
    ];
    ui::review("transfer/amount", title, &amount)
        .confirm()
        .c()?;

    confirm_fee_summary("transfer/summary", title, native_amount_str, maximum_fee)
}

fn confirm_tron_approve(
    recipient_addr: &str,
    Amount {
        value: amount_str,
        ticker,
    }: Amount,
    is_revoke: bool,
    maximum_fee: &str,
    native_amount_str: Option<&str>,
) -> Result<()> {
    let (title, action_subtitle, value_subtitle, allowance) = if is_revoke {
        (
            tr!("ethereum__approve_intro_title_revoke"),
            tr!("ethereum__approve_intro_revoke"),
            tr!("ethereum__approve_revoke_from"),
            // revoking names only the token: there is no amount to read
            Field::text(tr!("words__token"), ticker),
        )
    } else {
        (
            tr!("ethereum__approve_intro_title"),
            tr!("ethereum__approve_intro"),
            tr!("ethereum__approve_to"),
            Field::amount(
                tr!("ethereum__approve_amount_allowance"),
                amount_str,
                ticker,
            ),
        )
    };

    let intro = [Field::note(action_subtitle)];
    ui::review("approve", title, &intro).confirm().c()?;

    let spender = [Field::address(value_subtitle, recipient_addr)];
    ui::review("approve/spender", title, &spender)
        .confirm()
        .c()?;

    let amount = [allowance, Field::text(tr!("words__chain"), "Tron")];
    ui::review("approve/amount", title, &amount).confirm().c()?;

    confirm_fee_summary("approve/summary", title, native_amount_str, maximum_fee)
}

pub fn confirm_tron_voting(votes: &[TronVote]) -> Result<()> {
    let mut addresses = Vec::with_capacity(votes.len());
    let mut counts = Vec::with_capacity(votes.len());
    for vote in votes {
        addresses.push(get_encoded_address(&vote.address).c()?);
        counts.push(uformat!("{}", vote.count));
    }

    let mut items = Vec::with_capacity(votes.len() * 2);
    for (address, count) in addresses.iter().zip(counts.iter()) {
        items.push(Field::address(tr!("words__address"), address));
        items.push(Field::text(tr!("words__votes"), count));
    }

    ui::review("vote", tr!("words__voting"), &items)
        .confirm_strong()
        .c()
}

fn confirm_ethereum_unknown_contract_warning() -> Result<()> {
    let content = uformat!(
        "{} {}",
        tr!("ethereum__unknown_contract_address"),
        tr!("words__know_what_your_doing")
    );

    let warning = [Field::note(&content)];
    ui::review("unknown_contract", tr!("words__important"), &warning)
        .confirm_danger()
        .c()
}

pub fn confirm_unknown_smart_contract(
    contract: &TronTriggerSmartContract,
    fee_limit: u64,
    trx_value: Option<u64>,
) -> Result<()> {
    confirm_ethereum_unknown_contract_warning().c()?;

    let contract_address = get_encoded_address(&contract.contract_address).c()?;
    let address = [Field::address(tr!("words__address"), &contract_address)];
    ui::review("contract", tr!("ethereum__token_contract"), &address)
        .confirm()
        .c()?;

    // The calldata as hex: the app picks the encoding, core groups and pages it
    // like any other value to compare.
    let data_hex = hex_encode(&contract.data).map_err(|_| Error::DataError("calldata too long"))?;
    let data = [Field::address(tr!("ethereum__title_input_data"), &data_hex)];
    ui::review("contract/data", tr!("ethereum__title_input_data"), &data)
        .confirm()
        .c()?;

    let amount = trx_value.map(format_trx_amount);
    let fee = format_energy_amount(fee_limit);
    confirm_fee_summary(
        "summary",
        tr!("words__title_summary"),
        amount.as_deref(),
        &fee,
    )
}

pub fn confirm_known_trc20_smart_contract(
    is_approve: bool,
    recipient_addr: &[u8],
    amount_arg: &[u8],
    fee_limit: u64,
    token_decimals: u32,
    token_symbol: &str,
    trx_value: Option<u64>,
) -> Result<()> {
    let native_amount_str = trx_value.map(format_trx_amount);
    let native_amount_str = native_amount_str.as_deref();

    if is_approve {
        let mut is_revoke = false;
        let amount_str = if amount_arg.iter().all(|&byte| byte == 255) {
            String::from(tr!("words__unlimited"))
        } else {
            if amount_arg.iter().all(|&byte| byte == 0) {
                is_revoke = true;
            }
            format_token_amount(U256::from_big_endian(amount_arg), token_decimals)
        };

        confirm_tron_approve(
            &get_encoded_address(recipient_addr).c()?,
            Amount {
                value: &amount_str,
                ticker: token_symbol,
            },
            is_revoke,
            &format_energy_amount(fee_limit),
            native_amount_str,
        )
        .c()?;
    } else {
        confirm_tron_transfer(
            &get_encoded_address(recipient_addr).c()?,
            Amount {
                value: &format_token_amount(U256::from_big_endian(amount_arg), token_decimals),
                ticker: token_symbol,
            },
            &format_energy_amount(fee_limit),
            native_amount_str,
        )
        .c()?;
    }

    Ok(())
}
