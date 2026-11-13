use core::num::Saturating;
use core::ops::Range;

#[cfg(feature = "translations")]
use spin::RwLockReadGuard;

#[cfg(feature = "translations")]
use crate::translations::flash;
#[cfg(feature = "translations")]
use crate::translations::Translations;
use crate::ui::constant;
use crate::ui::geometry::Offset;
#[cfg(not(feature = "bootloader"))]
use crate::ui::geometry::{Point, Rect};
use crate::ui::shape::{Bitmap, BitmapFormat};

#[cfg(feature = "ui_font_kerning")]
/// Two-level kerning lookup table.
/// `index` is sorted by left character, enabling binary search.
/// Each entry stores `(left_char, count)` — the number of right-char pairs that
/// follow. The start offset in `pairs` is the sum of counts for all preceding
/// index entries.
#[derive(PartialEq, Eq)]
pub struct KerningTable {
    pub index: &'static [(u8, u8)], // (left_char, count), sorted by left_char
    pub pairs: &'static [(u8, i8)], // (right_char, kern_value)
}

#[cfg(feature = "ui_font_kerning")]
impl KerningTable {
    pub fn get(&self, left: u8, right: u8) -> i8 {
        let mut offset = 0usize;
        for &(l, count) in self.index {
            let next_offset = offset + usize::from(count);
            if l == left {
                for &(r, v) in &self.pairs[offset..next_offset] {
                    if r == right {
                        return v;
                    }
                }
                return 0;
            }
            if l > left {
                break; // index is sorted
            }
            offset = next_offset;
        }
        0
    }
}

/// Font information structure containing metadata and pointers to font data
#[derive(PartialEq, Eq)]
pub struct FontInfo {
    pub translation_blob_idx: u16,
    pub height: i16,
    pub max_height: i16,
    pub baseline: i16,
    pub glyph_data: &'static [&'static [u8]],
    /// Inverted `?`, drawn by the bootloader for chars the font cannot print.
    pub glyph_nonprintable: &'static [u8],
    #[cfg(feature = "ui_font_kerning")]
    pub kernings: Option<&'static KerningTable>,
}
/// Convenience type for font references defined in the `fonts` module.
pub type Font = &'static FontInfo;

/// Representation of a single glyph.
/// We use standard typographic terms. For a nice explanation, see, e.g.,
/// the FreeType docs at https://www.freetype.org/freetype2/docs/glyphs/glyphs-3.html
pub struct Glyph<'a> {
    /// Total width of the glyph itself
    pub width: i16,
    /// Total height of the glyph itself
    pub height: i16,
    /// Advance - how much to move the cursor after drawing this glyph
    pub adv: i16,
    /// Left-side horizontal bearing
    pub bearing_x: i16,
    /// Top-side vertical bearing
    pub bearing_y: i16,
    data: &'a [u8],
}

impl<'a> Glyph<'a> {
    /// Creates a new `Glyph` from a byte slice containing font data.
    ///
    /// Expected data format (bytes):
    /// - 0: glyph width
    /// - 1: glyph height
    /// - 2: advance width
    /// - 3: x-bearing
    /// - 4: y-bearing
    /// - 5...: bitmap data, packed according to FONT_BPP (bits per pixel)
    pub fn load(data: &'a [u8]) -> Self {
        let width = i16::from(data[0]);
        let height = i16::from(data[1]);

        let size = calculate_glyph_size(data);
        // This should check for equality but due to a previous bug in font generator,
        // some glyphs in older translation blobs might have a trailing zero byte.
        ensure!(data.len() >= size, "Invalid glyph data size");
        Glyph {
            width,
            height,
            adv: i16::from(data[2]),
            bearing_x: i16::from(data[3]),
            bearing_y: i16::from(data[4]),
            data: &data[5..],
        }
    }

    /// Space between the right edge of the glyph and the left edge of the next
    /// bounding box.
    pub const fn right_side_bearing(&self) -> i16 {
        self.adv - self.width - self.bearing_x
    }

    pub fn unpack_bpp1(&self, a: i16) -> u8 {
        let c_data = self.data[(a / 8) as usize];
        ((c_data >> (7 - (a % 8))) & 0x01) * 15
    }

    pub fn unpack_bpp2(&self, a: i16) -> u8 {
        let c_data = self.data[(a / 4) as usize];
        ((c_data >> (6 - (a % 4) * 2)) & 0x03) * 5
    }

    pub fn unpack_bpp4(&self, a: i16) -> u8 {
        let c_data = self.data[(a / 2) as usize];
        (c_data >> (4 - (a % 2) * 4)) & 0x0F
    }

    pub fn unpack_bpp8(&self, a: i16) -> u8 {
        let c_data = self.data[a as usize];
        c_data >> 4
    }

    pub fn bitmap(&self) -> Bitmap<'a> {
        match constant::FONT_BPP {
            1 => unwrap!(Bitmap::new(
                BitmapFormat::MONO1P,
                None,
                Offset::new(self.width, self.height),
                None,
                self.data,
            )),
            4 => unwrap!(Bitmap::new(
                BitmapFormat::MONO4,
                None,
                Offset::new(self.width, self.height),
                None,
                self.data,
            )),
            _ => unimplemented!(),
        }
    }
}

/// A provider of font glyphs and their metadata.
///
/// Manages access to font resources and handles UTF-8 character glyphs
///
/// The provider holds necessary lock for accessing translation data
/// and is typically used through the `FontInfo::with_glyph_data` method
/// to ensure proper resource cleanup.
///
/// # Example
/// ```
/// let font = FONT_NORMAL;
/// font.with_glyph_data(|data| {
///     let repr = data.get_char_repr('A');
///     // use repr...
/// });
/// ```
pub struct GlyphData {
    font: Font,
    #[cfg(feature = "translations")]
    translations_guard: Option<RwLockReadGuard<'static, Option<Translations<'static>>>>,
}

impl GlyphData {
    /// Code points in the font's own glyph table, from `' '` at
    /// `glyph_data[0]` (`ASCII` in `gen_font.py`). Glyphs from its end on come
    /// from the translations blob.
    pub const ASCII_GLYPHS: Range<u16> = 0x20..0x7F;

    fn new(font: Font) -> Self {
        #[cfg(feature = "translations")]
        let translations_guard = flash::get().ok();

        Self {
            font,
            #[cfg(feature = "translations")]
            translations_guard,
        }
    }

    /// How `ch` is drawn: with its own glyph, or as its [`CodePoint`] if the
    /// font cannot print it. Code points do not fit in the bootloader's flash,
    /// so it draws the font's nonprintable glyph instead.
    pub fn get_char_repr(&self, ch: char) -> CharRepr<'_> {
        let ch = match ch {
            '\u{00a0}' => '\u{0020}',
            c => c,
        };
        match self.get_glyph_data(ch) {
            Some(gl_data) => CharRepr::Glyph(Glyph::load(gl_data)),
            #[cfg(feature = "bootloader")]
            None => CharRepr::Glyph(Glyph::load(self.font.glyph_nonprintable)),
            #[cfg(not(feature = "bootloader"))]
            None => CharRepr::CodePoint(CodePoint {
                data: self,
                codepoint: u32::from(ch),
            }),
        }
    }

    /// The font's own glyph for `ch`, if it can print it.
    fn get_glyph_data(&self, ch: char) -> Option<&[u8]> {
        let codepoint = u16::try_from(ch).ok()?;

        if Self::ASCII_GLYPHS.contains(&codepoint) {
            // ASCII character
            let offset = codepoint - Self::ASCII_GLYPHS.start;
            Some(self.font.glyph_data[offset as usize])
        } else {
            #[cfg(feature = "translations")]
            {
                if codepoint >= Self::ASCII_GLYPHS.end {
                    // UTF8 character from embedded blob
                    return self
                        .translations_guard
                        .as_ref()
                        .and_then(|guard| guard.as_ref())
                        .and_then(|translations| {
                            translations.get_utf8_glyph(codepoint, self.font.translation_blob_idx)
                        });
                }
            }
            None
        }
    }
}

/// How a single char is drawn.
pub enum CharRepr<'a> {
    /// The font's own glyph for the char.
    Glyph(Glyph<'a>),
    /// The char's code point, if the font cannot print the char.
    #[cfg(not(feature = "bootloader"))]
    CodePoint(CodePoint<'a>),
}

impl CharRepr<'_> {
    /// Advance - how much to move the cursor after drawing the char
    pub fn adv(&self) -> i16 {
        match self {
            Self::Glyph(glyph) => glyph.adv,
            #[cfg(not(feature = "bootloader"))]
            Self::CodePoint(code_point) => code_point.adv(),
        }
    }

    /// Left-side horizontal bearing
    pub fn bearing_x(&self) -> i16 {
        match self {
            Self::Glyph(glyph) => glyph.bearing_x,
            #[cfg(not(feature = "bootloader"))]
            Self::CodePoint(_) => CodePoint::MARGIN,
        }
    }

    /// Space between the right edge of the char and the left edge of the
    /// next bounding box.
    pub fn right_side_bearing(&self) -> i16 {
        match self {
            Self::Glyph(glyph) => glyph.right_side_bearing(),
            #[cfg(not(feature = "bootloader"))]
            Self::CodePoint(_) => CodePoint::MARGIN,
        }
    }

    /// Height of the char above the baseline
    pub fn ascent(&self) -> i16 {
        match self {
            Self::Glyph(glyph) => glyph.bearing_y,
            #[cfg(not(feature = "bootloader"))]
            Self::CodePoint(code_point) => code_point.ascent(),
        }
    }

    /// Depth of the char below the baseline
    pub fn descent(&self) -> i16 {
        match self {
            Self::Glyph(glyph) => glyph.height - glyph.bearing_y,
            #[cfg(not(feature = "bootloader"))]
            Self::CodePoint(code_point) => code_point.descent(),
        }
    }
}

/// A char that the font cannot print, drawn as its code point (`U+XXXX`, at
/// least four hex digits) on a filled box. No printable char is drawn as a
/// filled box, so a code point cannot be mistaken for ordinary text. The only
/// exceptions are the manually trimmed fonts, which draw the chars they lack
/// as an inverted `?`.
#[cfg(not(feature = "bootloader"))]
pub struct CodePoint<'a> {
    data: &'a GlyphData,
    codepoint: u32,
}

#[cfg(not(feature = "bootloader"))]
impl<'a> CodePoint<'a> {
    /// Space around the box.
    const MARGIN: i16 = 1;

    /// Glyphs of `U+XXXX`.
    pub fn glyphs(&self) -> impl Iterator<Item = Glyph<'a>> {
        let (data, codepoint) = (self.data, self.codepoint);
        // TODO: use `codepoint.bit_width()` once we update to Rust 1.97
        let digits = (u32::BITS - codepoint.leading_zeros()).div_ceil(4).max(4);
        let hex = (0..digits).rev().map(move |i| {
            unwrap!(char::from_digit((codepoint >> (4 * i)) & 0xf, 16)).to_ascii_uppercase()
        });
        ['U', '+']
            .into_iter()
            .chain(hex)
            .map(move |c| Glyph::load(unwrap!(data.get_glyph_data(c))))
    }

    /// Space between the box and the glyphs inside it.
    pub fn padding(&self) -> i16 {
        (self.data.font.height / 10).max(1)
    }

    /// The box of the code point drawn at `pos` on the baseline.
    pub fn frame(&self, pos: Point) -> Rect {
        Rect::new(
            Point::new(pos.x + Self::MARGIN, pos.y - self.ascent()),
            Point::new(pos.x + self.adv() - Self::MARGIN, pos.y + self.descent()),
        )
    }

    fn adv(&self) -> i16 {
        let text_width: i16 = self.glyphs().map(|glyph| glyph.adv).sum();
        text_width + 2 * (self.padding() + Self::MARGIN)
    }

    fn ascent(&self) -> i16 {
        let ascent = self.glyphs().map(|glyph| glyph.bearing_y).max();
        ascent.unwrap_or(0) + self.padding()
    }

    fn descent(&self) -> i16 {
        let descent = self
            .glyphs()
            .map(|glyph| glyph.height - glyph.bearing_y)
            .max();
        descent.unwrap_or(0).max(0) + self.padding()
    }
}

fn calculate_glyph_size(header: &[u8]) -> usize {
    let width = i16::from(header[0]);
    let height = i16::from(header[1]);

    let data_bytes = match constant::FONT_BPP {
        1 => (width * height + 7) / 8, // packed bits
        2 => (width * height + 3) / 4, // packed bits
        4 => (width + 1) / 2 * height, // row aligned to bytes
        8 => width * height,
        _ => fatal_error!("Unsupported font bpp"),
    };

    5 + data_bytes as usize // header (5 bytes) + bitmap data
}

impl FontInfo {
    /// Supports UTF8 characters
    pub fn text_width(&'static self, text: &str) -> i16 {
        // Really long text makes width overflow into negative values.
        // It's better to return i16::MAX in that case.
        let mut width = Saturating(0);
        let mut prev_char: Option<char> = None;

        for c in text.chars() {
            width += prev_char.map_or(0, |left| i16::from(self.get_kerning(left, c)));
            width += self.char_width(c);
            prev_char = Some(c);
        }
        width.0
    }

    /// Width of the text that is visible.
    /// Not including the spaces before the first and after the last character.
    pub fn visible_text_width(&'static self, text: &str) -> i16 {
        if text.is_empty() {
            // No text, no width.
            return 0;
        }

        let (first_char_bearing, last_char_bearing) = self.with_glyph_data(|data| {
            let first = text
                .chars()
                .next()
                .map_or(0, |c| data.get_char_repr(c).bearing_x());
            let last = text
                .chars()
                .next_back()
                .map_or(0, |c| data.get_char_repr(c).right_side_bearing());
            (first, last)
        });

        // Strip leftmost and rightmost spaces/bearings/margins.
        self.text_width(text) - first_char_bearing - last_char_bearing
    }

    /// Calculates the height of visible text.
    ///
    /// It determines this height by finding the highest
    /// pixel above the baseline and the lowest pixel below the baseline among
    /// the glyphs representing the characters in the provided text.
    pub fn visible_text_height(&'static self, text: &str) -> i16 {
        let (mut ascent, mut descent) = (0, 0);
        self.with_glyph_data(|data| {
            for c in text.chars() {
                let repr = data.get_char_repr(c);
                ascent = ascent.max(repr.ascent());
                descent = descent.max(repr.descent());
            }
        });
        ascent + descent
    }
    #[cfg(feature = "ui_font_kerning")]
    pub fn get_kerning(&'static self, left_ch: char, right_ch: char) -> i8 {
        let Some(left) = u16::try_from(left_ch).ok() else {
            return 0;
        };
        let Some(right) = u16::try_from(right_ch).ok() else {
            return 0;
        };

        if !left_ch.is_ascii() || !right_ch.is_ascii() {
            #[cfg(feature = "translations")]
            {
                return self.with_glyph_data(|data| {
                    data.translations_guard
                        .as_ref()
                        .and_then(|guard| guard.as_ref())
                        .and_then(|translations| {
                            translations.get_utf8_kernings(left, right, self.translation_blob_idx)
                        })
                        .unwrap_or(0)
                });
            }
        } else {
            let left = left as u8;
            let right = right as u8;

            if let Some(table) = self.kernings {
                return table.get(left, right);
            }
        }
        0
    }

    #[cfg(not(feature = "ui_font_kerning"))]
    pub fn get_kerning(&'static self, _left_ch: char, _right_ch: char) -> i8 {
        0
    }

    /// Calculates the height of text containing both uppercase
    /// and lowercase characters.
    ///
    /// This function computes the height of a string containing both
    /// uppercase and lowercase characters of the given font.
    pub fn allcase_text_height(&'static self) -> i16 {
        self.visible_text_height("Ay")
    }

    /// Returning the x-bearing (offset) of the first character.
    /// Useful to enforce that the text is positioned correctly (e.g. centered).
    pub fn start_x_bearing(&'static self, text: &str) -> i16 {
        if text.is_empty() {
            return 0;
        }

        text.chars().next().map_or(0, |c| {
            self.with_glyph_data(|data| data.get_char_repr(c).bearing_x())
        })
    }

    pub fn char_width(&'static self, ch: char) -> i16 {
        self.with_glyph_data(|data| data.get_char_repr(ch).adv())
    }

    pub const fn text_height(&'static self) -> i16 {
        self.height
    }

    pub const fn text_max_height(&'static self) -> i16 {
        self.max_height
    }

    pub const fn text_baseline(&'static self) -> i16 {
        self.baseline
    }

    pub const fn line_height(&'static self) -> i16 {
        constant::LINE_SPACE + self.text_height()
    }

    /// Helper functions for **horizontal** text centering.
    ///
    /// The `text` is centered between `start` and `end`.
    ///
    /// Returns x-coordinate of the centered text start (including left
    /// bearing).
    pub fn horz_center(&'static self, start: i16, end: i16, text: &str) -> i16 {
        (start + end - self.visible_text_width(text)) / 2 - self.start_x_bearing(text)
    }

    /// Helper functions for **vertical** text centering.
    ///
    /// The `text` is centered between `start` and `end`.
    ///
    /// Returns y-coordinate of the centered text baseline.
    pub fn vert_center(&'static self, start: i16, end: i16, text: &str) -> i16 {
        (start + end + self.visible_text_height(text)) / 2
    }

    /// Safely manages temporary access to glyph data without risking
    /// translation lock deadlocks. See `GlyphData` for more details.
    pub fn with_glyph_data<T, F>(&'static self, f: F) -> T
    where
        F: FnOnce(&GlyphData) -> T,
    {
        // Create a new GlyphData instance that will be dropped at the end of this
        // function, releasing any translations lock
        let glyph_data = GlyphData::new(self);
        f(&glyph_data)
    }

    /// Get the longest prefix of a given `text` (breaking at word boundaries)
    /// that will fit into the area `width` pixels wide.
    pub fn longest_prefix<'a>(&'static self, width: i16, text: &'a str) -> &'a str {
        let mut prev_word_boundary = 0;
        let mut text_width = 0;
        self.with_glyph_data(|data| {
            for (i, c) in text.char_indices() {
                let c_width = data.get_char_repr(c).adv();
                if text_width + c_width > width {
                    // Another character would not fit => split at the previous word boundary
                    return &text[0..prev_word_boundary];
                }
                if c == ' ' {
                    prev_word_boundary = i;
                }
                text_width += c_width;
            }
            text // the whole text fits
        })
    }

    /// Get the longest prefix of a given `text` (breaking at letter boundaries)
    /// that will fit into the area `width` pixels wide.
    pub fn longest_prefix_break_words<'a>(&'static self, width: i16, text: &'a str) -> &'a str {
        let mut prefix = text;
        loop {
            if self.text_width(prefix) <= width {
                return prefix;
            }
            // remove exactly one UTF-8 char from the end
            if let Some((i, _)) = prefix.char_indices().next_back() {
                if i == 0 {
                    return "";
                }
                debug_assert!(prefix.is_char_boundary(i));
                prefix = &prefix[..i];
            } else {
                return ""; // empty string
            }
        }
    }

    /// Get the length of the longest suffix from a given `text`
    /// that will fit into the area `width` pixels wide.
    pub fn longest_suffix(&'static self, width: i16, text: &str) -> usize {
        let mut text_width = 0;

        self.with_glyph_data(|data| {
            for (chars_from_right, c) in text.chars().rev().enumerate() {
                let char_width = data.get_char_repr(c).adv();
                if text_width + char_width > width {
                    // Another character cannot be fitted, we're done.
                    return chars_from_right;
                }
                text_width += char_width;
            }
            text.len() // it fits in its entirety
        })
    }

    pub fn visible_text_height_ex(&'static self, text: &str) -> (i16, i16) {
        let (mut ascent, mut descent) = (0, 0);
        self.with_glyph_data(|data| {
            for c in text.chars() {
                let repr = data.get_char_repr(c);
                ascent = ascent.max(repr.ascent());
                descent = descent.max(repr.descent());
            }
            (ascent, descent)
        })
    }
}

pub trait GlyphMetrics {
    fn char_width(&self, ch: char) -> i16;
    fn text_width(&self, text: &str) -> i16;
    fn line_height(&self) -> i16;
    fn get_kerning(&self, _left: char, _right: char) -> i16;
}

impl GlyphMetrics for Font {
    fn char_width(&self, ch: char) -> i16 {
        FontInfo::char_width(self, ch)
    }

    fn text_width(&self, text: &str) -> i16 {
        FontInfo::text_width(self, text)
    }

    fn line_height(&self) -> i16 {
        FontInfo::line_height(self)
    }

    fn get_kerning(&self, left: char, right: char) -> i16 {
        FontInfo::get_kerning(self, left, right).into()
    }
}

#[cfg(test)]
pub mod tests {

    #[cfg(feature = "ui_font_kerning")]
    mod kerning_table_tests {
        use super::super::KerningTable;

        // index: (left_char, count), pairs: (right_char, kern_value)
        // 'A'=65, 'V'=86, 'T'=84, 'W'=87
        static INDEX: &[(u8, u8)] = &[
            (b'A', 2), // pairs[0..2]
            (b'T', 1), // pairs[2..3]
        ];
        static PAIRS: &[(u8, i8)] = &[
            (b'V', -3), // A + V
            (b'W', -2), // A + W
            (b'A', -4), // T + A
        ];

        fn table() -> KerningTable {
            KerningTable {
                index: INDEX,
                pairs: PAIRS,
            }
        }

        #[test]
        fn found_returns_kern_value() {
            let t = table();
            assert_eq!(t.get(b'A', b'V'), -3);
            assert_eq!(t.get(b'A', b'W'), -2);
            assert_eq!(t.get(b'T', b'A'), -4);
        }

        #[test]
        fn left_found_right_missing_returns_zero() {
            let t = table();
            assert_eq!(t.get(b'A', b'X'), 0);
            assert_eq!(t.get(b'T', b'V'), 0);
        }

        #[test]
        fn left_missing_returns_zero() {
            let t = table();
            assert_eq!(t.get(b'B', b'V'), 0);
            assert_eq!(t.get(b'Z', b'A'), 0);
        }

        #[test]
        fn early_exit_on_sorted_index() {
            // 'A' < 'T', so querying 'B' (between them) must still return 0
            // and not match 'T'
            let t = table();
            assert_eq!(t.get(b'B', b'A'), 0);
        }

        #[test]
        fn empty_table_returns_zero() {
            let t = KerningTable {
                index: &[],
                pairs: &[],
            };
            assert_eq!(t.get(b'A', b'V'), 0);
        }
    }

    cfg_if::cfg_if! {
        if #[cfg(feature = "layout_bolt")] {
            pub use crate::ui::layout_bolt::fonts::FONT_NORMAL as FONT;
        } else if #[cfg(feature = "layout_caesar")] {
            pub use crate::ui::layout_caesar::fonts::FONT_NORMAL as FONT;
        } else if #[cfg(feature = "layout_delizia")] {
            pub use crate::ui::layout_delizia::fonts::FONT_DEMIBOLD as FONT;
        } else if #[cfg(feature = "layout_eckhart")] {
            pub use crate::ui::layout_eckhart::fonts::FONT_SATOSHI_MEDIUM_26 as FONT;
        } else {
            compile_error!("Non supported layout feature enabled");
        }
    }

    #[test]
    fn longest_prefix_break_words_ascii() {
        let text = "Hello world";

        let w_h = FONT.text_width("H");
        let w_hello = FONT.text_width("Hello");
        let w_full = FONT.text_width(text);

        assert_eq!(FONT.longest_prefix_break_words(-10, text), "");
        assert_eq!(FONT.longest_prefix_break_words(0, text), "");
        assert_eq!(FONT.longest_prefix_break_words(w_h - 1, text), "");
        assert_eq!(FONT.longest_prefix_break_words(w_h, text), "H");

        // Just below "Hello" fits "Hell"
        assert_eq!(FONT.longest_prefix_break_words(w_hello - 1, text), "Hell");
        assert_eq!(FONT.longest_prefix_break_words(w_hello, text), "Hello");

        // Exact full width and bigger should return the whole string
        assert_eq!(FONT.longest_prefix_break_words(w_full, text), text);
        assert_eq!(FONT.longest_prefix_break_words(w_full + 1, text), text);
    }

    #[test]
    fn longest_prefix_break_words_unicode() {
        let text = "Ačéà";

        // Pick checkpoints
        let p1 = &text[.."A".len()];
        let p2 = &text[.."Ač".len()];
        let p3 = &text[.."Ačé".len()];
        let w1 = FONT.text_width(p1);
        let w2 = FONT.text_width(p2);
        let w3 = FONT.text_width(p3);
        let w_full = FONT.text_width(text);

        // Below first char → empty; at first char → that char
        assert_eq!(FONT.longest_prefix_break_words(0, text), "");
        assert_eq!(FONT.longest_prefix_break_words(w1 - 1, text), "");
        assert_eq!(FONT.longest_prefix_break_words(w1, text), p1);

        // Subsequent boundaries
        assert_eq!(FONT.longest_prefix_break_words(w2 - 1, text), p1);
        assert_eq!(FONT.longest_prefix_break_words(w2, text), p2);
        assert_eq!(FONT.longest_prefix_break_words(w3 - 1, text), p2);
        assert_eq!(FONT.longest_prefix_break_words(w3, text), p3);

        // Full width or larger → full text
        assert_eq!(FONT.longest_prefix_break_words(w_full, text), text);
        assert_eq!(
            FONT.longest_prefix_break_words(w_full.saturating_add(500), text),
            text
        );
    }

    #[test]
    #[cfg(not(feature = "bootloader"))]
    fn get_char_repr_unprintable_is_code_point() {
        use super::{CharRepr, GlyphData};

        fn code_point(data: &GlyphData, ch: char) -> Option<Vec<&[u8]>> {
            match data.get_char_repr(ch) {
                CharRepr::Glyph(_) => None,
                CharRepr::CodePoint(code_point) => {
                    Some(code_point.glyphs().map(|g| g.data).collect())
                }
            }
        }

        fn glyphs<'a>(data: &'a GlyphData, text: &str) -> Option<Vec<&'a [u8]>> {
            text.chars()
                .map(|c| match data.get_char_repr(c) {
                    CharRepr::Glyph(glyph) => Some(glyph.data),
                    CharRepr::CodePoint(_) => None,
                })
                .collect()
        }

        // A char the font cannot print is drawn as `U+XXXX` in a box. In
        // particular, a char outside the BMP (Basic Multilingual Plane) must not
        // alias the BMP glyph sharing its low 16 bits (e.g. U+10041 rendering as
        // 'A').
        FONT.with_glyph_data(|data| {
            assert_eq!(code_point(data, 'A'), None);
            assert_eq!(code_point(data, '\t'), glyphs(data, "U+0009"));
            assert_eq!(code_point(data, '\0'), glyphs(data, "U+0000"));
            assert_eq!(code_point(data, '\x1f'), glyphs(data, "U+001F"));
            assert_eq!(code_point(data, '\x20'), None);
            assert_eq!(code_point(data, '\x7e'), None);
            assert_eq!(code_point(data, '\x7f'), glyphs(data, "U+007F"));
            assert_eq!(code_point(data, '\u{10041}'), glyphs(data, "U+10041"));
            assert_eq!(code_point(data, '\u{10ffff}'), glyphs(data, "U+10FFFF"));
        });
    }
}
