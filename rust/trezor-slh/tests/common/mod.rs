//! Test helpers: hex, a minimal JSON reader (no dependencies), message
//! patterns shared with the C dumper.

#![allow(dead_code, unreachable_pub)]

use std::collections::BTreeMap;

pub fn unhex(s: &str) -> Vec<u8> {
    assert!(s.len().is_multiple_of(2), "odd hex length");
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).expect("hex"))
        .collect()
}

pub fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

/// The message of `len` bytes the C dumper (rust_xcheck.c) signs.
pub fn pattern(len: usize, salt: u8) -> Vec<u8> {
    (0..len)
        .map(|i| {
            ((i as u32)
                .wrapping_mul(131)
                .wrapping_add(u32::from(salt) * 7 + 1)
                & 0xff) as u8
        })
        .collect()
}

#[derive(Debug)]
pub enum Json {
    Null,
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<Json>),
    Obj(BTreeMap<String, Json>),
}

impl Json {
    pub fn get(&self, k: &str) -> Option<&Json> {
        match self {
            Json::Obj(m) => m.get(k),
            _ => None,
        }
    }
    pub fn str(&self) -> &str {
        match self {
            Json::Str(s) => s,
            _ => panic!("not a string: {self:?}"),
        }
    }
    pub fn arr(&self) -> &[Json] {
        match self {
            Json::Arr(a) => a,
            _ => panic!("not an array"),
        }
    }
    pub fn bool(&self) -> bool {
        match self {
            Json::Bool(b) => *b,
            _ => panic!("not a bool"),
        }
    }
    pub fn num(&self) -> f64 {
        match self {
            Json::Num(x) => *x,
            _ => panic!("not a number"),
        }
    }
}

pub fn parse_json(s: &str) -> Json {
    let mut p = Parser {
        b: s.as_bytes(),
        i: 0,
    };
    let v = p.value();
    p.ws();
    assert_eq!(p.i, p.b.len(), "trailing data");
    v
}

struct Parser<'a> {
    b: &'a [u8],
    i: usize,
}

impl Parser<'_> {
    fn ws(&mut self) {
        while self.i < self.b.len() && self.b[self.i].is_ascii_whitespace() {
            self.i += 1;
        }
    }
    fn eat(&mut self, c: u8) {
        self.ws();
        assert_eq!(self.b[self.i], c, "expected {} at {}", c as char, self.i);
        self.i += 1;
    }
    fn value(&mut self) -> Json {
        self.ws();
        match self.b[self.i] {
            b'{' => {
                self.i += 1;
                let mut m = BTreeMap::new();
                self.ws();
                if self.b[self.i] == b'}' {
                    self.i += 1;
                    return Json::Obj(m);
                }
                loop {
                    self.ws();
                    let k = self.string();
                    self.eat(b':');
                    let v = self.value();
                    m.insert(k, v);
                    self.ws();
                    let c = self.b[self.i];
                    self.i += 1;
                    match c {
                        b',' => continue,
                        b'}' => return Json::Obj(m),
                        _ => panic!("bad object at {}", self.i),
                    }
                }
            }
            b'[' => {
                self.i += 1;
                let mut a = Vec::new();
                self.ws();
                if self.b[self.i] == b']' {
                    self.i += 1;
                    return Json::Arr(a);
                }
                loop {
                    a.push(self.value());
                    self.ws();
                    let c = self.b[self.i];
                    self.i += 1;
                    match c {
                        b',' => continue,
                        b']' => return Json::Arr(a),
                        _ => panic!("bad array at {}", self.i),
                    }
                }
            }
            b'"' => Json::Str(self.string()),
            b't' => {
                self.i += 4;
                Json::Bool(true)
            }
            b'f' => {
                self.i += 5;
                Json::Bool(false)
            }
            b'n' => {
                self.i += 4;
                Json::Null
            }
            _ => {
                let st = self.i;
                while self.i < self.b.len() && b"+-0123456789.eE".contains(&self.b[self.i]) {
                    self.i += 1;
                }
                let t = std::str::from_utf8(&self.b[st..self.i]).unwrap();
                Json::Num(t.parse().expect("number"))
            }
        }
    }
    fn string(&mut self) -> String {
        self.eat(b'"');
        let mut out = Vec::new();
        loop {
            let c = self.b[self.i];
            self.i += 1;
            match c {
                b'"' => break,
                b'\\' => {
                    let e = self.b[self.i];
                    self.i += 1;
                    match e {
                        b'n' => out.push(b'\n'),
                        b't' => out.push(b'\t'),
                        b'r' => out.push(b'\r'),
                        b'b' => out.push(8),
                        b'f' => out.push(12),
                        b'u' => {
                            let h = std::str::from_utf8(&self.b[self.i..self.i + 4]).unwrap();
                            let cp = u32::from_str_radix(h, 16).unwrap();
                            self.i += 4;
                            let ch = char::from_u32(cp).unwrap_or('?');
                            let mut buf = [0; 4];
                            out.extend_from_slice(ch.encode_utf8(&mut buf).as_bytes());
                        }
                        other => out.push(other),
                    }
                }
                _ => out.push(c),
            }
        }
        String::from_utf8(out).expect("utf8")
    }
}

use trezor_slh::{Backend, Error, Key, Params, Platform, SignMode, State, config};

/// A test platform: an xorshift RNG (any sequence will do), the signer's
/// state, and a simulated persistent store counting every detection.
pub struct Mock {
    pub state: State,
    x: u32,
    /// What the persistent store (the Optiga counter) would hold.
    pub store: u32,
    /// Simulated memory-error flags: a window per operation of a session
    /// (`memory_begin` .. `memory_end`); `ecc_in`: the window, counted from
    /// 0, whose flags rise.
    pub ecc: u32,
    pub windows: u32,
    pub ecc_in: Option<u32>,
    pub ecc_open: bool,
    /// The flags that rise in that window: 2 as RAMCFG's DED, 1 as a
    /// corrected error (SEDC).
    pub ecc_val: u32,
    /// A window whose flags rise late, at its second read.
    pub ecc_late: Option<u32>,
    pub ecc_reads: u32,
    /// A window whose flags rise only as it closes (after every read).
    pub ecc_end: Option<u32>,
}

impl Mock {
    /// Another RNG stream (each run of a statistical test its own).
    pub fn reseed(&mut self, seed: u32) {
        self.x = seed | 1;
    }

    pub fn new() -> Box<Self> {
        Box::new(Mock {
            state: State::new(),
            x: 0x9E37_79B9,
            store: 0,
            ecc: 0,
            windows: 0,
            ecc_in: None,
            ecc_open: false,
            ecc_val: 2,
            ecc_late: None,
            ecc_reads: 0,
            ecc_end: None,
        })
    }

    pub fn seeded(x: u32) -> Box<Self> {
        let mut m = Self::new();
        m.x = x | 1;
        m
    }
}

impl Platform for Mock {
    fn rand32(&mut self) -> u32 {
        self.x ^= self.x << 13;
        self.x ^= self.x >> 17;
        self.x ^= self.x << 5;
        self.x
    }
    fn state(&mut self) -> &mut State {
        &mut self.state
    }
    fn fault_detected(&mut self, _count: u32) {
        self.store += 1;
    }
    fn fault_persisted(&mut self) -> u32 {
        self.store
    }
    fn memory_begin(&mut self) {
        self.ecc = 0;
        self.ecc_open = true;
        self.ecc_reads = 0;
        if self.ecc_in == Some(self.windows) {
            self.ecc = self.ecc_val;
        }
        self.windows += 1;
    }
    fn memory_errors(&mut self) -> u32 {
        if self.ecc_late == Some(self.windows.wrapping_sub(1)) {
            self.ecc_reads += 1;
            if self.ecc_reads >= 2 {
                self.ecc = self.ecc_val;
            }
        }
        self.ecc
    }
    fn memory_end(&mut self) -> u32 {
        let mut e = self.ecc;
        if self.ecc_end == Some(self.windows.wrapping_sub(1)) {
            e |= self.ecc_val;
        }
        self.ecc = 0;
        self.ecc_open = false;
        e
    }
}

/// One-call signing as the build allows it: `sign`, or the redundant
/// signature where the build requires it.
#[allow(clippy::too_many_arguments)]
pub fn sign1(
    p: &Params,
    b: &dyn Backend,
    plat: &mut Mock,
    key: &Key,
    msg: &[u8],
    opt_rand: Option<&[u8]>,
    top_cache: Option<&[u8]>,
    sig: &mut [u8],
) -> Result<usize, Error> {
    if config::REQUIRE_REDUNDANT {
        trezor_slh::sign_checked(
            p,
            b,
            plat,
            SignMode::Redundant,
            key,
            msg,
            opt_rand,
            top_cache,
            sig,
        )
    } else {
        trezor_slh::sign(p, b, plat, key, msg, opt_rand, top_cache, sig)
    }
}

use std::cell::Cell;
use trezor_slh::hash::{HashCtx, MsgFamily, Stream};
use trezor_slh::{Adrs, AdrsLayout};

/// Fault injection: a backend behind a wrapper that flips one bit of the
/// output of hash call number `fault_at` (thash and T; no slots, so every
/// F goes through it), as test_slh_sign.c's keccak-fault.
pub struct FaultBackend<'a> {
    pub inner: &'a dyn Backend,
    pub calls: Cell<u64>,
    pub fault_at: Cell<u64>,
    pub fired: Cell<u64>,
}

impl<'a> FaultBackend<'a> {
    pub fn new(inner: &'a dyn Backend) -> Self {
        FaultBackend {
            inner,
            calls: Cell::new(0),
            fault_at: Cell::new(u64::MAX),
            fired: Cell::new(0),
        }
    }

    /// Counting from zero, the fault at call `at` (u64::MAX: none).
    pub fn arm(&self, at: u64) {
        self.calls.set(0);
        self.fault_at.set(at);
    }

    /// No fault from now on; the count goes on.
    pub fn disarm(&self) {
        self.fault_at.set(u64::MAX);
    }

    fn fault(&self, out: &mut [u8]) {
        let c = self.calls.get();
        self.calls.set(c + 1);
        if c == self.fault_at.get() {
            out[0] ^= 1;
            self.fired.set(self.fired.get() + 1);
        }
    }
}

impl Backend for FaultBackend<'_> {
    fn name(&self) -> &'static str {
        "fault"
    }
    // The wrapped backend's functions, its family too (hardening.md H33).
    fn suite(&self) -> u32 {
        self.inner.suite()
    }
    fn adrs_layout(&self) -> AdrsLayout {
        self.inner.adrs_layout()
    }
    fn msg_family(&self) -> MsgFamily {
        self.inner.msg_family()
    }
    fn long_sk(&self) -> bool {
        self.inner.long_sk()
    }
    fn dedicated_mode(&self) -> Option<trezor_slh::MsgMode> {
        self.inner.dedicated_mode()
    }
    fn seed(&self, hc: &mut HashCtx) {
        self.inner.seed(hc);
    }
    fn has_prf_stream(&self) -> bool {
        self.inner.has_prf_stream()
    }
    fn prf_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        self.inner.prf_begin(st, hc, adrs);
    }
    fn prf_next(&self, st: &mut Stream, out: &mut [u8]) {
        self.inner.prf_next(st, out);
    }
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        self.inner.thash(hc, out, adrs, input);
        self.fault(out);
    }
    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        self.inner.t_begin(st, hc, adrs);
    }
    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        self.inner.t_absorb(st, input);
    }
    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        self.inner.t_finish(st, out);
        self.fault(out);
    }
}

/// A signature in steps: the steps taken, the result of the last, the
/// length finish returned, and whether progress grew to its total.
pub struct Stepped {
    pub steps: u32,
    pub last: Result<trezor_slh::Step, Error>,
    pub len: usize,
    pub progress_ok: bool,
}

/// Runs a stepped signature; `each` sees sig after every step.
#[allow(clippy::too_many_arguments)]
pub fn stepped<'a>(
    p: &'a Params,
    b: &'a dyn Backend,
    plat: &mut Mock,
    key: &Key,
    msg: &[u8],
    opt: Option<&[u8]>,
    tc: Option<&'a [u8]>,
    sig: &mut [u8],
    mode: trezor_slh::Steps,
    mut each: impl FnMut(u32, &mut trezor_slh::SignSession<'a, dyn Backend + 'a>, &[u8]),
) -> Stepped {
    let mut s = trezor_slh::SignSession::new(p, b);
    let mut out = Stepped {
        steps: 0,
        last: Ok(trezor_slh::Step::More),
        len: 0,
        progress_ok: true,
    };
    if let Err(e) = s.begin(plat, key, msg, opt, tc, sig, mode) {
        out.last = Err(e);
        out.len = s.finish(plat, sig);
        return out;
    }
    let mut prev = 0;
    while out.last == Ok(trezor_slh::Step::More) {
        each(out.steps, &mut s, sig);
        out.last = s.step(plat, msg, sig);
        out.steps += 1;
        let (done, total) = s.progress();
        if out.last.is_ok() {
            out.progress_ok &= done > prev && done <= total;
            if out.last == Ok(trezor_slh::Step::Done) {
                out.progress_ok &= done == total;
            }
        }
        prev = done;
    }
    each(out.steps, &mut s, sig);
    out.len = s.finish(plat, sig);
    out
}

/// The set the fault tests sign: SLH-DSA-*-128s, or SLH-DSA-*-128f in a
/// build with it (`p128f`: 33 FORS trees, so the 64-bit set of trees done;
/// 22 layers).
#[cfg(not(feature = "p128f"))]
#[allow(dead_code)]
pub const FAULT_SET: &Params = &trezor_slh::PARAMS_128S;
#[cfg(feature = "p128f")]
#[allow(dead_code)]
pub const FAULT_SET: &Params = &trezor_slh::PARAMS_128F;

/// The backend behind the fault tests' wrapper: SHA-2, or Starknet L1's
/// BLAKE2s in a build with it (`blake2s`), as the C's FAULT_BACKEND.
#[cfg(not(slh_hash_blake2s))]
#[allow(dead_code)]
pub const FAULT_INNER: &dyn Backend = &trezor_slh::Sha2;
#[cfg(slh_hash_blake2s)]
#[allow(dead_code)]
pub const FAULT_INNER: &dyn Backend = &trezor_slh::SlhBlake2s;

/// Whether the build's limits are the crate's own. A firmware profile's
/// (SLH_MAX_* in SLH_DEFINES_SECURE; switches.sh: fw-limits) are narrower:
/// the tests then check the sets within them, on the paths such a build
/// has (n a constant, no generic WOTS behind the HASH backend's slots).
#[allow(dead_code)]
pub const FULL_LIMITS: bool = trezor_slh::MAX_N >= 32
    && trezor_slh::MAX_K >= 24
    && trezor_slh::MAX_TREE_H >= 24
    && trezor_slh::MAX_WOTS_LEN >= 68;
