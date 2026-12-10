//! One handler per SDK high-trust function: Core serves them only to apps
//! signed into ring 0 or 1, like this one.

use trezor_app_sdk::high_trust;
use trezor_app_sdk::{Error, Result};

use crate::alloc_types::vec;
use crate::crypto::key_curve;
use crate::proto::testapp as wire;

/// Longest buffer `fill_random_buffer` fills, so it and the response fit in
/// the app's heap.
const RANDOM_MAX: u32 = 4096;

pub fn get_private_node(m: wire::GetPrivateNode) -> Result<wire::PrivateNode> {
    let node = high_trust::get_private_node(key_curve(m.curve)?, &m.address_n)?;
    Ok(wire::PrivateNode {
        depth: node.depth.into(),
        fingerprint: node.fingerprint,
        child_num: node.child_num,
        chain_code: node.chain_code.to_vec(),
        private_key: node.private_key.to_vec(),
    })
}

pub fn fill_random_buffer(m: wire::FillRandomBuffer) -> Result<wire::Data> {
    if m.length > RANDOM_MAX {
        return Err(Error::InvalidArgument);
    }
    let mut data = vec![0; m.length as usize];
    high_trust::fill_random_buffer(&mut data)?;
    Ok(wire::Data { data })
}
