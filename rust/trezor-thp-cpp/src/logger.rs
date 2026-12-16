//! Forwarding of log messages to a C++ [`Logger`](ffi::Logger).

use std::sync::{Mutex, PoisonError};

use cxx::UniquePtr;
use log::{Level, LevelFilter, Log, Metadata, Record};

use crate::ffi;

// The logger is called and destroyed by any thread using the library, under the mutex.
unsafe impl Send for ffi::Logger {}

static LOGGER: Mutex<Option<UniquePtr<ffi::Logger>>> = Mutex::new(None);

/// [`Log`] implementation passing the messages to [`LOGGER`].
struct Forwarder;

impl Log for Forwarder {
    fn enabled(&self, metadata: &Metadata<'_>) -> bool {
        metadata.level() <= log::max_level()
    }

    fn log(&self, record: &Record<'_>) {
        if !self.enabled(record.metadata()) {
            return;
        }
        let level = match record.level() {
            Level::Error => ffi::LogLevel::Error,
            Level::Warn => ffi::LogLevel::Warn,
            Level::Info => ffi::LogLevel::Info,
            Level::Debug => ffi::LogLevel::Debug,
            Level::Trace => ffi::LogLevel::Trace,
        };
        let message = record.args().to_string();
        let logger = LOGGER.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(logger) = logger.as_ref().and_then(|logger| logger.as_ref()) {
            logger.log(level, record.target(), &message);
        }
    }

    fn flush(&self) {}
}

static FORWARDER: Forwarder = Forwarder;

pub(crate) fn set_logger(logger: UniquePtr<ffi::Logger>, max_level: ffi::LogLevel) {
    // Fails if already set, by a previous call or by other Rust code linked into the same
    // library, whose messages are then also passed to the C++ logger.
    let _ = log::set_logger(&FORWARDER);
    let max_level = match max_level {
        _ if logger.is_null() => LevelFilter::Off,
        ffi::LogLevel::Error => LevelFilter::Error,
        ffi::LogLevel::Warn => LevelFilter::Warn,
        ffi::LogLevel::Info => LevelFilter::Info,
        ffi::LogLevel::Debug => LevelFilter::Debug,
        _ => LevelFilter::Trace,
    };
    *LOGGER.lock().unwrap_or_else(PoisonError::into_inner) = Some(logger);
    log::set_max_level(max_level);
}
