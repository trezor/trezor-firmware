use crate::ui::display::Color;
use crate::ui::shape::render::ScopedRenderer;
use crate::ui::shape::{DirectRenderer, Mono8Canvas, Viewport};

pub type ConcreteRenderer<'a, 'alloc> = DirectRenderer<'a, 'alloc, Mono8Canvas<'alloc>>;

/// Headless models (display_none) discard all drawing.
pub fn render_on_display<'env, F>(_viewport: Option<Viewport>, _bg_color: Option<Color>, _func: F)
where
    F: for<'alloc> FnOnce(&mut ScopedRenderer<'alloc, 'env, ConcreteRenderer<'_, 'alloc>>),
{
}
