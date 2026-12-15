use heapless::Vec;
use sys::time::Duration;

use super::Paginate;
use crate::strutil::{ShortString, TString};
use crate::ui::button_request::{ButtonRequest, ButtonRequestCode};
use crate::ui::component::{MsgMap, PageMap};
#[cfg(feature = "ble")]
use crate::ui::event::BLEEvent;
#[cfg(feature = "button")]
use crate::ui::event::ButtonEvent;
#[cfg(feature = "power_manager")]
use crate::ui::event::PMEvent;
use crate::ui::event::USBEvent;
#[cfg(feature = "touch")]
use crate::ui::event::{SwipeEvent, TouchEvent};
#[cfg(feature = "touch")]
use crate::ui::geometry::Direction;
use crate::ui::geometry::{Offset, Rect};
use crate::ui::shape::Renderer;
use crate::ui::util::Pager;
use crate::ui::UIError;

/// Type used by components that do not return any messages.
///
/// Alternative to the yet-unstable `!`-type.
#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub enum Never {}

/// User interface is composed of components that can react to `Event`s through
/// the `event` method, and know how to paint themselves to screen through the
/// `paint` method.  Components can emit messages as a reaction to events.
pub trait Component {
    type Msg;

    /// Position the component into some available space, specified by `bounds`.
    ///
    /// Component should lay itself out, together with all children, and return
    /// the total bounding box. This area can, occasionally, be larger than
    /// `bounds` (it is a soft-limit), but the component **should never** paint
    /// outside of it.
    ///
    /// No painting should be done in this phase.
    fn place(&mut self, bounds: Rect) -> Rect;

    /// React to an outside event. See the `Event` type for possible cases.
    ///
    /// Component should modify its internal state as a response to the event,
    /// and usually call `EventCtx::request_paint` to mark itself for painting.
    /// Component can also optionally return a message as a result of the
    /// interaction.
    ///
    /// For all components to work properly (e.g. react to `ctx.request_paint`),
    /// it is required to call `event` function to them, even if they never
    /// return a message.
    ///
    /// No painting should be done in this phase.
    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg>;

    /// Render to screen, based on current internal state.
    fn render<'s>(&'s self, _target: &mut impl Renderer<'s>);

    /// Whether `render_incremental` can bring the screen up to date: only
    /// what changed since the last frames is drawn, without clearing the
    /// screen first. Both frame buffers must already hold everything else.
    fn incremental_ready(&self) -> bool {
        false
    }

    /// Draw only what changed (see `incremental_ready`).
    fn render_incremental<'s>(&'s self, _target: &mut impl Renderer<'s>) {}
}

/// Components should always avoid unnecessary overpaint to prevent obvious
/// tearing and flickering. `Child` wraps an inner component `T` and keeps a
/// dirty flag for it. Any mutation of `T` has to happen through the `mutate`
/// accessor, `T` can then request a paint call to be scheduled later by calling
/// `EventCtx::request_paint` in its `event` pass.
#[derive(Clone)]
pub struct Child<T> {
    component: T,
    marked_for_paint: bool,
}

impl<T> Child<T> {
    pub const fn new(component: T) -> Self {
        Self {
            component,
            marked_for_paint: true,
        }
    }

    pub fn inner(&self) -> &T {
        &self.component
    }

    pub fn into_inner(self) -> T {
        self.component
    }

    /// Access inner component mutably, track whether a paint call has been
    /// requested, and propagate the flag upwards the component tree.
    pub fn mutate<F, U>(&mut self, ctx: &mut EventCtx, component_func: F) -> U
    where
        F: FnOnce(&mut EventCtx, &mut T) -> U,
    {
        let prev_requested = core::mem::replace(&mut ctx.paint_requested, false);
        let result = component_func(ctx, &mut self.component);
        if ctx.paint_requested {
            // If a paint was requested anywhere in the inner component tree, we need to
            // mark ourselves for paint as well, and keep the `ctx` flag so it can
            // propagate upwards.
            self.marked_for_paint = true;
        } else {
            // Paint has not been requested in the *inner* component, so there's no need to
            // paint it, but we need to preserve the previous flag carried in `ctx` so it
            // properly propagates upwards (i.e. from our previous siblings).
            ctx.paint_requested = prev_requested;
        }
        result
    }

    /// Do not draw on screen until an event requests paint. This is used by
    /// homescreens to avoid flickering when workflow restart happens.
    pub fn skip_paint(&mut self) {
        self.marked_for_paint = false;
    }

    pub fn will_paint(&self) -> bool {
        self.marked_for_paint
    }
}

impl<T> Component for Child<T>
where
    T: Component,
{
    type Msg = T::Msg;

    fn place(&mut self, bounds: Rect) -> Rect {
        self.component.place(bounds)
    }

    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        self.mutate(ctx, |ctx, c| {
            // Handle the internal invalidation event here, so components don't have to. We
            // still pass it inside, so the event propagates correctly to all components in
            // the sub-tree.
            if matches!(event, Event::RequestPaint | Event::Attach(_)) {
                ctx.request_paint();
            }
            c.event(ctx, event)
        })
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        self.component.render(target);
    }
}

impl<T: Paginate> Paginate for Child<T> {
    fn pager(&self) -> Pager {
        self.component.pager()
    }

    fn change_page(&mut self, active_page: u16) {
        self.component.change_page(active_page);
    }
}

#[cfg(feature = "ui_debug")]
impl<T> crate::trace::Trace for Child<T>
where
    T: crate::trace::Trace,
{
    fn trace(&self, t: &mut dyn crate::trace::Tracer) {
        self.component.trace(t)
    }
}

impl<M, T, U> Component for (T, U)
where
    T: Component<Msg = M>,
    U: Component<Msg = M>,
{
    type Msg = M;

    fn place(&mut self, bounds: Rect) -> Rect {
        self.0.place(bounds).union(self.1.place(bounds))
    }

    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        self.0
            .event(ctx, event)
            .or_else(|| self.1.event(ctx, event))
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        self.0.render(target);
        self.1.render(target);
    }
}

#[cfg(feature = "ui_debug")]
impl<T, U> crate::trace::Trace for (T, U)
where
    T: crate::trace::Trace,
    U: crate::trace::Trace,
{
    fn trace(&self, t: &mut dyn crate::trace::Tracer) {
        t.in_list("children", &|l| {
            l.child(&self.0);
            l.child(&self.1);
        });
    }
}

impl<M, T, U, V> Component for (T, U, V)
where
    T: Component<Msg = M>,
    U: Component<Msg = M>,
    V: Component<Msg = M>,
{
    type Msg = M;

    fn place(&mut self, bounds: Rect) -> Rect {
        self.0
            .place(bounds)
            .union(self.1.place(bounds))
            .union(self.2.place(bounds))
    }

    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        self.0
            .event(ctx, event)
            .or_else(|| self.1.event(ctx, event))
            .or_else(|| self.2.event(ctx, event))
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        self.0.render(target);
        self.1.render(target);
        self.2.render(target);
    }
}

impl<T> Component for Option<T>
where
    T: Component,
{
    type Msg = T::Msg;

    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        match self {
            Some(ref mut c) => c.event(ctx, event),
            _ => None,
        }
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        if let Some(ref c) = self {
            c.render(target)
        }
    }

    fn place(&mut self, bounds: Rect) -> Rect {
        match self {
            Some(ref mut c) => c.place(bounds),
            _ => bounds.with_size(Offset::zero()),
        }
    }
}

pub trait ComponentExt: Sized {
    fn map<F>(self, func: F) -> MsgMap<Self, F>;
    fn with_pages<F>(self, func: F) -> PageMap<Self, F>;
    fn into_child(self) -> Child<Self>;
    fn request_complete_repaint(&mut self, ctx: &mut EventCtx);
}

impl<T> ComponentExt for T
where
    T: Component,
{
    fn map<F>(self, func: F) -> MsgMap<Self, F> {
        MsgMap::new(self, func)
    }

    fn with_pages<F>(self, func: F) -> PageMap<Self, F> {
        PageMap::new(self, func)
    }

    fn into_child(self) -> Child<Self> {
        Child::new(self)
    }

    fn request_complete_repaint(&mut self, ctx: &mut EventCtx) {
        if self.event(ctx, Event::RequestPaint).is_some() {
            // Messages raised during a `RequestPaint` dispatch are not propagated, let's
            // make sure we don't do that.
            #[cfg(feature = "ui_debug")]
            fatal_error!("Cannot raise messages during RequestPaint");
        }
        // Make sure to at least a propagate the paint flag upwards (in case there are
        // no `Child` instances in `self`, paint would not get automatically requested
        // by sending `Event::RequestPaint` down the tree).
        ctx.request_paint();
    }
}

#[derive(Copy, Clone, PartialEq, Eq)]
#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub enum AttachType {
    /// Initial attach, redraw the whole screen
    Initial,
    /// The layout is already rendered on display, resume any animation
    /// where we left off. The animation state is expected to be stored locally
    /// in the given component.
    Resume,
    #[cfg(feature = "touch")]
    Swipe(Direction),
}

/// Fresh construction parameters handed to a layout by the application layer,
/// in response to a `EventCtx::request_params()` request.
///
/// Opaque on purpose: the concrete shape of the parameters is known only to the
/// component that asked for them, which unpacks the wrapped MicroPython object
/// itself.
///
/// Ownership stays with the caller. The object belongs to the application layer
/// that passed it to `LayoutObj.update_params`, which keeps it alive for the
/// duration of that call and no longer. A handler may read the parameters and
/// copy what it needs out of them; it must not retain the object past the event
/// pass, and must not mutate it - the object is the caller's, and writing to it
/// would change what the application layer still holds.
#[cfg(feature = "micropython")]
#[derive(Copy, Clone, PartialEq, Eq)]
pub struct ParamsObj(crate::micropython::obj::Obj);

#[cfg(feature = "micropython")]
impl ParamsObj {
    /// Crate-private: the only legitimate source of parameters is
    /// `LayoutObj::obj_update_params`, so components can receive and read them
    /// but nothing outside can mint them from an arbitrary object.
    pub(crate) fn new(obj: crate::micropython::obj::Obj) -> Self {
        Self(obj)
    }

    /// The wrapped object, to be unpacked within this event pass.
    pub fn obj(&self) -> crate::micropython::obj::Obj {
        self.0
    }
}

#[cfg(all(feature = "micropython", feature = "debug"))]
impl ufmt::uDebug for ParamsObj {
    fn fmt<W>(&self, f: &mut ufmt::Formatter<'_, W>) -> Result<(), W::Error>
    where
        W: ufmt::uWrite + ?Sized,
    {
        f.write_str("ParamsObj")
    }
}

#[derive(Copy, Clone, PartialEq, Eq)]
#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub enum Event {
    #[cfg(feature = "button")]
    Button(ButtonEvent),
    #[cfg(feature = "touch")]
    Touch(TouchEvent),
    #[cfg(feature = "ble")]
    BLE(BLEEvent),
    #[cfg(feature = "power_manager")]
    PM(PMEvent),
    USBWire,
    USBDebug,
    #[cfg(feature = "ble")]
    BLEIface,
    USB(USBEvent),
    /// Previously requested timer was triggered. This invalidates the timer
    /// token (another timer has to be requested).
    Timer(TimerToken),
    /// Advance progress bar. Progress screens only.
    Progress(u16, TString<'static>),
    /// Component has been attached to component tree, all children should
    /// prepare for painting and/or start their timers.
    /// This event is sent once before any other events.
    Attach(AttachType),
    /// The application layer supplies fresh construction parameters, previously
    /// asked for via `EventCtx::request_params()`. Components that request
    /// params are responsible for unpacking and applying them.
    #[cfg(feature = "micropython")]
    UpdateParams(ParamsObj),
    /// Internally-handled event to inform all `Child` wrappers in a sub-tree to
    /// get scheduled for painting.
    RequestPaint,
    /// Swipe and transition events
    #[cfg(feature = "touch")]
    Swipe(SwipeEvent),
}

/// Result of an event processor.
///
/// Indicates whether to continue processing the event, propagate it further,
/// or stop processing it.
#[derive(Copy, Clone, PartialEq, Eq)]
#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub enum EventPropagation {
    /// Event was not consumed by the component, propagate it further.
    Continue,
    /// Event was consumed by the component, do not propagate it further.
    Stop,
}

#[derive(Copy, Clone, PartialEq, Eq)]
#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub struct TimerToken(u32);

impl TimerToken {
    pub const fn from_raw(raw: u32) -> Result<Self, UIError> {
        if raw == Timer::INVALID_TOKEN_VALUE || raw > Timer::TOKEN_BITMASK {
            return Err(UIError::InvalidValue);
        }
        Ok(Self(raw))
    }

    pub const fn into_raw(self) -> u32 {
        self.0
    }
}
#[derive(Copy, Clone, PartialEq, Eq)]
#[cfg_attr(feature = "debug", derive(ufmt::derive::uDebug))]
pub struct Timer(u32);

impl Timer {
    /// Value of an invalid (or missing) token.
    const INVALID_TOKEN_VALUE: u32 = 0;

    /// Reserved value of the animation frame timer.
    const ANIM_FRAME: TimerToken = TimerToken(1);

    /// Starting token value
    const STARTING_TOKEN: u32 = 2;

    const IS_RUNNING_BITMASK: u32 = 1 << 31;
    const TOKEN_BITMASK: u32 = Timer::IS_RUNNING_BITMASK - 1;

    fn next_token() -> u32 {
        static mut NEXT_TOKEN: u32 = Timer::STARTING_TOKEN;

        // SAFETY: we are in single-threaded environment
        let token = unsafe { NEXT_TOKEN };
        debug_assert!(token >= Timer::STARTING_TOKEN);
        debug_assert!(token <= Timer::TOKEN_BITMASK);
        let next = {
            if token == Timer::TOKEN_BITMASK {
                Self::STARTING_TOKEN
            } else {
                token + 1
            }
        };
        // SAFETY: we are in single-threaded environment
        unsafe { NEXT_TOKEN = next };
        token
    }

    /// Create a new stopped timer.
    pub const fn new() -> Self {
        Self(Timer::INVALID_TOKEN_VALUE)
    }

    const fn token(&self) -> TimerToken {
        TimerToken(self.0 & Timer::TOKEN_BITMASK)
    }

    const fn is_invalid(&self) -> bool {
        self.token().0 == Timer::INVALID_TOKEN_VALUE
    }

    pub const fn is_running(&self) -> bool {
        self.0 & Timer::IS_RUNNING_BITMASK != 0
    }

    /// Start this timer for a given duration.
    ///
    /// Requests the internal timer token to be scheduled to `duration` from
    /// now. If the timer was already running, its token is rescheduled.
    pub fn start(&mut self, ctx: &mut EventCtx, duration: Duration) {
        if self.is_invalid() {
            self.0 = Timer::next_token(); // new stopped timer
        }
        self.0 |= Timer::IS_RUNNING_BITMASK;
        ctx.register_timer(self.token(), duration);
    }

    /// Stop the timer.
    ///
    /// Does not affect scheduling, only clears the internal timer token. This
    /// means that _some_ scheduled task might keep running, but this timer
    /// will not trigger when that task expires.
    pub fn stop(&mut self) {
        self.0 &= Timer::TOKEN_BITMASK;
    }

    /// Check if the timer has expired.
    ///
    /// Returns `true` if the given event is a timer event and the token matches
    /// the internal token of this timer.
    pub fn expire(&mut self, event: Event) -> bool {
        if self.is_running() && event == Event::Timer(self.token()) {
            self.stop();
            true
        } else {
            false
        }
    }
}

pub struct EventCtx {
    timers: Vec<(TimerToken, Duration), { Self::MAX_TIMERS }>,
    place_requested: bool,
    paint_requested: bool,
    anim_frame_scheduled: bool,
    page_count: Option<u16>,
    button_request: Option<ButtonRequest>,
    root_repaint_requested: bool,
    swipe_disable_req: bool,
    swipe_enable_req: bool,
    params_requested: bool,
}

impl EventCtx {
    /// Timer token dedicated for animation frames.
    pub const ANIM_FRAME_TIMER: TimerToken = Timer::ANIM_FRAME;

    /// How long into the future we should schedule the animation frame timer.
    const ANIM_FRAME_DURATION: Duration = Duration::from_millis(1);

    /// Maximum amount of timers requested in one event tick.
    const MAX_TIMERS: usize = 4;

    pub fn new() -> Self {
        Self {
            timers: Vec::new(),
            place_requested: false,
            paint_requested: false,
            anim_frame_scheduled: false,
            page_count: None,
            button_request: None,
            root_repaint_requested: false,
            swipe_disable_req: false,
            swipe_enable_req: false,
            params_requested: false,
        }
    }

    /// Indicate that position or sizes of components inside the component tree
    /// have changed, and we should perform a place pass before next event or
    /// paint traversals.
    pub fn request_place(&mut self) {
        self.place_requested = true;
    }

    /// Returns `true` if we should first perform a place traversal before
    /// processing events or painting.
    pub fn needs_place(&self) -> bool {
        self.place_requested
    }

    /// Indicate that the inner state of the component has changed, any screen
    /// content it has painted before is now invalid, and it should be painted
    /// again by the nearest `Child` wrapper.
    pub fn request_paint(&mut self) {
        self.paint_requested = true;
    }

    /// Request an animation frame timer to fire as soon as possible.
    pub fn request_anim_frame(&mut self) {
        if !self.anim_frame_scheduled {
            self.anim_frame_scheduled = true;
            self.register_timer(Self::ANIM_FRAME_TIMER, Self::ANIM_FRAME_DURATION);
        }
    }

    pub fn is_anim_frame(event: Event) -> bool {
        matches!(event, Event::Timer(token) if token == Self::ANIM_FRAME_TIMER)
    }

    pub fn request_repaint_root(&mut self) {
        self.root_repaint_requested = true;
    }

    pub fn needs_repaint_root(&self) -> bool {
        self.root_repaint_requested
    }

    pub fn needs_repaint(&self) -> bool {
        self.paint_requested
    }

    pub fn set_page_count(&mut self, count: u16) {
        // #[cfg(feature = "ui_debug")]
        // assert!(self.page_count.unwrap_or(count) == count);
        self.page_count = Some(count);
    }

    pub fn map_page_count(&mut self, func: impl Fn(u16) -> u16) {
        self.page_count = Some(func(self.page_count.unwrap_or(1)));
    }

    pub fn page_count(&self) -> Option<u16> {
        self.page_count
    }

    pub fn send_button_request(&mut self, code: ButtonRequestCode, name: TString<'static>) {
        debug_assert!(self.button_request.is_none());
        self.button_request = Some(ButtonRequest::new(code, name));
    }

    pub fn button_request(&mut self) -> Option<ButtonRequest> {
        self.button_request.take()
    }

    /// Ask the application layer for fresh construction parameters. The layout
    /// keeps running; the params arrive later as an `Event::UpdateParams`.
    ///
    /// Use this instead of returning a "please restart me" message when only
    /// the layout's inputs went stale -- it avoids tearing the layout down and
    /// redrawing it from scratch.
    pub fn request_params(&mut self) {
        self.params_requested = true;
    }

    /// Returns `true` if a component asked for fresh construction parameters
    /// during this event pass.
    pub fn params_requested(&self) -> bool {
        self.params_requested
    }

    pub fn pop_timer(&mut self) -> Option<(TimerToken, Duration)> {
        self.timers.pop()
    }

    pub fn disable_swipe(&mut self) {
        self.swipe_disable_req = true;
    }

    pub fn disable_swipe_requested(&self) -> bool {
        self.swipe_disable_req
    }

    pub fn enable_swipe(&mut self) {
        self.swipe_enable_req = true;
    }

    pub fn enable_swipe_requested(&self) -> bool {
        self.swipe_enable_req
    }

    pub fn clear(&mut self) {
        debug_assert!(self.button_request.is_none());
        // replace self with a new instance, keeping only the fields we care about
        *self = Self::new();
    }

    fn register_timer(&mut self, token: TimerToken, duration: Duration) {
        if self.timers.push((token, duration)).is_err() {
            // The timer queue is full, this would be a development error in the layout
            // layer. Let's panic in the debug env.
            #[cfg(feature = "ui_debug")]
            fatal_error!("Timer queue is full");
        }
    }
}

/// Component::Msg for component parts of a swipe flow. Converting results of
/// different screens to a shared type makes things easier to work with.
///
/// Also currently the type for message emitted by Flow::event to
/// micropython. They don't need to be the same.
#[derive(Clone)]
pub enum FlowMsg {
    Confirmed,
    Cancelled,
    Info,
    Back,
    Next,
    Choice(usize),
    Text(ShortString),
}

#[cfg(feature = "micropython")]
impl TryFrom<FlowMsg> for crate::micropython::Obj {
    type Error = crate::micropython::Error;

    fn try_from(val: FlowMsg) -> Result<crate::micropython::Obj, Self::Error> {
        use crate::ui::layout::result;

        match val {
            FlowMsg::Confirmed | FlowMsg::Next => Ok(result::CONFIRMED.as_obj()),
            FlowMsg::Back => Ok(result::BACK.as_obj()),
            FlowMsg::Cancelled => Ok(result::CANCELLED.as_obj()),
            FlowMsg::Info => Ok(result::INFO.as_obj()),
            FlowMsg::Choice(i) => i.try_into(),
            FlowMsg::Text(s) => s.as_str().try_into(),
        }
    }
}
