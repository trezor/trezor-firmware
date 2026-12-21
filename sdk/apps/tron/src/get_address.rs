use crate::{
    common::{COIN, SLIP44_ID, derive_address},
    paths::{Bip32Path, PATTERNS_ADDRESS},
    proto::tron::{TronAddress, TronGetAddress},
};
use trezor_app_sdk::{Result, ResultExt, crypto, ui};

pub(crate) fn get_address(msg: TronGetAddress) -> Result<TronAddress> {
    let dp: Bip32Path = Bip32Path::from_slice(&msg.address_n);

    let address = derive_address(&dp).c()?;
    let mac = crypto::get_address_mac(dp.as_ref(), &address, SLIP44_ID).c()?;

    if msg.show_display {
        let account_name = dp
            .get_account_name(COIN, &PATTERNS_ADDRESS, SLIP44_ID)
            .ok_or(crate::Error::DataError("Failed to get account name"))
            .c()?;
        let path = dp.format_path();
        ui::verify_address("address", &address, Some(&account_name), Some(&path)).c()?;
    }

    let res = TronAddress {
        address,
        mac: mac.to_vec(),
    };

    Ok(res)
}
