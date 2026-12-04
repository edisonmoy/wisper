"""First-run setup guide: welcome → permissions → hotkey → try it.

A short, one-thing-per-screen onboarding in the spirit of Wispr Flow and
Granola. Each page shows live status: the window polls once a second, so a
permission or setting flips to a green checkmark the moment macOS reports
it — no restart, no "click here when done". The last page is a practice
box: hold the hotkey, speak, and the transcript lands right in the window.
"""

import objc
from AppKit import (
    NSURL,
    NSApp,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSDraggingItem,
    NSFont,
    NSImage,
    NSImageSymbolConfiguration,
    NSImageView,
    NSObject,
    NSScreen,
    NSTextField,
    NSView,
    NSWindow,
    NSWorkspace,
)
from Foundation import NSMakeRect, NSTimer

import permissions
from config import REPO_DIR

WIN_W = 520
WIN_H = 460
PAD = 32
ROW_H = 72
BTN_W = 132
FOOTER_TOP = WIN_H - 24 - 30  # top edge of the footer buttons

# NSWindowStyleMask
_TITLED = 1 << 0
_CLOSABLE = 1 << 1
_FULL_SIZE_CONTENT = 1 << 15
_FLOATING_LEVEL = 3  # NSFloatingWindowLevel — stays above System Settings
_DRAG_OP_COPY = 1  # NSDragOperationCopy
_TITLE_HIDDEN = 1  # NSWindowTitleHidden
_ALIGN_CENTER = 2  # NSTextAlignmentCenter (macOS value; 1 is right-aligned)
_WRAP = 0  # NSLineBreakByWordWrapping
_BADGE_PT = 20.0

PAGES = ("welcome", "permissions", "hotkey", "try")

_INTRO = "So Wisper can hear you, and type for you."
_ALL_SET = "You're all set."

# Permission rows: (key, title, detail shown until granted)
_STEPS = [
    ("mic", "Microphone", "To hear your voice."),
    ("ax", "Accessibility", "To detect your hotkey and paste text."),
]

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
        field.setAlignment_(_ALIGN_CENTER)
    return field


def _symbol(name):
    return NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)


def _drag_hint_text(name):
    if name == "Wisper":
        return "Turn on Wisper. Not listed? Drag this in:"
    # Not launched through Wisper.app, so macOS lists the Python interpreter.
    return f"Turn on {name} (that's Wisper). Not listed? Drag this in:"


def _wisper_icon():
    """Wisper's app icon if it's been generated, else the binary's generic Finder icon."""
    icns = REPO_DIR / "assets" / "wisper.icns"
    if icns.exists():
        return NSImage.alloc().initWithContentsOfFile_(str(icns))
    return NSWorkspace.sharedWorkspace().iconForFile_(permissions.responsible_binary())


def _dots(page):
    """Step indicator, e.g. "●  ○  ○  ○" on the first page."""
    current = PAGES.index(page)
    return "  ".join("●" if i == current else "○" for i in range(len(PAGES)))


def _place(parent, view, x, top, w, h):
    # AppKit's origin is bottom-left; lay out from the top for readability.
    view.setFrame_(NSMakeRect(x, WIN_H - top - h, w, h))
    parent.addSubview_(view)
    return view


class _DragTile(NSView):
    """Icon + name of the binary macOS tracks permissions for, draggable into Settings lists.

    Fallback for when the row isn't already in the Accessibility list: drag
    the tile onto the list to add it.
    """

    def mouseDown_(self, event):
        path = permissions.responsible_binary()
        item = NSDraggingItem.alloc().initWithPasteboardWriter_(NSURL.fileURLWithPath_(path))
        item.setDraggingFrame_contents_(self.bounds(), self._icon)
        self.beginDraggingSessionWithItems_event_source_([item], event, self)

    def draggingSession_sourceOperationMaskForDraggingContext_(self, _session, _context):
        return _DRAG_OP_COPY


def create_setup_window(
    on_change, on_finish=None, hotkey_label=lambda: "fn", model_ready=lambda: True
) -> "SetupWindowController":
    """Module-level factory — keeps the extra args away from PyObjC's selector scanner.

    ``on_change(statuses)`` is called on the main thread whenever any
    permission's status changes, with a dict like {"mic": "granted", ...}.
    ``on_finish()`` is called when the user clicks Finish on the last page.
    ``hotkey_label()`` returns the current hotkey's display name ("fn").
    ``model_ready()`` says whether the speech model has finished downloading.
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
    obj._drag_hint = []
    obj._intro = None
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
        self._dots = _place(content, _label("", 11, secondary=True, center=True), 0, 18, WIN_W, 16)
        self._back = _place(
            content,
            NSButton.buttonWithTitle_target_action_("Back", self, "backClicked:"),
            PAD,
            FOOTER_TOP,
            90,
            30,
        )
        self._skip = _place(
            content,
            NSButton.buttonWithTitle_target_action_("Skip for now", self, "nextClicked:"),
            WIN_W - PAD - BTN_W - 8 - 120,
            FOOTER_TOP,
            120,
            30,
        )
        primary = NSButton.buttonWithTitle_target_action_("Continue", self, "nextClicked:")
        primary.setBezelColor_(NSColor.controlAccentColor())
        primary.setKeyEquivalent_("\r")
        self._primary = _place(content, primary, WIN_W - PAD - BTN_W, FOOTER_TOP, BTN_W, 30)

        self._window = win

    @objc.python_method
    def _build_welcome(self, page):
        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 96, 96))
        icon.setImage_(_wisper_icon())
        _place(page, icon, (WIN_W - 96) / 2, 52, 96, 96)
        _place(
            page,
            _label("Welcome to Wisper", 26, bold=True, center=True),
            PAD,
            160,
            WIN_W - 2 * PAD,
            34,
        )
        _place(
            page,
            _label("Speak instead of type — in any app.", 15, secondary=True, center=True),
            PAD,
            198,
            WIN_W - 2 * PAD,
            22,
        )
        top = 248
        for symbol, text in _FEATURES:
            glyph = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 20, 20))
            glyph.setImage_(_symbol(symbol))
            glyph.setContentTintColor_(NSColor.controlAccentColor())
            _place(page, glyph, PAD + 24, top, 20, 20)
            _place(page, _label(text, 13, lines=2), PAD + 56, top, WIN_W - 2 * PAD - 80, 36)
            top += 42

    @objc.python_method
    def _build_permissions(self, page):
        _place(page, _label("Two quick permissions", 22, bold=True), PAD, 48, WIN_W - 2 * PAD, 30)
        self._intro = _place(
            page, _label(_INTRO, 13, secondary=True, lines=2), PAD, 84, WIN_W - 2 * PAD, 36
        )

        badge_config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(_BADGE_PT, 0.0)
        top = 140
        for key, title, detail in _STEPS:
            badge = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 26, 26))
            badge.setSymbolConfiguration_(badge_config)
            _place(page, badge, PAD, top, 26, 26)
            _place(page, _label(title, 14, bold=True), PAD + 40, top, 260, 20)
            detail_label = _place(
                page,
                _label(detail, 12, secondary=True, lines=2),
                PAD + 40,
                top + 22,
                WIN_W - 2 * PAD - 40 - BTN_W - 8,
                32,
            )
            button = NSButton.buttonWithTitle_target_action_("Allow", self, f"{key}Clicked:")
            _place(page, button, WIN_W - PAD - BTN_W, top + 2, BTN_W, 28)
            self._rows[key] = {"badge": badge, "detail": detail_label, "button": button}
            top += ROW_H

        # Drag fallback under the Accessibility row (hidden until that step is started).
        hint = _place(
            page,
            _label(_drag_hint_text(permissions.responsible_name()), 11, secondary=True, lines=2),
            PAD + 40,
            top - 14,
            WIN_W - 2 * PAD - 40 - 80,
            30,
        )
        tile = _DragTile.alloc().initWithFrame_(NSMakeRect(0, 0, 64, 52))
        icon = _wisper_icon()
        icon.setSize_((36, 36))
        tile._icon = icon
        icon_view = NSImageView.alloc().initWithFrame_(NSMakeRect(14, 14, 36, 36))
        icon_view.setImage_(icon)
        tile.addSubview_(icon_view)
        name = _label(permissions.responsible_name(), 9, secondary=True, center=True)
        name.setFrame_(NSMakeRect(0, 0, 64, 12))
        tile.addSubview_(name)
        tile.setToolTip_("Drag into the Accessibility list in System Settings")
        _place(page, tile, WIN_W - PAD - 64, top - 20, 64, 52)
        self._drag_hint = [hint, tile]

    @objc.python_method
    def _build_hotkey(self, page):
        self._hotkey_title = _place(page, _label("", 22, bold=True), PAD, 48, WIN_W - 2 * PAD, 30)
        _place(
            page,
            _label(
                "Hold it while you talk and let go when you're done — Wisper types it "
                "wherever your cursor is. You can change the key anytime from the menu bar.",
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
        _place(page, cap, (WIN_W - 112) / 2, 156, 112, 84)

        badge = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 26, 26))
        badge.setSymbolConfiguration_(
            NSImageSymbolConfiguration.configurationWithPointSize_weight_(_BADGE_PT, 0.0)
        )
        _place(page, badge, PAD, 276, 26, 26)
        title = _place(page, _label("", 14, bold=True), PAD + 40, 276, 300, 20)
        detail = _place(
            page,
            _label("", 12, secondary=True, lines=3),
            PAD + 40,
            298,
            WIN_W - 2 * PAD - 40 - BTN_W - 8,
            48,
        )
        button = NSButton.buttonWithTitle_target_action_("Open Settings", self, "globeClicked:")
        _place(page, button, WIN_W - PAD - BTN_W, 278, BTN_W, 28)
        self._globe_row = {"badge": badge, "title": title, "detail": detail, "button": button}

    @objc.python_method
    def _build_try(self, page):
        _place(page, _label("Give it a try", 22, bold=True), PAD, 48, WIN_W - 2 * PAD, 30)
        self._try_hint = _place(
            page, _label("", 13, secondary=True, lines=2), PAD, 84, WIN_W - 2 * PAD, 36
        )
        box = NSTextField.textFieldWithString_("")
        box.setEditable_(False)
        box.setSelectable_(True)
        box.setFont_(NSFont.systemFontOfSize_(17.0))
        box.setPlaceholderString_("Your words will show up here…")
        box.cell().setWraps_(True)
        box.cell().setScrollable_(False)
        box.setUsesSingleLineMode_(False)
        self._transcript_box = _place(page, box, PAD, 136, WIN_W - 2 * PAD, 150)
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
        permissions.request_microphone()

    def axClicked_(self, _sender):
        permissions.request_accessibility()
        for view in self._drag_hint:
            view.setHidden_(False)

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
        self._stop_timer_if_done()

    def tick_(self, _timer):
        self._refresh()

    # -------------------------------------------------------------- internal

    @objc.python_method
    def _go(self, page):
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
        if statuses == self._statuses and not force:
            return
        changed = statuses != self._statuses
        self._statuses = statuses

        for i, (key, _title, detail) in enumerate(_STEPS, start=1):
            self._render_row(i, key, detail, statuses[key])

        # Only reveal the drag fallback once the user has started that step.
        if force or statuses["ax"] == "granted":
            for view in self._drag_hint:
                view.setHidden_(True)
        self._intro.setStringValue_(_ALL_SET if everything else _INTRO)

        if changed:
            self._on_change(statuses)
        if not self._window.isVisible():
            self._stop_timer_if_done()

    @objc.python_method
    def _render_row(self, index, key, detail, status):
        row = self._rows[key]
        badge, button = row["badge"], row["button"]
        if status == "granted":
            name, color, text = "checkmark.circle.fill", NSColor.systemGreenColor(), "Enabled"
        elif status == "denied":
            name, color = "exclamationmark.circle.fill", NSColor.systemOrangeColor()
            text = "Turned off. Enable it in Settings."
        else:
            name, color, text = f"{index}.circle", NSColor.tertiaryLabelColor(), detail
        badge.setImage_(_symbol(name))
        badge.setContentTintColor_(color)
        row["detail"].setStringValue_(text)
        button.setHidden_(status == "granted")
        if key == "mic" and status == "missing":
            button.setTitle_("Allow")
        else:
            button.setTitle_("Open Settings")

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
