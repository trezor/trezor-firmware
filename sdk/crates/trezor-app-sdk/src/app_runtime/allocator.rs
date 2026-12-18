// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

use core::alloc::{GlobalAlloc, Layout};

use crate::traits::allocator::{GlobalAllocatorV1Dyn as _, GlobalAllocatorV1Ref};

// Under `test`, this crate is linked into a `std` test binary running many
// independent unit tests in a shared process — most of them never call
// `applet_main`/`mock::sdk_init` at all, so routing every allocation through
// `get_api_or_die()` would panic on the very first allocation the test
// harness itself makes. Let `std`'s default allocator handle test binaries.
#[cfg(not(feature = "test"))]
#[global_allocator]
static REMOTE_ALLOCATOR: RedirAllocator = RedirAllocator;

/// Global allocator that forwards every allocation to Core's allocator for
/// this app's heap.
pub struct RedirAllocator;

impl RedirAllocator {
    fn allocator(&self) -> GlobalAllocatorV1Ref<'_> {
        super::get_api_or_die().allocator
    }
}

unsafe impl GlobalAlloc for RedirAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let remote = self.allocator();
        unsafe { remote.alloc(layout.into()) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        let remote = self.allocator();
        unsafe { remote.dealloc(ptr, layout.into()) }
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        let remote = self.allocator();
        unsafe { remote.alloc_zeroed(layout.into()) }
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let remote = self.allocator();
        unsafe { remote.realloc(ptr, layout.into(), new_size) }
    }
}
