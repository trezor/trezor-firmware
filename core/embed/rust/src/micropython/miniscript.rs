extern crate alloc;

use alloc::string::ToString;

use miniscript::bitcoin::hashes::{hash160, ripemd160, sha256};
use miniscript::{hash256, SerializedPublicKey, TranslateErr, Translator};

use crate::micropython::buffer::{get_buffer, StrBuffer};
use crate::micropython::error::Error;
use crate::micropython::list::List;
use crate::micropython::module::Module;
use crate::micropython::obj::Obj;
use crate::micropython::qstr::Qstr;
#[cfg(feature = "tracked_allocator")]
use crate::micropython::tracked_allocator::with_alloc;

/// Allow test builds to succeed without tracked allocator.
#[cfg(not(feature = "tracked_allocator"))]
fn with_alloc<F, R>(f: F) -> R
where
    F: FnOnce() -> R,
{
    f()
}

use crate::micropython::util;
use crate::miniscript::{Descriptor, DummyHash, KeyExpr};

impl From<crate::miniscript::Error> for Error {
    fn from(e: crate::miniscript::Error) -> Self {
        match e {
            crate::miniscript::Error::Invalid => Self::ValueError(c"Invalid miniscript"),
        }
    }
}

struct Derive {
    // This function object returns a serialized `secp256k1` compressed public key,
    // derived from BIP-388 wallet policy. The policy, the derivation index and
    // external/internal flag is captured in the object.
    derive_cb: Obj,
}

impl Translator<KeyExpr> for Derive {
    type TargetPk = SerializedPublicKey;
    type Error = Error;

    fn pk(&mut self, k: &KeyExpr) -> Result<Self::TargetPk, Self::Error> {
        let args: [Obj; _] = k.as_tuple().into();
        // Invoke MicroPython callback to derive and serialize the public key.
        // If the derivation fails, MicroPython error is propagated.
        let buf: Obj = self.derive_cb.call_with_n_args(&args)?;
        // SAFETY: reference is discarded at the end of the block
        let buf_slice: &[u8] = unsafe { get_buffer(buf)? };
        SerializedPublicKey::from_slice(buf_slice)
            .map_err(|_| Error::RuntimeError(c"Invalid pubkey"))
    }

    // Hash fragments are not supported.

    fn sha256(&mut self, _: &DummyHash) -> Result<sha256::Hash, Self::Error> {
        Err(Error::NotImplementedError)
    }

    fn hash256(&mut self, _: &DummyHash) -> Result<hash256::Hash, Self::Error> {
        Err(Error::NotImplementedError)
    }

    fn ripemd160(&mut self, _: &DummyHash) -> Result<ripemd160::Hash, Self::Error> {
        Err(Error::NotImplementedError)
    }

    fn hash160(&mut self, _: &DummyHash) -> Result<hash160::Hash, Self::Error> {
        Err(Error::NotImplementedError)
    }
}

impl From<TranslateErr<Error>> for Error {
    fn from(e: TranslateErr<Error>) -> Self {
        match e {
            // pk() failed (e.g. `derive_obj` raised)
            TranslateErr::TranslatorErr(e) => e,
            // the resulting miniscript is invalid
            TranslateErr::OuterError(e) => crate::miniscript::Error::from(e).into(),
        }
    }
}

impl KeyExpr {
    // Convert into a tuple of smallints for MicroPython to handle.
    fn as_tuple(&self) -> (Obj, Obj, Obj) {
        (self.key.into(), self.child.0.into(), self.child.1.into())
    }
}

extern "C" fn upy_collect_keys(desc_obj: Obj) -> Obj {
    let block = || {
        let desc_str: StrBuffer = desc_obj.try_into()?;
        let mut list = List::with_capacity(0)?;
        with_alloc(|| {
            // Heap allocation is needed for miniscript parsing
            Descriptor::<KeyExpr>::parse(&desc_str)?
                .try_for_each_key(|k| list.append(Obj::try_from(k.as_tuple())?))
        })?;
        Ok(list.leak().into())
    };
    unsafe { util::try_or_raise(block) }
}

extern "C" fn upy_compile(desc_obj: Obj, derive_cb: Obj) -> Obj {
    let block = || {
        let desc_str: StrBuffer = desc_obj.try_into()?;
        with_alloc(|| {
            // Heap allocation is needed for miniscript parsing and script compilation
            let script = Descriptor::parse(&desc_str)?
                .translate_pk(&mut Derive { derive_cb })?
                .inner_script();
            Obj::try_from(script.as_bytes())
        })
    };
    unsafe { util::try_or_raise(block) }
}

extern "C" fn upy_lift(desc_obj: Obj) -> Obj {
    let block = || {
        let desc_str: StrBuffer = desc_obj.try_into()?;
        with_alloc(|| {
            // Heap allocation is needed for miniscript parsing and policy formatting
            let policy = Descriptor::<KeyExpr>::parse(&desc_str)?.lift()?;
            Obj::try_from(policy.to_string().as_str())
        })
    };
    unsafe { util::try_or_raise(block) }
}

#[no_mangle]
pub static mp_module_trezorminiscript: Module = obj_module! {
    Qstr::MP_QSTR___name__ => Qstr::MP_QSTR_trezorminiscript.to_obj(),

    /// def collect_keys(descriptor: str) -> list[tuple[int, int, int]]:
    ///     """Parse the descriptor string and returns a list of `KeyExpr` tuples."""
    Qstr::MP_QSTR_collect_keys => obj_fn_1!(upy_collect_keys).as_obj(),

    /// def compile(descriptor: str, derive_cb: Callable[[int, int, int], bytes]) -> bytes:
    ///     """
    ///     Parse the descriptor string and compile into `wsh()` inner script (before hashing).
    ///     `derive_cb` is called for each KeyExpr in the descriptor, derives and returns the compressed secp256k1 public key.
    ///     """
    Qstr::MP_QSTR_compile => obj_fn_2!(upy_compile).as_obj(),

    /// def lift(descriptor: str) -> str:
    ///     """
    ///     Parse the descriptor string and return its semantic policy, e.g.
    ///     `or(pk(@0/<0;1>/*),and(pk(@1/<0;1>/*),older(52596)))`: `wsh()` and
    ///     the miniscript wrappers are dropped and fragments are reduced to
    ///     `pk`, `and`, `or`, `thresh`, `older` and `after`.
    ///     """
    Qstr::MP_QSTR_lift => obj_fn_1!(upy_lift).as_obj(),
};
