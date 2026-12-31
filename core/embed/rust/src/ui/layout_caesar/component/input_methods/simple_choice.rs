use heapless::Vec;

use super::super::{
    ButtonDetails, ButtonLayout, ChoiceControls, ChoiceFactory, ChoiceItem, ChoiceMsg, ChoicePage,
    ScrollBar,
};
use crate::strutil::TString;
use crate::ui::component::{Component, Event, EventCtx, Paginate};
use crate::ui::geometry::Rect;
use crate::ui::shape::Renderer;

// So that there is only one implementation, and not multiple generic ones
// as would be via `const N: usize` generics. Callers must size their `Vec`
// with this constant rather than repeating the literal.
pub const MAX_LENGTH: usize = 32;

/// `select_menu()` renders through `SimpleChoice`, handing it a list already
/// bounded by `MAX_MENU_ITEMS`. Keep the capacity at or above that bound so
/// raising `MAX_MENU_ITEMS` alone cannot stop this model from building.
#[cfg(feature = "micropython")]
const _: () = assert!(MAX_LENGTH >= crate::ui::ui_firmware::MAX_MENU_ITEMS);

struct ChoiceFactorySimple {
    choices: Vec<TString<'static>, MAX_LENGTH>,
    controls: ChoiceControls,
    select_text: TString<'static>,
    /// Using the context menu buttons - arrow glyph to enter an item.
    menu_buttons: bool,
}

impl ChoiceFactorySimple {
    fn new(
        choices: Vec<TString<'static>, MAX_LENGTH>,
        controls: ChoiceControls,
        select_text: TString<'static>,
    ) -> Self {
        Self {
            choices,
            controls,
            select_text,
            menu_buttons: false,
        }
    }

    fn get_string(&self, choice_index: usize) -> TString<'static> {
        self.choices[choice_index]
    }
}

impl ChoiceFactory for ChoiceFactorySimple {
    type Action = usize;
    type Item = ChoiceItem;

    fn count(&self) -> usize {
        self.choices.len()
    }

    fn get(&self, choice_index: usize) -> (Self::Item, Self::Action) {
        let text = &self.choices[choice_index];
        let btn_layout = if self.menu_buttons {
            // The first/last item buttons are adjusted below.
            ButtonLayout::menu_item(false, false)
        } else {
            ButtonLayout::arrow_armed_arrow(self.select_text)
        };
        let mut choice_item = text.map(|t| ChoiceItem::new(t, btn_layout));

        // Disabling prev/next buttons for the first/last choice when not in carousel.
        // (could be done to the same item if there is only one)
        if self.controls != ChoiceControls::Carousel {
            if choice_index == 0 {
                if self.controls == ChoiceControls::Cancellable {
                    choice_item.set_left_btn(Some(ButtonDetails::cancel_icon()));
                } else {
                    choice_item.set_left_btn(None);
                }
            }
            if choice_index == self.count() - 1 {
                choice_item.set_right_btn(None);
            }
        }

        (choice_item, choice_index)
    }
}

/// Simple wrapper around `ChoicePage` that allows for
/// inputting a list of values and receiving the chosen one.
pub struct SimpleChoice {
    choice_page: ChoicePage<ChoiceFactorySimple, usize>,
    page_count: u16,
    return_index: bool,
    ignore_cancelled: bool,
    /// Which items are dangerous (e.g. cancelling the whole flow).
    danger_items: Vec<bool, MAX_LENGTH>,
    /// Page counter at the top right, shown in context menus.
    scrollbar: Option<ScrollBar>,
}

impl SimpleChoice {
    pub fn new(
        str_choices: Vec<TString<'static>, MAX_LENGTH>,
        controls: ChoiceControls,
        select_text: TString<'static>,
    ) -> Self {
        let page_count = str_choices.len() as u16;
        let choices = ChoiceFactorySimple::new(str_choices, controls, select_text);
        let choice_page = ChoicePage::new(choices).with_controls(controls);
        Self {
            choice_page,
            page_count,
            return_index: false,
            ignore_cancelled: false,
            danger_items: Vec::new(),
            scrollbar: None,
        }
    }

    /// Context menu: menu buttons, page counter and the neighbouring items
    /// shown. Returns the index of the selected item, closing it is not
    /// reported as cancelling to MicroPython. Shared by `select_menu` and the
    /// tutorial menu.
    pub fn menu(
        labels: Vec<TString<'static>, MAX_LENGTH>,
        danger_items: Vec<bool, MAX_LENGTH>,
        current: usize,
    ) -> Self {
        Self::new(labels, ChoiceControls::Cancellable, TString::empty())
            .with_menu_buttons(danger_items)
            .with_initial_page_counter(current)
            .with_show_incomplete()
            .with_return_index()
            .with_ignore_cancelled()
    }

    /// Set the page counter at the very beginning.
    pub fn with_initial_page_counter(mut self, page_counter: usize) -> Self {
        self.choice_page = self.choice_page.with_initial_page_counter(page_counter);
        self
    }

    /// Show only the currently selected item, nothing left/right.
    pub fn with_only_one_item(mut self) -> Self {
        self.choice_page = self.choice_page.with_only_one_item(true);
        self
    }

    /// Show choices even when they do not fit entirely.
    pub fn with_show_incomplete(mut self) -> Self {
        self.choice_page = self.choice_page.with_incomplete(true);
        self
    }

    /// Returning chosen page index instead of the string result.
    pub fn with_return_index(mut self) -> Self {
        self.return_index = true;
        self
    }

    /// Returning `CONFIRMED` to MicroPython (instead of `CANCELLED`).
    pub fn with_ignore_cancelled(mut self) -> Self {
        self.ignore_cancelled = true;
        self
    }

    /// Using the context menu buttons - arrow glyph to enter an item - and
    /// the page counter. `danger_items` marks the items that are dangerous.
    pub fn with_menu_buttons(mut self, danger_items: Vec<bool, MAX_LENGTH>) -> Self {
        self.choice_page = self.choice_page.with_choice_factory(|choices| {
            choices.menu_buttons = true;
        });
        self.danger_items = danger_items;
        self.scrollbar = Some(ScrollBar::new(self.page_count));
        self
    }

    /// Keeping the page counter in sync with the current item.
    fn update_scrollbar(&mut self) {
        let page = self.choice_page.page_index() as u16;
        if let Some(scrollbar) = &mut self.scrollbar {
            scrollbar.change_page(page);
        }
    }

    /// Translating the resulting index into actual string choice.
    pub fn result_by_index(&self, index: usize) -> TString<'static> {
        self.choice_page.choice_factory().get_string(index)
    }
}

impl Component for SimpleChoice {
    type Msg = ChoiceMsg<usize>;

    fn place(&mut self, bounds: Rect) -> Rect {
        self.update_scrollbar();
        self.scrollbar.place(bounds);
        self.choice_page.place(bounds)
    }

    fn event(&mut self, ctx: &mut EventCtx, event: Event) -> Option<Self::Msg> {
        ctx.set_page_count(self.page_count);
        let msg = self.choice_page.event(ctx, event);
        // The choice page repaints the whole screen when the item changes
        self.update_scrollbar();
        msg
    }

    fn render<'s>(&'s self, target: &mut impl Renderer<'s>) {
        self.choice_page.render(target);
        self.scrollbar.render(target);
    }
}

#[cfg(feature = "micropython")]
mod micropython {
    use super::SimpleChoice;
    use crate::micropython::{Error, Obj};
    use crate::ui::layout::obj::ComponentMsgObj;
    use crate::ui::layout::result::{CANCELLED, CONFIRMED};

    impl ComponentMsgObj for SimpleChoice {
        fn msg_try_into_obj(&self, msg: Self::Msg) -> Result<Obj, Error> {
            match msg {
                Self::Msg::Cancel => Ok(if self.ignore_cancelled {
                    // avoid raising `ActionCancelled` exception
                    CONFIRMED.as_obj()
                } else {
                    CANCELLED.as_obj()
                }),
                Self::Msg::Choice { item, .. } => {
                    if self.return_index {
                        item.try_into()
                    } else {
                        let text = self.result_by_index(item);
                        text.try_into()
                    }
                }
            }
        }
    }
}

// DEBUG-ONLY SECTION BELOW

#[cfg(feature = "ui_debug")]
impl crate::trace::Trace for SimpleChoice {
    fn trace(&self, t: &mut dyn crate::trace::Tracer) {
        t.component("SimpleChoice");
        t.child("choice_page", &self.choice_page);
        t.in_list("danger_items", &|l| {
            for danger in self.danger_items.iter() {
                l.bool(*danger);
            }
        });
    }
}
