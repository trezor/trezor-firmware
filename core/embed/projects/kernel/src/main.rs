#![no_std]
#![no_main]

// force pull in Rust generated symbols (incl. the panic handler)
use io as _;
// The Rust SLH signer's C entry points (sec/src/slh_rust.rs), where this
// kernel runs the signer; benchmark builds only.
#[cfg(feature = "slh_bench")]
use sec as _;
use sys as _;
