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
    /// size and pixel offset for the next chunk.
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
            if let Some(chunk_config) = self.style.chunks {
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
            if let Some(max_rows) = self.style.chunks.and_then(|c| c.max_rows) {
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
                self.style.chunks,
            );

            if let Some(chunk_config) = self.style.chunks {
                // Last chunk on the page should not be rendered, put just ellipsis there
                // Chunks is last when the next chunk would not fit on the page horizontally or
                // the span doesn't cover the whole chunk size

                let is_last_chunk = (2 * span.advance.x - chunk_config.x_offset) > remaining_width
                    || span.length < usize::from(chunk_config.chunk_size);
                if is_last_line
                    && is_last_chunk
                    && remaining_text.len() > chunk_config.chunk_size.into()
                {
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
    /// Find how much of `text` fits on the current line, `max_width` wide.
    ///
    /// If the line has to break, `line_ending_space` is left free at its end
    /// (e.g. for the page-ending ellipsis). With `chunks`, the text is laid out
    /// chunk by chunk instead of word by word.
    pub fn fit_horizontally(
        text: &str,
        max_width: i16,
        text_font: impl GlyphMetrics,
        breaking: LineBreaking,
        line_ending_space: i16,
        chunks: Option<Chunks>,
    ) -> Self {
        if text.is_empty() {
            return Self::same_line(0, 0);
        }
        match chunks {
            Some(chunks) => Self::fit_chunk(text, max_width, &text_font, chunks),
            None => Self::fit_words(text, max_width, &text_font, breaking, line_ending_space),
        }
    }

    /// Lay out the next `chunk_size` characters as one unbreakable chunk,
    /// followed by a gap of `x_offset`. Break the line if the chunk doesn't
    /// fit.
    fn fit_chunk(text: &str, max_width: i16, font: &impl GlyphMetrics, chunks: Chunks) -> Self {
        let length = text
            .char_indices()
            .nth(chunks.chunk_size.into())
            .map_or(text.len(), |(i, _)| i);
        let width = font.text_width(&text[..length]);
        if width <= max_width {
            Self::same_line(length, width + chunks.x_offset)
        } else {
            Self::line_break(0, 0, font.line_height())
        }
    }

    /// Lay out the text up to the last line break that fits: at whitespace if
    /// possible, otherwise inside a word (see `LineBreaking`). Break right away
    /// at a newline.
    fn fit_words(
        text: &str,
        max_width: i16,
        font: &impl GlyphMetrics,
        breaking: LineBreaking,
        line_ending_space: i16,
    ) -> Self {
        // Trailing whitespace isn't drawn, so it doesn't count.
        let fits_completely = font.text_width(text.trim_end()) <= max_width;
        let reserved = if fits_completely {
            LineEnding::NONE
        } else {
            LineEnding::new(font, breaking, line_ending_space)
        };
        let line_height = font.line_height();

        // Where to break the line once the text stops fitting. If no text fits at
        // all, break before the first character.
        let mut line = Self::line_break(0, 0, line_height);
        let mut found_any_whitespace = false;
        let mut width = 0;

        for c in measure_chars(text, font) {
            if matches!(c.ch, ASCII_SPACE | ASCII_LF) && width + reserved.after_word <= max_width {
                // Break before the whitespace and skip it.
                line = Self {
                    skip_next_chars: 1,
                    ..Self::line_break(c.start, width, line_height)
                };
                if c.ch == ASCII_LF {
                    return line;
                }
                found_any_whitespace = true;
            } else if width + c.width > max_width {
                // This character doesn't fit, break at the last breakpoint.
                return line;
            } else if width + c.width + reserved.after_broken_word <= max_width
                && (breaking != LineBreaking::BreakAtWhitespace || !found_any_whitespace)
            {
                // Break inside the word, after this character.
                line = Self {
                    insert_hyphen_before_line_break: reserved.hyphen,
                    ..Self::line_break(c.end, width + c.width, line_height)
                };
            }
            width += c.width;
        }

        // The whole text fits on the current line.
        Self::same_line(text.len(), width)
    }

    /// Lay out `length` bytes of text, `width` pixels wide, and stay on the
    /// same line.
    fn same_line(length: usize, width: i16) -> Self {
        Self {
            length,
            skip_next_chars: 0,
            advance: Offset::x(width),
            insert_hyphen_before_line_break: false,
        }
    }

    /// Lay out `length` bytes of text, `width` pixels wide, then break the
    /// line.
    fn line_break(length: usize, width: i16, line_height: i16) -> Self {
        Self {
            length,
            skip_next_chars: 0,
            advance: Offset::new(width, line_height),
            insert_hyphen_before_line_break: false,
        }
    }
}

const ASCII_LF: char = '\n';
const ASCII_SPACE: char = ' ';
const ASCII_HYPHEN: char = '-';

/// Space to leave free at the end of a line that has to break.
struct LineEnding {
    /// Space after a whole word, e.g. for the page-ending ellipsis.
    after_word: i16,
    /// Space after a broken word, for the hyphen or the ellipsis.
    after_broken_word: i16,
    /// Whether a broken word ends with a hyphen.
    hyphen: bool,
}

impl LineEnding {
    const NONE: Self = Self {
        after_word: 0,
        after_broken_word: 0,
        hyphen: false,
    };

    fn new(font: &impl GlyphMetrics, breaking: LineBreaking, line_ending_space: i16) -> Self {
        // The ellipsis takes the place of the hyphen.
        let hyphen = line_ending_space <= 0 && breaking != LineBreaking::BreakWordsNoHyphen;
        Self {
            after_word: line_ending_space,
            after_broken_word: if hyphen {
                font.char_width(ASCII_HYPHEN)
            } else {
                line_ending_space
            },
            hyphen,
        }
    }
}

/// A character of the laid out text, with its position and width.
struct MeasuredChar {
    ch: char,
    /// Byte offset of the character in the text.
    start: usize,
    /// Byte offset right after the character.
    end: usize,
    /// Advance width, including kerning with the preceding character.
    width: i16,
}

fn measure_chars<'a, F: GlyphMetrics>(
    text: &'a str,
    font: &'a F,
) -> impl Iterator<Item = MeasuredChar> + 'a {
    let mut prev = None;
    text.char_indices().map(move |(start, ch)| {
        let kerning = prev.map_or(0, |p| font.get_kerning(p, ch));
        prev = Some(ch);
        MeasuredChar {
            ch,
            start,
            end: start + ch.len_utf8(),
            width: font.char_width(ch) + kerning,
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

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
}
