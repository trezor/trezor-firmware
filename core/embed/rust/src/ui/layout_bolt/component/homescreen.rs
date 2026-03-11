use sys::time::{Duration, Instant};

use super::super::constant;
use super::super::theme::IMAGE_HOMESCREEN;
use super::{theme, Loader, LoaderMsg};
use crate::io::BinaryData;
use crate::strutil::TString;
use crate::translations::TR;
use crate::trezorhal::usb::usb_configured;
use crate::ui::component::text::TextStyle;
use crate::ui::component::{Component, Event, EventCtx, Label, Pad, Timer};
use crate::ui::constant::{HEIGHT, WIDTH};
use crate::ui::display::image::{ImageInfo, ToifFormat};
use crate::ui::display::toif::Icon;
use crate::ui::display::Color;
use crate::ui::event::TouchEvent;
use crate::ui::geometry::{Alignment, Alignment2D, Insets, Offset, Point, Rect};
use crate::ui::layout::util::get_user_custom_image;
use crate::ui::notification::{Notification, NotificationLevel};
use crate::ui::shape::{self, Renderer};

const AREA: Rect = constant::screen();
const LABEL_Y: i16 = HEIGHT - 18;
const LOCKED_Y: i16 = HEIGHT / 2 - 13;
const TAP_Y: i16 = HEIGHT / 2 + 14;
const HOLD_Y: i16 = 200;
const HOLD_SIDE_INSET: i16 = 6;
const COINJOIN_Y: i16 = 30;
const LOADER_OFFSET: Offset = Offset::y(-10);
const LOADER_DELAY: Duration = Duration::from_millis(500);
const LOADER_DURATION: Duration = Duration::from_millis(2000);
const HOMESCREEN_IMAGE_WIDTH: i16 = WIDTH;
const HOMESCREEN_IMAGE_HEIGHT: i16 = HEIGHT;
const HOMESCREEN_TOIF_SIZE: i16 = 144;

#[derive(Clone, Copy)]
pub struct HomescreenText<'a> {
    pub text: TString<'a>,
    pub style: TextStyle,
    pub offset: Offset,
    pub icon: Option<Icon>,
}

pub struct Homescreen {
    label: TString<'static>,
    notification: Option<Notification>,
    image: BinaryData<'static>,
    hold_to_lock: bool,
    loader: Loader,
    loader_label: Label<'static>,
    pad: Pad,
    paint_notification_only: bool,
    delay: Timer,
}

#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub enum HomescreenMsg {
    Dismissed,
}

impl Homescreen {
    pub fn new(
        label: TString<'static>,
        notification: Option<Notification>,
        hold_to_lock: bool,
    ) -> Self {
        Self {
            label,
            notification,
            image: get_homescreen_image(),
            hold_to_lock,
            loader: Loader::with_lock_icon().with_durations(LOADER_DURATION, LOADER_DURATION / 3),
            loader_label: Label::centered(TR::progress__locking_device.into(), theme::TEXT_NORMAL),
            pad: Pad::with_background(theme::BG),
            paint_notification_only: false,
            delay: Timer::new(),
        }
    }

    fn level_to_style(level: NotificationLevel) -> (Color, Icon) {
        match level {
            NotificationLevel::Success => (theme::YELLOW, theme::ICON_COINJOIN),
            NotificationLevel::Info => (theme::VIOLET, theme::ICON_MAGIC),
            NotificationLevel::Warning => (theme::YELLOW, theme::ICON_WARN),
            NotificationLevel::Alert => (theme::RED, theme::ICON_WARN),
        }
    }

    fn get_notification(&self) -> Option<Notification> {
        if !usb_configured() {
            Some(Notification {
                text: TR::homescreen__title_no_usb_connection.into(),
                level: NotificationLevel::Alert,
                actionable: false,
            })
        } else {
            self.notification.clone()
        }
    }

    fn render_loader<'s>(&'s self, target: &mut impl Renderer<'s>) {
        self.loader.render(target);
        self.loader_label.render(target);
    }

    pub fn set_paint_notification(&mut self) {
        self.paint_notification_only = true;
    }

    fn event_usb(&mut self, ctx: &mut EventCtx, event: Event) {
        if let Event::USB(_) = event {
            self.paint_notification_only = true;
            ctx.request_paint();
        }
    }

    fn event_hold(&mut self, ctx: &mut EventCtx, event: Event) -> bool {
        match event {
            Event::Touch(TouchEvent::TouchStart(_)) => {
                if self.loader.is_animating() {
                    self.loader.start_growing(ctx, Instant::now());
                } else {
                    self.delay.start(ctx, LOADER_DELAY);
                }
            }
            Event::Touch(TouchEvent::TouchEnd(_)) => {
                self.delay.stop();
                let now = Instant::now();
                if self.loader.is_completely_grown(now) {
                    return true;
                }
                if self.loader.is_animating() {
                    self.loader.start_shrinking(ctx, now);
                }
            }
            Event::Timer(_) if self.delay.expire(event) => {
                self.paint_notification_only = false;
                self.loader.start_growing(ctx, Instant::now());
            }
            _ => {}
        }

        match self.loader.event(ctx, event) {
            Some(LoaderMsg::GrownCompletely) => {
                // Wait for TouchEnd before returning.
            }
            Some(LoaderMsg::ShrunkCompletely) => {
                self.loader.reset();
                self.paint_notification_only = false;
                ctx.request_paint()
            }
            None => {}
        }

        false
    }
}

impl Component for Homescreen {
    type Msg = HomescreenMsg;

    fn place(&mut self, bounds: Rect) -> Rect {
        self.pad.place(AREA);
        self.loader.place(AREA.translate(LOADER_OFFSET));
        // First line baseline at `HOLD_Y`, longer translations wrap to a second line
        // below.
        let font = self.loader_label.font();
        let label_top = HOLD_Y - (font.text_max_height() - font.text_baseline());
        self.loader_label.place(AREA.inset(Insets::new(
            label_top,
            HOLD_SIDE_INSET,
            0,
            HOLD_SIDE_INSET,
        )));
        bounds
    }

    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        Self::event_usb(self, ctx, event);
        if self.hold_to_lock {
            Self::event_hold(self, ctx, event).then_some(HomescreenMsg::Dismissed)
        } else {
            None
        }
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        self.pad.render(target);
        if self.loader.is_animating() || self.loader.is_completely_grown(Instant::now()) {
            self.render_loader(target);
        } else {
            match ImageInfo::parse(self.image) {
                ImageInfo::Jpeg(_) => {
                    shape::JpegImage::new_image(self.pad.area.center(), self.image)
                        .with_align(Alignment2D::CENTER)
                        .render(target)
                }
                ImageInfo::Toif(_) => {
                    shape::ToifImage::new_image(self.pad.area.center(), self.image)
                        .with_align(Alignment2D::CENTER)
                        .render(target)
                }
                _ => {}
            }

            self.label.map(|t| {
                let r = Rect::new(
                    Point::new(6, LABEL_Y - 24),
                    Point::new(WIDTH - 6, LABEL_Y + 11),
                );
                shape::Bar::new(r)
                    .with_bg(Color::black())
                    .with_alpha(89)
                    .with_radius(3)
                    .render(target);

                let style = theme::TEXT_DEMIBOLD;
                let pos = Point::new(self.pad.area.center().x, LABEL_Y);
                shape::Text::new(pos, t, style.text_font)
                    .with_align(Alignment::Center)
                    .with_fg(theme::FG)
                    .render(target);
            });

            if let Some(notif) = self.get_notification() {
                const NOTIFICATION_HEIGHT: i16 = 36;
                const NOTIFICATION_BORDER: i16 = 6;
                const TEXT_ICON_SPACE: i16 = 8;
                const TEXT_PADDING: i16 = 2;

                let (color, icon) = Self::level_to_style(notif.level);
                let style = theme::TEXT_BOLD;
                let font = style.text_font;
                let icon_width = icon.toif.width() + TEXT_ICON_SPACE;

                let banner = self
                    .pad
                    .area
                    .inset(Insets::sides(NOTIFICATION_BORDER))
                    .with_height(NOTIFICATION_HEIGHT)
                    .translate(Offset::y(NOTIFICATION_BORDER));

                // Text too long for one line wraps into two lines in the text
                // column right of the icon, and the banner grows by one line
                // height.
                let text_column =
                    banner.inset(Insets::new(0, TEXT_PADDING, 0, TEXT_PADDING + icon_width));
                let two_lines = notif.text.map(|t| font.text_width(t) > text_column.width());
                let banner = if two_lines {
                    banner.with_height(NOTIFICATION_HEIGHT + font.line_height())
                } else {
                    banner
                };

                shape::Bar::new(banner)
                    .with_radius(2)
                    .with_bg(color)
                    .render(target);

                let text_x0 = if two_lines {
                    let mut label = Label::centered(notif.text, style).vertically_centered();
                    label.place(text_column.with_height(banner.height()));
                    label.render_with_alpha(target, 255);
                    text_column.x0
                } else {
                    notif.text.map(|t| {
                        let text_pos = Point::new(
                            font.horz_center(banner.x0 + icon_width, banner.x1, t),
                            font.vert_center(banner.y0, banner.y1, "A"),
                        );
                        shape::Text::new(text_pos, t, font)
                            .with_fg(style.text_color)
                            .render(target);
                        text_pos.x
                    })
                };

                let icon_pos = Point::new(text_x0 - icon_width, banner.center().y);

                shape::ToifImage::new(icon_pos, icon.toif)
                    .with_fg(style.text_color)
                    .with_align(Alignment2D::CENTER_LEFT)
                    .render(target);
            }
        }
    }
}

#[cfg(feature = "ui_debug")]
impl crate::trace::Trace for Homescreen {
    fn trace(&self, t: &mut dyn crate::trace::Tracer) {
        t.component("Homescreen");
        t.string("label", self.label);
    }
}

pub struct Lockscreen<'a> {
    label: TString<'a>,
    image: BinaryData<'a>,
    bootscreen: bool,
    coinjoin_authorized: bool,
}

impl<'a> Lockscreen<'a> {
    pub fn new(label: TString<'a>, bootscreen: bool, coinjoin_authorized: bool) -> Self {
        Lockscreen {
            label,
            image: get_homescreen_image(),
            bootscreen,
            coinjoin_authorized,
        }
    }
}

impl Component for Lockscreen<'_> {
    type Msg = HomescreenMsg;

    fn place(&mut self, bounds: Rect) -> Rect {
        bounds
    }

    fn event(&mut self, _ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        if let Event::Touch(TouchEvent::TouchEnd(_)) = event {
            return Some(HomescreenMsg::Dismissed);
        }
        None
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        let center = constant::screen().center();

        match ImageInfo::parse(self.image) {
            ImageInfo::Jpeg(_) => shape::JpegImage::new_image(center, self.image)
                .with_align(Alignment2D::CENTER)
                .with_blur(4)
                .with_dim(140)
                .render(target),
            ImageInfo::Toif(_) => shape::ToifImage::new_image(center, self.image)
                .with_align(Alignment2D::CENTER)
                //.with_blur(5)
                .render(target),
            _ => {}
        }

        let (locked, tap) = if self.bootscreen {
            (
                TR::lockscreen__title_not_connected,
                TR::lockscreen__tap_to_connect,
            )
        } else {
            (TR::lockscreen__title_locked, TR::lockscreen__tap_to_unlock)
        };

        let mut label_style = theme::TEXT_DEMIBOLD;
        label_style.text_color = theme::GREY_LIGHT;

        let mut texts: &[HomescreenText] = &[
            HomescreenText {
                text: "".into(),
                style: theme::TEXT_NORMAL,
                offset: Offset::new(2, COINJOIN_Y),
                icon: Some(theme::ICON_COINJOIN),
            },
            HomescreenText {
                text: locked.into(),
                style: theme::TEXT_BOLD,
                offset: Offset::y(LOCKED_Y),
                icon: Some(theme::ICON_LOCK),
            },
            HomescreenText {
                text: tap.into(),
                style: theme::TEXT_NORMAL,
                offset: Offset::y(TAP_Y),
                icon: None,
            },
            HomescreenText {
                text: self.label,
                style: label_style,
                offset: Offset::y(LABEL_Y),
                icon: None,
            },
        ];

        if !self.coinjoin_authorized {
            texts = &texts[1..];
        }

        for item in texts.iter() {
            item.text.map(|t| {
                const TEXT_ICON_SPACE: i16 = 2;

                let icon_width = match item.icon {
                    Some(icon) => icon.toif.width() + TEXT_ICON_SPACE,
                    None => 0,
                };

                let area = constant::screen();

                let text_pos = Point::new(
                    item.style
                        .text_font
                        .horz_center(area.x0 + icon_width, area.x1, t),
                    0,
                ) + item.offset;

                shape::Text::new(text_pos, t, item.style.text_font)
                    .with_fg(item.style.text_color)
                    .render(target);

                if let Some(icon) = item.icon {
                    let icon_pos = Point::new(text_pos.x - icon_width, text_pos.y);
                    shape::ToifImage::new(icon_pos, icon.toif)
                        .with_align(Alignment2D::BOTTOM_LEFT)
                        .with_fg(item.style.text_color)
                        .render(target);
                }
            });
        }
    }
}

pub fn check_homescreen_format(image: BinaryData, accept_toif: bool) -> bool {
    match ImageInfo::parse(image) {
        ImageInfo::Jpeg(info) => {
            info.width() == HOMESCREEN_IMAGE_WIDTH
                && info.height() == HOMESCREEN_IMAGE_HEIGHT
                && info.mcu_height() <= 16
        }
        ImageInfo::Toif(info) => {
            accept_toif
                && info.width() == HOMESCREEN_TOIF_SIZE
                && info.height() == HOMESCREEN_TOIF_SIZE
                && info.format() == ToifFormat::FullColorBE
        }
        _ => false,
    }
}

fn get_homescreen_image() -> BinaryData<'static> {
    if let Ok(image) = get_user_custom_image() {
        if check_homescreen_format(image, true) {
            return image;
        }
    }
    IMAGE_HOMESCREEN.into()
}

#[cfg(feature = "ui_debug")]
impl crate::trace::Trace for Lockscreen<'_> {
    fn trace(&self, t: &mut dyn crate::trace::Tracer) {
        t.component("Lockscreen");
    }
}
