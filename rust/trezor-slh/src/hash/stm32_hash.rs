//! SLH-DSA-SHA2 on the STM32U5 HASH peripheral (the C's sha2-hw-reseed,
//! `stm32u5/slh_hash_sha2_hw.c`), over a register-access trait the firmware
//! implements with volatile MMIO; this module stays safe.
//!
//! The peripheral cannot load a midstate, so each digest re-sends the
//! 64-byte seed block (PK.seed, zero padded), as ST documents its use. It
//! takes n = 16 (the SHA-2 sets: SLH-DSA-128s, SHRINCS), as the C
//! (`max_n`); with `sha2hw-sets` also n = 20 (Bonsai's and leanSPHINCS-160's
//! trees on SHA-256), as 16 + 4: each routine built once, its four value
//! words as for n = 16 and a fifth after them where the call is for n = 20
//! ([`Wide`]), PK.seed's fifth word in the seed block (zero at n = 16). Fast: the chain, WOTS-key, FORS-leaf and FORS-tree slots;
//! `small`: the same without the FORS-tree walk (the core walks FORS trees
//! through the FORS-leaf slot), as the C's SLH_SMALL.
//!
//! The C's cost-model counters (slh_prim_calls) are not kept.

#[cfg(slh_hw_fors_tree)]
use super::TreeOut;
use super::{Backend, HashCtx, MsgFamily, Stream, WotsParams};
use crate::adrs::{Adrs, AdrsLayout, types};
use crate::util::{wipe, wipe_words};

/// Access to the HASH peripheral's registers (offsets from its base, as
/// [`reg`] names them). The firmware implements it with volatile reads and
/// writes; host tests with a model of the engine.
pub trait HashRegs {
    /// Reads the register at `offset`.
    fn read(&self, offset: usize) -> u32;
    /// Writes the register at `offset`.
    fn write(&self, offset: usize, value: u32);
    /// Enables the peripheral's clock (the C's `hw_clock_enable`, once per
    /// key).
    fn clock_enable(&self) {}
}

/// Register offsets (STM32U5 reference manual, HASH).
pub mod reg {
    /// Control.
    pub const CR: usize = 0x00;
    /// Data input.
    pub const DIN: usize = 0x04;
    /// Start: NBLW (valid bits of the last word), DCAL.
    pub const STR: usize = 0x08;
    /// Digest words 0..4.
    pub const HR0: usize = 0x0C;
    /// Status.
    pub const SR: usize = 0x24;
    /// Context swap registers 0..53.
    pub const CSR0: usize = 0xF8;
}

/// CR fields (RM0456, HASH_CR): INIT bit 2, DATATYPE bits 4..5, MODE
/// bit 6, ALGO bits 17..18 (0b11 SHA-256, 0b10 SHA-224, 0b00 SHA-1).
const CR_INIT: u32 = 1 << 2;
const CR_DATATYPE_POS: u32 = 4;
const CR_ALGO_POS: u32 = 17;
/// CR: SHA-256 (ALGO 0b11), byte data (DATATYPE 0b10), hash mode, as the
/// C's HASH_CR_ALGO_0 | HASH_CR_ALGO_1 | HASH_CR_DATATYPE_1 (CMSIS: ALGO_0
/// is bit 17; its comment's 0x80 is the older series' position).
const CR_SHA256_BYTES: u32 = (0b11 << CR_ALGO_POS) | (0b10 << CR_DATATYPE_POS);
const STR_DCAL: u32 = 1 << 8;
/// SR: room for a block in the input FIFO.
pub const SR_DINIS: u32 = 1 << 0;
/// SR: digest complete.
pub const SR_DCIS: u32 = 1 << 1;
/// SR: a block in progress.
pub const SR_BUSY: u32 = 1 << 3;

/// Polls of a flag before the engine counts as stopped (the C's
/// `WAIT_POLLS`): a digest takes tens of cycles.
const WAIT_POLLS: u32 = 1_000_000;

/// A stopped engine: the device stops (a panic in secmon reboots), as the
/// C's `wait_stuck` calls `error_shutdown`. Not a refusal: the step's
/// digests would be garbage, compared and counted.
#[cold]
#[inline(never)]
fn stuck() -> ! {
    panic!("HASH engine stopped")
}
/// Context words a suspended SHA-256 needs.
pub const CSR_WORDS: usize = 38;
/// The ADRSc length.
const AL: usize = 22;
/// n = 16, in words.
const N: usize = 16;
const NW: usize = 4;
/// The most value words: 4, or 5 with the n = 20 sets.
#[cfg(not(slh_sha2hw_sets))]
const MW: usize = NW;
#[cfg(slh_sha2hw_sets)]
const MW: usize = NW + 1;
/// The WOTS key the key slot frames: 35 chains (SLH-DSA-128s, SHRINCS);
/// 53 with the n = 20 sets (Bonsai's trees).
#[cfg(not(slh_sha2hw_sets))]
const TOPS_LEN: usize = 35;
#[cfg(slh_sha2hw_sets)]
const TOPS_LEN: usize = 53;
/// The WOTS routine's words: PK.seed, SK.seed, the PRF and chain ADRSc, the
/// chain count, the steps of a chain.
const CTX: usize = 2 * MW + 14;

/// Whether a call is for n = 20 (the fifth value word): with the n = 20
/// sets a flag, else nothing (the n = 16 code as it was).
#[cfg(slh_sha2hw_sets)]
#[derive(Clone, Copy)]
struct Wide(bool);
#[cfg(not(slh_sha2hw_sets))]
#[derive(Clone, Copy)]
struct Wide;

impl Wide {
    /// The call's n: None where the backend does not take it.
    #[inline(always)]
    fn of(hc: &HashCtx) -> Option<Self> {
        match hc.n() {
            #[cfg(slh_sha2hw_sets)]
            N => Some(Wide(false)),
            #[cfg(slh_sha2hw_sets)]
            20 => Some(Wide(true)),
            #[cfg(not(slh_sha2hw_sets))]
            N => Some(Wide),
            _ => None,
        }
    }

    #[inline(always)]
    fn get(self) -> bool {
        #[cfg(slh_sha2hw_sets)]
        return self.0;
        #[cfg(not(slh_sha2hw_sets))]
        false
    }

    /// n in words.
    #[inline(always)]
    fn words(self) -> usize {
        NW + usize::from(self.get())
    }
}

/// A T stream between its groups: the engine's context, the bytes not yet
/// written, the seed (the stream's first group starts with it).
#[derive(Clone)]
pub struct HwState {
    csr: [u32; CSR_WORDS],
    buf: [u8; 64],
    pending: usize,
    started: bool,
    seed: [u32; MW],
}

impl HwState {
    /// Zeroes the state.
    pub fn wipe(&mut self) {
        wipe_words(&mut self.csr);
        wipe(&mut self.buf);
        self.pending = 0;
        self.started = false;
    }
}

/// The backend over the registers `R`.
pub struct Stm32Hash<R: HashRegs> {
    regs: R,
}

impl<R: HashRegs> Stm32Hash<R> {
    /// The backend on these registers.
    pub const fn new(regs: R) -> Self {
        Stm32Hash { regs }
    }

    /// The registers.
    pub fn regs(&self) -> &R {
        &self.regs
    }

    #[inline(always)]
    fn din(&self, w: u32) {
        self.regs.write(reg::DIN, w);
    }

    /// Configuration and INIT in one write, as ST's HAL starts a hash.
    #[inline(always)]
    fn init(&self) {
        self.regs.write(reg::CR, CR_SHA256_BYTES | CR_INIT);
    }

    /// Valid bits of the last word, then DCAL.
    #[inline(always)]
    fn dcal(&self, nblw_bits: u32) {
        self.regs.write(reg::STR, nblw_bits);
        self.regs.write(reg::STR, nblw_bits | STR_DCAL);
    }

    /// A flag set within `WAIT_POLLS` reads, or the engine stopped (a clock
    /// or a fault): the device stops as the C's does (`wait_stuck`, hardening.md
    /// H10), instead of hanging in the signer with the session open.
    #[inline(always)]
    fn wait(&self, flag: u32) {
        let mut polls = 0u32;
        while self.regs.read(reg::SR) & flag == 0 {
            polls += 1;
            if polls == WAIT_POLLS {
                stuck();
            }
        }
    }

    /// The same bound for BUSY to clear.
    #[inline(always)]
    fn wait_idle(&self) {
        let mut polls = 0u32;
        while self.regs.read(reg::SR) & SR_BUSY != 0 {
            polls += 1;
            if polls == WAIT_POLLS {
                stuck();
            }
        }
    }

    /// The seed block's words (PK.seed; the rest are zeros).
    #[cfg(not(slh_hw_unroll))]
    #[inline(always)]
    fn seed_block(&self, seed: &[u32; MW]) {
        for &w in seed {
            self.din(w);
        }
        for _ in MW..16 {
            self.din(0);
        }
    }

    /// The seed block's words, straight-line (`SLH_RUST_HW_UNROLL`: the
    /// firmware's size pipeline keeps loops rolled, a counter and branch
    /// per register write).
    #[cfg(slh_hw_unroll)]
    #[inline(always)]
    fn seed_block(&self, seed: &[u32; MW]) {
        self.din(seed[0]);
        self.din(seed[1]);
        self.din(seed[2]);
        self.din(seed[3]);
        macro_rules! zeros {
            ($($i:tt)*) => { $( let _ = $i; self.din(0); )* };
        }
        #[cfg(not(slh_sha2hw_sets))]
        zeros!(0 1 2 3 4 5 6 7 8 9 10 11);
        #[cfg(slh_sha2hw_sets)]
        {
            self.din(seed[MW - 1]);
            zeros!(0 1 2 3 4 5 6 7 8 9 10);
        }
    }

    /// The n-byte value v after a half word carry, each word split across
    /// two writes; the last half word.
    #[cfg(not(slh_hw_unroll))]
    #[inline(always)]
    fn value_words(&self, mut carry: u32, v: &[u32; MW], wide: Wide) -> u32 {
        for &w in v[..NW].iter() {
            self.din(carry | w << 16);
            carry = w >> 16;
        }
        if wide.get() {
            let w = v[MW - 1];
            self.din(carry | w << 16);
            carry = w >> 16;
        }
        carry
    }

    #[cfg(slh_hw_unroll)]
    #[inline(always)]
    fn value_words(&self, carry: u32, v: &[u32; MW], wide: Wide) -> u32 {
        let (a, b, c, d) = (v[0], v[1], v[2], v[3]);
        self.din(carry | a << 16);
        self.din(a >> 16 | b << 16);
        self.din(b >> 16 | c << 16);
        self.din(c >> 16 | d << 16);
        if wide.get() {
            let e = v[MW - 1];
            self.din(d >> 16 | e << 16);
            return e >> 16;
        }
        d >> 16
    }

    /// The digest's first n bytes, as little-endian words.
    #[cfg(not(slh_hw_unroll))]
    #[inline(always)]
    fn read_digest(&self, v: &mut [u32; MW], wide: Wide) {
        for (i, x) in v[..NW].iter_mut().enumerate() {
            *x = self.regs.read(reg::HR0 + 4 * i).swap_bytes();
        }
        if wide.get() {
            v[MW - 1] = self.regs.read(reg::HR0 + 4 * NW).swap_bytes();
        }
    }

    #[cfg(slh_hw_unroll)]
    #[inline(always)]
    fn read_digest(&self, v: &mut [u32; MW], wide: Wide) {
        v[0] = self.regs.read(reg::HR0).swap_bytes();
        v[1] = self.regs.read(reg::HR0 + 4).swap_bytes();
        v[2] = self.regs.read(reg::HR0 + 8).swap_bytes();
        v[3] = self.regs.read(reg::HR0 + 12).swap_bytes();
        if wide.get() {
            v[MW - 1] = self.regs.read(reg::HR0 + 16).swap_bytes();
        }
    }

    /// Starts a digest: the seed block and data word w0. The peripheral
    /// takes a block only once the next word arrives, so wait for room
    /// after w0.
    #[inline(always)]
    fn begin(&self, seed: &[u32; MW], w0: u32) {
        self.init();
        self.seed_block(seed);
        self.din(w0);
        self.wait(SR_DINIS);
    }

    /// Ends a digest of len data bytes into the first d.len() words, each
    /// the little-endian load of its output bytes.
    #[inline(always)]
    fn finish(&self, len: usize, d: &mut [u32]) {
        self.dcal(8 * (len % 4) as u32);
        self.wait(SR_DCIS);
        for (i, x) in d.iter_mut().enumerate() {
            *x = self.regs.read(reg::HR0 + 4 * i).swap_bytes();
        }
    }

    /// ADRSc words 1..5 and the words x after begin() took word 0: ADRSc is
    /// 22 bytes, so each data word is split across two writes, and the
    /// message ends with a half word.
    #[inline(always)]
    fn adrs_after(&self, aw: &[u32; 6], x: &[u32]) {
        #[cfg(not(slh_hw_unroll))]
        for &w in &aw[1..5] {
            self.din(w);
        }
        #[cfg(slh_hw_unroll)]
        {
            self.din(aw[1]);
            self.din(aw[2]);
            self.din(aw[3]);
            self.din(aw[4]);
        }
        let mut carry = aw[5] & 0xffff;
        for &w in x {
            self.din(carry | w << 16);
            carry = w >> 16;
        }
        self.din(carry);
    }

    /// The seed block, ADRSc words 0..4 with the hash address h (big-endian)
    /// in the top half of word 4; h's bottom half, the first data half word.
    #[inline(always)]
    fn begin_adrs(&self, seed: &[u32; MW], aw: &[u32; 6], h: u32) -> u32 {
        let rh = h.swap_bytes();
        self.begin(seed, aw[0]);
        self.din(aw[1]);
        self.din(aw[2]);
        self.din(aw[3]);
        self.din((aw[4] & 0xffff) | rh << 16);
        rh >> 16
    }

    /// F or PRF of v, in place, at hash address h. (22 + n bytes end on a
    /// half word at n = 16 and 20 alike.)
    #[inline(always)]
    fn digest(&self, seed: &[u32; MW], aw: &[u32; 6], h: u32, v: &mut [u32; MW], wide: Wide) {
        let carry = self.begin_adrs(seed, aw, h);
        let carry = self.value_words(carry, v, wide);
        self.din(carry);
        self.dcal(8 * ((AL + N) % 4) as u32);
        self.wait(SR_DCIS);
        self.read_digest(v, wide);
    }

    /// The PRF and FORS-leaf digests: one shared copy in `small`.
    #[cfg_attr(slh_small, inline(never))]
    fn digest_leaf(&self, seed: &[u32; MW], aw: &[u32; 6], h: u32, v: &mut [u32; MW], wide: Wide) {
        self.digest(seed, aw, h, v, wide);
    }

    #[inline(never)]
    fn chain_n(
        &self,
        seed: &[u32; MW],
        d: &mut [u32; MW],
        aw: &[u32; 6],
        start: u32,
        steps: u32,
        wide: Wide,
    ) {
        // v ends as *d: no copy left to wipe (the C keeps it in registers).
        let mut v = *d;
        for h in start..start + steps {
            self.digest(seed, aw, h, &mut v, wide);
        }
        *d = v;
    }

    /// One digest of [`Self::wots_chains_run`]: the next value, as the engine
    /// returns it (HR0..3), from the value r in that form: H(seed block ||
    /// ADRSc || value), [`Self::digest`]'s register sequence. `start`: the
    /// seed words and ADRSc word 0; ADRSc words 1..5 are ctx\[A + 1..A + 6\].
    /// Also returns word 5 as read.
    ///
    /// The engine works on a block for longer than a digest takes to
    /// prepare, so what can be is done in its two waits: ADRSc words 1..5
    /// are read while it hashes the seed block, and `next` runs while it
    /// hashes the last block (the caller steps the hash address in ctx and
    /// reads what the next digest starts with). Between the waits only
    /// the register writes and the value's byte order are left.
    ///
    /// ctx is read through black_box, which makes each read a load at that
    /// place: a load stays where it is written, while arithmetic moves to
    /// its use, and a value kept across the loop is reloaded from the stack
    /// where it is used.
    #[inline(always)]
    fn wots_digest<const A: usize, T>(
        &self,
        start: ([u32; MW], u32),
        ctx: &mut [u32; CTX],
        r: [u32; MW],
        wide: Wide,
        next: impl FnOnce(&mut [u32; CTX]) -> T,
    ) -> ([u32; MW], u32, T) {
        use core::hint::black_box;
        // The engine is idle: INIT, the seed block, ADRSc word 0.
        let (s, a0) = start;
        self.init();
        self.din(s[0]);
        self.din(s[1]);
        self.din(s[2]);
        self.din(s[3]);
        macro_rules! zeros {
            ($($i:tt)*) => { $( let _ = $i; self.din(0); )* };
        }
        #[cfg(not(slh_sha2hw_sets))]
        zeros!(0 1 2 3 4 5 6 7 8 9 10 11);
        #[cfg(slh_sha2hw_sets)]
        {
            self.din(s[MW - 1]);
            zeros!(0 1 2 3 4 5 6 7 8 9 10);
        }
        self.din(a0);
        // It hashes the seed block.
        let c = black_box(&*ctx);
        let a = [c[A + 1], c[A + 2], c[A + 3], c[A + 4], c[A + 5]];
        self.wait(SR_DINIS);
        // ADRSc is 22 bytes: its last half word and the value's words are
        // split across two writes, a word's top half with the next one's
        // bottom half. x: the value's words with their halves swapped (a
        // rev16 of the digest word); the last one as it is (a rev).
        let x = [
            r[0].swap_bytes().rotate_left(16),
            r[1].swap_bytes().rotate_left(16),
            r[2].swap_bytes().rotate_left(16),
        ];
        let last = r[3].swap_bytes();
        self.din(a[0]);
        self.din(a[1]);
        self.din(a[2]);
        self.din(a[3]);
        self.din((a[4] & 0xffff) | (x[0] & 0xffff_0000));
        self.din((x[0] & 0xffff) | (x[1] & 0xffff_0000));
        self.din((x[1] & 0xffff) | (x[2] & 0xffff_0000));
        self.din((x[2] & 0xffff) | last << 16);
        // n = 20: the value's fifth word after the fourth.
        if wide.get() {
            let fifth = r[MW - 1].swap_bytes();
            self.din(last >> 16 | fifth << 16);
            self.din(fifth >> 16);
        } else {
            self.din(last >> 16);
        }
        self.dcal(8 * ((AL + N) % 4) as u32);
        // It hashes the last block.
        let t = next(black_box(ctx));
        self.wait(SR_DCIS);
        let mut o = [0u32; MW];
        o[0] = self.regs.read(reg::HR0);
        o[1] = self.regs.read(reg::HR0 + 4);
        o[2] = self.regs.read(reg::HR0 + 8);
        o[3] = self.regs.read(reg::HR0 + 12);
        if wide.get() {
            o[MW - 1] = self.regs.read(reg::HR0 + 16);
        }
        (o, a[4], t)
    }

    /// A WOTS key's chains in one routine. ctx: the words of PK.seed (MW),
    /// SK.seed (MW), the PRF ADRSc (6) and the chain ADRSc (6), the chain
    /// count (not read here: `order` carries it) and the steps of a chain
    /// (w - 1). For each i of `order`: v = PRF(SK.seed) at the PRF ADRSc
    /// with word 2 = i, then the steps of F at the chain ADRSc with word
    /// 2 = i and hash address 0, 1, ..; v into tops at i times n's words.
    ///
    /// No call per chain or digest. The value stays in registers, as the
    /// engine's digest words. Everything else is ctx's words, read as a
    /// digest needs them ([`Self::wots_digest`]): PK.seed, SK.seed and the
    /// two ADRSc, word 2 patched once per chain, the chain's hash address
    /// once per step. The chain ADRSc's word 5 is the address's last two
    /// bytes (h << 8) and, in the half ADRSc does not reach, the steps left
    /// after that one less 1: one subtraction steps both, and the sign
    /// tells the last step. (ctx's other ADRSc bytes change too: word 2's
    /// top bytes and the hash addresses are set, not kept.)
    ///
    /// Stops (a panic): an index of `order` outside `tops`, before its chain
    /// is computed; 256 steps or more (w is a byte).
    ///
    /// Secrets: SK.seed is read from ctx, which the caller wipes. The chain
    /// values are in registers and end as the chain end, which is public;
    /// there is no buffer of them here. Whether a register is spilled to
    /// the stack is the compiler's choice, so the frame is wiped afterwards
    /// ([`Self::wots_chains`]).
    ///
    /// Built for speed on the device whatever the crate's opt-level: in a
    /// build for size the outliner cuts calls into the digest.
    #[inline(never)]
    #[cfg_attr(target_os = "none", optimize(speed))]
    fn wots_chains_run(&self, ctx: &mut [u32; CTX], order: &[u8], tops: &mut [u32], wide: Wide) {
        /// ctx: the PRF and chain ADRSc.
        const PRF: usize = 2 * MW;
        const CHAIN: usize = PRF + 6;
        /// A step in the chain ADRSc's word 5: one left less (bits 16..),
        /// the hash address one more (h << 8).
        const STEP: u32 = (1 << 16) - (1 << 8);
        // What a digest starts with: the seed words and ADRSc word 0.
        fn start<const A: usize>(c: &[u32; CTX]) -> ([u32; MW], u32) {
            (core::array::from_fn(|i| c[i]), c[A])
        }
        let steps = ctx[CTX - 1];
        let nw = wide.words();
        assert!(steps < 256);
        // Word 2 (the chain, one byte) is ADRSc bytes 14..17, the hash
        // address bytes 18..21: the top half of word 3, word 4, the bottom
        // half of word 5. The PRF's address is 0.
        ctx[PRF + 3] &= 0xffff;
        ctx[PRF + 5] = 0;
        ctx[CHAIN + 3] &= 0xffff;
        for &i in order {
            let i = usize::from(i);
            let top = &mut tops[nw * i..nw * i + nw];
            // Chain i, hash address 0; the first step's count.
            ctx[PRF + 4] = (i as u32) << 8;
            ctx[CHAIN + 4] = (i as u32) << 8;
            ctx[CHAIN + 5] = (steps << 16).wrapping_sub(2 << 16);
            let c = core::hint::black_box(&*ctx);
            let sk: [u32; MW] = core::array::from_fn(|j| c[MW + j].swap_bytes());
            let first = start::<PRF>(c);
            let (mut r, _, mut st) =
                self.wots_digest::<PRF, _>(first, ctx, sk, wide, |c| start::<CHAIN>(c));
            if steps != 0 {
                loop {
                    // While the step's last block is hashed: the next step
                    // in the chain ADRSc.
                    let at;
                    (r, at, st) = self.wots_digest::<CHAIN, _>(st, ctx, r, wide, |c| {
                        c[CHAIN + 5] = c[CHAIN + 5].wrapping_sub(STEP);
                        start::<CHAIN>(c)
                    });
                    // The step done was the last: its count is below 0.
                    if (at as i32) < 0 {
                        break;
                    }
                }
            }
            top[0] = r[0].swap_bytes();
            top[1] = r[1].swap_bytes();
            top[2] = r[2].swap_bytes();
            top[3] = r[3].swap_bytes();
            if wide.get() {
                top[NW] = r[MW - 1].swap_bytes();
            }
        }
    }

    /// [`Self::wots_chains_run`], then its stack wiped: zeros in a frame in
    /// its place and larger than its own (which holds a few pointers and
    /// counts, and whatever the compiler spilled of the value).
    #[inline(never)]
    fn wots_chains(&self, ctx: &mut [u32; CTX], order: &[u8], tops: &mut [u32], wide: Wide) {
        #[inline(never)]
        fn wipe_frame() {
            // black_box: the zeros are written.
            core::hint::black_box([0u32; 40]);
        }
        self.wots_chains_run(ctx, order, tops, wide);
        wipe_frame();
    }

    /// F(PRF(SK.seed)) at FORS index idx.
    #[inline(never)]
    #[allow(clippy::too_many_arguments)] // the words, as the C passes them
    fn fors_leaf_n(
        &self,
        seed: &[u32; MW],
        d: &mut [u32; MW],
        sk: &[u32; MW],
        prf_aw: &[u32; 6],
        leaf_aw: &[u32; 6],
        idx: u32,
        wide: Wide,
    ) {
        let mut v = *sk;
        self.digest_leaf(seed, prf_aw, idx, &mut v, wide);
        // The secret is overwritten by the leaf, which is public.
        self.digest_leaf(seed, leaf_aw, idx, &mut v, wide);
        *d = v;
    }

    /// H of left || right.
    #[cfg(slh_hw_fors_tree)]
    #[inline(never)]
    #[allow(clippy::too_many_arguments)] // the words, as the C passes them
    fn h_n(
        &self,
        seed: &[u32; MW],
        d: &mut [u32; MW],
        aw: &[u32; 6],
        left: &[u32; MW],
        right: &[u32; MW],
        h: u32,
        wide: Wide,
    ) {
        let carry = self.begin_adrs(seed, aw, h);
        let carry = self.value_words(carry, left, wide);
        let carry = self.value_words(carry, right, wide);
        self.din(carry);
        self.dcal(16); // 22 + 2n bytes end on a half word
        self.wait(SR_DCIS);
        self.read_digest(d, wide);
    }

    /// SHA-256 of the seed block || ADRSc || the words x, of any length:
    /// waits for room after the first data word and after every 16 more.
    fn hash_long(&self, seed: &[u32; MW], aw: &[u32; 6], x: &[u32], d: &mut [u32]) {
        self.begin(seed, aw[0]);
        let mut k = 1u32; // the first word, taken by begin()
        let put = |w: u32, k: &mut u32| {
            self.din(w);
            *k += 1;
            if *k & 15 == 1 {
                self.wait(SR_DINIS);
            }
        };
        for &w in &aw[1..5] {
            put(w, &mut k);
        }
        let mut carry = aw[5] & 0xffff;
        for &w in x {
            put(carry | w << 16, &mut k);
            carry = w >> 16;
        }
        put(carry, &mut k);
        self.finish(AL + 4 * x.len(), d);
    }

    /// The stream: suspends the engine after a group.
    fn suspend(&self, s: &mut HwState) {
        self.wait_idle();
        self.wait(SR_DINIS);
        for (i, c) in s.csr.iter_mut().enumerate() {
            *c = self.regs.read(reg::CSR0 + 4 * i);
        }
    }

    /// Before the first group: a fresh start (which must not wait for DINIS
    /// before the next word). Afterwards the saved context.
    fn resume(&self, s: &HwState) {
        self.init();
        if !s.started {
            self.seed_block(&s.seed);
            return;
        }
        for (i, &c) in s.csr.iter().enumerate() {
            self.regs.write(reg::CSR0 + 4 * i, c);
        }
        self.wait(SR_DINIS);
    }

    /// len bytes as little-endian words (the peripheral swaps bytes).
    fn write_words(&self, data: &[u8]) {
        for c in data.chunks(4) {
            let mut b = [0u8; 4];
            b[..c.len()].copy_from_slice(c);
            self.din(u32::from_le_bytes(b));
        }
    }

    fn absorb(&self, s: &mut HwState, mut input: &[u8]) {
        while !input.is_empty() {
            let cap = if s.started { 64 } else { 4 };
            let take = (cap - s.pending).min(input.len());
            s.buf[s.pending..s.pending + take].copy_from_slice(&input[..take]);
            s.pending += take;
            input = &input[take..];
            if s.pending == cap {
                if s.started {
                    self.resume(s);
                    let buf = s.buf;
                    self.write_words(&buf[..cap]);
                } else {
                    self.begin(&s.seed, le32(&s.buf[..4]));
                }
                self.suspend(s);
                s.started = true;
                s.pending = 0;
            }
        }
    }
}

#[inline(always)]
fn le32(b: &[u8]) -> u32 {
    u32::from_le_bytes([b[0], b[1], b[2], b[3]])
}

/// PK.seed's words; a fifth past n = 16 is zero (the seed block's padding).
fn seed_words(hc: &HashCtx) -> [u32; MW] {
    let s = hc.pk_seed();
    core::array::from_fn(|i| s.get(4 * i..4 * i + 4).map_or(0, le32))
}

fn sk_words(hc: &HashCtx) -> [u32; MW] {
    let s = hc.sk_seed();
    core::array::from_fn(|i| s.get(4 * i..4 * i + 4).map_or(0, le32))
}

/// SK.seed's words into `out`, in a function of its own: the caller's
/// registers do not hold them afterwards (what a caller leaves in its
/// registers, the functions it calls next save on the stack).
#[inline(never)]
fn sk_words_to(hc: &HashCtx, out: &mut [u32]) {
    for (w, c) in out.iter_mut().zip(hc.sk_seed().chunks_exact(4)) {
        *w = le32(c);
    }
}

fn adrs_words(a: &Adrs) -> [u32; 6] {
    core::array::from_fn(|i| le32(&a.raw()[4 * i..]))
}

/// The tree height in ADRSc bytes 14..17 (the top of word 3, the bottom of
/// word 4).
#[cfg(slh_hw_fors_tree)]
fn adrs_words_height(aw: &mut [u32; 6], z: u32) {
    aw[3] = (aw[3] & 0xffff) | ((z >> 24) & 0xff) << 16 | ((z >> 16) & 0xff) << 24;
    aw[4] = (aw[4] & 0xffff_0000) | ((z >> 8) & 0xff) | (z & 0xff) << 8;
}

fn store(out: &mut [u8], d: &[u32]) {
    for (c, w) in out.chunks_mut(4).zip(d) {
        c.copy_from_slice(&w.to_le_bytes()[..c.len()]);
    }
}

fn load(d: &mut [u32; MW], x: &[u8]) {
    for (w, c) in d.iter_mut().zip(x.chunks_exact(4)) {
        *w = le32(c);
    }
}

impl<R: HashRegs> Backend for Stm32Hash<R> {
    fn name(&self) -> &'static str {
        "sha2-hw-reseed"
    }
    fn suite(&self) -> u32 {
        crate::hash::suite::SHA2
    }

    fn adrs_layout(&self) -> AdrsLayout {
        AdrsLayout::Compressed
    }

    fn msg_family(&self) -> MsgFamily {
        MsgFamily::Sha2
    }

    fn max_n(&self) -> usize {
        if cfg!(slh_sha2hw_sets) { 20 } else { N }
    }

    fn seed(&self, hc: &mut HashCtx) {
        let _ = hc;
        self.regs.clock_enable();
    }

    /// ADRSc || input of whole words straight to the engine (every F, H and
    /// PRF of the sets); anything else through the stream.
    fn thash(&self, hc: &HashCtx, out: &mut [u8], adrs: &Adrs, input: &[u8]) {
        let fits = adrs.len() == AL && input.len().is_multiple_of(4) && input.len() <= 2 * hc.n();
        let Some(wide) = Wide::of(hc).filter(|_| fits) else {
            let mut st = Stream::default();
            self.t_begin(&mut st, hc, adrs);
            self.t_absorb(&mut st, input);
            self.t_finish(&mut st, out);
            return;
        };
        let aw = adrs_words(adrs);
        let mut x = [0u32; 2 * MW];
        let xw = input.len() / 4;
        for (w, c) in x.iter_mut().zip(input.chunks_exact(4)) {
            *w = le32(c);
        }
        self.begin(&seed_words(hc), aw[0]);
        self.adrs_after(&aw, &x[..xw]);
        let mut d = [0u32; MW];
        self.dcal(8 * ((AL + input.len()) % 4) as u32);
        self.wait(SR_DCIS);
        self.read_digest(&mut d, wide);
        store(out, &d);
        wipe_words(&mut x);
    }

    fn t_begin(&self, st: &mut Stream, hc: &HashCtx, adrs: &Adrs) {
        let mut s = HwState {
            csr: [0; CSR_WORDS],
            buf: [0; 64],
            pending: 0,
            started: false,
            seed: seed_words(hc),
        };
        self.absorb(&mut s, adrs.bytes());
        *st = Stream::Hw(s);
    }

    fn t_absorb(&self, st: &mut Stream, input: &[u8]) {
        if let Stream::Hw(s) = st {
            self.absorb(s, input);
        }
    }

    /// All writes so far are whole words: the last word's valid bits
    /// depend only on the pending bytes.
    fn t_finish(&self, st: &mut Stream, out: &mut [u8]) {
        if let Stream::Hw(s) = st {
            self.resume(s);
            let buf = s.buf;
            self.write_words(&buf[..s.pending]);
            let mut d = [0u32; 8];
            let nw = out.len().div_ceil(4);
            self.finish(s.pending, &mut d[..nw]);
            store(out, &d[..nw]);
        }
    }

    fn chain(&self, hc: &HashCtx, x: &mut [u8], adrs: &Adrs, start: u32, steps: u32) -> bool {
        let Some(wide) = Wide::of(hc) else {
            return false;
        };
        if adrs.len() != AL {
            return false;
        }
        let mut d = [0u32; MW];
        load(&mut d, x);
        self.chain_n(
            &seed_words(hc),
            &mut d,
            &adrs_words(adrs),
            start,
            steps,
            wide,
        );
        // d is x's new value (the caller's): nothing more to wipe.
        store(x, &d);
        true
    }

    /// The WOTS public key: each chain from its secret, the chain ends
    /// packed, then T_len in one pass. Declined for keys longer than the
    /// frame (35 chains).
    fn wots_leaf(
        &self,
        hc: &HashCtx,
        out: &mut [u8],
        p: &WotsParams,
        layer: u32,
        tree: u64,
        keypair: u32,
    ) -> bool {
        let len = usize::from(p.len);
        let Some(wide) = Wide::of(hc) else {
            return false;
        };
        if len > TOPS_LEN {
            return false;
        }
        let nw = wide.words();
        let mut a = Adrs::new(AdrsLayout::Compressed);
        a.set_layer(layer);
        a.set_tree(tree);
        let (mut pk, mut sk) = (a, a);
        pk.set_type(types::WOTS_PK);
        pk.set_word(1, keypair);
        sk.set_type(types::WOTS_PRF);
        sk.set_word(1, keypair);
        a.set_type(types::WOTS_HASH);
        a.set_word(1, keypair);
        let seed = seed_words(hc);
        let mut tops = [0u32; TOPS_LEN * MW];
        // The chains in p's order, each end at its index.
        let mut order = [0u8; TOPS_LEN];
        let mut i = p.first();
        for o in order[..len].iter_mut() {
            *o = i as u8;
            i = p.next(i);
        }
        let mut ctx = [0u32; CTX];
        ctx[..MW].copy_from_slice(&seed);
        sk_words_to(hc, &mut ctx[MW..2 * MW]);
        ctx[2 * MW..2 * MW + 6].copy_from_slice(&adrs_words(&sk));
        ctx[2 * MW + 6..2 * MW + 12].copy_from_slice(&adrs_words(&a));
        ctx[CTX - 2] = len as u32;
        ctx[CTX - 1] = u32::from(p.w) - 1;
        self.wots_chains(&mut ctx, &order[..len], &mut tops[..len * nw], wide);
        wipe_words(&mut ctx);
        let mut d = [0u32; MW];
        self.hash_long(&seed, &adrs_words(&pk), &tops[..len * nw], &mut d[..nw]);
        store(out, &d);
        // tops: the chain ends, public (they hash to the leaf); not wiped, as
        // the C's.
        true
    }

    fn fors_leaf(
        &self,
        hc: &HashCtx,
        out: &mut [u8],
        prf: &mut Adrs,
        leaf: &mut Adrs,
        idx: u32,
    ) -> bool {
        let Some(wide) = Wide::of(hc) else {
            return false;
        };
        if prf.len() != AL {
            return false;
        }
        prf.set_word(3, idx);
        leaf.set_word(3, idx);
        let mut sk = sk_words(hc);
        let mut d = [0u32; MW];
        self.fors_leaf_n(
            &seed_words(hc),
            &mut d,
            &sk,
            &adrs_words(prf),
            &adrs_words(leaf),
            idx,
            wide,
        );
        store(out, &d);
        wipe_words(&mut sk);
        true
    }

    /// A whole FORS tree: leaves and nodes on a stack of one node per
    /// level, the auth path copied out on the way (fast only).
    #[cfg(slh_hw_fors_tree)]
    fn fors_tree(
        &self,
        hc: &HashCtx,
        root: &mut [u8],
        height: u32,
        offset: u32,
        prf: &Adrs,
        node: &Adrs,
        mut out: TreeOut<'_>,
        bulk: bool,
    ) -> bool {
        let Some(wide) = Wide::of(hc) else {
            return false;
        };
        if bulk || prf.len() != AL || height > 24 {
            return false;
        }
        let n = hc.n();
        let seed = seed_words(hc);
        let prf_aw = adrs_words(prf);
        let mut node_aw = adrs_words(node);
        adrs_words_height(&mut node_aw, 0);
        let leaf_aw = node_aw;
        let mut sk = sk_words(hc);
        let mut cur = [0u32; MW];
        let mut stack = [[0u32; MW]; 24];
        for i in 0..(1u32 << height) {
            self.fors_leaf_n(&seed, &mut cur, &sk, &prf_aw, &leaf_aw, offset + i, wide);
            let mut idx = i;
            let mut level = 0u32;
            loop {
                let l = level as usize;
                if let Some(a) = out.auth.as_deref_mut()
                    && idx == ((out.auth_leaf >> level) ^ 1)
                {
                    store(&mut a[l * n..l * n + n], &cur);
                }
                if level == height {
                    store(root, &cur);
                    wipe_words(&mut sk);
                    return true;
                }
                if idx & 1 == 0 {
                    stack[l] = cur;
                    break;
                }
                adrs_words_height(&mut node_aw, level + 1);
                let left = stack[l];
                let right = cur;
                let h = (offset >> (level + 1)) + (idx >> 1);
                self.h_n(&seed, &mut cur, &node_aw, &left, &right, h, wide);
                level += 1;
                idx >>= 1;
            }
        }
        wipe_words(&mut sk);
        true
    }
}

/// A host model of the engine behind [`HashRegs`] (as the C tests'
/// slh_hw_mock.h): it hashes the bytes written, honours NBLW and the
/// context save and restore, and panics where the real engine would
/// deadlock (waiting for DINIS with a full block queued and no next word).
#[cfg(any(test, slh_test_hooks, feature = "hw-model"))]
pub mod model {
    use super::{
        CR_ALGO_POS, CR_DATATYPE_POS, CR_INIT, HashRegs, SR_DCIS, SR_DINIS, STR_DCAL, reg,
    };
    use crate::hash::sha256::Sha256;
    use core::cell::RefCell;

    #[derive(Clone, Copy)]
    struct Run {
        buf: [u8; 4096],
        len: usize,
        words: u32,
    }

    struct Engine {
        cur: Run,
        saved: [Run; 8],
        nsaved: u32,
        hr: [u32; 8],
        nblw: u32,
        digests: u32,
        stuck: u32,
        configured: bool,
    }

    /// The model.
    pub struct EngineModel(RefCell<Engine>);

    impl Default for EngineModel {
        fn default() -> Self {
            Self::new()
        }
    }

    impl EngineModel {
        /// A fresh engine.
        pub const fn new() -> Self {
            let run = Run {
                buf: [0; 4096],
                len: 0,
                words: 0,
            };
            EngineModel(RefCell::new(Engine {
                cur: run,
                saved: [run; 8],
                nsaved: 0,
                hr: [0; 8],
                nblw: 0,
                digests: 0,
                stuck: 0,
                configured: false,
            }))
        }

        /// Digests computed so far.
        pub fn digests(&self) -> u32 {
            self.0.borrow().digests
        }
    }

    impl HashRegs for EngineModel {
        fn read(&self, offset: usize) -> u32 {
            let mut e = self.0.borrow_mut();
            match offset {
                reg::SR => {
                    // A full block queued and no next word: the real engine
                    // never sets DINIS (a deadlock if waited for).
                    if e.cur.words > 0 && e.cur.words.is_multiple_of(16) {
                        e.stuck += 1;
                        assert!(
                            e.stuck < 1000,
                            "DINIS wait with a full block and no next word"
                        );
                        SR_DCIS
                    } else {
                        SR_DINIS | SR_DCIS
                    }
                }
                o if (reg::HR0..reg::HR0 + 20).contains(&o) => e.hr[(o - reg::HR0) / 4],
                o if o == reg::CSR0 => {
                    let i = e.nsaved as usize % 8;
                    e.saved[i] = e.cur;
                    e.nsaved += 1;
                    i as u32
                }
                _ => 0,
            }
        }

        fn write(&self, offset: usize, value: u32) {
            let mut e = self.0.borrow_mut();
            match offset {
                reg::CR => {
                    // The fields the engine decodes: a reserved bit, another
                    // algorithm, data type or HMAC mode is not modelled (the
                    // engine would compute another digest), so it stops.
                    const WRITABLE: u32 = (1 << 2)
                        | (1 << 3)
                        | (0b11 << CR_DATATYPE_POS)
                        | (1 << 6)
                        | (1 << 13)
                        | (1 << 16)
                        | (0b11 << CR_ALGO_POS);
                    assert_eq!(value & !WRITABLE, 0, "CR: reserved bits {value:#x}");
                    assert_eq!(
                        (value >> CR_ALGO_POS) & 0b11,
                        0b11,
                        "CR: ALGO not SHA-256 ({value:#x})"
                    );
                    assert_eq!(
                        (value >> CR_DATATYPE_POS) & 0b11,
                        0b10,
                        "CR: DATATYPE not bytes ({value:#x})"
                    );
                    assert_eq!(value & (1 << 6), 0, "CR: HMAC mode");
                    e.configured = true;
                    if value & CR_INIT != 0 {
                        e.cur.len = 0;
                        e.cur.words = 0;
                    }
                }
                reg::DIN => {
                    assert!(e.configured, "DIN before CR");
                    e.stuck = 0;
                    let l = e.cur.len;
                    e.cur.buf[l..l + 4].copy_from_slice(&value.to_le_bytes());
                    e.cur.len += 4;
                    e.cur.words += 1;
                }
                reg::STR => {
                    e.nblw = value & 0x1f;
                    if value & STR_DCAL != 0 {
                        if e.nblw != 0 {
                            e.cur.len -= 4 - e.nblw as usize / 8;
                        }
                        let d = Sha256::digest(&e.cur.buf[..e.cur.len]);
                        for (i, h) in e.hr.iter_mut().enumerate() {
                            *h = u32::from_be_bytes([
                                d[4 * i],
                                d[4 * i + 1],
                                d[4 * i + 2],
                                d[4 * i + 3],
                            ]);
                        }
                        e.digests += 1;
                    }
                }
                o if o == reg::CSR0 => {
                    let r = e.saved[value as usize % 8];
                    e.cur = r;
                }
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{CTX, MW, TOPS_LEN, Wide};

    /// n = 16.
    fn n16() -> Wide {
        #[cfg(slh_sha2hw_sets)]
        return Wide(false);
        #[cfg(not(slh_sha2hw_sets))]
        Wide
    }

    /// The C driver's CR value: HASH_CR_ALGO_0 | HASH_CR_ALGO_1 |
    /// HASH_CR_DATATYPE_1 (stm32u5a9xx.h: ALGO at bits 17..18).
    #[test]
    fn cr_is_the_c_drivers() {
        assert_eq!(super::CR_SHA256_BYTES | super::CR_INIT, 0x0006_0024);
    }

    /// The specification of [`super::Stm32Hash::wots_chains`], straight
    /// from the scheme: for each i of `order`, the SHA-256 chain of
    /// PRF(SK.seed) at the PRF ADRSc with word 2 = i and hash address 0,
    /// then the steps of F at the chain ADRSc with word 2 = i and hash
    /// address 0, 1, ..; its end into tops at i times nw words. nw: n in
    /// words (4, or 5 with the n = 20 sets). Returns the digests.
    fn chains_spec(ctx: &[u32; CTX], order: &[u8], tops: &mut [u32], nw: usize) -> u32 {
        use crate::hash::sha256::Sha256;
        let n = 4 * nw;
        let mut digests = 0;
        let mut dig = |aw: &[u32], i: u32, h: u32, v: &mut [u8]| {
            // The seed block (the routine's MW seed words), ADRSc (22
            // bytes: word 2 at 14, the hash address at 18, both
            // big-endian), the value.
            let mut m = [0u8; 64 + 22 + 20];
            for (c, w) in m[..4 * MW].chunks_exact_mut(4).zip(&ctx[..MW]) {
                c.copy_from_slice(&w.to_le_bytes());
            }
            let mut a = [0u8; 24];
            for (c, w) in a.chunks_exact_mut(4).zip(aw) {
                c.copy_from_slice(&w.to_le_bytes());
            }
            a[14..18].copy_from_slice(&i.to_be_bytes());
            a[18..22].copy_from_slice(&h.to_be_bytes());
            m[64..64 + 22].copy_from_slice(&a[..22]);
            m[64 + 22..64 + 22 + n].copy_from_slice(v);
            v.copy_from_slice(&Sha256::digest(&m[..64 + 22 + n])[..n]);
            digests += 1;
        };
        for &i in order {
            let i = u32::from(i);
            let mut v = [0u8; 20];
            let v = &mut v[..n];
            for (c, w) in v.chunks_exact_mut(4).zip(&ctx[MW..2 * MW]) {
                c.copy_from_slice(&w.to_le_bytes());
            }
            dig(&ctx[2 * MW..2 * MW + 6], i, 0, v);
            for h in 0..ctx[CTX - 1] {
                dig(&ctx[2 * MW + 6..2 * MW + 12], i, h, v);
            }
            let at = nw * i as usize;
            for (k, c) in v.chunks_exact(4).enumerate() {
                tops[at + k] = u32::from_le_bytes([c[0], c[1], c[2], c[3]]);
            }
        }
        digests
    }

    /// The WOTS-key routine on the engine model against its specification:
    /// any words (the hash address and word 2's top bytes of the ADRSc
    /// given are not kept), shuffled orders, any step count, short keys.
    #[test]
    fn wots_chains_as_specified() {
        use super::{Stm32Hash, model::EngineModel};
        let mut x = 0x1234_5678u32;
        let mut rnd = move || {
            x ^= x << 13;
            x ^= x >> 17;
            x ^= x << 5;
            x
        };
        let cases = [(35, 15), (35, 0), (5, 1), (7, 3), (1, 255), (16, 16)];
        #[cfg(not(slh_sha2hw_sets))]
        let cases = cases.map(|c| (c, Wide));
        // n = 16 and, with the n = 20 sets, n = 20 (Bonsai's 53 chains).
        #[cfg(slh_sha2hw_sets)]
        let cases = cases
            .map(|c| (c, Wide(false)))
            .into_iter()
            .chain([(35, 15), (53, 7), (40, 15), (1, 255), (5, 0)].map(|c| (c, Wide(true))));
        for ((len, steps), wide) in cases {
            let nw = wide.words();
            let hw = Stm32Hash::new(EngineModel::new());
            let mut ctx = [0u32; CTX];
            for w in ctx[..CTX - 2].iter_mut() {
                *w = rnd();
            }
            ctx[CTX - 2] = len as u32;
            ctx[CTX - 1] = steps;
            let mut order = [0u8; TOPS_LEN];
            for (i, o) in order.iter_mut().enumerate() {
                *o = i as u8;
            }
            for i in (1..len).rev() {
                order.swap(i, rnd() as usize % (i + 1));
            }
            let mut c1 = ctx;
            let (mut t1, mut t2) = ([0u32; TOPS_LEN * MW], [0u32; TOPS_LEN * MW]);
            hw.wots_chains(&mut c1, &order[..len], &mut t1[..nw * len], wide);
            let digests = chains_spec(&ctx, &order[..len], &mut t2[..nw * len], nw);
            assert_eq!(t1, t2, "{len} chains of {steps} steps");
            assert_eq!(digests, len as u32 * (steps + 1));
            assert_eq!(hw.regs().digests(), digests);
            // PK.seed, SK.seed, the counts and the ADRSc bytes before word
            // 2 are as given.
            let (prf, chain) = (2 * MW, 2 * MW + 6);
            assert_eq!(c1[..prf + 3], ctx[..prf + 3]);
            assert_eq!(c1[chain..chain + 3], ctx[chain..chain + 3]);
            assert_eq!(c1[CTX - 2..], ctx[CTX - 2..]);
        }
    }

    /// An index outside `tops` stops the routine.
    #[test]
    #[should_panic]
    fn wots_chains_index_outside_tops() {
        use super::{Stm32Hash, model::EngineModel};
        let hw = Stm32Hash::new(EngineModel::new());
        let mut ctx = [7u32; CTX];
        ctx[CTX - 1] = 15;
        let mut tops = [0u32; 8];
        hw.wots_chains(&mut ctx, &[1, 2], &mut tops, n16());
    }

    /// Before its chain: the chains before it are computed, no digest
    /// more.
    #[test]
    fn wots_chains_stops_before_the_chain() {
        extern crate std;
        use super::{Stm32Hash, model::EngineModel};
        use std::panic::{AssertUnwindSafe, catch_unwind};
        let hw = Stm32Hash::new(EngineModel::new());
        let mut ctx = [7u32; CTX];
        ctx[CTX - 1] = 15;
        let mut tops = [0u32; 8];
        let r = catch_unwind(AssertUnwindSafe(|| {
            hw.wots_chains(&mut ctx, &[1, 2, 0], &mut tops, n16());
        }));
        assert!(r.is_err());
        assert_eq!(hw.regs().digests(), 16);
        assert_eq!(tops[..4], [0; 4]);
        assert_ne!(tops[4..], [0; 4]);
    }

    /// More steps than a byte's w has: refused.
    #[test]
    #[should_panic]
    fn wots_chains_steps_of_a_byte() {
        use super::{Stm32Hash, model::EngineModel};
        let hw = Stm32Hash::new(EngineModel::new());
        let mut ctx = [7u32; CTX];
        ctx[CTX - 1] = 256;
        let mut tops = [0u32; 4];
        hw.wots_chains(&mut ctx, &[0], &mut tops, n16());
    }
}
