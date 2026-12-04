"""First-run setup guide: welcome → permissions → hotkey → try it.

A short, one-thing-per-screen onboarding in the spirit of Wispr Flow and
Granola. Each page shows live status: the window polls once a second, so a
permission or setting flips to a green checkmark the moment macOS reports
it — no restart, no "click here when done".

The permissions page goes past "is the switch on": once the microphone is
allowed it listens for a moment and confirms it can actually hear you (or
says what's wrong), and when it sends you to System Settings a small card
docks beside that window showing exactly what to click (settings_guide.py).

The last page is a practice box: hold the hotkey, speak, and the transcript
lands right in the window.
"""

import time
from typing import NamedTuple

import objc
from AppKit import (
    NSApp,
    NSBackingStoreBuffered,
    NSBox,
    NSButton,
    NSColor,
    NSFont,
    NSImage,
    NSImageSymbolConfiguration,
    NSImageView,
    NSLevelIndicator,
    NSObject,
    NSScreen,
    NSTextAlignmentCenter,
    NSTextField,
    NSView,
    NSWindow,
)
from Foundation import NSMakeRect, NSTimer

import permissions
from mic_check import MicLevelMonitor
from settings_guide import create_settings_guide, wisper_icon

WIN_W = 520
WIN_H = 460
PAD = 32
BTN_W = 132
FOOTER_W = 168  # primary button: fits "Start using Wisper"
CARD_H = 100  # a rounded card per permission / fix
_LARGE = 3  # NSControlSizeLarge
FOOTER_TOP = WIN_H - 24 - 32  # top edge of the footer buttons

# NSWindowStyleMask
_TITLED = 1 << 0
_CLOSABLE = 1 << 1
_FULL_SIZE_CONTENT = 1 << 15
_FLOATING_LEVEL = 3  # NSFloatingWindowLevel — stays above System Settings
_LEVEL_CONTINUOUS = 1  # NSLevelIndicatorStyleContinuousCapacity
_TITLE_HIDDEN = 1  # NSWindowTitleHidden
_WRAP = 0  # NSLineBreakByWordWrapping
_BADGE_PT = 20.0

PAGES = ("welcome", "permissions", "hotkey", "try")

_INTRO = "Two switches so Wisper can hear you and type for you. Takes about a minute."
_ALL_SET = "You're all set — both permissions are on and working."
_PRIVACY = (
    "Private by design: Wisper only listens while you hold your hotkey, and everything "
    "is transcribed right here on your Mac. Nothing is uploaded."
)

# Permission rows: (key, title)
_STEPS = [("mic", "Microphone"), ("ax", "Accessibility")]
ROW_TOPS = (124, 236)  # top of each permission card
AX_STUCK_S = 20.0  # waiting this long for the Accessibility switch → offer a reset


class RowState(NamedTuple):
    """How one permission row looks. ``mode`` says what its button does."""

    symbol: str  # SF Symbol for the badge
    tone: str  # "todo" | "ok" | "warn" | "wait"
    detail: str
    button: str | None = None  # button title, or None for no button
    mode: str | None = None


def mic_row_state(status, heard_on, monitor) -> RowState:
    """Microphone row: allowed? and if so, can we actually hear you?"""
    if status == "denied":
        return RowState(
            "exclamationmark.circle.fill",
            "warn",
            "Microphone access is turned off. Switch Wisper on in Settings — we'll show you where.",
            "Open Settings",
            "settings",
        )
    if status != "granted":
        return RowState(
            "1.circle",
            "todo",
            "So Wisper can hear you. macOS will ask — click Allow.",
            "Allow",
            "allow",
        )
    if heard_on:
        return RowState("checkmark.circle.fill", "ok", f"Working — heard you on {heard_on}.")
    if monitor.error:
        return RowState(
            "exclamationmark.circle.fill",
            "warn",
            "Allowed, but the microphone wouldn't start. Is one connected?",
            "Try Again",
            "retry",
        )
    if monitor.silent_too_long:
        return RowState(
            "exclamationmark.circle.fill",
            "warn",
            f"Allowed, but it's silent on {monitor.device_name()}. Pick the right mic "
            "or turn up the input level.",
            "Sound Settings",
            "sound",
        )
    if monitor.running:
        return RowState("waveform", "wait", "Allowed. Now say something to check it works…")
    return RowState("checkmark.circle.fill", "ok", "Allowed.")


def ax_row_state(status, requested_at, now, can_reset) -> RowState:
    """Accessibility row: not asked yet → waiting on you in Settings → stuck → on."""
    if status == "granted":
        return RowState(
            "checkmark.circle.fill", "ok", "Enabled — Wisper can see your hotkey and paste."
        )
    if requested_at is None:
        return RowState(
            "2.circle",
            "todo",
            "So Wisper can notice your hotkey and paste text. You'll flip one switch.",
            "Open Settings",
            "settings",
        )
    if can_reset and now - requested_at >= AX_STUCK_S:
        return RowState(
            "exclamationmark.circle.fill",
            "warn",
            "Switched it on and still waiting? macOS may be holding an old entry "
            "for Wisper — a reset clears it.",
            "Reset & Retry",
            "reset",
        )
    return RowState(
        "hourglass",
        "wait",
        "Waiting for you to switch on Wisper in System Settings…",
        "Show Me Again",
        "settings",
    )


_FEATURES = [
    ("mic.fill", "Hold a key, speak, let go — your words appear at your cursor."),
    ("lock.fill", "Runs entirely on your Mac. Your voice never leaves it."),
    ("bolt.fill", "Works anywhere you can type: email, Slack, docs, code."),
]

_PRIMARY_TITLES = {
    "welcome": "Get started",
    "permissions": "Continue",
    "hotkey": "Continue",
    "try": "Finish",
}


def _label(text, size=13.0, bold=False, secondary=False, lines=1, center=False):
    field = NSTextField.labelWithString_(text)
    field.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
    if secondary:
        field.setTextColor_(NSColor.secondaryLabelColor())
    if lines > 1:
        field.setLineBreakMode_(_WRAP)
        field.setMaximumNumberOfLines_(lines)
    if center:
        field.setAlignment_(NSTextAlignmentCenter)
    return field


def _symbol(name):
    return NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)


def _dots(page):
    """Step indicator, e.g. "● ○ ○ ○" on the first page."""
    current = PAGES.index(page)
    return " ".join("●" if i == current else "○" for i in range(len(PAGES)))


def _card(parent, x, top, w, h):
    """A soft rounded panel that groups one row (System Settings style)."""
    box = NSBox.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    box.setBoxType_(4)  # NSBoxCustom
    box.setTitlePosition_(0)  # NSNoTitle
    box.setCornerRadius_(12.0)
    box.setBorderColor_(NSColor.separatorColor())
    box.setFillColor_(NSColor.labelColor().colorWithAlphaComponent_(0.05))
    return _place(parent, box, x, top, w, h)


def _button(title, target, action, large=False):
    button = NSButton.buttonWithTitle_target_action_(title, target, action)
    if large:
        button.setControlSize_(_LARGE)
    return button


def _place(parent, view, x, top, w, h):
    # AppKit's origin is bottom-left; lay out from the top for readability.
    view.setFrame_(NSMakeRect(x, WIN_H - top - h, w, h))
    parent.addSubview_(view)
    return view


def create_setup_window(
    on_change,
    on_finish=None,
    hotkey_label=lambda: "fn",
    model_ready=lambda: True,
    mic_device=lambda: None,
) -> "SetupWindowController":
    """Module-level factory — keeps the extra args away from PyObjC's selector scanner.

    ``on_change(statuses)`` is called on the main thread whenever any
    permission's status changes, with a dict like {"mic": "granted", ...}.
    ``on_finish()`` is called when the user clicks Finish on the last page.
    ``hotkey_label()`` returns the current hotkey's display name ("fn").
    ``model_ready()`` says whether the speech model has finished downloading.
    ``mic_device()`` names the input Wisper records from (None = system default).
    """
    obj = SetupWindowController.alloc().init()
    obj._on_change = on_change
    obj._on_finish = on_finish or (lambda: None)
    obj._hotkey_label = hotkey_label
    obj._model_ready = model_ready
    obj._window = None
    obj._page = "welcome"
    obj._pages = {}
    obj._rows = {}
    obj._timer = None
    obj._statuses = {}
    obj._fn_conflict = None
    obj._model_is_ready = None
    obj._capturing = False
    obj._got_transcript = False
    obj._mic_device = mic_device
    obj._intro = None
    obj._mic = MicLevelMonitor()
    obj._mic_heard_on = None  # device name once the mic check heard you
    obj._meter_timer = None
    obj._ax_requested_at = None
    obj._row_states = {}
    obj._guide = create_settings_guide(on_done=obj._guide_done)
    return obj


class SetupWindowController(NSObject):
    # ---------------------------------------------------------------- build

    @objc.python_method
    def _build(self):
        frame = NSMakeRect(0, 0, WIN_W, WIN_H)
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, _TITLED | _CLOSABLE | _FULL_SIZE_CONTENT, NSBackingStoreBuffered, False
        )
        win.setTitle_("Set up Wisper")
        win.setTitlebarAppearsTransparent_(True)
        win.setTitleVisibility_(_TITLE_HIDDEN)
        win.setReleasedWhenClosed_(False)
        win.setLevel_(_FLOATING_LEVEL)
        win.setDelegate_(self)
        content = win.contentView()

        for name in PAGES:
            page = NSView.alloc().initWithFrame_(frame)
            content.addSubview_(page)
            self._pages[name] = page
        self._build_welcome(self._pages["welcome"])
        self._build_permissions(self._pages["permissions"])
        self._build_hotkey(self._pages["hotkey"])
        self._build_try(self._pages["try"])

        # Shared chrome: step dots on top, Back / Skip / primary in the footer.
        self._dots = _place(content, _label("", 9, secondary=True, center=True), 0, 16, WIN_W, 14)
        back = _button("Back", self, "backClicked:", large=True)
        self._back = _place(content, back, PAD, FOOTER_TOP, 90, 32)
        # "Skip for now" is a quiet text link, so the one real next step stands out.
        skip = _button("Skip for now", self, "nextClicked:")
        skip.setBordered_(False)
        skip.setContentTintColor_(NSColor.secondaryLabelColor())
        self._skip = _place(content, skip, WIN_W - PAD - FOOTER_W - 112, FOOTER_TOP + 6, 104, 20)
        primary = _button("Continue", self, "nextClicked:", large=True)
        primary.setBezelColor_(NSColor.controlAccentColor())
        primary.setKeyEquivalent_("\r")
        self._primary = _place(content, primary, WIN_W - PAD - FOOTER_W, FOOTER_TOP, FOOTER_W, 32)

        self._window = win
        self._guide._companion = win  # the Settings card keeps clear of this window

    @objc.python_method
    def _build_welcome(self, page):
        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 96, 96))
        icon.setImage_(wisper_icon())
        _place(page, icon, (WIN_W - 96) / 2, 44, 96, 96)
        _place(
            page,
            _label("Welcome to Wisper", 26, bold=True, center=True),
            PAD,
            156,
            WIN_W - 2 * PAD,
            34,
        )
        _place(
            page,
            _label("Speak instead of type — in any app.", 15, secondary=True, center=True),
            PAD,
            194,
            WIN_W - 2 * PAD,
            22,
        )
        _card(page, PAD, 240, WIN_W - 2 * PAD, 132)
        top = 256
        for symbol, text in _FEATURES:
            glyph = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 20, 20))
            glyph.setImage_(_symbol(symbol))
            glyph.setContentTintColor_(NSColor.controlAccentColor())
            _place(page, glyph, PAD + 18, top, 20, 20)
            _place(page, _label(text, 13), PAD + 50, top + 1, WIN_W - 2 * PAD - 66, 18)
            top += 36

    @objc.python_method
    def _build_permissions(self, page):
        _place(page, _label("Two quick permissions", 22, bold=True), PAD, 48, WIN_W - 2 * PAD, 30)
        self._intro = _place(
            page, _label(_INTRO, 13, secondary=True, lines=2), PAD, 82, WIN_W - 2 * PAD, 36
        )

        badge_config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(_BADGE_PT, 0.0)
        inner = PAD + 16  # left edge of a card's contents
        text_x = inner + 38
        text_w = WIN_W - PAD - 16 - BTN_W - 16 - text_x
        for (key, title), top in zip(_STEPS, ROW_TOPS):
            _card(page, PAD, top, WIN_W - 2 * PAD, CARD_H)
            badge = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 26, 26))
            badge.setSymbolConfiguration_(badge_config)
            _place(page, badge, inner, top + 14, 26, 26)
            _place(page, _label(title, 14, bold=True), text_x, top + 16, text_w, 20)
            detail = _place(
                page, _label("", 12, secondary=True, lines=3), text_x, top + 38, text_w, 46
            )
            button = _button("Allow", self, f"{key}Clicked:", large=True)
            _place(page, button, WIN_W - PAD - 16 - BTN_W, top + (CARD_H - 32) / 2, BTN_W, 32)
            self._rows[key] = {"badge": badge, "detail": detail, "button": button, "mode": None}

        # Live input meter under the Microphone row, shown while checking the mic.
        meter = NSLevelIndicator.alloc().initWithFrame_(NSMakeRect(0, 0, text_w, 10))
        meter.setLevelIndicatorStyle_(_LEVEL_CONTINUOUS)
        meter.setMinValue_(0.0)
        meter.setMaxValue_(1.0)
        meter.setHidden_(True)
        self._meter = _place(page, meter, text_x, ROW_TOPS[0] + 78, text_w, 8)

        lock = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 16, 16))
        lock.setImage_(_symbol("lock.fill"))
        lock.setContentTintColor_(NSColor.secondaryLabelColor())
        _place(page, lock, PAD + 4, 354, 14, 14)
        _place(
            page,
            _label(_PRIVACY, 11, secondary=True, lines=2),
            PAD + 24,
            352,
            WIN_W - 2 * PAD - 24,
            30,
        )

    @objc.python_method
    def _build_hotkey(self, page):
        self._hotkey_title = _place(page, _label("", 22, bold=True), PAD, 48, WIN_W - 2 * PAD, 30)
        _place(
            page,
            _label(
                "Hold it, talk, let go — Wisper types it wherever your cursor is. "
                "You can change the key anytime from the menu bar.",
                13,
                secondary=True,
                lines=3,
            ),
            PAD,
            84,
            WIN_W - 2 * PAD,
            54,
        )

        # A big keycap so there's no doubt which key we mean.
        cap = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 112, 84))
        cap.setWantsLayer_(True)
        cap.layer().setCornerRadius_(14.0)
        cap.layer().setBorderWidth_(1.5)
        cap.layer().setBorderColor_(NSColor.tertiaryLabelColor().CGColor())
        self._keycap = _label("", 30, bold=True, center=True)
        self._keycap.setFrame_(NSMakeRect(0, 22, 112, 40))
        cap.addSubview_(self._keycap)
        _place(page, cap, (WIN_W - 112) / 2, 148, 112, 84)

        badge = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 26, 26))
        badge.setSymbolConfiguration_(
            NSImageSymbolConfiguration.configurationWithPointSize_weight_(_BADGE_PT, 0.0)
        )
        top = 256
        text_x = PAD + 16 + 38
        text_w = WIN_W - PAD - 16 - BTN_W - 16 - text_x
        _card(page, PAD, top, WIN_W - 2 * PAD, CARD_H)
        _place(page, badge, PAD + 16, top + 14, 26, 26)
        title = _place(page, _label("", 14, bold=True), text_x, top + 16, text_w, 20)
        detail = _place(page, _label("", 12, secondary=True, lines=3), text_x, top + 38, text_w, 46)
        button = _button("Open Settings", self, "globeClicked:", large=True)
        _place(page, button, WIN_W - PAD - 16 - BTN_W, top + (CARD_H - 32) / 2, BTN_W, 32)
        self._globe_row = {"badge": badge, "title": title, "detail": detail, "button": button}

    @objc.python_method
    def _build_try(self, page):
        _place(page, _label("Give it a try", 22, bold=True), PAD, 48, WIN_W - 2 * PAD, 30)
        self._try_hint = _place(
            page, _label("", 13, secondary=True, lines=2), PAD, 84, WIN_W - 2 * PAD, 36
        )
        _card(page, PAD, 136, WIN_W - 2 * PAD, 150)
        box = NSTextField.textFieldWithString_("")
        box.setBezeled_(False)
        box.setDrawsBackground_(False)
        box.setEditable_(False)
        box.setSelectable_(True)
        box.setFont_(NSFont.systemFontOfSize_(17.0))
        box.setPlaceholderString_("Your words will show up here…")
        box.cell().setWraps_(True)
        box.cell().setScrollable_(False)
        box.setUsesSingleLineMode_(False)
        self._transcript_box = _place(page, box, PAD + 14, 150, WIN_W - 2 * PAD - 28, 124)
        self._try_status = _place(
            page, _label("", 12, secondary=True, lines=2), PAD, 298, WIN_W - 2 * PAD, 34
        )

    # ------------------------------------------------------------ public API

    def show_(self, _):
        """Show the window on whichever page it's on (the welcome page at first)."""
        if self._window is None:
            self._build()
        self._render_page()
        self._refresh(force=True)
        # Park on the left so System Settings (which opens centered) stays visible.
        screen = NSScreen.mainScreen()
        if screen is not None:
            vf = screen.visibleFrame()
            self._window.setFrameOrigin_(
                (vf.origin.x + 40, vf.origin.y + (vf.size.height - WIN_H) / 2)
            )
        NSApp.activateIgnoringOtherApps_(True)
        self._window.makeKeyAndOrderFront_(None)
        self._capturing = self._page == "try"
        self._sync_mic_check()  # now that the window is actually on screen
        if self._timer is None:
            self._timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                1.0, self, "tick:", None, True
            )

    def showPage_(self, page):
        self._page = page if page in PAGES else "welcome"
        self.show_(None)

    def close_(self, _):
        self._capturing = False
        if self._window is not None:
            self._window.orderOut_(None)
        self._leave_permissions()
        self._stop_timer_if_done()

    @objc.python_method
    def wants_transcript(self) -> bool:
        """True while the practice page is up — the app shows text here instead of pasting.

        Safe to call from any thread (plain attribute read).
        """
        return self._capturing

    def receiveTranscript_(self, text):
        """Show a practice transcription. Call on the main thread."""
        if not self._capturing or not text:
            return
        self._got_transcript = True
        self._transcript_box.setStringValue_(text)
        self._try_status.setStringValue_(
            "That's it. Wisper now works in every app — just hold "
            f"{self._hotkey_label()} wherever you can type."
        )
        self._primary.setTitle_("Start using Wisper")

    # --------------------------------------------------------------- actions

    def micClicked_(self, _sender):
        mode = self._rows["mic"]["mode"]
        if mode == "allow":
            permissions.request_microphone()  # native "Allow" prompt
        elif mode == "settings":
            permissions.open_settings("Microphone")
            self._guide.show_for("Microphone")
        elif mode == "sound":
            permissions.open_sound_settings()
        elif mode == "retry":
            self._mic.stop()
            self._mic.error = None
        self._refresh(force=True)

    def axClicked_(self, _sender):
        if self._rows["ax"]["mode"] == "reset":
            permissions.reset_permission("Accessibility")
        # Adds Wisper to the list (if it isn't there) and opens the pane.
        permissions.request_accessibility()
        self._guide.show_for("Accessibility")
        self._ax_requested_at = time.monotonic()
        self._refresh(force=True)

    def meterTick_(self, _timer):
        """Fast tick (10×/s) while the mic check runs: drive the meter."""
        self._meter.setDoubleValue_(self._mic.level)
        if self._mic.heard:
            self._mic_heard_on = self._mic.device_name()
            self._stop_mic_check()
        self._render_rows()

    def globeClicked_(self, _sender):
        permissions.open_keyboard_settings()

    def nextClicked_(self, _sender):
        if self._page == "try":
            self._on_finish()
            self.close_(None)
            return
        self._go(PAGES[PAGES.index(self._page) + 1])

    def backClicked_(self, _sender):
        index = PAGES.index(self._page)
        if index > 0:
            self._go(PAGES[index - 1])

    def windowWillClose_(self, _notification):
        self._capturing = False
        self._leave_permissions()
        self._stop_timer_if_done()

    def tick_(self, _timer):
        self._refresh()

    # -------------------------------------------------------------- internal

    @objc.python_method
    def _guide_done(self):
        """The Settings card finished celebrating — bring the setup guide back up."""
        if self._window is not None and self._window.isVisible():
            NSApp.activateIgnoringOtherApps_(True)
            self._window.makeKeyAndOrderFront_(None)

    @objc.python_method
    def _leave_permissions(self):
        self._stop_mic_check()
        self._guide.hide_(None)

    @objc.python_method
    def _stop_mic_check(self):
        self._mic.stop()
        if self._meter_timer is not None:
            self._meter_timer.invalidate()
            self._meter_timer = None

    @objc.python_method
    def _sync_mic_check(self):
        """Run the live mic check only while it's useful and on screen."""
        wanted = (
            self._page == "permissions"
            and self._window.isVisible()
            and self._statuses.get("mic") == "granted"
            and self._mic_heard_on is None
            and self._mic.error is None
        )
        if wanted and not self._mic.running:
            self._mic.device = self._mic_device()
            self._mic.start()
            if self._mic.running:
                self._meter_timer = (
                    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                        0.1, self, "meterTick:", None, True
                    )
                )
        elif not wanted and self._mic.running:
            self._stop_mic_check()

    @objc.python_method
    def _go(self, page):
        if self._page == "permissions" and page != "permissions":
            self._leave_permissions()
        self._page = page
        self._render_page()
        self._refresh(force=True)
        self._capturing = page == "try"

    @objc.python_method
    def _render_page(self):
        page = self._page
        for name, view in self._pages.items():
            view.setHidden_(name != page)
        self._dots.setStringValue_(_dots(page))
        self._back.setHidden_(page == "welcome")
        self._primary.setTitle_(_PRIMARY_TITLES[page])
        self._primary.setEnabled_(True)
        self._skip.setHidden_(True)

        hotkey = self._hotkey_label()
        if page == "hotkey":
            self._hotkey_title.setStringValue_(f"Hold {hotkey} to talk")
            self._keycap.setStringValue_(hotkey)
        elif page == "try":
            self._got_transcript = False
            self._transcript_box.setStringValue_("")
            self._try_hint.setStringValue_(
                f"Hold {hotkey} and say something — like "
                "“Hey, this is way faster than typing.” Let go when you're done."
            )
            self._model_is_ready = None  # force the status line to redraw

    @objc.python_method
    def _stop_timer_if_done(self):
        # Keep polling after "Later" so a permission granted afterwards still
        # reaches the app (hotkey restart, menu bar warning cleared).
        if self._timer is not None and permissions.all_granted(self._statuses):
            self._timer.invalidate()
            self._timer = None

    @objc.python_method
    def _refresh(self, force=False):
        self._refresh_permissions(force)
        if self._page == "hotkey":
            self._refresh_globe(force)
        elif self._page == "try":
            self._refresh_model()

    @objc.python_method
    def _refresh_permissions(self, force):
        statuses = permissions.current_statuses()
        everything = permissions.all_granted(statuses)
        if self._page == "permissions":
            self._primary.setEnabled_(everything)
            self._skip.setHidden_(everything)
        changed = statuses != self._statuses
        self._statuses = statuses
        if changed or force:
            self._intro.setStringValue_(_ALL_SET if everything else _INTRO)
        if changed:
            if statuses["ax"] == "granted":
                self._ax_requested_at = None
            # Flipped on while the Settings card was up → it celebrates and leaves.
            for pane, key in (("Microphone", "mic"), ("Accessibility", "ax")):
                if statuses[key] == "granted" and self._guide.is_showing(pane):
                    self._guide.mark_done()
            self._on_change(statuses)
        self._sync_mic_check()
        self._render_rows(force)
        if not self._window.isVisible():
            self._stop_timer_if_done()

    @objc.python_method
    def _render_rows(self, force=False):
        states = {
            "mic": mic_row_state(self._statuses["mic"], self._mic_heard_on, self._mic),
            "ax": ax_row_state(
                self._statuses["ax"],
                self._ax_requested_at,
                time.monotonic(),
                permissions.can_reset(),
            ),
        }
        # The first row that still needs you gets the accent color: one clear next step.
        active = next((k for k, _ in _STEPS if states[k].button), None)
        for key, state in states.items():
            if force or state != self._row_states.get(key):
                self._render_row(key, state)
            self._rows[key]["button"].setBezelColor_(
                NSColor.controlAccentColor() if key == active else None
            )
        self._row_states = states
        self._meter.setHidden_(states["mic"].tone != "wait")

    @objc.python_method
    def _render_row(self, key, state):
        row = self._rows[key]
        color = {
            "ok": NSColor.systemGreenColor,
            "warn": NSColor.systemOrangeColor,
            "wait": NSColor.controlAccentColor,
        }.get(state.tone, NSColor.tertiaryLabelColor)()
        row["badge"].setImage_(_symbol(state.symbol))
        row["badge"].setContentTintColor_(color)
        row["detail"].setStringValue_(state.detail)
        row["button"].setHidden_(state.button is None)
        if state.button:
            row["button"].setTitle_(state.button)
        row["mode"] = state.mode

    @objc.python_method
    def _refresh_globe(self, force):
        # The Globe key's own action only collides with fn as the hotkey.
        conflict = self._hotkey_label() == "fn" and permissions.fn_key_conflict()
        if conflict == self._fn_conflict and not force:
            return
        self._fn_conflict = conflict
        row = self._globe_row
        if conflict:
            row["badge"].setImage_(_symbol("exclamationmark.circle.fill"))
            row["badge"].setContentTintColor_(NSColor.systemOrangeColor())
            row["title"].setStringValue_("One quick fix")
            row["detail"].setStringValue_(
                "Pressing 🌐 fn opens emoji or dictation. In Keyboard settings, set "
                "“Press 🌐 key to” → “Do Nothing”."
            )
        else:
            row["badge"].setImage_(_symbol("checkmark.circle.fill"))
            row["badge"].setContentTintColor_(NSColor.systemGreenColor())
            row["title"].setStringValue_("Ready to go")
            row["detail"].setStringValue_("Nothing else is using this key.")
        row["button"].setHidden_(not conflict)

    @objc.python_method
    def _refresh_model(self):
        ready = bool(self._model_ready())
        if ready == self._model_is_ready or self._got_transcript:
            return
        self._model_is_ready = ready
        self._try_status.setStringValue_(
            "Ready when you are."
            if ready
            else "Getting the speech model ready — a one-time download, then it's instant."
        )
