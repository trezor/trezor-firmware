use alloc::{
    string::{String, ToString},
    vec::Vec,
};

/// The ticker of a TRX amount.
pub const TRX: &str = "TRX";
/// The ticker of an amount in SUN, the unit of a fee limit.
pub const SUN: &str = "SUN";

/// A TRX amount, given in SUN, as the person reads it: the number alone, its
/// ticker is [`TRX`].
pub fn format_trx_amount(amount: u64) -> String {
    // 1 SUN = 0.000001 TRX
    const TRX_AMOUNT_DECIMALS: u32 = 6;

    format_amount_from_digits(&amount.to_string(), TRX_AMOUNT_DECIMALS as usize)
}

/// A token amount as the person reads it: the number alone, its ticker is the
/// token's symbol.
pub fn format_token_amount(amount: &[u8], token_decimals: u32) -> String {
    format_amount_from_digits(&be_bytes_to_decimal(amount), token_decimals as usize)
}

/// The decimal digits of a big-endian unsigned integer, e.g. a TRC-20 uint256.
fn be_bytes_to_decimal(bytes: &[u8]) -> String {
    let mut number = bytes.to_vec();
    let mut digits = Vec::new();
    loop {
        // divide by 10 in place, keeping the remainder as the next digit
        let mut remainder = 0u32;
        for byte in number.iter_mut() {
            let current = (remainder << 8) | u32::from(*byte);
            *byte = (current / 10) as u8;
            remainder = current % 10;
        }
        digits.push(char::from(b'0' + remainder as u8));
        if number.iter().all(|&byte| byte == 0) {
            break;
        }
    }
    digits.iter().rev().collect()
}

/// An amount in SUN as the person reads it: the number alone, its ticker is
/// [`SUN`].
pub fn format_energy_amount(amount: u64) -> String {
    format_amount_from_digits(&amount.to_string(), 0)
}

fn format_amount_from_digits(digits: &str, decimals: usize) -> String {
    let mut out = String::with_capacity(digits.len() + digits.len() / 3 + 3);

    if decimals == 0 {
        push_grouped_digits(&mut out, digits);
        return out;
    }

    if digits.len() <= decimals {
        out.push('0');
        out.push('.');
        for _ in 0..(decimals - digits.len()) {
            out.push('0');
        }
        out.push_str(digits);
    } else {
        let split = digits.len() - decimals;
        let (int_part, frac_part) = digits.split_at(split);
        push_grouped_digits(&mut out, int_part);
        out.push('.');
        out.push_str(frac_part);
    }

    while out.ends_with('0') {
        out.pop();
    }
    if out.ends_with('.') {
        out.pop();
    }

    out
}

fn push_grouped_digits(out: &mut String, digits: &str) {
    for (i, ch) in digits.chars().enumerate() {
        if i != 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
}

/// Formats a block count as a duration (Tron produces one block every 3 seconds), e.g. "3d 2h".
pub fn format_blocks_as_time(blocks: u64) -> String {
    let total_seconds = blocks * 3;

    let days = total_seconds / 86400;
    let hours = (total_seconds % 86400) / 3600;
    let minutes = (total_seconds % 3600) / 60;
    let seconds = total_seconds % 60;

    let mut out = String::new();
    for (value, unit) in [(days, 'd'), (hours, 'h'), (minutes, 'm'), (seconds, 's')] {
        if value != 0 {
            if !out.is_empty() {
                out.push(' ');
            }
            out.push_str(&value.to_string());
            out.push(unit);
        }
    }
    out
}

/// Groups digits from the right in chunks of 3 separated by spaces, e.g. 1234 => "1 234".
pub fn chunkify_number(number: u64) -> String {
    let digits = number.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (i, ch) in digits.chars().enumerate() {
        if i != 0 && (digits.len() - i).is_multiple_of(3) {
            out.push(' ');
        }
        out.push(ch);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_format_blocks_as_time() {
        assert_eq!(format_blocks_as_time(0), "");
        assert_eq!(format_blocks_as_time(1), "3s");
        assert_eq!(format_blocks_as_time(20), "1m");
        assert_eq!(format_blocks_as_time(86400), "3d");
        assert_eq!(format_blocks_as_time(86400 + 1201), "3d 1h 3s");
    }

    #[test]
    fn test_format_token_amount() {
        let amount = |value: u64| {
            let mut bytes = [0u8; 32];
            bytes[24..].copy_from_slice(&value.to_be_bytes());
            bytes
        };
        assert_eq!(format_token_amount(&amount(0), 6), "0");
        assert_eq!(format_token_amount(&amount(1), 6), "0.000001");
        assert_eq!(format_token_amount(&amount(1_500_000), 6), "1.5");
        assert_eq!(
            format_token_amount(&amount(1_234_567_000), 0),
            "1,234,567,000"
        );
        assert_eq!(
            format_token_amount(&amount(u64::MAX), 0),
            "18,446,744,073,709,551,615"
        );
        assert_eq!(
            format_token_amount(&[0xff; 32], 18),
            "115,792,089,237,316,195,423,570,985,008,687,907,853,269,984,665,640,564,039,457.584007913129639935"
        );
    }

    #[test]
    fn test_chunkify_number() {
        assert_eq!(chunkify_number(0), "0");
        assert_eq!(chunkify_number(123), "123");
        assert_eq!(chunkify_number(1234), "1 234");
        assert_eq!(chunkify_number(123456), "123 456");
        assert_eq!(chunkify_number(1234567), "1 234 567");
    }
}
