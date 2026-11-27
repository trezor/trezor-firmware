from typing import *
from buffer_types import *
from trezor import utils
from trezor.enums import ButtonRequestType, RecoveryType
# Note: `PropertyType` / `StrPropertyType` are very much WIP.
# Historical context: Initially all we had was
# `tuple[str, str]`, `tuple[str | None, str | bytes | None, bool | None]`, etc.
# which we unified under `PropertyType`.
# We then later introduced `StrPropertyType` for cases where the value
# cannot be `bytes` and started getting rid of `PropertyType` uses.
# There are still a few instances where properties use `bytes`,
# but we should probably get rid of all and drop `PropertyType` completely.
# The next goal would be to replace the `bool` with something
# that can encode actual types / rendering strategies.
# See more details here: https://github.com/trezor/trezor-firmware/issues/5411
PropertyType = tuple[str | None, StrOrBytes | None, bool | None]
StrPropertyType = tuple[str | None, str | None, bool | None]
T = TypeVar("T")


# rust/src/ui/api/firmware_micropython.rs
class LayoutObj(Generic[T]):
    """Representation of a Rust-based layout object.
    see `trezor::ui::layout::obj::LayoutObj`.
    """
    def attach_timer_fn(
        self, fn: Callable[[int, int], None], attach_type: AttachType | None
    ) -> LayoutState | None:
        """Attach a timer setter function.
        The layout object can call the timer setter with two arguments,
        `token` and `duration_ms`. When `duration_ms` elapses, the layout object
        expects a callback to `self.timer(token)`.
        """
    if utils.USE_TOUCH:
        def touch_event(self, event: int, x: int, y: int) -> LayoutState | None:
            """Receive a touch event `event` at coordinates `x`, `y`."""
    if utils.USE_BUTTON:
        def button_event(self, event: int, button: int) -> LayoutState | None:
            """Receive a button event `event` for button `button`."""
    if utils.USE_BLE:
        def ble_event(self, event: int, data: bytes) -> LayoutState | None:
            """Receive a BLE event."""
    if utils.USE_POWER_MANAGER:
        def pm_event(self, flags: int) -> LayoutState | None:
            """Receive a power management event with packed flags."""
    def progress_event(self, value: int, description: str) -> LayoutState | None:
        """Receive a progress event."""
    def usb_event(self, connected: bool) -> LayoutState | None:
        """Receive a USB connect/disconnect event."""
    def timer(self, token: int) -> LayoutState | None:
        """Callback for the timer set by `attach_timer_fn`.
        This function should be called by the executor after the corresponding
        duration elapses.
        """
    def paint(self) -> bool:
        """Paint the layout object on screen.
        Will only paint updated parts of the layout as required.
        Returns True if any painting actually happened.
        """
    def request_complete_repaint(self) -> None:
        """Request a complete repaint of the screen.
        Does not repaint the screen, a subsequent call to `paint()` is required.
        """
    if __debug__:
        def trace(self, tracer: Callable[[str], None]) -> None:
            """Generate a JSON trace of the layout object.
            The JSON can be emitted as a sequence of calls to `tracer`, each of
            which is not necessarily a valid JSON chunk. The caller must
            reassemble the chunks to get a sensible result.
            """
        def bounds(self) -> None:
            """Paint bounds of individual components on screen."""
    def page_count(self) -> int:
        """Return the number of pages in the layout object."""
    def button_request(self) -> tuple[ButtonRequestType, str] | None:
        """Return (code, type) of button request made during the last event or timer pass."""
    def needs_params_refresh(self) -> bool:
        """Return True if the layout is waiting for fresh construction
        parameters.
        The request stays pending until `update_params()` serves it.
        """
    def update_params(self, params: Mapping[str, Any]) -> LayoutState | None:
        """Hand fresh construction parameters to the layout.
        `params` takes the same keys the layout was constructed with. The
        layout updates itself in place, without being restarted.
        """
    def get_transition_out(self) -> AttachType:
        """Return the transition type."""
    def return_value(self) -> T | None:
        """Take the return value of the layout object.
        Not idempotent: after `return_value()` is called, subsequent calls will return None.
        May raise in case there was an error when constructing the return value.
        """
    # TODO: remove after https://github.com/trezor/trezor-firmware/issues/6811 is resolved.
    def __del__(self) -> None:
        """Calls drop on contents of the root component."""
    # TODO: remove after https://github.com/trezor/trezor-firmware/issues/6811 is resolved.
    def __enter__(self) -> LayoutObj[T]:
        """Enters a context manager (checking the root component is not dropped)."""
    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exits a context manager (dropping the root component)."""


# rust/src/ui/api/firmware_micropython.rs
class LayoutContext(Protocol[T]):
    """Scopes the lifetime of a Rust-based layout object."""
    def __enter__(self) -> LayoutObj[T]:
        """Enters a context manager (checking the root component is not dropped)."""
    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Exits a context manager (dropping the root component)."""


# rust/src/ui/api/firmware_micropython.rs
class UiResult:
    """Result of a UI operation."""
    pass
CONFIRMED: UiResult
BACK: UiResult
CANCELLED: UiResult
INFO: UiResult


# rust/src/ui/api/firmware_micropython.rs
def check_homescreen_format(data: AnyBytes) -> bool:
    """Check homescreen format and dimensions."""


# rust/src/ui/api/firmware_micropython.rs
def disable_animation(disable: bool) -> None:
    """Disable animations, debug builds only."""


# rust/src/ui/api/firmware_micropython.rs
def backlight_get() -> int:
    """Get currently set backlight level. Returns None if backlight is not supported."""


# rust/src/ui/api/firmware_micropython.rs
def backlight_set(level: int) -> None:
    """Set backlight to desired level."""


# rust/src/ui/api/firmware_micropython.rs
def backlight_fade(level: int) -> None:
    """Fade backlight to desired level."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_action(
    *,
    title: str,
    action: str | None,
    description: str | None,
    subtitle: str | None = None,
    verb: str | None = None,
    cancel: bool = True,
    verb_cancel: str | None = None,
    hold: bool = False,
    danger: bool = False,  # unused on caesar
    reverse: bool = False,
    prompt_screen: bool = False,
    prompt_title: str | None = None,
    external_menu: bool = False,
) -> LayoutContext[UiResult]:
    """Confirm action. Delizia: with an external menu and no text, only the hold prompt
    is shown."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_address(
    *,
    title: str,
    address: StrOrBytes,
    address_label: str | None = None,
    verb: str | None = None,
    info_button: bool = False,
    chunkify: bool = False,
) -> LayoutContext[UiResult]:
    """Confirm address."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_trade(
    *,
    title: str,
    subtitle: str,
    sell_amount: str | None,
    buy_amount: str,
    back_button: bool = False,
) -> LayoutContext[UiResult]:
    """A general way to confirm a "trade", which consists of
    two amounts - one that is sold and what that is bought."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_value(
    *,
    title: str,
    value: StrOrBytes,
    description: str | None,
    is_data: bool = True,
    extra: str | None = None,
    subtitle: str | None = None,
    verb: str | None = None,
    verb_cancel: str | None = None,
    info: bool = False,
    hold: bool = False,
    chunkify: bool = False,
    page_counter: bool = False,
    prompt_screen: bool = False,
    cancel: bool = False,
    back_button: bool = False,
    footer: tuple[str, bool] | None = None,
    external_menu: bool = False,
) -> LayoutContext[UiResult]:
    """Confirm a generic piece of information on the screen.
    The value can either be human readable text (`is_data=False`)
    or something else - like an address or a blob of data.
    The difference between the two kinds of values
    is both in the font and in the linebreak strategy."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_value_intro(
    *,
    title: str,
    value: StrOrBytes,
    subtitle: str | None = None,
    verb: str | None = None,
    verb_cancel: str | None = None,
    hold: bool = False,
    chunkify: bool = False,
    verb_view_all: str | None = None,
    external_menu: bool = False,
) -> LayoutContext[UiResult]:
    """Similar to `confirm_value`, but only the first page is shown.
    This function is intended as a building block for a higher level `confirm_blob`
    abstraction which can paginate the blob, show just the first page
    and instruct the user to view the complete blob if they wish."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_coinjoin(
    *,
    max_rounds: str,
    max_feerate: str,
    max_coordinator_fee_pct: str,
) -> LayoutContext[UiResult]:
    """Confirm coinjoin authorization."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_emphasized(
    *,
    title: str,
    items: Iterable[str | tuple[bool, str]],
    verb: str | None = None,
) -> LayoutContext[UiResult]:
    """Confirm formatted text that has been pre-split in python. For tuples
    the first component is a bool indicating whether this part is emphasized."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_fido(
    *,
    title: str,
    app_name: str,
    icon_name: str | None,
    accounts: Sequence[str | None],
) -> LayoutContext[int | UiResult]:
    """FIDO confirmation.
    Returns page index in case of confirmation and CANCELLED otherwise.
    """


# rust/src/ui/api/firmware_micropython.rs
def confirm_homescreen(
    *,
    title: str,
    image: AnyBytes,
) -> LayoutContext[UiResult]:
    """Confirm homescreen."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_modify_fee(
    *,
    title: str,
    sign: int,
    user_fee_change: str,
    total_fee_new: str,
    fee_rate_amount: str | None,
) -> LayoutContext[UiResult]:
    """Decrease or increase transaction fee."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_modify_output(
    *,
    sign: int,
    amount_change: str,
    amount_new: str,
) -> LayoutContext[UiResult]:
    """Decrease or increase output amount."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_more(
    *,
    title: str,
    button: str,
    button_style_confirm: bool = False,
    hold: bool = False,
    items: Iterable[tuple[StrOrBytes, bool]],
) -> LayoutContext[UiResult]:
    """Confirm long content with the possibility to go back from any page.
    Meant to be used with confirm_with_info on UI Bolt and Caesar."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_properties(
    *,
    title: str,
    subtitle: str | None = None,
    items: Sequence[PropertyType],
    hold: bool = False,
    verb: str | None = None,
    external_menu: bool = False,
) -> LayoutContext[UiResult]:
    """Confirm list of key-value pairs. The third component in the tuple should be True if
    the value is to be rendered as binary with monospace font, False otherwise."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_reset_device(recovery: bool) -> LayoutContext[UiResult]:
    """Confirm TOS before creating wallet creation or wallet recovery."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_summary(
    *,
    amount: str | None,
    amount_label: str | None,
    fee: str,
    fee_label: str,
    title: str | None = None,
    account_items: Iterable[StrPropertyType] | None = None,
    account_title: str | None = None,
    extra_items: Iterable[StrPropertyType] | None = None,
    extra_title: str | None = None,
    verb_cancel: str | None = None,
    back_button: bool = False,
    external_menu: bool = False,
) -> LayoutContext[UiResult]:
    """Confirm summary of a transaction.
    account_items and extra_items need to be:
     * a list (on Eckhart)
     * an iterable (on Delizia)
     * None / non-None on Bolt
     * None on Caesar (shown in the external menu instead)
    TODO: get rid of account_items and extra_items for consistency!
    """


# rust/src/ui/api/firmware_micropython.rs
def confirm_with_info(
    *,
    title: str,
    subtitle: str | None = None,
    items: Iterable[tuple[StrOrBytes, bool]],
    verb: str,
    verb_info: str | None = None,
    verb_cancel: str | None = None,
    external_menu: bool = False,
) -> LayoutContext[UiResult]:
    """Confirm given items but with third button. Always single page
    without scrolling. In Delizia, the button is placed in
    context menu."""


# rust/src/ui/api/firmware_micropython.rs
def continue_recovery_homepage(
    *,
    text: str,
    subtext: str | None,
    button: str | None,
    recovery_type: RecoveryType,
    show_instructions: bool = False,  # unused on bolt
    remaining_shares: Iterable[tuple[str, str]] | None = None,
) -> LayoutContext[UiResult]:
    """Device recovery homescreen."""


# rust/src/ui/api/firmware_micropython.rs
def flow_confirm_set_new_code(
    *,
    is_wipe_code: bool,
) -> LayoutContext[UiResult]:
    """Confirm new PIN/wipe code setup with an option to cancel action."""


# rust/src/ui/api/firmware_micropython.rs
def flow_get_address(
    *,
    address: str,
    title: str,
    subtitle: str | None,
    description: str | None,
    hint: str | None,
    chunkify: bool,
    address_qr: str,
    case_sensitive: bool,
    account: str | None,
    path: str | None,
    xpubs: Sequence[tuple[str, str]],
    br_code: ButtonRequestType,
    br_name: str,
) -> LayoutContext[UiResult]:
    """Get address / receive funds."""


# rust/src/ui/api/firmware_micropython.rs
def flow_get_pubkey(
    *,
    pubkey: str,
    title: str,
    subtitle: str | None,
    description: str | None,
    hint: str | None,
    chunkify: bool,
    pubkey_qr: str,
    case_sensitive: bool,
    account: str | None,
    path: str | None,
    br_code: ButtonRequestType,
    br_name: str,
) -> LayoutContext[UiResult]:
    """Get public key."""


# rust/src/ui/api/firmware_micropython.rs
def multiple_pages_texts(
    *,
    title: str,
    verb: str,
    items: Sequence[str],
) -> LayoutContext[UiResult]:
    """Show multiple texts, each on its own page. TR specific."""


# rust/src/ui/api/firmware_micropython.rs
def prompt_backup() -> LayoutContext[UiResult]:
    """Strongly recommend user to do a backup."""


# rust/src/ui/api/firmware_micropython.rs
def request_bip39(
    *,
    prompt: str,
    prefill_word: str,
    can_go_back: bool,
) -> LayoutContext[str]:
    """BIP39 word input keyboard."""


# rust/src/ui/api/firmware_micropython.rs
def request_slip39(
    *,
    prompt: str,
    prefill_word: str,
    can_go_back: bool,
) -> LayoutContext[str]:
    """SLIP39 word input keyboard."""


# rust/src/ui/api/firmware_micropython.rs
def request_number(
    *,
    title: str,
    count: int,
    min_count: int,
    max_count: int,
    description: str | None = None,
    more_info_callback: Callable[[int], str] | None = None,
) -> LayoutContext[tuple[UiResult, int]]:
    """Number input with + and - buttons, optional static description and optional dynamic
    description."""


# rust/src/ui/api/firmware_micropython.rs
def request_duration(
    *,
    title: str,
    duration_ms: int,
    min_ms: int,
    max_ms: int,
    description: str | None = None,
) -> LayoutContext[tuple[UiResult, int]]:
    """Duration input with + and - buttons, optional static description. """


# rust/src/ui/api/firmware_micropython.rs
def request_pin(
    *,
    prompt: str,
    attempts: str,
    allow_cancel: bool = True,
    wrong_pin: bool = False,
    last_attempt: bool = False,
) -> LayoutContext[str | UiResult]:
    """Request pin on device."""


# rust/src/ui/api/firmware_micropython.rs
def request_passphrase(
    *,
    prompt: str,
    prompt_empty: str,
    max_len: int,
) -> LayoutContext[str | UiResult]:
    """Passphrase input keyboard."""


# rust/src/ui/api/firmware_micropython.rs
def request_string(
    *,
    prompt: str,
    max_len: int,
    allow_empty: bool,
    prefill: str | None,
) -> LayoutContext[str | UiResult]:
    """Label input keyboard."""


# rust/src/ui/api/firmware_micropython.rs
def select_menu(
    *,
    items: Iterable[tuple[str, int]],
    current: int,
) -> LayoutContext[int | UiResult]:
    """Select an item from a menu. Each item is its label and its
    `MenuItemIntent`. Returns index in range `0..len(items)`."""


# rust/src/ui/api/firmware_micropython.rs
def select_word(
    *,
    title: str,
    description: str,
    words: Iterable[str],
) -> LayoutContext[int]:
    """Select mnemonic word from three possibilities - seed check after backup. The
    iterable must be of exact size. Returns index in range `0..3`."""


# rust/src/ui/api/firmware_micropython.rs
def select_word_count(
    *,
    recovery_type: RecoveryType,
) -> LayoutContext[int | str | UiResult]:  # TR returns str
    """Select a mnemonic word count from the options: 12, 18, 20, 24, or 33.
    For unlocking a repeated backup, select between 20 and 33."""


# rust/src/ui/api/firmware_micropython.rs
def set_brightness(*, current: int | None = None) -> LayoutContext[UiResult]:
    """Show the brightness configuration dialog."""


# rust/src/ui/api/firmware_micropython.rs
def show_address_details(
    *,
    qr_title: str,
    address: str,
    case_sensitive: bool,
    details_title: str,
    account: tuple[str, str] | None,
    path: tuple[str, str] | None,
    xpubs: Sequence[tuple[str, str]],
) -> LayoutContext[UiResult]:
    """Show address details - QR code, account, path, cosigner xpubs."""


# rust/src/ui/api/firmware_micropython.rs
def show_checklist(
    *,
    title: str,
    items: Iterable[str],
    active: int,
    button: str,
    back_button: bool = False,
) -> LayoutContext[UiResult]:
    """Checklist of backup steps. Active index is highlighted, previous items have check
    mark next to them. Limited to 3 items."""


# rust/src/ui/api/firmware_micropython.rs
def show_danger(
    *,
    title: str,
    description: str,
    value: str = "",
    menu_title: str | None = None,
    verb_cancel: str | None = None,
) -> LayoutContext[UiResult]:
    """Warning modal that makes it easier to cancel than to continue."""


# rust/src/ui/api/firmware_micropython.rs
def show_error(
    *,
    title: str,
    button: str,
    description: str = "",
    allow_cancel: bool = True,
    time_ms: int = 0,
    hint: str | None = None,
) -> LayoutContext[UiResult]:
    """Error modal. No buttons shown when `button` is empty string.
    Eckhart only: `hint` is shown above the buttons."""


# rust/src/ui/api/firmware_micropython.rs
def show_group_share_success(
    *,
    lines: Iterable[str],
) -> LayoutContext[UiResult]:
    """Shown after successfully finishing a group."""


# rust/src/ui/api/firmware_micropython.rs
def show_homescreen(
    *,
    label: str,
    notification: tuple[str, int, bool] | None = None,
    lockable: bool,
    skip_first_paint: bool,
) -> LayoutContext[UiResult]:
    """Idle homescreen."""


# rust/src/ui/api/firmware_micropython.rs
class DeviceMenuParams(TypedDict):
    """Everything the device menu is built from.
    The same set opens the menu and refreshes a running one through
    `LayoutObj.update_params`. A refresh always carries the complete set
    and rebuilds the menu from it; there is no partial update or diff, so
    every key is always present. A value of `None` therefore means "not
    applicable on this device", never "unchanged".
    """
    init_submenu_idx: int | None
    init_submenu_offset: int
    backup_failed: bool
    backup_needed: bool
    ble_enabled: bool
    paired_devices: Iterable[tuple[str, tuple[str, str] | None]]
    connected_idx: int | None
    pin_enabled: bool | None
    auto_lock: tuple[str, str] | None
    wipe_code_enabled: bool | None
    backup_check_allowed: bool
    device_name: str | None
    brightness: str | None
    tap_to_wake_enabled: bool | None
    haptics_enabled: bool | None
    led_enabled: bool | None
    about_items: Sequence[tuple[str | None, StrOrBytes | None, bool | None]]
    production_year: str | None


# rust/src/ui/api/firmware_micropython.rs
def show_device_menu(
    params: DeviceMenuParams,
) -> LayoutContext[tuple[str, int | None, int, int]]:
    """Show the device menu. Result is a tuple (action, action_arg, next_menu_id, next_menu_offset)."""


# rust/src/ui/api/firmware_micropython.rs
def show_pairing_device_name(
    *,
    description: str,
    device_name: str,
) -> LayoutContext[UiResult]:
    """Pairing device: first screen (device name).
    Returns if BLEEvent::PairingRequest is received."""


# rust/src/ui/api/firmware_micropython.rs
def show_ble_pairing_code(
    *,
    title: str,
    description: str,
    code: str,
) -> LayoutContext[UiResult]:
    """BLE pairing: second screen (pairing code).
    Returns on BLEEvent::{PairingCanceled, Disconnected}."""


# rust/src/ui/api/firmware_micropython.rs
def wait_ble_host_confirmation() -> LayoutContext[UiResult]:
    """Pairing device: third screen (waiting for host confirmation).
    Returns on BLEEvent::{PairingCanceled, Disconnected}."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_thp_pairing(
    *,
    title: str,
    description: str,
    args: Iterable[str],
) -> LayoutContext[UiResult]:
    """THP pairing: first screen (host and app names)."""


# rust/src/ui/api/firmware_micropython.rs
def show_thp_pairing_code(
    *,
    title: str,
    description: str,
    code: str,
) -> LayoutContext[UiResult]:
    """THP pairing: second screen (pairing code)."""


# rust/src/ui/api/firmware_micropython.rs
def show_info(
    *,
    title: str,
    description: str = "",
    button: tuple[str, bool] | None = None,
    time_ms: int = 0,
    external_menu: bool = False,
    hint: str | None = None,
    cancel: bool = False,
) -> LayoutContext[UiResult]:
    """Info screen.
    Eckhart only: `hint` is shown above the buttons, with an info icon. `cancel`
    adds a cancel button (X); without `button`, the confirm button is a checkmark."""


# rust/src/ui/api/firmware_micropython.rs
def show_nfc_tap(
    *,
    title: str,
    description: str,
    warning: bool = False,
    highlight: bool = False,
) -> LayoutContext[UiResult]:
    """Ask to hold an NFC card to the back of the device. Shows the NFC graphic and
    the menu button. `warning` makes the title yellow with an info icon (e.g. after
    a problem with the previous card), `highlight` makes it green. Eckhart only."""


# rust/src/ui/api/firmware_micropython.rs
def show_info_with_cancel(
    *,
    title: str,
    items: list[StrPropertyType],
    horizontal: bool = False,
    chunkify: bool = False,
) -> LayoutContext[UiResult]:
    """Show metadata for outgoing transaction with a 'close' button."""


# rust/src/ui/api/firmware_micropython.rs
def show_lockscreen(
    *,
    label: str | None,
    bootscreen: bool,
    skip_first_paint: bool,
    coinjoin_authorized: bool = False,
) -> LayoutContext[UiResult]:
    """Homescreen for locked device."""


# rust/src/ui/api/firmware_micropython.rs
def show_mismatch(*, title: str) -> LayoutContext[UiResult]:
    """Warning of receiving address mismatch."""


# rust/src/ui/api/firmware_micropython.rs
def show_progress(
    *,
    description: str,
    indeterminate: bool = False,
    title: str | None = None,
    danger: bool = False,
) -> LayoutObj[UiResult]:
    """Show progress loader. Please note that the number of lines reserved on screen for
    description is determined at construction time. If you want multiline descriptions
    make sure the initial description has at least that amount of lines."""


# rust/src/ui/api/firmware_micropython.rs
def show_progress_coinjoin(
    *,
    title: str,
    indeterminate: bool = False,
    time_ms: int = 0,
    skip_first_paint: bool = False,
) -> LayoutObj[UiResult]:
    """Show progress loader for coinjoin. Returns CANCELLED after a specified time when
    time_ms timeout is passed."""


# rust/src/ui/api/firmware_micropython.rs
def show_properties(
    *,
    title: str,
    value: Sequence[PropertyType] | str,
    subtitle: str | None = None,
) -> LayoutContext[None]:
    """Show a list of key-value pairs, or a monospace string."""


# rust/src/ui/api/firmware_micropython.rs
def show_remaining_shares(
    *,
    pages: Iterable[tuple[str, str]],
) -> LayoutContext[UiResult]:
    """Shows SLIP39 state after info button is pressed on `confirm_recovery`."""


# rust/src/ui/api/firmware_micropython.rs
def show_share_words(
    *,
    words: Iterable[str],
    title: str | None = None,
) -> LayoutContext[UiResult]:
    """Show mnemonic for backup."""


# rust/src/ui/api/firmware_micropython.rs
def show_share_words_extended(
    *,
    words: Iterable[str],
    subtitle: str | None,
    instructions: Iterable[str],
    instructions_verb: str | None,
    text_footer: str | None,
    text_confirm: str,
    text_check: str,
) -> LayoutContext[UiResult]:
    """Show mnemonic for wallet backup preceded by an instruction screen and followed by a
    confirmation screen."""


# rust/src/ui/api/firmware_micropython.rs
def show_simple(
    *,
    text: str,
    title: str | None = None,
    button: str | None = None,
) -> LayoutContext[UiResult]:
    """Simple dialog with text. TT: optional button."""


# rust/src/ui/api/firmware_micropython.rs
def show_success(
    *,
    title: str,
    button: str,
    description: str = "",
    allow_cancel: bool = False,
    time_ms: int = 0,
    subtext: str | None = None,
    muted: bool = False,
) -> LayoutContext[UiResult]:
    """Success modal. No buttons shown when `button` is empty string.
    Eckhart only: `subtext` is a smaller paragraph under the description, `muted`
    makes the title grey."""


# rust/src/ui/api/firmware_micropython.rs
def show_warning(
    *,
    title: str | None,
    button: str,
    value: str = "",
    description: str = "",
    allow_cancel: bool = True,
    danger: bool = False,  # unused on bolt
) -> LayoutContext[UiResult]:
    """Warning modal. Bolt: No buttons shown when `button` is empty string. Caesar: middle button and centered text."""


# rust/src/ui/api/firmware_micropython.rs
def confirm_cancel() -> LayoutContext[UiResult]:
    """Ask the user to confirm the cancellation (or cancel the cancellation and go back to
    the previous flow)"""


# rust/src/ui/api/firmware_micropython.rs
def tutorial() -> LayoutContext[UiResult]:
    """Show user how to interact with the device."""


# rust/src/ui/api/firmware_micropython.rs
def process_ipc_message(
    *,
    data: bytes,
) -> tuple[LayoutObj[UiResult], ButtonRequestType, str | None]:
    """Process an IPC message by deserializing it and dispatching to the appropriate UI function."""


# rust/src/ui/api/firmware_micropython.rs
def serialize_ui_result(
    *,
    result: UiResult | int,
) -> bytes:
    """Serialize a UI result into bytes to send to the app."""


# rust/src/ui/api/firmware_micropython.rs
def deserialize_progress_message(
    *,
    data: bytes,
) -> Any:
    """Deserialize a progress message from bytes and return it as a MicroPython object."""


# rust/src/ui/api/firmware_micropython.rs
class BacklightLevels:
    """Backlight levels. Values dynamically update based on user settings."""
    MAX: ClassVar[int]
    NORMAL: ClassVar[int]
    LOW: ClassVar[int]
    DIM: ClassVar[int]
    NONE: ClassVar[int]


# rust/src/ui/api/firmware_micropython.rs
class AttachType:
    INITIAL: ClassVar[int]
    RESUME: ClassVar[int]
    SWIPE_UP: ClassVar[int]
    SWIPE_DOWN: ClassVar[int]
    SWIPE_LEFT: ClassVar[int]
    SWIPE_RIGHT: ClassVar[int]


# rust/src/ui/api/firmware_micropython.rs
class NotificationLevel:
    """Notification level determining the style of notification."""
    ALERT: ClassVar[int]
    WARNING: ClassVar[int]
    INFO: ClassVar[int]
    SUCCESS: ClassVar[int]


# rust/src/ui/api/firmware_micropython.rs
class MenuItemIntent:
    """What a menu entry means; each model renders it in its own way."""
    STANDARD: ClassVar[int]
    DANGER: ClassVar[int]


# rust/src/ui/api/firmware_micropython.rs
class LayoutState:
    """Layout state."""
    INITIAL: "ClassVar[LayoutState]"
    ATTACHED: "ClassVar[LayoutState]"
    TRANSITIONING: "ClassVar[LayoutState]"
    DONE: "ClassVar[LayoutState]"


# rust/src/ui/api/firmware_micropython.rs
class DeviceMenuResult:
    """Result of a device menu operation."""
    Close: ClassVar[str]
    ReviewFailedBackup: ClassVar[str]
    DisconnectDevice: ClassVar[str]
    PairDevice: ClassVar[str]
    UnpairDevice: ClassVar[str]
    UnpairAllDevices: ClassVar[str]
    ToggleBluetooth: ClassVar[str]
    SetOrChangePin: ClassVar[str]
    RemovePin: ClassVar[str]
    SetAutoLockBattery: ClassVar[str]
    SetAutoLockUSB: ClassVar[str]
    SetOrChangeWipeCode: ClassVar[str]
    RemoveWipeCode: ClassVar[str]
    CheckBackup: ClassVar[str]
    SetDeviceName: ClassVar[str]
    SetBrightness: ClassVar[str]
    ToggleTapToWake: ClassVar[str]
    ToggleHaptics: ClassVar[str]
    ToggleLed: ClassVar[str]
    WipeDevice: ClassVar[str]
    Reboot: ClassVar[str]
    RebootToBootloader: ClassVar[str]
    TurnOff: ClassVar[str]
