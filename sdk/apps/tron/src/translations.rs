// Include generated translations

include!(concat!(env!("OUT_DIR"), "/translations.rs"));

#[cfg(test)]
mod tests {
    #[test]
    fn test_known_key_compile() {
        // If a key is missing in the current lang's JSON this won't compile
        let _ = tr!("ethereum__token_contract");
    }

    #[test]
    #[cfg(feature = "lang_en")]
    fn test_english_key() {
        assert_eq!(tr!("ethereum__token_contract"), "Contract address");
    }

    #[test]
    #[cfg(feature = "lang_cs")]
    fn test_czech_key() {
        assert_eq!(tr!("ethereum__token_contract"), "Adresa kontraktu");
    }
}
