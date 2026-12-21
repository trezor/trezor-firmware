pub(crate) const TYPE_URL_TEMPLATE: &str = "type.googleapis.com/protocol.";

pub(crate) struct Token {
    pub address: &'static [u8; 21],
    pub symbol: &'static str,
    pub decimals: u32,
}

const TRON_TOKENS: &[Token] = &[
    // SHASTA_USDT_ADDRESS
    Token {
        address:
            b"\x41\x42\xa1\xe3\x9a\xef\xa4\x92\x90\xf2\xb3\xf9\xed\x68\x8d\x7c\xec\xf8\x6c\xd6\xe0",
        symbol: "tUSDT",
        decimals: 6,
    },
    // USDT_ADDRESS
    Token {
        address:
            b"\x41\xa6\x14\xf8\x03\xb6\xfd\x78\x09\x86\xa4\x2c\x78\xec\x9c\x7f\x77\xe6\xde\xd1\x3c",
        symbol: "USDT",
        decimals: 6,
    },
    // USDD_ADDRESS
    Token {
        address:
            b"\x41\xe9\x1a\x74\x11\xe5\x6c\xe7\x9e\x83\x57\x05\x70\xf4\x9b\x9f\xc3\x5b\x77\x27\xc5",
        symbol: "USDD",
        decimals: 18,
    },
    // SUN_ADDRESS
    Token {
        address:
            b"\x41\xb4\xa4\x28\xab\x70\x92\xc2\xf1\x39\x5f\x37\x6c\xe2\x97\x03\x3b\x3b\xb4\x46\xc1",
        symbol: "SUN",
        decimals: 18,
    },
    // JST_ADDRESS
    Token {
        address:
            b"\x41\x18\xfd\x06\x26\xda\xf3\xaf\x02\x38\x9a\xef\x3e\xd8\x7d\xb9\xc3\x3f\x63\x8f\xfa",
        symbol: "JST",
        decimals: 18,
    },
    // BTT_ADDRESS
    Token {
        address:
            b"\x41\x03\x20\x17\x41\x1f\x46\x63\xb3\x17\xfe\x77\xc2\x57\xd2\x8d\x5c\xd1\xb2\x6e\x3d",
        symbol: "BTT",
        decimals: 18,
    },
    //WIN_ADDRESS
    Token {
        address:
            b"\x41\x74\x47\x2e\x7d\x35\x39\x5a\x6b\x5a\xdd\x42\x7e\xec\xb7\xf4\xb6\x2a\xd2\xb0\x71",
        symbol: "WIN",
        decimals: 6,
    },
    // WBTC_ADDRESS
    Token {
        address:
            b"\x41\xf9\x53\x35\xa4\xd4\x2d\xb4\xb7\x0a\x96\x88\xa3\x93\x27\x9f\x2c\x90\xfa\x10\x25",
        symbol: "WBTC",
        decimals: 8,
    },
    // ETH_TRON_ADDRESS
    Token {
        address:
            b"\x41\x53\x90\x83\x08\xf4\xaa\x22\x0f\xb1\x0d\x77\x8b\x5d\x1b\x34\x48\x9c\xd6\xed\xfc",
        symbol: "ETH(Tron)",
        decimals: 18,
    },
    // USD1_ADDRESS
    Token {
        address:
            b"\x41\x91\xbe\xd8\xe7\x84\x24\x9c\x91\x61\x1e\x61\xc4\x58\x5c\x40\xe2\x1f\xd0\xac\xe2",
        symbol: "USD1",
        decimals: 18,
    },
    // HTX_ADDRESS
    Token {
        address:
            b"\x41\xca\x03\x03\xe8\xb9\xa7\x38\x12\x17\x77\x11\x6d\xce\xa4\x19\xfe\x52\x4f\x27\x1a",
        symbol: "HTX",
        decimals: 18,
    },
    // TUSD_ADDRESS
    Token {
        address:
            b"\x41\xce\xbd\xe7\x10\x77\xb8\x30\xb9\x58\xc8\xda\x17\xbc\xdd\xee\xb8\x5d\x0b\xcf\x25",
        symbol: "TUSD",
        decimals: 18,
    },
    // WBT_ADDRESS
    Token {
        address:
            b"\x41\x40\x3e\x0f\xfc\xa2\x31\xf6\x0f\x8d\x3e\xba\xd4\x26\xf7\x7a\xa6\xb5\x07\x30\x9d",
        symbol: "WBT",
        decimals: 8,
    },
    // WTRX_ADDRESS
    Token {
        address:
            b"\x41\x89\x1c\xdb\x91\xd1\x49\xf2\x3b\x1a\x45\xd9\xc5\xca\x78\xa8\x8d\x0c\xb4\x4c\x18",
        symbol: "WTRX",
        decimals: 6,
    },
    // SUNOLD_ADDRESS
    Token {
        address:
            b"\x41\x6b\x51\x51\x32\x03\x59\xec\x18\xb0\x86\x07\xc7\x0a\x3b\x74\x39\xaf\x62\x6a\xa3",
        symbol: "SUNOLD",
        decimals: 18,
    },
    // AINFT_ADDRESS
    Token {
        address:
            b"\x41\x3d\xfe\x63\x7b\x2b\x9a\xe4\x19\x0a\x45\x8b\x5f\x3e\xfc\x19\x69\xaf\xe2\x78\x19",
        symbol: "AINFT",
        decimals: 6,
    },
    // STRX_ADDRESS
    Token {
        address:
            b"\x41\xc6\x4e\x69\xac\xde\x1c\x7b\x16\xc2\xa3\xef\xcd\xbb\xda\xa9\x6c\x36\x44\xc2\xb3",
        symbol: "sTRX",
        decimals: 18,
    },
    // KLEVER_ADDRESS
    Token {
        address:
            b"\x41\xd8\xb8\x08\x98\x56\xce\xd3\x03\x86\x01\xcb\xeb\x1e\x3f\x76\x5c\xab\xc1\x2a\x41",
        symbol: "Klever",
        decimals: 6,
    },
];

pub(crate) fn token_by_address(address: &[u8]) -> Option<&'static Token> {
    TRON_TOKENS.iter().find(|token| address == token.address)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `TRON_TOKENS` as tronscan lists them, in the same order: the address at
    /// https://tronscan.org/#/token20/<address> (tUSDT on shasta.tronscan.org),
    /// the symbol and the decimals.
    const TRONSCAN: &[(&str, &str, u32)] = &[
        ("TG3XXyExBkPp9nzdajDZsozEu4BkaSJozs", "tUSDT", 6),
        ("TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t", "USDT", 6),
        ("TXDk8mbtRbXeYuMNS83CfKPaYYT8XWv9Hz", "USDD", 18),
        ("TSSMHYeV2uE9qYH95DqyoCuNCzEL1NvU3S", "SUN", 18),
        ("TCFLL5dx5ZJdKnWuesXxi1VPwjLVmWZZy9", "JST", 18),
        ("TAFjULxiVgT4qWk6UZwjqwZXTSaGaqnVp4", "BTT", 18),
        ("TLa2f6VPqDgRE67v1736s7bJ8Ray5wYjU7", "WIN", 6),
        ("TYhWwKpw43ENFWBTGpzLHn3882f2au7SMi", "WBTC", 8),
        ("THb4CqiFdwNHsWsQCs4JhzwjMWys4aqCbF", "ETH(Tron)", 18),
        ("TPFqcBAaaUMCSVRCqPaQ9QnzKhmuoLR6Rc", "USD1", 18),
        ("TUPM7K8REVzD2UdV4R5fe5M8XbnR2DdoJ6", "HTX", 18),
        ("TUpMhErZL2fhh4sVNULAbNKLokS4GjC1F4", "TUSD", 18),
        ("TFptbWaARrWTX5Yvy3gNG5Lm8BmhPx82Bt", "WBT", 8),
        ("TNUC9Qb1rRpS5CbWLmNMxXBjyFoydXjWFR", "WTRX", 6),
        ("TKkeiboTkxXKJpbmVFbv4a8ov5rAfRDMf9", "SUNOLD", 18),
        ("TFczxzPhnThNSqr5by8tvxsdCFRRz6cPNq", "AINFT", 6),
        ("TU3kjFuhtEo42tsCBtfYUAZxoqQ4yuSLQ5", "sTRX", 18),
        ("TVj7RNVHy6thbM7BWdSe9G6gXwKhjhdNZS", "Klever", 6),
    ];

    #[test]
    fn token_table_matches_tronscan() {
        assert_eq!(TRON_TOKENS.len(), TRONSCAN.len());
        for (token, (expected, expected_symbol, expected_decimals)) in
            TRON_TOKENS.iter().zip(TRONSCAN)
        {
            let encoded = bs58::encode(token.address).with_check().into_string();
            assert_eq!(encoded, *expected, "{}", token.symbol);
            assert_eq!(token.symbol, *expected_symbol);
            assert_eq!(token.decimals, *expected_decimals);
        }
    }

    #[test]
    fn token_by_address_finds_known_tokens_only() {
        let usdt =
            token_by_address(TRON_TOKENS[1].address).map(|token| (token.decimals, token.symbol));
        assert_eq!(usdt, Some((6, "USDT")));
        assert!(token_by_address(&[0x41; 21]).is_none());
    }
}
