use crate::{
    alloc_types::{String, ToString},
    common::COIN,
};

const HARDENED: u32 = 0x8000_0000;

/// The path as the person reads it, e.g. `m/44'/195'/0'/0/0`.
pub(crate) fn format_path(path: &[u32]) -> String {
    let mut s = String::from("m");
    for &segment in path {
        s.push('/');
        s.push_str(&(segment & !HARDENED).to_string());
        if segment & HARDENED != 0 {
            s.push('\'');
        }
    }
    s
}

/// The account's name, e.g. `Tron #1`: BIP-44 puts the account third, as in
/// `m/44'/195'/account'/change/address_index`.
pub(crate) fn account_name(path: &[u32]) -> Option<String> {
    let account = path.get(2)? & !HARDENED;
    let mut s = String::from(COIN);
    s.push_str(" #");
    s.push_str(&(account + 1).to_string());
    Some(s)
}

#[cfg(test)]
mod tests {
    use super::*;

    const H: u32 = HARDENED;

    #[test]
    fn test_format_path() {
        assert_eq!(format_path(&[]), "m");
        assert_eq!(
            format_path(&[44 | H, 195 | H, H, 0, 5]),
            "m/44'/195'/0'/0/5"
        );
    }

    #[test]
    fn test_account_name() {
        assert_eq!(
            account_name(&[44 | H, 195 | H, H, 0, 0]).as_deref(),
            Some("Tron #1")
        );
        assert_eq!(
            account_name(&[44 | H, 195 | H, 4 | H]).as_deref(),
            Some("Tron #5")
        );
        assert_eq!(
            account_name(&[44 | H, 195 | H, 4]).as_deref(),
            Some("Tron #5")
        );
        assert_eq!(account_name(&[44 | H, 195 | H]), None);
    }
}
