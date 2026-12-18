#[cfg(not(feature = "bootloader"))]
use crate::ui::display::font::GlyphData;
use crate::ui::display::toif::Icon;
use crate::ui::display::{Color, Font, GlyphMetrics};
use crate::ui::geometry::{Alignment, Alignment2D, Dimensions, Offset, Point, Rect};
use crate::ui::shape::{self, Renderer};

const ELLIPSIS: &str = "...";

#[derive(PartialEq, Eq, Copy, Clone)]
pub enum LineBreaking {
    /// Break line only at whitespace, if possible. If we don't find any
    /// whitespace, break words.
    BreakAtWhitespace,
    /// Break words, adding a hyphen before the line-break. Does not use any
    /// smart algorithm, just char-by-char.
    BreakWordsAndInsertHyphen,
    /// Break words char-by-char, don't insert hyphens.
    BreakWordsNoHyphen,
}

#[derive(PartialEq, Eq, Copy, Clone)]
pub enum PageBreaking {
    /// Stop after hitting the bottom-right edge of the bounds.
    Cut,
    /// Before stopping at the bottom-right edge, insert ellipsis to signify
    /// more content is available, but only if no hyphen has been inserted yet.
    CutAndInsertEllipsis,
    /// Same as `CutAndInsertEllipsis` but also insert an ellipsis/icon at the
    /// beginning of the next page.
    CutAndInsertEllipsisBoth,
}

/// Visual instructions for laying out a formatted block of text.
#[derive(Copy, Clone)]
pub struct TextLayout {
    /// Bounding box restricting the layout dimensions.
    pub bounds: Rect,

    /// Additional space before beginning of text, can be negative to shift text
    /// upwards.
    pub padding_top: i16,
    /// Additional space between end of text and bottom of bounding box, can be
    /// negative.
    pub padding_bottom: i16,

    /// Fonts, colors, line/page breaking behavior.
    pub style: TextStyle,
    /// Horizontal alignment.
    pub align: Alignment,

    /// Whether to draw "..." (or an icon) at the beginning.
    pub continues_from_prev_page: bool,
}

/// Configuration for chunkifying the text into smaller parts.
#[derive(PartialEq, Eq, Copy, Clone)]
pub struct Chunks {
    /// How many characters will be grouped in one chunk.
    pub chunk_size: u8,
    /// How big will be the space between chunks (in pixels).
    pub x_offset: i16,
    /// Maximum amount of rows on one page, if any.
    pub max_rows: Option<u8>,
}

impl Chunks {
    pub const fn new(chunk_size: u8, x_offset: i16) -> Self {
        Chunks {
            chunk_size,
            x_offset,
            max_rows: None,
        }
    }

    pub const fn with_max_rows(mut self, max_rows: u8) -> Self {
        self.max_rows = Some(max_rows);
        self
    }
}

#[derive(PartialEq, Eq, Copy, Clone)]
pub struct TextStyle {
    /// Text font ID.
    pub text_font: Font,
    /// Text color.
    pub text_color: Color,
    /// Background color.
    pub background_color: Color,

    /// Foreground color used for drawing the hyphen.
    pub hyphen_color: Color,
    /// Foreground color used for drawing the ellipsis.
    pub ellipsis_color: Color,

    /// Optional icon shown as ellipsis, including its margin from text.
    pub ellipsis_icon: Option<(Icon, i16)>,
    /// Optional icon to signal content continues from previous page,
    /// including text margin.
    pub prev_page_ellipsis_icon: Option<(Icon, i16)>,

    /// Specifies which line-breaking strategy to use.
    pub line_breaking: LineBreaking,
    /// Specifies what to do at the end of the page.
    pub page_breaking: PageBreaking,

    /// Optionally chunkify all the text with a specified chunk
    /// size and pixel offset for the next chunk. Only printable ASCII
    /// text is chunkified, see `TextLayout::layout_text`.
    pub chunks: Option<Chunks>,

    /// Optionally increase the vertical space between text lines
    /// (can be even negative, in which case it will decrease it).
    pub line_spacing: i16,
}

impl TextStyle {
    pub const fn new(
        text_font: Font,
        text_color: Color,
        background_color: Color,
        hyphen_color: Color,
        ellipsis_color: Color,
    ) -> Self {
        TextStyle {
            text_font,
            text_color,
            background_color,
            hyphen_color,
            ellipsis_color,
            ellipsis_icon: None,
            prev_page_ellipsis_icon: None,
            line_breaking: LineBreaking::BreakAtWhitespace,
            page_breaking: PageBreaking::CutAndInsertEllipsis,
            chunks: None,
            line_spacing: 0,
        }
    }

    pub const fn with_line_breaking(mut self, line_breaking: LineBreaking) -> Self {
        self.line_breaking = line_breaking;
        self
    }

    pub const fn with_page_breaking(mut self, page_breaking: PageBreaking) -> Self {
        self.page_breaking = page_breaking;
        self
    }

    /// Adding optional icon shown instead of "..." ellipsis.
    pub const fn with_ellipsis_icon(mut self, icon: Icon, margin: i16) -> Self {
        self.ellipsis_icon = Some((icon, margin));
        self
    }

    /// Adding optional icon signalling content continues from previous page.
    pub const fn with_prev_page_icon(mut self, icon: Icon, margin: i16) -> Self {
        self.prev_page_ellipsis_icon = Some((icon, margin));
        self
    }

    /// Adding optional chunkification to the text.
    pub const fn with_chunks(mut self, chunks: Chunks) -> Self {
        self.chunks = Some(chunks);
        self
    }

    /// Adding optional change of vertical line spacing.
    pub const fn with_line_spacing(mut self, line_spacing: i16) -> Self {
        self.line_spacing = line_spacing;
        self
    }

    fn ellipsis_width(&self) -> i16 {
        if let Some((icon, margin)) = self.ellipsis_icon {
            icon.toif.width() + margin
        } else {
            self.text_font.text_width(ELLIPSIS)
        }
    }

    fn prev_page_ellipsis_width(&self) -> i16 {
        if let Some((icon, margin)) = self.prev_page_ellipsis_icon {
            icon.toif.width() + margin
        } else {
            self.text_font.text_width(ELLIPSIS)
        }
    }

    fn prev_page_ellipsis_width_no_margin(&self) -> i16 {
        if let Some((icon, _)) = self.prev_page_ellipsis_icon {
            icon.toif.width()
        } else {
            self.text_font.text_width(ELLIPSIS)
        }
    }
}

impl TextLayout {
    /// Create a new text layout, with empty size and default text parameters
    /// filled from `T`.
    pub const fn new(style: TextStyle) -> Self {
        Self {
            bounds: Rect::zero(),
            padding_top: 0,
            padding_bottom: 0,
            style,
            align: Alignment::Start,
            continues_from_prev_page: false,
        }
    }

    pub const fn with_bounds(mut self, bounds: Rect) -> Self {
        self.bounds = bounds;
        self
    }

    pub const fn with_align(mut self, align: Alignment) -> Self {
        self.align = align;
        self
    }

    /// Baseline `Point` where we are starting to draw the text.
    pub fn initial_cursor(&self) -> Point {
        let font = &self.style.text_font;
        self.bounds.top_left()
            + Offset::y(font.text_max_height() - font.text_baseline() + self.padding_top)
    }

    /// Trying to fit the content on the current screen.
    pub fn fit_text(&self, text: &str) -> LayoutFit {
        self.layout_text(text, &mut self.initial_cursor(), &mut TextNoOp)
    }

    /// Draw as much text as possible on the current screen.
    pub fn render_text<'s>(
        &self,
        text: &str,
        target: &mut impl Renderer<'s>,
        must_fit: bool,
    ) -> LayoutFit {
        self.render_text_with_alpha(text, target, 255, must_fit)
    }

    /// Draw as much text as possible on the current screen.
    pub fn render_text_with_alpha<'s>(
        &self,
        text: &str,
        target: &mut impl Renderer<'s>,
        alpha: u8,
        _must_fit: bool,
    ) -> LayoutFit {
        let fit = self.layout_text(
            text,
            &mut self.initial_cursor(),
            &mut TextRenderer::new(target).with_alpha(alpha),
        );

        #[cfg(feature = "ui_debug")]
        if _must_fit && matches!(fit, LayoutFit::OutOfBounds { .. }) {
            target.raise_overflow_exception();
        }

        fit
    }

    /// Render the text, ensuring that the end of the text stays visible.
    ///
    /// If the text laid out in `self.bounds` is taller than the `clip` area,
    /// the text is shifted upwards so that its bottom edge is aligned with
    /// the bottom of `clip` and the beginning of the text is cut off. The
    /// rendering is then clipped to `clip`. Otherwise, the text is rendered
    /// normally within `self.bounds`.
    pub fn render_text_ensure_end_visible<'s>(
        &self,
        text: &str,
        clip: Rect,
        target: &mut impl Renderer<'s>,
    ) {
        let height = match self.fit_text(text) {
            LayoutFit::Fitting { height, .. } => height,
            LayoutFit::OutOfBounds { .. } => self.bounds.height(),
        };
        let dy = self.bounds.y0 + height - clip.y1;
        if dy <= 0 {
            self.render_text(text, target, true);
        } else {
            let shifted = self.with_bounds(self.bounds.translate(Offset::y(-dy)));
            target.in_clip(clip, &|target| {
                shifted.render_text(text, target, true);
            });
        }
    }

    /// Loop through the `text` and try to fit it on the current screen,
    /// reporting events to `sink`, which may do something with them (e.g. draw
    /// on screen).
    pub fn layout_text(
        &self,
        text: &str,
        cursor: &mut Point,
        sink: &mut dyn LayoutSink,
    ) -> LayoutFit {
        let init_cursor = *cursor;
        let mut remaining_text = text;
        let mut num_lines = 1;

        // Only text made of the font's own ASCII glyphs is chunkified. Chunks
        // are meant for text such as addresses, where all chars are about
        // equally wide. Other chars may be drawn as their code points, which
        // are much wider, so a chunk of them might not fit on any line and the
        // layout would never get past it. The bootloader draws no code points.
        #[cfg(not(feature = "bootloader"))]
        let chunks = self.style.chunks.filter(|_| {
            text.chars().all(|ch| {
                u16::try_from(ch)
                    .is_ok_and(|codepoint| GlyphData::ASCII_GLYPHS.contains(&codepoint))
            })
        });
        #[cfg(feature = "bootloader")]
        let chunks = self.style.chunks;

        // Check if bounding box is high enough for at least one line.
        if cursor.y > self.bottom_y() {
            sink.out_of_bounds();
            return LayoutFit::OutOfBounds {
                processed_chars: 0,
                height: 0,
            };
        }

        // Draw the arrow icon if we are in the middle of a string
        if matches!(
            self.style.page_breaking,
            PageBreaking::CutAndInsertEllipsisBoth
        ) && self.continues_from_prev_page
        {
            // Move the cursor to the right, always the same distance
            // Special case in chunkifying text - move the cursor so that we
            // start with the second chunk.
            if let Some(chunk_config) = chunks {
                // Showing the arrow at the last chunk position
                // Assuming mono-font, so all the letters have the same width
                let letter_size = self.style.text_font.text_width("a");
                let icon_offset = self.style.prev_page_ellipsis_width_no_margin() + 2;
                cursor.x += i16::from(chunk_config.chunk_size) * letter_size - icon_offset;
                sink.prev_page_ellipsis(*cursor, self);
                cursor.x += icon_offset + chunk_config.x_offset;
            } else {
                sink.prev_page_ellipsis(*cursor, self);
                cursor.x += self.style.prev_page_ellipsis_width();
            }
        }

        while !remaining_text.is_empty() {
            let mut force_next_page = false;

            // Check if we have not reached the maximum number of lines we want to draw.
            if let Some(max_rows) = chunks.and_then(|c| c.max_rows) {
                if num_lines >= max_rows {
                    force_next_page = true;
                }
            }

            let is_last_line =
                (cursor.y + self.style.text_font.line_height() + self.style.line_spacing
                    > self.bottom_y())
                    || force_next_page;

            let line_ending_space = if is_last_line {
                self.style.ellipsis_width()
            } else {
                0
            };

            let remaining_width = self.bounds.x1 - cursor.x;
            let mut span = Span::fit_horizontally(
                remaining_text,
                remaining_width,
                self.style.text_font,
                self.style.line_breaking,
                line_ending_space,
                chunks,
            );

            if let Some(chunk_config) = chunks {
                // Last chunk on the page should not be rendered, put just ellipsis there
                // Chunks is last when the next chunk would not fit on the page horizontally or
                // the span doesn't cover the whole chunk size.
                // Chunk size is in characters, while `span.length` is in bytes.
                let chunk_size = usize::from(chunk_config.chunk_size);
                let is_last_chunk = (2 * span.advance.x - chunk_config.x_offset) > remaining_width
                    || remaining_text[..span.length].chars().count() < chunk_size;
                if is_last_line && is_last_chunk && remaining_text.chars().count() > chunk_size {
                    // Making sure no text is rendered here, and that we force a line break
                    span.length = 0;
                    span.advance.x = 2; // To start at the same horizontal line as the chunk itself
                    span.advance.y = self.bounds.y1;
                    span.insert_hyphen_before_line_break = false;
                    span.skip_next_chars = 0;
                }
            }

            cursor.x += match self.align {
                Alignment::Start => 0,
                Alignment::Center => (remaining_width - span.advance.x) / 2,
                Alignment::End => remaining_width - span.advance.x,
            };

            // Report the span at the cursor position.
            // Not doing it when the span length is 0, as that
            // means we encountered a newline/line-break, which we do not draw.
            // Line-breaks are reported later.
            if span.length > 0 {
                sink.text(*cursor, self, &remaining_text[..span.length]);
            }

            // Continue with the rest of the remaining_text.
            remaining_text = &remaining_text[span.length + span.skip_next_chars..];

            // Advance the cursor horizontally.
            cursor.x += span.advance.x;

            if span.advance.y > 0 {
                // We're advancing to the next line.
                num_lines += 1;

                // Possibly making a bigger/smaller vertical jump
                span.advance.y += self.style.line_spacing;

                // Check if we should be appending a hyphen at this point.
                if span.insert_hyphen_before_line_break {
                    sink.hyphen(*cursor, self);
                }

                // Cannot be is_last_line since it includes self.style.line_spacing which is
                // moot for page break.
                if force_next_page || cursor.y + span.advance.y > self.bottom_y() {
                    // Not enough space on this page.
                    if !remaining_text.is_empty() {
                        // Append ellipsis to indicate more content is available, but only if we
                        // haven't already appended a hyphen.
                        let should_append_ellipsis = matches!(
                            self.style.page_breaking,
                            PageBreaking::CutAndInsertEllipsis
                                | PageBreaking::CutAndInsertEllipsisBoth
                        ) && !span.insert_hyphen_before_line_break;
                        if should_append_ellipsis {
                            sink.ellipsis(*cursor, self);
                        }
                    }

                    // Report we are out of bounds and quit.
                    sink.out_of_bounds();

                    return LayoutFit::OutOfBounds {
                        processed_chars: text.len() - remaining_text.len(),
                        height: self.layout_height(init_cursor, *cursor),
                    };
                } else {
                    // Advance the cursor to the beginning of the next line.
                    cursor.x = self.bounds.x0;
                    cursor.y += span.advance.y;

                    // Report a line break. While rendering works using the cursor coordinates, we
                    // use explicit line-break reporting in the `Trace` impl.
                    sink.line_break(*cursor);
                }
            }
        }

        LayoutFit::Fitting {
            processed_chars: text.len(),
            height: self.layout_height(init_cursor, *cursor),
        }
    }

    /// Overall height of the content, including paddings.
    pub fn layout_height(&self, init_cursor: Point, end_cursor: Point) -> i16 {
        self.padding_top
            + self.style.text_font.text_height()
            + (end_cursor.y - init_cursor.y)
            + self.padding_bottom
    }

    /// Y coordinate of the bottom of the available space/bounds
    pub fn bottom_y(&self) -> i16 {
        (self.bounds.y1 - self.padding_bottom).max(self.bounds.y0)
    }
}

impl Dimensions for TextLayout {
    fn fit(&mut self, area: Rect) {
        self.bounds = area;
    }

    fn area(&self) -> Rect {
        self.bounds
    }
}

/// Whether we can fit content on the current screen.
/// Knows how many characters got processed and how high the content is.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum LayoutFit {
    /// Entire content fits. Vertical size is returned in `height`.
    Fitting { processed_chars: usize, height: i16 },
    /// Content fits partially or not at all.
    OutOfBounds { processed_chars: usize, height: i16 },
}

impl LayoutFit {
    /// How high is the processed/fitted content.
    pub fn height(&self) -> i16 {
        match self {
            LayoutFit::Fitting { height, .. } => *height,
            LayoutFit::OutOfBounds { height, .. } => *height,
        }
    }
}

/// Visitor for text segment operations.
/// Defines responses for certain kind of events encountered
/// when processing the content.
pub trait LayoutSink {
    /// Text should be processed.
    fn text(&mut self, _cursor: Point, _layout: &TextLayout, _text: &str) {}
    /// Hyphen at the end of line.
    fn hyphen(&mut self, _cursor: Point, _layout: &TextLayout) {}
    /// Ellipsis at the end of the page.
    fn ellipsis(&mut self, _cursor: Point, _layout: &TextLayout) {}
    /// Ellipsis at the beginning of the page.
    fn prev_page_ellipsis(&mut self, _cursor: Point, _layout: &TextLayout) {}
    /// Line break - a newline.
    fn line_break(&mut self, _cursor: Point) {}
    /// Content cannot fit on the screen.
    fn out_of_bounds(&mut self) {}
}

/// `LayoutSink` without any functionality.
/// Used to consume events when counting pages
/// or navigating to a certain page number.
pub struct TextNoOp;

impl LayoutSink for TextNoOp {}

pub struct TextRenderer<'a, 's, R>
where
    R: Renderer<'s>,
{
    pub renderer: &'a mut R,
    pd: core::marker::PhantomData<&'s ()>,
    alpha: u8,
}

impl<'a, 's, R> TextRenderer<'a, 's, R>
where
    R: Renderer<'s>,
{
    pub fn new(target: &'a mut R) -> Self {
        Self {
            renderer: target,
            pd: core::marker::PhantomData,
            alpha: 255,
        }
    }

    pub fn with_alpha(self, alpha: u8) -> Self {
        Self { alpha, ..self }
    }
}

impl<'a, 's, R> LayoutSink for TextRenderer<'a, 's, R>
where
    R: Renderer<'s>,
{
    fn text(&mut self, cursor: Point, layout: &TextLayout, text: &str) {
        shape::Text::new(cursor, text, layout.style.text_font)
            .with_fg(layout.style.text_color)
            .with_alpha(self.alpha)
            .render(self.renderer);
    }

    fn hyphen(&mut self, cursor: Point, layout: &TextLayout) {
        shape::Text::new(cursor, "-", layout.style.text_font)
            .with_fg(layout.style.hyphen_color)
            .with_alpha(self.alpha)
            .render(self.renderer);
    }

    fn ellipsis(&mut self, cursor: Point, layout: &TextLayout) {
        if let Some((icon, margin)) = layout.style.ellipsis_icon {
            let bottom_left = cursor + Offset::x(margin);
            shape::ToifImage::new(bottom_left, icon.toif)
                .with_align(Alignment2D::BOTTOM_LEFT)
                .with_fg(layout.style.ellipsis_color)
                .with_alpha(self.alpha)
                .render(self.renderer);
        } else {
            shape::Text::new(cursor, ELLIPSIS, layout.style.text_font)
                .with_fg(layout.style.ellipsis_color)
                .with_alpha(self.alpha)
                .render(self.renderer);
        }
    }

    fn prev_page_ellipsis(&mut self, cursor: Point, layout: &TextLayout) {
        if let Some((icon, _margin)) = layout.style.prev_page_ellipsis_icon {
            shape::ToifImage::new(cursor, icon.toif)
                .with_align(Alignment2D::BOTTOM_LEFT)
                .with_fg(layout.style.ellipsis_color)
                .with_alpha(self.alpha)
                .render(self.renderer);
        } else {
            shape::Text::new(cursor, ELLIPSIS, layout.style.text_font)
                .with_fg(layout.style.ellipsis_color)
                .with_alpha(self.alpha)
                .render(self.renderer);
        }
    }
}

#[cfg(feature = "ui_debug")]
pub mod trace {
    use super::*;
    use crate::trace::ListTracer;
    use crate::ui::geometry::Point;

    /// `LayoutSink` for debugging purposes.
    pub struct TraceSink<'a>(pub &'a mut dyn ListTracer);

    impl LayoutSink for TraceSink<'_> {
        fn text(&mut self, _cursor: Point, _layout: &TextLayout, text: &str) {
            self.0.string(&text.into());
        }

        fn hyphen(&mut self, _cursor: Point, _layout: &TextLayout) {
            self.0.string(&"-".into());
        }

        fn ellipsis(&mut self, _cursor: Point, _layout: &TextLayout) {
            self.0.string(&ELLIPSIS.into());
        }

        fn prev_page_ellipsis(&mut self, _cursor: Point, _layout: &TextLayout) {
            self.0.string(&ELLIPSIS.into());
        }

        fn line_break(&mut self, _cursor: Point) {
            self.0.string(&"\n".into());
        }
    }
}

/// Carries info about the content that was processed
/// on the current line.
#[derive(Debug, PartialEq, Eq)]
struct Span {
    /// How many characters from the input text this span is laying out.
    length: usize,
    /// How many chars from the input text should we skip before fitting the
    /// next span?
    skip_next_chars: usize,
    /// By how much to offset the cursor after this span. If the vertical offset
    /// is bigger than zero, it means we are breaking the line.
    advance: Offset,
    /// If we are breaking the line, should we insert a hyphen right after this
    /// span to indicate a word-break?
    insert_hyphen_before_line_break: bool,
}

pub struct Lines<'a, F> {
    text: &'a str,
    max_width: i16,
    font: F,
}

impl<'a, F> Lines<'a, F> {
    pub fn split(text: &'a str, max_width: i16, font: F) -> Self {
        Self {
            text,
            max_width,
            font,
        }
    }
}

impl<'a, F> Iterator for Lines<'a, F>
where
    F: Copy + GlyphMetrics,
{
    type Item = &'a str;

    fn next(&mut self) -> Option<Self::Item> {
        if self.text.is_empty() {
            return None;
        }
        let span = Span::fit_horizontally(
            self.text,
            self.max_width,
            self.font,
            LineBreaking::BreakAtWhitespace,
            0,
            None,
        );
        let chunk = &self.text[..span.length];
        self.text = &self.text[span.length + span.skip_next_chars..];
        if chunk.is_empty() {
            None
        } else {
            Some(chunk)
        }
    }
}

impl Span {
    pub fn fit_horizontally(
        text: &str,
        max_width: i16,
        text_font: impl GlyphMetrics,
        breaking: LineBreaking,
        line_ending_space: i16,
        chunks: Option<Chunks>,
    ) -> Self {
        const ASCII_LF: char = '\n';
        const ASCII_SPACE: char = ' ';
        const ASCII_HYPHEN: char = '-';

        fn is_whitespace(ch: char) -> bool {
            ch == ASCII_SPACE || ch == ASCII_LF
        }

        // Checking if the trimmed text fits the line - the whitespace is not being
        // drawn, so we don't need to account for it.
        let fits_completely = text_font.text_width(text.trim_end()) <= max_width;
        let mut use_hyphens = !matches!(breaking, LineBreaking::BreakWordsNoHyphen);

        // How much space we need to left unused at the end of the line
        // (e.g. for the line-ending hyphen or page-ending ellipsis).
        // Differs for incomplete and complete words (incomplete need
        // to account for a possible hyphen).
        let incomplete_word_end_width = if fits_completely {
            use_hyphens = false;
            0
        } else if line_ending_space > 0 {
            use_hyphens = false;
            line_ending_space
        } else if use_hyphens {
            text_font.char_width(ASCII_HYPHEN)
        } else {
            0
        };
        let complete_word_end_width = if fits_completely {
            0
        } else {
            line_ending_space
        };

        // The span we return in case the line has to break. We mutate it in the
        // possible break points, and its initial value is returned in case no text
        // at all is fitting the constraints: zero length, zero width, full line
        // break.
        let mut line = Self {
            length: 0,
            advance: Offset::y(text_font.line_height()),
            insert_hyphen_before_line_break: false,
            skip_next_chars: 0,
        };

        let mut span_width = 0;
        let mut prev_char: Option<char> = None;
        let mut found_any_whitespace = false;

        let mut char_indices_iter = text.char_indices().peekable();
        // Iterating manually because we need a reference to the iterator inside the
        // loop.
        while let Some((i, ch)) = char_indices_iter.next() {
            let kern = prev_char.map_or(0, |p| text_font.get_kerning(p, ch));
            let char_width = text_font.char_width(ch) + kern;

            // All chunkification logic goes here.
            if let Some(chunkify_config) = chunks {
                let final_index = match text
                    .char_indices()
                    .nth(usize::from(chunkify_config.chunk_size))
                {
                    Some((index, _char)) => index,
                    None => text.len(),
                };
                let chunk_width = text_font.text_width(&text[..final_index]);
                if chunk_width <= max_width {
                    return Self {
                        length: final_index,
                        advance: Offset::x(chunk_width + chunkify_config.x_offset),
                        insert_hyphen_before_line_break: false,
                        skip_next_chars: 0,
                    };
                } else {
                    // We cannot fit the chunk on this line, line break.
                    return Self {
                        length: 0,
                        advance: Offset::y(text_font.line_height()),
                        insert_hyphen_before_line_break: false,
                        skip_next_chars: 0,
                    };
                }
            }

            // Consider if we could be breaking the line at this position.
            if is_whitespace(ch) && span_width + complete_word_end_width <= max_width {
                // Break before the whitespace, without hyphen.
                line.length = i;
                line.advance.x = span_width;
                line.insert_hyphen_before_line_break = false;
                line.skip_next_chars = 1;
                if ch == ASCII_LF {
                    // End of line, break immediately.
                    return line;
                }
                found_any_whitespace = true;
            } else if span_width + char_width > max_width {
                // Cannot fit on this line. Return the last breakpoint.
                return line;
            } else {
                let have_space_for_break =
                    span_width + char_width + incomplete_word_end_width <= max_width;
                let can_break_word =
                    !matches!(breaking, LineBreaking::BreakAtWhitespace) || !found_any_whitespace;
                if have_space_for_break && can_break_word {
                    // Break after this character, append hyphen.
                    line.length = match char_indices_iter.peek() {
                        Some((idx, _)) => *idx,
                        None => text.len(),
                    };
                    line.advance.x = span_width + char_width;
                    line.insert_hyphen_before_line_break = use_hyphens;
                    line.skip_next_chars = 0;
                }
            }

            span_width += char_width;
            prev_char = Some(ch);
        }

        // The whole text is fitting on the current line.
        Self {
            length: text.len(),
            advance: Offset::x(span_width),
            insert_hyphen_before_line_break: false,
            skip_next_chars: 0,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::display::font::tests::FONT;

    #[derive(Copy, Clone)]
    pub struct Fixed {
        pub width: i16,
        pub height: i16,
    }

    impl GlyphMetrics for Fixed {
        fn char_width(&self, _ch: char) -> i16 {
            self.width
        }

        fn line_height(&self) -> i16 {
            self.height
        }

        fn text_width(&self, text: &str) -> i16 {
            self.width * text.len() as i16
        }

        fn get_kerning(&self, _left: char, _right: char) -> i16 {
            0
        }
    }

    const FIXED_FONT: Fixed = Fixed {
        width: 1,
        height: 1,
    };

    cfg_if::cfg_if! {
        if #[cfg(feature = "layout_bolt")] {
            use crate::ui::layout_bolt::fonts::FONT_NORMAL as FONT;
        } else if #[cfg(feature = "layout_caesar")] {
            use crate::ui::layout_caesar::fonts::FONT_NORMAL as FONT;
        } else if #[cfg(feature = "layout_delizia")] {
            use crate::ui::layout_delizia::fonts::FONT_DEMIBOLD as FONT;
        } else if #[cfg(feature = "layout_eckhart")] {
            use crate::ui::layout_eckhart::fonts::FONT_SATOSHI_MEDIUM_26 as FONT;
        } else {
            compile_error!("Non supported layout feature enabled");
        }
    }

    /// Collects the text reported by `TextLayout::layout_text`.
    #[derive(Default)]
    struct TextCollector(Vec<String>);

    impl LayoutSink for TextCollector {
        fn text(&mut self, _cursor: Point, _layout: &TextLayout, text: &str) {
            self.0.push(text.into());
        }
    }

    #[test]
    fn test_span() {
        assert_eq!(spans_from("hello", 5, None), vec![("hello", false)]);
        assert_eq!(spans_from("", 5, None), vec![("", false)]);
        assert_eq!(
            spans_from("hello world", 5, None),
            vec![("hello", false), ("world", false)]
        );
        assert_eq!(
            spans_from("hello\nworld", 5, None),
            vec![("hello", false), ("world", false)]
        );
    }

    #[test]
    #[ignore]
    fn test_leading_trailing() {
        assert_eq!(
            spans_from("\nhello\nworld\n", 5, None),
            vec![("", false), ("hello", false), ("world", false), ("", false)]
        );
    }

    #[test]
    fn test_long_word() {
        assert_eq!(
            spans_from("Down with the establishment!", 5, None),
            vec![
                ("Down", false),
                ("with", false),
                ("the", false),
                ("esta", true),
                ("blis", true),
                ("hmen", true),
                ("t!", false),
            ]
        );
    }

    #[test]
    fn test_char_boundary() {
        assert_eq!(
            spans_from("+ěščřžýáíé", 5, None),
            vec![("+ěšč", true), ("řžýá", true), ("íé", false)]
        );
        assert_eq!(
            spans_from("+ěščřžýáíé", 100, Some(Chunks::new(4, 0))),
            vec![("+ěšč", false), ("řžýá", false), ("íé", false)]
        );
    }

    #[test]
    fn test_chunks_multibyte_last_chunk_on_last_line() {
        // Two-byte characters only: the final chunk "žýá" is shorter than
        // `chunk_size` in characters, but longer in bytes.
        let text = "ěščřžýá";
        let chunks = Chunks::new(4, 10);
        let style = TextStyle::new(
            FONT,
            Color::white(),
            Color::black(),
            Color::white(),
            Color::white(),
        )
        .with_chunks(chunks);

        // A single line, with room for exactly two full chunks.
        let chunk_width = FONT.text_width("ěščř") + chunks.x_offset;
        let size = Offset::new(2 * chunk_width - chunks.x_offset, FONT.line_height());
        let layout =
            TextLayout::new(style).with_bounds(Rect::from_top_left_and_size(Point::zero(), size));

        let mut sink = TextCollector::default();
        let fit = layout.layout_text(text, &mut layout.initial_cursor(), &mut sink);

        // The final chunk must be rendered, not replaced by an ellipsis.
        assert_eq!(sink.0, ["ěščř", "žýá"]);
        assert!(matches!(
            fit,
            LayoutFit::Fitting { processed_chars, .. } if processed_chars == text.len()
        ));
    }

    fn spans_from(text: &str, max_width: i16, chunks: Option<Chunks>) -> Vec<(&str, bool)> {
        let mut spans = vec![];
        let mut remaining_text = text;
        loop {
            let span = Span::fit_horizontally(
                remaining_text,
                max_width,
                FIXED_FONT,
                LineBreaking::BreakAtWhitespace,
                0,
                chunks,
            );
            spans.push((
                &remaining_text[..span.length],
                span.insert_hyphen_before_line_break,
            ));
            remaining_text = &remaining_text[span.length + span.skip_next_chars..];
            if remaining_text.is_empty() {
                break;
            }
        }
        spans
    }

    #[test]
    fn test_split_lines() {
        let text = "Hello World!";

        let mut i = Lines::split(text, 13, FIXED_FONT);
        assert_eq!(i.next(), Some("Hello World!"));
        assert_eq!(i.next(), None);

        let mut i = Lines::split(text, 12, FIXED_FONT);
        assert_eq!(i.next(), Some("Hello World!"));
        assert_eq!(i.next(), None);

        let mut i = Lines::split(text, 11, FIXED_FONT);
        assert_eq!(i.next(), Some("Hello"));
        assert_eq!(i.next(), Some("World!"));
        assert_eq!(i.next(), None);

        let mut i = Lines::split(text, 10, FIXED_FONT);
        assert_eq!(i.next(), Some("Hello"));
        assert_eq!(i.next(), Some("World!"));
        assert_eq!(i.next(), None);

        let mut i = Lines::split(text, 6, FIXED_FONT);
        assert_eq!(i.next(), Some("Hello"));
        assert_eq!(i.next(), Some("World!"));
        assert_eq!(i.next(), None);
    }

    /// Collects the text spans reported by the layout.
    #[derive(Default)]
    struct Spans(Vec<String>);

    impl LayoutSink for Spans {
        fn text(&mut self, _cursor: Point, _layout: &TextLayout, text: &str) {
            self.0.push(text.into());
        }
    }

    #[test]
    fn test_chunks_printable_ascii_only() {
        let style = TextStyle::new(
            FONT,
            Color::white(),
            Color::black(),
            Color::white(),
            Color::white(),
        )
        .with_chunks(Chunks::new(4, 0));
        let layout = TextLayout::new(style).with_bounds(Rect::from_size(Offset::new(1000, 1000)));
        let spans = |text| {
            let mut sink = Spans::default();
            layout.layout_text(text, &mut layout.initial_cursor(), &mut sink);
            sink.0
        };

        assert_eq!(spans("abcdefgh"), ["abcd", "efgh"]);
        // Text with a non-ASCII or a control char is laid out without chunks.
        assert_eq!(spans("abcdéfgh"), ["abcdéfgh"]);
        assert_eq!(spans("abcd\u{1}fgh"), ["abcd\u{1}fgh"]);
    }
}
