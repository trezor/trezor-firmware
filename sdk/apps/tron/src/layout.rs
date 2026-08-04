use crate::{
    alloc_types::{Vec, vec},
    common::get_encoded_address,
    helpers::{
        chunkify_number, format_blocks_as_time, format_energy_amount, format_token_amount,
        format_trx_amount,
    },
    proto::{
        common::button_request::ButtonRequestType,
        tron::{TronResourceCode, TronTransferContract, TronTriggerSmartContract},
    },
    strutil::hex_encode,
    uformat,
};
use primitive_types::U256;
use trezor_app_sdk::{
    Error, Result, ResultExt,
    ui::{self, ConfirmValue, Property},
};

fn confirm_address(
    title: &str,
    address: &str,
    subtitle: Option<&str>,
    description: Option<&str>,
    verb: Option<&str>,
    footer: Option<(&str, bool)>,
    chunkify: Option<bool>,
    br_name: Option<&str>,
    br_code: i32,
    info_items: Option<&[Property]>,
    info_title: Option<&str>,
) -> Result<()> {
    confirm_value(
        title,
        address,
        description,
        Some(br_name.unwrap_or("confirm_address")),
        br_code,
        true,
        verb,
        subtitle,
        false,
        chunkify.unwrap_or(true),
        info_items,
        info_title,
        footer,
    )
    .c()?;
    Ok(())
}

fn get_account_info_items<'a>(
    account: Option<&'a str>,
    account_path: Option<&'a str>,
) -> Vec<Property<'a>> {
    let mut items = Vec::with_capacity(2);
    if let Some(acc) = account {
        items.push(Property::new(tr!("words__account"), acc, false))
    }
    if let Some(path) = account_path {
        items.push(Property::new(
            tr!("address_details__derivation_path"),
            path,
            false,
        ))
    }

    items
}

/// General confirmation dialog, used by many other confirm_* functions.
pub fn confirm_value(
    title: &str,
    content: &str,
    description: Option<&str>,
    br_name: Option<&str>,
    br_code: i32,
    is_data: bool,
    verb: Option<&str>,
    subtitle: Option<&str>,
    hold: bool,
    chunkify: bool,
    info_items: Option<&[Property]>,
    info_title: Option<&str>,
    footer: Option<(&str, bool)>,
) -> Result<()> {
    let info_title = info_title.unwrap_or(tr!("words__title_information"));
    let details =
        info_items.map(|props| [ui::Details::new(info_title, props, None, None, br_code)]);
    let children: &[ui::Details] = details.as_ref().map(|d| d.as_slice()).unwrap_or(&[]);
    let menu = ui::Menu::new(children, Some(ui::Cancel::new(tr!("buttons__cancel"))));

    ui::error_if_not_confirmed(
        ui::interact_with_menu_flow(
            |name| {
                ui::confirm_value(ConfirmValue::new(
                    title,
                    content,
                    description,
                    name,
                    br_code,
                    is_data,
                    verb,
                    subtitle,
                    false,
                    hold,
                    chunkify,
                    false,
                    false,
                    true,
                    footer,
                ))
            },
            &menu,
            br_name,
        )
        .c()?,
    )
    .c()?;
    Ok(())
}

/// Same as Python's `confirm_properties`: menu with a cancel entry.
fn confirm_properties(
    title: &str,
    props: &[Property],
    subtitle: Option<&str>,
    verb: Option<&str>,
    hold: bool,
    br_name: &str,
    br_code: i32,
) -> Result<()> {
    let menu = ui::Menu::new(&[], Some(ui::Cancel::new(tr!("buttons__cancel"))));
    ui::error_if_not_confirmed(
        ui::interact_with_menu_flow(
            |name| {
                ui::confirm_properties(ui::ConfirmProperties::new(
                    title, props, subtitle, verb, hold, name, br_code, true,
                ))
            },
            &menu,
            Some(br_name),
        )
        .c()?,
    )
    .c()
}

pub fn confirm_blob(
    title: &str,
    data: &str,
    description: Option<&str>,
    subtitle: Option<&str>,
    br_name: &str,
    br_code: i32,
    hold: bool,
    verb: Option<&str>,
    verb_cancel: Option<&str>,
    chunkify: bool,
    ask_pagination: bool,
    is_data: bool,
) -> Result<()> {
    if ask_pagination {
        // like Core's `confirm_blob`: the intro's menu offers "View all data",
        // which can confirm too, and cancel
        let menu_items = [tr!("buttons__view_all_data").into()];
        let mut intro_br_name = Some(br_name);
        loop {
            let intro = ui::confirm_value_intro(
                ui::ConfirmValueIntro::new(
                    title,
                    data,
                    description,
                    verb,
                    None,
                    None,
                    hold,
                    chunkify,
                    intro_br_name,
                    br_code,
                )
                .with_external_menu(),
            )
            .c()?;
            // the ButtonRequest is sent once, for the first intro
            intro_br_name = None;
            match intro {
                ui::TrezorUiResult::Confirmed => return Ok(()),
                ui::TrezorUiResult::Info => {}
                _ => return Err(Error::Cancelled),
            }
            loop {
                let choice = ui::select_menu(
                    ui::SelectMenu::new(
                        &menu_items,
                        Some(verb_cancel.unwrap_or(tr!("buttons__cancel"))),
                        ButtonRequestType::Other.into(),
                    ),
                    menu_items.len(),
                )
                .c()?;
                match choice {
                    ui::TrezorUiResult::Integer(0) => {
                        let view_all = ui::confirm_value(ui::ConfirmValue::new(
                            subtitle.unwrap_or(title),
                            data,
                            None,
                            None,
                            ButtonRequestType::Other.into(),
                            is_data,
                            None,
                            None,
                            false,
                            hold,
                            chunkify,
                            true,
                            true,
                            false,
                            None,
                        ))
                        .c()?;
                        if matches!(view_all, ui::TrezorUiResult::Confirmed) {
                            return Ok(());
                        }
                        // dismissed: back to the menu
                    }
                    ui::TrezorUiResult::Cancelled => return Err(Error::Cancelled),
                    // the menu was closed: back to the intro
                    _ => break,
                }
            }
        }
    } else {
        confirm_value(
            title,
            data,
            description,
            Some(br_name),
            br_code,
            true,
            verb,
            subtitle,
            hold,
            chunkify,
            None,
            None,
            None,
        )
        .c()?;
    };
    Ok(())
}

pub fn confirm_freeze_operations(
    owner_address: &[u8],
    balance: u64,
    resource: i32,
    title: &str,
    chunkify: bool,
) -> Result<()> {
    confirm_address(
        title,
        &get_encoded_address(owner_address).c()?,
        None,
        None,
        None,
        None,
        Some(chunkify),
        None,
        ButtonRequestType::Other.into(),
        None,
        None,
    )
    .c()?;

    confirm_properties(
        tr!("words__title_summary"),
        &[
            Property::new(tr!("words__amount"), &format_trx_amount(balance), false),
            Property::new(tr!("words__resource"), resource_name(resource), false),
        ],
        None,
        None,
        true,
        "tron/freeze",
        ButtonRequestType::ConfirmOutput.into(),
    )
    .c()?;
    Ok(())
}

fn resource_name(resource: i32) -> &'static str {
    if resource == TronResourceCode::Energy as i32 {
        "Energy"
    } else {
        "Bandwidth"
    }
}

pub fn confirm_delegate_resource(
    receiver_address: &[u8],
    balance: u64,
    resource: i32,
    lock_period: Option<u64>,
) -> Result<()> {
    let title = tr!("tron__delegate_resource");
    let br_name = "tron/delegate";

    confirm_address(
        title,
        &get_encoded_address(receiver_address).c()?,
        None,
        Some(tr!("words__recipient")),
        None,
        None,
        Some(true),
        Some(uformat!("{}/recipient", br_name).as_str()),
        ButtonRequestType::Other.into(),
        None,
        None,
    )
    .c()?;

    confirm_properties(
        title,
        &[
            Property::new(tr!("words__amount"), &format_trx_amount(balance), false),
            Property::new(tr!("words__resource"), resource_name(resource), false),
        ],
        None,
        None,
        lock_period.is_none(),
        uformat!("{}/resource", br_name).as_str(),
        ButtonRequestType::ConfirmOutput.into(),
    )
    .c()?;

    if let Some(lock_period) = lock_period {
        confirm_properties(
            title,
            &[
                Property::new(
                    tr!("tron__lockperiod_time"),
                    &format_blocks_as_time(lock_period),
                    true,
                ),
                Property::new(
                    tr!("tron__lockperiod_blocks"),
                    &chunkify_number(lock_period),
                    true,
                ),
            ],
            Some(tr!("tron__lock_period")),
            None,
            true,
            uformat!("{}/lock_period", br_name).as_str(),
            ButtonRequestType::ConfirmOutput.into(),
        )
        .c()?;
    }

    Ok(())
}

pub fn confirm_undelegate_resource(
    receiver_address: &[u8],
    balance: u64,
    resource: i32,
) -> Result<()> {
    let title = tr!("tron__undelegate_resource");
    let br_name = "tron/undelegate";

    confirm_address(
        title,
        &get_encoded_address(receiver_address).c()?,
        None,
        Some(tr!("words__from_title")),
        None,
        None,
        Some(true),
        Some(uformat!("{}/from_address", br_name).as_str()),
        ButtonRequestType::Other.into(),
        None,
        None,
    )
    .c()?;

    confirm_properties(
        title,
        &[
            Property::new(tr!("words__amount"), &format_trx_amount(balance), false),
            Property::new(tr!("words__resource"), resource_name(resource), false),
        ],
        None,
        None,
        true,
        uformat!("{}/resource", br_name).as_str(),
        ButtonRequestType::ConfirmOutput.into(),
    )
    .c()?;

    Ok(())
}

pub fn confirm_claim(
    owner_address: Option<&str>,
    account_details: (Option<&str>, &str),
    intro_question: &str,
    chunkify: bool,
) -> Result<()> {
    let title = tr!("ethereum__staking_claim");

    // When the owner address differs from the signing address, confirm it first
    // (with a warning footer) so the final screen is the hold-to-confirm action.
    if let Some(owner_address) = owner_address {
        confirm_address(
            title,
            owner_address,
            None,
            Some(tr!("tron__owner_address")),
            Some(tr!("buttons__continue")),
            Some((tr!("address__warning_not_yours"), true)),
            Some(chunkify),
            None,
            ButtonRequestType::Other.into(),
            None,
            None,
        )
        .c()?;
    }

    confirm_tron_claim(
        title,
        intro_question,
        account_details.0,
        Some(account_details.1),
        "tron/claim",
        ButtonRequestType::SignTx.into(),
    )
    .c()?;

    Ok(())
}

pub fn confirm_trx_transfer(
    contract: &TronTransferContract,
    account_details: (Option<&str>, &str),
    chunkify: bool,
) -> Result<()> {
    confirm_tron_send(
        Some(&format_trx_amount(contract.amount)),
        None,
        account_details,
        &get_encoded_address(&contract.to_address).c()?,
        chunkify,
    )
}

pub fn confirm_tron_claim(
    title: &str,
    intro_question: &str,
    account: Option<&str>,
    account_path: Option<&str>,
    br_name: &str,
    br_code: i32,
) -> Result<()> {
    let mut menu_items = Vec::with_capacity(1);

    let account_properties = get_account_info_items(account, account_path);

    if !account_properties.is_empty() {
        menu_items.push(ui::Details::new(
            tr!("address_details__account_info"),
            account_properties.as_slice(),
            None,
            Some(tr!("send__send_from")),
            br_code,
        ));
    };

    ui::error_if_not_confirmed(
        ui::interact_with_menu_flow(
            |name| {
                ui::confirm_action(ui::ConfirmAction::new(
                    title,
                    intro_question,
                    None,
                    None,
                    true,
                    None,
                    false,
                    name,
                    br_code,
                    true,
                ))
            },
            &ui::Menu::new(
                &menu_items,
                Some(ui::Cancel::new(tr!("buttons__cancel_sign"))),
            ),
            Some(br_name),
        )
        .c()?,
    )
    .c()?;

    Ok(())
}

fn confirm_tron_summary(
    title: Option<&str>,
    amount: Option<&str>,
    fee: Option<&str>,
    account_details: Option<(Option<&str>, &str)>,
) -> Result<()> {
    let account_items = account_details.map(|(account, path)| {
        vec![
            Property::new(tr!("words__account"), account.unwrap_or(""), false),
            Property::new(tr!("address_details__derivation_path"), path, false),
        ]
    });

    let amount = amount.unwrap_or("");
    let amount_label = if amount.is_empty() {
        ""
    } else {
        tr!("words__amount")
    };

    let fee_label = if fee.is_some() {
        tr!("words__fee_limit")
    } else {
        ""
    };

    ui::error_if_not_confirmed(
        ui::confirm_summary(ui::ConfirmSummary::new(
            title.unwrap_or(tr!("words__send")),
            Some(amount),
            Some(amount_label),
            fee.unwrap_or(""),
            fee_label,
            Some(tr!("address_details__account_info")),
            account_items.as_deref(),
            None,
            None,
            false,
            Some("tron/summary"),
            ButtonRequestType::SignTx.into(),
        ))
        .c()?,
    )
    .c()?;

    Ok(())
}

fn confirm_tron_send(
    amount: Option<&str>,
    fee: Option<&str>,
    account_details: (Option<&str>, &str),
    address: &str,
    chunkify: bool,
) -> Result<()> {
    confirm_address(
        tr!("words__send"),
        address,
        Some(tr!("words__recipient")),
        None,
        Some(tr!("buttons__continue")),
        Some((tr!("address__check_with_source"), false)),
        Some(chunkify),
        Some("tron/send"),
        ButtonRequestType::Other.into(),
        Some(&[
            Property::plain(tr!("words__account"), account_details.0.unwrap_or("")),
            Property::plain(tr!("address_details__derivation_path"), account_details.1),
        ]),
        Some(tr!("address_details__account_info")),
    )
    .c()?;
    confirm_tron_summary(Some(tr!("words__send")), amount, fee, Some(account_details)).c()?;
    Ok(())
}

pub fn confirm_tron_transfer(
    recipient_addr: &str,
    amount_str: &str,
    maximum_fee: &str,
    native_amount_str: Option<&str>,
    chunkify: bool,
) -> Result<()> {
    let br_name = "tron/transfer";
    let title = tr!("words__send");

    confirm_value(
        title,
        recipient_addr,
        None,
        Some(br_name),
        ButtonRequestType::Other.into(),
        true,
        Some(tr!("buttons__continue")),
        Some(tr!("words__recipient")),
        false,
        chunkify,
        None,
        None,
        None,
    )
    .c()?;

    let properties = vec![
        Property::new(tr!("words__amount"), amount_str, false),
        Property::new(tr!("words__chain"), "Tron", true),
    ];

    confirm_properties(
        title,
        &properties,
        None,
        Some(tr!("buttons__continue")),
        false,
        br_name,
        ButtonRequestType::ConfirmOutput.into(),
    )
    .c()?;

    ui::error_if_not_confirmed(
        ui::confirm_summary(ui::ConfirmSummary::new(
            title,
            native_amount_str,
            native_amount_str.map(|_| tr!("words__amount")),
            maximum_fee,
            tr!("words__fee_limit"),
            None,
            None,
            None,
            None,
            false,
            Some(br_name),
            ButtonRequestType::SignTx.into(),
        ))
        .c()?,
    )
    .c()?;

    Ok(())
}

fn confirm_tron_approve(
    recipient_addr: &str,
    amount_str: &str,
    is_revoke: bool,
    maximum_fee: &str,
    native_amount_str: Option<&str>,
    chunkify: bool,
) -> Result<()> {
    let br_name = "tron/approve";

    let (title, action_subtitle, value_subtitle, summary_view) = if is_revoke {
        (
            tr!("ethereum__approve_intro_title_revoke"),
            tr!("ethereum__approve_intro_revoke"),
            tr!("ethereum__approve_revoke_from"),
            Property::new(tr!("words__token"), &amount_str[2..], true),
        )
    } else {
        (
            tr!("ethereum__approve_intro_title"),
            tr!("ethereum__approve_intro"),
            tr!("ethereum__approve_to"),
            Property::new(tr!("ethereum__approve_amount_allowance"), amount_str, false),
        )
    };

    ui::error_if_not_confirmed(
        ui::interact_with_menu_flow(
            |name| {
                ui::confirm_action(ui::ConfirmAction::new(
                    title,
                    action_subtitle,
                    None,
                    None,
                    false,
                    Some(tr!("buttons__continue")),
                    false,
                    name,
                    ButtonRequestType::Other.into(),
                    true,
                ))
            },
            &ui::Menu::new(&[], Some(ui::Cancel::new(tr!("buttons__cancel")))),
            Some(br_name),
        )
        .c()?,
    )
    .c()?;

    confirm_value(
        title,
        recipient_addr,
        None,
        Some(br_name),
        ButtonRequestType::Other.into(),
        true,
        Some(tr!("buttons__continue")),
        Some(value_subtitle),
        false,
        chunkify,
        None,
        None,
        None,
    )
    .c()?;

    let properties = [
        summary_view,
        Property::new(tr!("words__chain"), "Tron", true),
    ];

    confirm_properties(
        title,
        &properties,
        None,
        Some(tr!("buttons__continue")),
        false,
        br_name,
        ButtonRequestType::ConfirmOutput.into(),
    )
    .c()?;

    ui::error_if_not_confirmed(
        ui::confirm_summary(ui::ConfirmSummary::new(
            title,
            native_amount_str,
            native_amount_str.map(|_| tr!("words__amount")),
            maximum_fee,
            tr!("words__fee_limit"),
            None,
            None,
            None,
            None,
            false,
            Some("confirm_total"),
            ButtonRequestType::SignTx.into(),
        ))
        .c()?,
    )
    .c()?;

    Ok(())
}

pub fn confirm_tron_voting<'a>(items: &[Property<'a>]) -> Result<()> {
    ui::error_if_not_confirmed(
        ui::confirm_properties(ui::ConfirmProperties::new(
            tr!("words__review"),
            items,
            Some(tr!("words__voting")),
            None,
            true,
            Some("tron/vote"),
            ButtonRequestType::SignTx.into(),
            false,
        ))
        .c()?,
    )
    .c()?;

    Ok(())
}

fn confirm_ethereum_unknown_contract_warning(title: Option<&str>) -> Result<()> {
    let content = uformat!(
        "{} {}",
        tr!("ethereum__unknown_contract_address"),
        tr!("words__know_what_your_doing")
    );
    ui::show_danger(ui::ShowDanger::new(
        tr!("words__important"),
        &content,
        Some("unknown_contract_warning"),
        ButtonRequestType::Warning.into(),
        Some(tr!("buttons__cancel_sign")),
        title,
    ))
    .c()?;

    Ok(())
}

pub fn confirm_unknown_smart_contract(
    contract: &TronTriggerSmartContract,
    fee_limit: u64,
    trx_value: Option<u64>,
    chunkify: bool,
) -> Result<()> {
    confirm_ethereum_unknown_contract_warning(Some(tr!("words__send"))).c()?;

    let contract_address = get_encoded_address(&contract.contract_address).c()?;

    confirm_address(
        tr!("ethereum__token_contract"),
        &contract_address,
        None,
        None,
        None,
        None,
        Some(chunkify),
        None,
        ButtonRequestType::Other.into(),
        None,
        None,
    )
    .c()?;

    confirm_blob(
        tr!("ethereum__title_input_data"),
        &hex_encode(&contract.data)
            .map_err(|_| Error::DataError("Failed to hexlify contract data"))
            .c()?,
        None,
        None,
        "confirm_smart_contract_data",
        ButtonRequestType::SignTx.into(),
        false,
        Some(tr!("buttons__confirm")),
        Some(tr!("buttons__cancel_sign")),
        false,
        true,
        true,
    )
    .c()?;

    confirm_tron_summary(
        Some(tr!("words__title_summary")),
        trx_value.map(format_trx_amount).as_deref(),
        Some(format_energy_amount(fee_limit).as_str()),
        None,
    )
    .c()?;

    Ok(())
}

pub fn confirm_known_trc20_smart_contract(
    is_approve: bool,
    recipient_addr: &[u8],
    amount_arg: &[u8],
    fee_limit: u64,
    token_decimals: u32,
    token_symbol: &str,
    trx_value: Option<u64>,
    chunkify: bool,
) -> Result<()> {
    let native_amount_str = trx_value.map(format_trx_amount);
    let native_amount_str = native_amount_str.as_deref();

    if is_approve {
        let mut is_revoke = false;
        let amount_str = if amount_arg.iter().all(|&byte| byte == 255) {
            uformat!("{} {}", tr!("words__unlimited"), token_symbol)
        } else {
            if amount_arg.iter().all(|&byte| byte == 0) {
                is_revoke = true;
            }
            format_token_amount(
                U256::from_big_endian(amount_arg),
                token_decimals,
                token_symbol,
            )
        };

        confirm_tron_approve(
            &get_encoded_address(recipient_addr).c()?,
            &amount_str,
            is_revoke,
            &format_energy_amount(fee_limit),
            native_amount_str,
            chunkify,
        )
        .c()?;
    } else {
        confirm_tron_transfer(
            &get_encoded_address(recipient_addr).c()?,
            &format_token_amount(
                U256::from_big_endian(amount_arg),
                token_decimals,
                token_symbol,
            ),
            &format_energy_amount(fee_limit),
            native_amount_str,
            chunkify,
        )
        .c()?;
    }

    Ok(())
}
