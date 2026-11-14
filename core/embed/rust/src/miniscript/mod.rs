use core::str::FromStr;

use miniscript::bitcoin::ScriptBuf;
use miniscript::descriptor::Wsh;
use miniscript::expression::{FromTree, Tree};
use miniscript::policy::{semantic, Liftable};
use miniscript::{
    ForEachKey, FromStrKey, MiniscriptKey, SerializedPublicKey, TranslateErr, Translator,
};

extern crate alloc;

#[cfg_attr(test, derive(Debug))]
pub enum Error {
    Unsupported,
    Invalid,
}

impl From<miniscript::Error> for Error {
    fn from(_e: miniscript::Error) -> Self {
        #[cfg(test)]
        log::error!("Miniscript error: {}", _e);
        Error::Invalid
    }
}

/// Script descriptor, simplified from `rust-miniscript` crate.
/// Supports only parsing and translation of `wsh` descriptors.
pub enum Descriptor<Pk: MiniscriptKey> {
    /// Pay-to-Witness-ScriptHash with Segwitv0 context
    Wsh(Wsh<Pk>),
}

impl<Pk: FromStrKey + MiniscriptKey> Descriptor<Pk> {
    pub fn parse(s: &str) -> Result<Descriptor<Pk>, Error> {
        let tree = Tree::from_str(s)?;
        let root = tree.root();
        let ret = match (root.name(), root.n_children()) {
            ("wsh", 1) => Descriptor::Wsh(Wsh::from_tree(root)?),
            _ => return Err(Error::Unsupported),
        };
        ret.sanity_check()?;
        ret.lift()?;
        Ok(ret)
    }

    /// Checks whether the descriptor is safe.
    fn sanity_check(&self) -> Result<(), Error> {
        Ok(match *self {
            Descriptor::Wsh(ref wsh) => wsh.sanity_check()?,
        })
    }

    /// Lifts descriptor into semantic policy.
    fn lift(&self) -> Result<semantic::Policy<Pk>, Error> {
        Ok(match *self {
            Descriptor::Wsh(ref wsh) => wsh.lift()?,
        })
    }

    /// Converts a descriptor using one kind of keys to another kind of key.
    pub fn translate_pk<T>(
        &self,
        t: &mut T,
    ) -> Result<Descriptor<T::TargetPk>, TranslateErr<T::Error>>
    where
        T: Translator<Pk>,
    {
        Ok(match *self {
            Descriptor::Wsh(ref wsh) => Descriptor::Wsh(wsh.translate_pk(t)?),
        })
    }

    /// Calls the callback for each key expression in the descriptor.
    pub fn try_for_each_key<'a, E, F>(&'a self, mut callback: F) -> Result<(), E>
    where
        F: FnMut(&'a Pk) -> Result<(), E>,
    {
        let mut result = Ok(());
        match *self {
            Descriptor::Wsh(ref wsh) => wsh.for_each_key(|pk| {
                if let Err(e) = callback(pk) {
                    result = Err(e);
                }
                result.is_ok() // early exit if the callback failed.
            }),
        };
        result
    }
}

impl Descriptor<SerializedPublicKey> {
    pub fn inner_script(&self) -> ScriptBuf {
        match *self {
            Descriptor::Wsh(ref wsh) => wsh.inner_script(),
        }
    }
}

/// BIP-388 wallet policy key expression.
/// Extracted using `Descriptor<KeyExpr>::parse()`.
#[derive(Copy, Clone, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct KeyExpr {
    pub key: u8,
    pub child: (u8, u8),
}

/// Those traits must be defined for `MiniscriptKey` trait - unused by firmware.
impl core::fmt::Display for KeyExpr {
    fn fmt(&self, f: &mut core::fmt::Formatter) -> core::fmt::Result {
        write!(f, "@{}/<{};{}>/*", self.key, self.child.0, self.child.1)
    }
}

impl core::fmt::Debug for KeyExpr {
    fn fmt(&self, f: &mut core::fmt::Formatter) -> core::fmt::Result {
        write!(f, "{}", self)
    }
}

/// Hash fragments are not supported.
#[derive(Debug)]
pub struct NoHashError;

/// Those traits must be defined for `FromStrKey` trait - unused by firmware.
impl core::fmt::Display for NoHashError {
    fn fmt(&self, f: &mut core::fmt::Formatter) -> core::fmt::Result {
        write!(f, "NoHashError")
    }
}

/// Placeholder type for unsupported hashes, used in `MiniscriptKey`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct DummyHash;

impl FromStr for DummyHash {
    type Err = NoHashError;

    fn from_str(_: &str) -> Result<Self, Self::Err> {
        Err(NoHashError)
    }
}

impl core::fmt::Display for DummyHash {
    fn fmt(&self, f: &mut core::fmt::Formatter) -> core::fmt::Result {
        write!(f, "NoHash")
    }
}

/// We don't support hash fragments in Miniscript policy.
impl miniscript::MiniscriptKey for KeyExpr {
    type Sha256 = DummyHash;
    type Hash256 = DummyHash;
    type Ripemd160 = DummyHash;
    type Hash160 = DummyHash;
}

/// Returned when a key expression parsing fails.
#[derive(Debug)]
#[cfg_attr(test, derive(Eq, PartialEq))]
pub struct InvalidKeyExpr;

impl core::fmt::Display for InvalidKeyExpr {
    fn fmt(&self, f: &mut core::fmt::Formatter) -> core::fmt::Result {
        write!(f, "invalid key expression")
    }
}

impl core::str::FromStr for KeyExpr {
    type Err = InvalidKeyExpr;

    /// Parse `KeyExpr` from a string, like "@0/<1;2>/*".
    /// We support single-digit indices only, `/**` syntax is not supported.
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        fn _trim<'a>(s: &'a str, prefix: &str, suffix: &str) -> Result<&'a str, InvalidKeyExpr> {
            // NOTE: suffix and prefix must not overlap to avoid panic.
            if s.starts_with(prefix) && s.ends_with(suffix) {
                Ok(&s[prefix.len()..s.len() - suffix.len()])
            } else {
                Err(InvalidKeyExpr)
            }
        }

        fn _split<'a>(s: &'a str, sep: &str) -> Result<(&'a str, &'a str), InvalidKeyExpr> {
            let mut parts = s.split(sep);
            let first = parts.next().ok_or(InvalidKeyExpr)?;
            let second = parts.next().ok_or(InvalidKeyExpr)?;
            if parts.next().is_some() {
                return Err(InvalidKeyExpr);
            }
            Ok((first, second))
        }

        fn _parse(s: &str) -> Result<u8, InvalidKeyExpr> {
            // TODO: support larger indices, disallow leading zeroes.
            if s.len() != 1 {
                return Err(InvalidKeyExpr);
            }
            s.parse().map_err(|_| InvalidKeyExpr)
        }

        let (key, change) = _split(_trim(s, "@", "/*")?, "/")?;
        let (left, right) = _split(_trim(change, "<", ">")?, ";")?;
        Ok(KeyExpr {
            key: _parse(key)?,
            child: (_parse(left)?, _parse(right)?),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_key_expr() {
        for k in 0..10 {
            for i in 0..10 {
                for j in 0..10 {
                    assert_eq!(
                        format!("@{}/<{};{}>/*", k, i, j).parse::<KeyExpr>(),
                        Ok(KeyExpr {
                            key: k,
                            child: (i, j)
                        })
                    );
                }
            }
        }
    }

    #[test]
    fn test_invalid_key_expr() {
        assert!("0/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1;2>/".parse::<KeyExpr>().is_err());
        assert!("@0/>1;2>/".parse::<KeyExpr>().is_err());
        assert!("@0/<1;2</".parse::<KeyExpr>().is_err());
        assert!("@0/>1;2</".parse::<KeyExpr>().is_err());
        assert!("@0/**".parse::<KeyExpr>().is_err());
        assert!("@0/*".parse::<KeyExpr>().is_err());
        assert!("@0".parse::<KeyExpr>().is_err());
        assert!("@/*".parse::<KeyExpr>().is_err());
        assert!("@<;>/*".parse::<KeyExpr>().is_err());
        assert!("@<>/*".parse::<KeyExpr>().is_err());
        assert!("@+0/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<+1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1;+2>/*".parse::<KeyExpr>().is_err());
        assert!("@-0/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<-1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1;-2>/*".parse::<KeyExpr>().is_err());
        assert!("@00/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@10/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<01;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<10;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1;02>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1;20>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1/2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/1/*".parse::<KeyExpr>().is_err());
        assert!("@x/<1;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<x;2>/*".parse::<KeyExpr>().is_err());
        assert!("@0/<1;x>/*".parse::<KeyExpr>().is_err());
    }

    #[test]
    fn test_parse_and_lift() {
        for (desc, lifted) in [
            ("wsh(pk(A))", "pk(A)"),
            ("wsh(pkh(A))", "pk(A)"),
            ("wsh(or_b(pk(A),s:pk(B)))", "or(pk(A),pk(B))"),
            ("wsh(sortedmulti(2,A,B))", "and(pk(A),pk(B))"),
            ("wsh(sortedmulti(2,A,B,C))", "thresh(2,pk(A),pk(B),pk(C))"),
            ("wsh(sortedmulti(1,A,B,C))", "or(pk(A),pk(B),pk(C))"),
            (
                "wsh(thresh(3,pk(A),s:pk(B),s:pk(C),sln:older(12960)))",
                "thresh(3,pk(A),pk(B),pk(C),older(12960))",
            ),
            (
                "wsh(or_d(pk(A),and_v(v:pkh(B),older(123))))",
                "or(pk(A),and(pk(B),older(123)))",
            ),
            (
                "wsh(or_d(pk(A),and_v(v:multi(2,B,C,D),older(65535))))",
                "or(pk(A),and(thresh(2,pk(B),pk(C),pk(D)),older(65535)))",
            ),
            (
                "wsh(and_v(v:multi(2,A,B,C),after(1893456000)))",
                "and(thresh(2,pk(A),pk(B),pk(C)),after(1893456000))",
            ),
        ] {
            // key expressions are passed verbatim into lifted policy.
            let d = Descriptor::<String>::parse(desc).unwrap();
            assert_eq!(d.lift().unwrap().to_string(), lifted);
        }
    }
}
