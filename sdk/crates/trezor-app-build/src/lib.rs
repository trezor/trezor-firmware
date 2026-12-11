// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

mod helpers;
mod link;
mod protob;
mod translations;

pub use link::link;
pub use protob::build_protobufs;
pub use translations::build_translations;
