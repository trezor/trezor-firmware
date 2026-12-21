// Include generated protobuf code

pub mod common {
    include!(concat!(env!("OUT_DIR"), "/hw.trezor.common.rs"));
}

pub mod tron {
    include!(concat!(env!("OUT_DIR"), "/hw.trezor.tron.rs"));
}

pub mod messages {
    include!(concat!(env!("OUT_DIR"), "/hw.trezor.messages.rs"));
}

// TRON's own definitions. Generated variants all end in `Contract`.
#[allow(clippy::enum_variant_names)]
pub mod protocol {
    include!(concat!(env!("OUT_DIR"), "/protocol.rs"));
}
