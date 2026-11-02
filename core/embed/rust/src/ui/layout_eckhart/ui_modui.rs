use super::component::Button;
use super::firmware::{ActionBar, Header, Hint, TextScreen};
use super::theme::gradient::Gradient;
use super::{flow, theme, UIEckhart};
use crate::micropython::gc::Gc;
use crate::micropython::list::List;
use crate::micropython::Error;
use crate::strutil::TString;
use crate::translations::TR;
use crate::ui::button_request::ButtonRequestCode;
use crate::ui::component::text::paragraphs::ParagraphSource as _;
use crate::ui::geometry::LinearPlacement;
use crate::ui::layout::obj::{LayoutObj, RootComponent};
use crate::ui::ui_firmware::FirmwareUI;
use crate::ui::ui_modui::{FieldStyles, Fields, ModUI};

/// `amount` is the style the summary draws its amount with, `address` keeps
/// the chunking this model gives addresses, and a `note` is plain text: a
/// label's style would make it read as one.
static FIELD_STYLES: FieldStyles = FieldStyles {
    label: &theme::TEXT_SMALL_LIGHT,
    text: &theme::TEXT_REGULAR,
    amount: &theme::TEXT_MONO_MEDIUM_LIGHT,
    address: &theme::TEXT_MONO_ADDRESS_CHUNKS,
    note: &theme::TEXT_REGULAR,
    warning: &theme::TEXT_SMALL_WARNING,
    label_spacing: theme::PROP_INNER_SPACING,
    field_spacing: theme::PROPS_SPACING,
};

impl ModUI for UIEckhart {
    fn review(
        title: TString<'static>,
        fields: Fields,
        verb: Option<TString<'static>>,
        hold: bool,
    ) -> Result<Gc<LayoutObj>, Error> {
        // One screen for every review, whatever it holds. The menu button
        // opens the driver's menu, which holds the way out. A streamed field's
        // pages are counted in the hint.
        let paragraphs = fields
            .paragraphs(&FIELD_STYLES)
            .into_paragraphs()
            .with_placement(LinearPlacement::vertical());
        // Core's own confirm button: green when it confirms, a hold when held.
        let confirm = match (hold, verb) {
            (true, verb) => Button::with_text(verb.unwrap_or(TR::buttons__hold_to_confirm.into()))
                .with_long_press(theme::CONFIRM_HOLD_DURATION)
                .styled(theme::firmware::button_confirm())
                .with_gradient(Gradient::SignGreen),
            (false, Some(verb)) => Button::with_text(verb),
            (false, None) => Button::with_text(TR::buttons__confirm.into())
                .styled(theme::firmware::button_confirm())
                .with_gradient(Gradient::SignGreen),
        };
        let mut screen = TextScreen::new(paragraphs)
            .with_header(Header::new(title).with_menu_button())
            .with_action_bar(ActionBar::new_single(confirm))
            .with_external_menu(true);
        if fields.is_streamed() {
            screen = screen.with_hint(Hint::new_page_counter());
        }
        LayoutObj::new_root(RootComponent::new(screen))
    }

    fn extra(title: TString<'static>, fields: Fields) -> Result<Gc<LayoutObj>, Error> {
        // One fact per screen, so the bar offers the way forward; the header's
        // close button leaves the extra at any fact.
        let paragraphs = fields
            .paragraphs(&FIELD_STYLES)
            .into_paragraphs()
            .with_placement(LinearPlacement::vertical());
        // Continue moves to the extra's next page, as the other models' extras do.
        let screen = TextScreen::new(paragraphs)
            .with_header(Header::new(title).with_close_button())
            .with_action_bar(ActionBar::new_single(Button::with_text(
                TR::buttons__continue.into(),
            )));
        LayoutObj::new_root(RootComponent::new(screen))
    }

    fn danger(title: TString<'static>, fields: Fields) -> Result<Gc<LayoutObj>, Error> {
        LayoutObj::new_root(flow::show_danger::new_show_danger_fields(
            title,
            fields.paragraphs(&FIELD_STYLES),
        )?)
    }

    fn verify_address(
        address: TString<'static>,
        account: Option<TString<'static>>,
        path: Option<TString<'static>>,
        br_name: TString<'static>,
    ) -> Result<Gc<LayoutObj>, Error> {
        LayoutObj::new_root(Self::flow_get_address(
            address,
            TR::words__receive.into(),
            None,
            Some(TString::empty()),
            None,
            true,
            address,
            true,
            account,
            path,
            List::alloc(&[])?.into(),
            ButtonRequestCode::Address as u16,
            br_name,
        )?)
    }

    fn verify_pubkey(
        pubkey: TString<'static>,
        account: Option<TString<'static>>,
        path: Option<TString<'static>>,
        br_name: TString<'static>,
    ) -> Result<Gc<LayoutObj>, Error> {
        LayoutObj::new_root(Self::flow_get_pubkey(
            pubkey,
            TR::address__public_key.into(),
            None,
            None,
            pubkey,
            account,
            path,
            ButtonRequestCode::PublicKey as u16,
            br_name,
        )?)
    }

    fn done(text: TString<'static>, time_ms: u32) -> Result<Gc<LayoutObj>, Error> {
        Self::show_success(
            TR::words__title_done.into(),
            TR::instructions__continue_in_app.into(),
            text,
            false,
            time_ms,
        )
    }
}
