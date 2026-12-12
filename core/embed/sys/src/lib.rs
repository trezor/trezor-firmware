#![no_std]

mod ffi;

// Compiled out for host-side unit tests, where std provides the handler.
// Cargo builds test targets and their dependencies with `panic = "unwind"`;
// all firmware and emulator profiles use `abort` or `immediate-abort`.
#[cfg(not(panic = "unwind"))]
mod panic;

pub mod buffer;
#[cfg(feature = "ipc")]
pub mod ipc;
pub mod irq;
pub mod sysevent;
#[cfg(feature = "dbg_console")]
pub mod syslog;

#[cfg(not(feature = "dbg_console"))]
pub mod syslog_fallback;
#[cfg(not(feature = "dbg_console"))]
pub use syslog_fallback as syslog;
pub mod task;

#[cfg(all(feature = "dbg_console", feature = "log_external"))]
pub mod log_external;

pub mod ulog;

pub mod time;

#[cfg(all(test, feature = "arm_emu", feature = "emulator"))]
mod arm_emu_tests;
