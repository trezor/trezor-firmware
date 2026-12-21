use crate::{
    common::{SLIP44_ID, derive_address},
    paths::{account_name, format_path},
    proto::tron::{TronAddress, TronGetAddress},
};
use trezor_app_sdk::{Result, ResultExt, crypto, ui};

pub(crate) fn get_address(msg: TronGetAddress) -> Result<TronAddress> {
    let address = derive_address(&msg.address_n).c()?.encode();
    let mac = crypto::get_address_mac(&msg.address_n, &address, SLIP44_ID).c()?;

    if msg.show_display {
        let account_name = account_name(&msg.address_n)
            .ok_or(crate::Error::DataError("Failed to get account name"))
            .c()?;
        let path = format_path(&msg.address_n);
        ui::verify_address("address", &address, Some(&account_name), Some(&path)).c()?;
    }

    let res = TronAddress {
        address,
        mac: mac.to_vec(),
    };

    Ok(res)
}
