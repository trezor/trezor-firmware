use spin::Mutex;

use super::BRIGHTNESS;
use crate::trezorhal::storage;

/// Cached brightness setting, `None` if it is not stored or not loaded yet.
///
/// The backlight level is read on every layout start and fade, including
/// from the PIN progress callback, which runs while the storage is busy
/// unlocking. The cache keeps those paths from re-entering the storage.
static BRIGHTNESS_CACHE: Mutex<Option<u8>> = Mutex::new(None);

/// Get the brightness setting.
///
/// Returns `None` if the setting is not stored or `reload_brightness()` has
/// not been called yet.
pub fn get_brightness() -> Option<u8> {
    *BRIGHTNESS_CACHE.lock()
}

/// Store the brightness setting.
pub fn set_brightness(value: u8) {
    let _ = storage::set(BRIGHTNESS, &[value]);
    *BRIGHTNESS_CACHE.lock() = Some(value);
}

/// Load the brightness setting from storage into the cache.
///
/// Must be called once the storage is initialized and whenever it changes
/// behind the cache's back, e.g. after a wipe.
pub fn reload_brightness() {
    let mut dest: [u8; 1] = [0; 1];
    let found = storage::get(BRIGHTNESS, &mut dest).is_ok();
    *BRIGHTNESS_CACHE.lock() = found.then_some(dest[0]);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn brightness_cache_follows_storage() {
        storage::init();
        storage::wipe();

        reload_brightness();
        assert_eq!(get_brightness(), None);

        set_brightness(123);
        assert_eq!(get_brightness(), Some(123));

        // The cache only sees writes done through this module.
        storage::wipe();
        assert_eq!(get_brightness(), Some(123));
        reload_brightness();
        assert_eq!(get_brightness(), None);
    }
}
