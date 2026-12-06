use core::str::FromStr;

use miniscript::bitcoin::ScriptBuf;
use miniscript::descriptor::Wsh;
use miniscript::expression::{FromTree, Tree};
use miniscript::policy::{semantic, Liftable};
use miniscript::{
    ForEachKey, FromStrKey, MiniscriptKey, SerializedPublicKey, TranslateErr, Translator,
};

extern crate alloc;

#[cfg_attr(test, derive(Debug, PartialEq, Eq))]
pub enum Error {
    Unsupported,
    Invalid,
}

impl From<miniscript::Error> for Error {
    fn from(_e: miniscript::Error) -> Self {
        #[cfg(test)]
        log::debug!("Miniscript error: {:?}", _e);
        Error::Invalid
    }
}

/// Script descriptor, simplified from `rust-miniscript` crate.
/// Supports only parsing and translation of `wsh` descriptors.
#[cfg_attr(test, derive(Debug, PartialEq, Eq))]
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
                result = callback(pk);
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
        fn digit(s: &str) -> Option<u8> {
            // TODO: support larger indices, disallow leading zeroes.
            if s.len() != 1 {
                return None;
            }
            s.parse().ok()
        }

        fn key_expr(s: &str) -> Option<KeyExpr> {
            let (key, change) = s.strip_prefix('@')?.strip_suffix("/*")?.split_once("/")?;
            let children = change.strip_prefix('<')?.strip_suffix('>')?;
            let (left, right) = children.split_once(";")?;
            Some(KeyExpr {
                key: digit(key)?,
                child: (digit(left)?, digit(right)?),
            })
        }

        key_expr(s).ok_or(InvalidKeyExpr)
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
        assert_eq!("0/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;2>/".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/>1;2>/".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;2</".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/>1;2</".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/**".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@<;>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@<>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@+0/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<+1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;+2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@-0/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<-1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;-2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@00/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@10/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<01;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<10;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;02>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;20>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1/2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/1/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@x/<1;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<x;2>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
        assert_eq!("@0/<1;x>/*".parse::<KeyExpr>(), Err(InvalidKeyExpr));
    }

    #[test]
    fn test_lift() {
        for (desc, lifted) in [
            ("wsh(pk(A))", "pk(A)"),
            ("wsh(pkh(A))", "pk(A)"),
            ("wsh(or_b(pk(A),s:pk(B)))", "or(pk(A),pk(B))"),
            ("wsh(sortedmulti(2,A,B))", "and(pk(A),pk(B))"),
            ("wsh(and_v(v:pk(A),pk(B)))", "and(pk(A),pk(B))"),
            ("wsh(and_v(v:pk(A),sha256(H)))", "and(pk(A),sha256(H))"),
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
            // key expressions and hashes are passed into lifted policy as-is.
            let d = Descriptor::<String>::parse(desc).unwrap();
            assert_eq!(d.lift().unwrap().to_string(), lifted);
        }
    }

    #[test]
    fn test_not_supported() {
        for s in [
            "unknown",
            "pk(K)",
            "pkh(K)",
            "sh(pk(K))",
            "wpkh(K)",
            "multi(2,A,B,C)",
            "sortedmulti(2,A,B,C)",
            "raw(H)",
            "tr(K)",
        ] {
            assert_eq!(Descriptor::<String>::parse(s), Err(Error::Unsupported));
        }
    }

    #[test]
    fn test_collect_keys() {
        let s = "wsh(and_v(v:pk(@0/<1;2>/*),pk(@3/<4;5>/*)))";
        let d = Descriptor::<KeyExpr>::parse(s).unwrap();

        // Both keys are collected.
        let mut keys: Vec<KeyExpr> = vec![];
        let callback = |k: &KeyExpr| -> Result<(), ()> { Ok(keys.push(*k)) };
        d.try_for_each_key(callback).unwrap();
        assert_eq!(
            keys,
            vec![
                KeyExpr {
                    key: 0,
                    child: (1, 2)
                },
                KeyExpr {
                    key: 3,
                    child: (4, 5)
                }
            ]
        );

        // Error is propagated and stops iteration.
        #[derive(Debug, PartialEq, Eq)]
        struct CustomError;

        let mut calls = 0;
        let fail = |_: &KeyExpr| -> Result<(), CustomError> {
            calls += 1;
            Err(CustomError)
        };
        assert_eq!(d.try_for_each_key(fail), Err(CustomError));
        assert_eq!(calls, 1);
    }

    #[test]
    fn test_errors() {
        for s in [
            "wsh(sha256(e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855))", /* hashes are not parsed */
            "wsh(and_v(v:pk(@0/<1;2>/*),pk(@0/<1;2>/*)))", // repeated keys
        ] {
            assert_eq!(Descriptor::<KeyExpr>::parse(s), Err(Error::Invalid));
        }
    }
}
