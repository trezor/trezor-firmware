use crate::alloc_types::{String, ToString, Vec};
use core::convert::AsRef;

// BIP-44 for basic (legacy) Bitcoin accounts, and widely used for other currencies:
// https://github.com/bitcoin/bips/blob/master/bip-0044.mediawiki
const PATTERN_BIP44: &str = "m/44'/coin_type'/account'/change/address_index";
pub const PATTERNS_ADDRESS: [&str; 1] = [PATTERN_BIP44];

const HARDENED: u32 = 0x8000_0000;

pub(crate) struct Bip32Path {
    path: Vec<u32>,
}

impl Bip32Path {
    pub fn from_slice(path: &[u32]) -> Self {
        Self {
            path: path.to_vec(),
        }
    }

    pub fn as_slice(&self) -> &[u32] {
        &self.path
    }

    pub fn format_path(&self) -> String {
        if self.path.is_empty() {
            return String::from("m");
        }

        let mut s = String::from("m");
        for segment in &self.path {
            s.push('/');
            if segment & HARDENED != 0 {
                s.push_str(&(segment ^ HARDENED).to_string());
                s.push('\'');
            } else {
                s.push_str(&segment.to_string());
            }
        }
        s
    }

    pub fn get_account_name(&self, coin: &str, pattern: &[&str], slip44_id: u32) -> Option<String> {
        let account_num = self.get_account_num(pattern, slip44_id)?;
        let mut s = String::from(coin);
        s.push_str(" #");
        s.push_str(&account_num.to_string());
        Some(s)
    }

    fn get_account_num(&self, patterns: &[&str], slip44_id: u32) -> Option<u32> {
        for pattern in patterns {
            if let Some(num) = self.get_account_num_single(pattern, slip44_id) {
                return Some(num);
            }
        }
        None
    }

    fn get_account_num_single(&self, pattern: &str, _slip44_id: u32) -> Option<u32> {
        if let Some(account_pos) = pattern.find("/account") {
            let slash_count = pattern[..account_pos].matches('/').count();

            if slash_count >= self.path.len() {
                return None;
            }

            let num = self.path[slash_count];

            if num & HARDENED != 0 {
                Some((num ^ HARDENED) + 1)
            } else {
                Some(num + 1)
            }
        } else {
            None
        }
    }
}

impl AsRef<[u32]> for Bip32Path {
    fn as_ref(&self) -> &[u32] {
        &self.path
    }
}
