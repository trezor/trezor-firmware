//! Generates the firmware registration descriptor of a built-in app from its
//! manifest.
//!
//! The descriptor mirrors `app_descriptor_t` (`core/embed/io/app_arena/inc/io/
//! app_header.h`), so strings are packed the same way `trezor-app-tool` packs
//! them into an image header: zero-padded fixed-size fields, and lists as
//! NUL-terminated strings back to back.

use std::path::PathBuf;
use std::{env, fs};

use anyhow::{Context, Result, ensure};
use quote::quote;
use serde::Deserialize;

// Field sizes of `app_descriptor_t`; `AppDescriptor` in the SDK uses the same
// constants, so a mismatch fails to compile in the app.
const ID_LEN: usize = 32;
const NAME_LEN: usize = 32;
const VENDOR_LEN: usize = 32;
const CURVES_LEN: usize = 64;
const PATHS_LEN: usize = 256;

#[derive(Deserialize)]
struct Manifest {
    package: Package,
}

#[derive(Deserialize)]
struct Package {
    version: String,
    metadata: Metadata,
}

#[derive(Deserialize)]
struct Metadata {
    trezor: AppMetadata,
}

#[derive(Deserialize)]
#[serde(rename_all = "kebab-case")]
struct AppMetadata {
    id: String,
    name: String,
    vendor: String,
    stack_size: u32,
    heap_size: u32,
    ipc_buffer_size: u32,
    app_ring: u8,
    curves: Vec<String>,
    paths: Vec<String>,
}

/// Writes a `AppDescriptor` expression to `OUT_DIR/app_descriptor.rs` using the
/// calling app's manifest. The app library must define `crate::applet_main`.
pub fn build_descriptor() -> Result<()> {
    let manifest = PathBuf::from(
        env::var_os("CARGO_MANIFEST_DIR").context("Missing Cargo CARGO_MANIFEST_DIR")?,
    )
    .join("Cargo.toml");
    println!("cargo:rerun-if-changed={}", manifest.display());
    let manifest_content =
        fs::read_to_string(&manifest).with_context(|| format!("Reading {}", manifest.display()))?;
    let descriptor = generate_descriptor(&manifest_content)
        .with_context(|| format!("Building the app descriptor from {}", manifest.display()))?;
    let out = PathBuf::from(env::var_os("OUT_DIR").context("Missing Cargo OUT_DIR")?)
        .join("app_descriptor.rs");
    fs::write(&out, descriptor).with_context(|| format!("Writing {}", out.display()))
}

fn generate_descriptor(manifest: &str) -> Result<String> {
    let manifest: Manifest = toml::from_str(manifest)?;
    let app = manifest.package.metadata.trezor;

    let id = pack_str::<ID_LEN>(&app.id, "App id")?;
    let app_name = pack_str::<NAME_LEN>(&app.name, "App name")?;
    let vendor_name = pack_str::<VENDOR_LEN>(&app.vendor, "Vendor name")?;
    let version = pack_version(&manifest.package.version)?;
    let curves = pack_str_array::<CURVES_LEN>(&app.curves, "curves")?;
    let paths = pack_str_array::<PATHS_LEN>(&app.paths, "paths")?;
    let AppMetadata {
        stack_size,
        heap_size,
        ipc_buffer_size,
        app_ring,
        ..
    } = app;

    Ok(quote! {
        ::trezor_app_sdk::builtin::AppDescriptor {
            id: [#(#id),*],
            app_name: [#(#app_name),*],
            vendor_name: [#(#vendor_name),*],
            version: ::core::primitive::u32::from_ne_bytes([#(#version),*]),
            applet_main: crate::applet_main,
            stack_size: #stack_size,
            heap_size: #heap_size,
            ipc_buffer_size: #ipc_buffer_size,
            app_ring: #app_ring,
            rfu: 0,
            curves: [#(#curves),*],
            paths: [#(#paths),*],
        }
    }
    .to_string())
}

/// Converts one to four dot-separated numeric version components into the
/// 4-byte `major.minor.patch.build` form, padding omitted components with
/// zeroes.
fn pack_version(version: &str) -> Result<[u8; 4]> {
    let mut packed = [0; 4];

    for (index, component) in version.split('.').enumerate() {
        ensure!(
            index < packed.len(),
            "Version '{version}' has more than 4 components"
        );
        ensure!(
            !component.is_empty(),
            "Version '{version}' has an empty component"
        );
        packed[index] = component.parse().with_context(|| {
            format!("Version '{version}' has an invalid component '{component}'")
        })?;
    }

    Ok(packed)
}

/// Packs a string into a fixed-size, zero-padded byte array.
fn pack_str<const MAX_LEN: usize>(string: &str, label: &str) -> Result<[u8; MAX_LEN]> {
    let bytes = string.as_bytes();

    ensure!(
        bytes.len() <= MAX_LEN,
        "{label} '{string}' is too long (max {MAX_LEN} bytes)"
    );

    let mut result = [0u8; MAX_LEN];
    result[..bytes.len()].copy_from_slice(bytes);

    Ok(result)
}

/// Packs a list of strings into a fixed-size byte array, each string
/// NUL-terminated and the remainder zero-padded.
fn pack_str_array<const MAX_LEN: usize>(strings: &[String], label: &str) -> Result<[u8; MAX_LEN]> {
    let mut result = [0u8; MAX_LEN];
    let mut offset = 0;

    for string in strings {
        let bytes = string.as_bytes();

        ensure!(
            offset + bytes.len() < MAX_LEN,
            "{label} are too long (max {MAX_LEN} bytes)"
        );

        result[offset..offset + bytes.len()].copy_from_slice(bytes);
        offset += bytes.len() + 1; // keep the NUL terminator
    }

    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    const MANIFEST: &str = r#"
        [package]
        name = "tron"
        version = "1.2.3"

        [package.metadata.trezor]
        id = "tron.trezor.com"
        name = "Tron"
        vendor = "SatoshiLabs"
        stack-size = 16384
        heap-size = 65536
        ipc-buffer-size = 8192
        app-ring = 2
        curves = ["secp256k1", "ed25519"]
        paths = ["m/44'/195'/account'/change/address_index/**"]
    "#;

    #[test]
    fn generates_packed_fields() {
        let out = generate_descriptor(MANIFEST).unwrap();
        assert!(out.contains("id : [116u8 , 114u8 , 111u8 , 110u8"), "{out}");
        assert!(
            out.contains("from_ne_bytes ([1u8 , 2u8 , 3u8 , 0u8])"),
            "{out}"
        );
        assert!(out.contains("stack_size : 16384u32"), "{out}");
        assert!(out.contains("app_ring : 2u8"), "{out}");
        assert!(out.contains("applet_main : crate :: applet_main"), "{out}");
    }

    #[test]
    fn rejects_too_long_id() {
        let manifest = MANIFEST.replace("tron.trezor.com", &"x".repeat(ID_LEN + 1));
        assert!(generate_descriptor(&manifest).is_err());
    }

    #[test]
    fn packs_strings_nul_terminated_in_order() {
        let strings = ["secp256k1".to_string(), "ed25519".to_string()];
        let packed: [u8; 20] = pack_str_array(&strings, "curves").unwrap();
        assert_eq!(&packed[..18], b"secp256k1\0ed25519\0");
        assert_eq!(&packed[18..], [0, 0]);
    }

    #[test]
    fn exact_fit_without_terminator_is_rejected() {
        let strings = ["abc".to_string()];
        assert!(pack_str_array::<3>(&strings, "curves").is_err());
        assert_eq!(pack_str_array::<4>(&strings, "curves").unwrap(), *b"abc\0");
    }
}
