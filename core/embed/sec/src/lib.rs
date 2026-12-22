#![cfg_attr(not(test), no_std)]
#![no_main]
#![feature(custom_test_frameworks)]
#![reexport_test_harness_main = "test_main"]

#[cfg(all(feature = "slh_rust", not(slh_rust_off)))]
mod slh_rust_shared;
// The Rust signer's glue, one module per instance (sec/build.rs from
// src/slh_rust.rs; several with slh_rust_multi).
#[cfg(all(feature = "slh_rust", not(slh_rust_off)))]
include!(concat!(env!("OUT_DIR"), "/slh_rust_gen.rs"));

#[cfg(test)]
#[unsafe(no_mangle)]
pub fn main() -> i32 {
    unsafe extern "C" {
        safe fn rust_tests_c_setup();
    }

    // Initialize the C part of the library before running any tests
    rust_tests_c_setup();

    // Call the Rust test harness main function
    // The function panics if any test fails.
    // Asserting that it returns () to ensure that if a future Rust version
    // changes the signature and behavior, we'll be notified.
    assert_eq!(test_main(), ());

    // Return 0 to indicate success
    0
}
