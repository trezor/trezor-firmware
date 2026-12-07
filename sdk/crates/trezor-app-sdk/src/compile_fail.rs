//! What an app must not be able to write, as `compile_fail` doctests: they
//! guard the API, so they stay out of its docs.

/// A `String` is not a log argument; `.as_str()` is.
///
/// ```compile_fail,E0277
/// let reason = String::from("bad state");
/// trezor_app_sdk::info!("failed: {}", reason);
/// ```
struct LogTakesNoString;

/// A hasher cannot be fed after `finalize`.
///
/// ```compile_fail,E0382
/// use trezor_app_sdk::crypto::{self, HasherExt, HashingAlgorithm};
///
/// let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
/// hasher.finalize();
/// hasher.update(b"more");
/// ```
struct FinalizeConsumesHasher;

/// A field is built only by its constructors.
///
/// ```compile_fail,E0639
/// use trezor_app_sdk::traits::ui::WireField;
///
/// let note = WireField::Note { text: "built by hand".into() };
/// ```
struct FieldIsOpaque;

/// An extra is built only by `Extra::new`.
///
/// ```compile_fail,E0451
/// use trezor_app_sdk::structs::Slice;
/// use trezor_app_sdk::traits::ui::WireExtra;
///
/// let extra = WireExtra { label: "built by hand".into(), fields: Slice::new(&[]) };
/// ```
struct ExtraIsOpaque;
