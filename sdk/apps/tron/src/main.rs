#![no_std]
#![no_main]

#[trezor_app_sdk::app]
fn app() -> trezor_app_sdk::Result<()> {
    tron::app()
}
