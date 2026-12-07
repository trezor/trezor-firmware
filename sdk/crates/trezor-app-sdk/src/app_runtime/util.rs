use ufmt::derive::uDebug;

use crate::app_runtime;
use crate::traits::util::TIMEOUT_MAX;

/// Milliseconds since the device started.
///
/// Wraps around after about 49.7 days, so compare ticks by their difference.
///
/// # Example
///
/// ```
/// # trezor_app_sdk::mock::sdk_init();
/// use trezor_app_sdk::util::{Timeout, systick_ms};
///
/// let start = systick_ms();
/// Timeout::ms(50).sleep();
/// assert!(systick_ms().wrapping_sub(start) >= 50);
/// ```
pub fn systick_ms() -> u32 {
    app_runtime::systick_ms()
}

/// A duration of up to [`Timeout::max`], in milliseconds.
#[derive(uDebug, Copy, Clone, PartialEq, Eq)]
pub struct Timeout(pub(crate) u32);

impl Timeout {
    /// A timeout of `ms` milliseconds.
    ///
    /// # Panics
    ///
    /// If `ms` exceeds [`Timeout::max`].
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::util::Timeout;
    ///
    /// assert_eq!(Timeout::ms(1500).as_ms(), 1500);
    /// ```
    pub fn ms(ms: u32) -> Self {
        assert!(ms <= TIMEOUT_MAX, "Timeout too long");
        Self(ms)
    }

    /// A timeout of `seconds` seconds.
    ///
    /// # Panics
    ///
    /// If it exceeds [`Timeout::max`].
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::util::Timeout;
    ///
    /// assert!(Timeout::seconds(2) == Timeout::ms(2000));
    /// ```
    pub fn seconds(seconds: u32) -> Self {
        // saturate, so an overflow fails the TIMEOUT_MAX check instead of wrapping
        Self::ms(seconds.saturating_mul(1000))
    }

    /// A timeout of `minutes` minutes.
    ///
    /// # Panics
    ///
    /// If it exceeds [`Timeout::max`].
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::util::Timeout;
    ///
    /// assert!(Timeout::minutes(1) == Timeout::seconds(60));
    /// ```
    pub fn minutes(minutes: u32) -> Self {
        Self::seconds(minutes.saturating_mul(60))
    }

    /// The longest timeout, about 24.8 days.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::util::Timeout;
    ///
    /// assert_eq!(Timeout::max().as_ms() / (24 * 60 * 60 * 1000), 24);
    /// ```
    pub fn max() -> Self {
        Self::ms(TIMEOUT_MAX)
    }

    /// The timeout in milliseconds.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::util::Timeout;
    ///
    /// assert_eq!(Timeout::seconds(3).as_ms(), 3000);
    /// ```
    pub fn as_ms(&self) -> u32 {
        self.0
    }

    /// Blocks until this timeout elapses.
    ///
    /// # Example
    ///
    /// ```
    /// # trezor_app_sdk::mock::sdk_init();
    /// use trezor_app_sdk::util::Timeout;
    ///
    /// Timeout::ms(100).sleep();
    /// ```
    pub fn sleep(&self) {
        app_runtime::sleep(self.0);
    }
}

/// Formats into a byte buffer without allocating, through [`ufmt::uWrite`]; a
/// write that does not fit fails.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::Error;
/// use trezor_app_sdk::util::SliceWriter;
///
/// let mut buf = [0; 16];
/// let mut writer = SliceWriter::new(&mut buf);
/// ufmt::uwrite!(writer, "fee: {}", 42u32).map_err(|()| Error::ValueError("too long"))?;
/// assert_eq!(writer.as_ref(), "fee: 42");
/// # Ok::<(), Error>(())
/// ```
pub struct SliceWriter<'a> {
    slice: &'a mut [u8],
    pos: usize,
}

impl<'a> SliceWriter<'a> {
    /// A writer that fills `slice` from its start.
    pub fn new(slice: &'a mut [u8]) -> Self {
        Self { slice, pos: 0 }
    }
}

impl<'a> ufmt::uWrite for SliceWriter<'a> {
    type Error = ();

    fn write_str(&mut self, s: &str) -> Result<(), Self::Error> {
        if self.pos + s.len() > self.slice.len() {
            return Err(());
        }
        self.slice[self.pos..self.pos + s.len()].copy_from_slice(s.as_bytes());
        self.pos += s.len();
        Ok(())
    }
}

impl<'a> AsRef<str> for SliceWriter<'a> {
    fn as_ref(&self) -> &str {
        // SAFETY: The only way to write is by invoking the ufmt::uWrite impl,
        // which appends valid Rust &strs.
        unsafe { core::str::from_utf8_unchecked(&self.slice[..self.pos]) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn systick_ms_reads_core() {
        // the mock API's clock advances by sleeping
        crate::mock::sdk_init();
        let start = systick_ms();
        Timeout::ms(10).sleep();
        assert!(systick_ms().wrapping_sub(start) >= 10);
    }

    #[test]
    fn timeout_units() {
        assert_eq!(Timeout::seconds(2).as_ms(), 2000);
        assert_eq!(Timeout::minutes(2).as_ms(), 120_000);
    }

    // 4_294_968 s wraps to 704 ms without the overflow guard
    #[test]
    #[should_panic(expected = "Timeout too long")]
    fn timeout_seconds_overflow_panics() {
        Timeout::seconds(4_294_968);
    }

    #[test]
    #[should_panic(expected = "Timeout too long")]
    fn timeout_minutes_overflow_panics() {
        Timeout::minutes(71_583_000);
    }
}
