"""Floating helper that sits next to System Settings while you flip a switch.

Like Granola and Wispr Flow: when the setup guide sends you to System
Settings, a small card docks beside the Settings window with exactly what to
do there ("Find Wisper ← switch it on"), plus Wisper's icon to drag into the
list if it isn't there yet. It follows the Settings window around, and the
moment macOS reports the permission granted it says so and gets out of the
way.
"""

import objc
from AppKit import (
    NSURL,
    NSBackingStoreBuffered,
    NSColor,
    NSDraggingItem,
    NSFont,
    NSImage,
    NSImageView,
    NSObject,
    NSPanel,
    NSScreen,
    NSTextField,
    NSView,
    NSWindowCollectionBehaviorMoveToActiveSpace,
    NSWorkspace,
)
from Foundation import NSMakeRect, NSTimer

import permissions
from config import REPO_DIR

GUIDE_W = 290
GAP = 14  # space between System Settings and the card
TOP_INSET = 56  # line the card up with the Settings content, below its toolbar
DONE_LINGER_S = 1.4

# NSWindowStyleMask
_TITLED = 1 << 0
_CLOSABLE = 1 << 1
_UTILITY = 1 << 4
_NONACTIVATING = 1 << 7
_FLOATING_LEVEL = 3
_DRAG_OP_COPY = 1  # NSDragOperationCopy
_ALIGN_CENTER = 2  # NSTextAlignmentCenter on macOS
_WRAP = 0  # NSLineBreakByWordWrapping

# Per pane: steps shown in the card, and whether the list accepts a dragged app.
# (Only Accessibility-style lists have a "+"/drop target; Microphone doesn't.)
_PANES = {
    "Accessibility": (
        ["Find Wisper in the list", "Switch it on", "Approve with Touch ID if asked"],
        True,
    ),
    "Microphone": (["Find Wisper in the list", "Switch it on"], False),
}
_ARROWS = {"right": " ←", "left": " →", "inside": "", None: ""}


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


def wisper_icon():
    """Wisper's app icon if it's been generated, else the binary's generic Finder icon."""
    icns = REPO_DIR / "assets" / "wisper.icns"
    if icns.exists():
        return NSImage.alloc().initWithContentsOfFile_(str(icns))
    return NSWorkspace.sharedWorkspace().iconForFile_(permissions.responsible_binary())


def guide_height(pane):
    steps, droppable = _PANES[pane]
    return 64 + 26 * len(steps) + (84 if droppable else 0) + 12


def dock_origin(bounds, primary_h, visible, w, h):
    """Where to put a ``w``×``h`` card next to the Settings window.

    ``bounds`` is the Settings window in Quartz coordinates (top-left origin,
    from permissions.settings_window_bounds) or None; ``primary_h`` is the
    primary display's height; ``visible`` is (x, y, w, h) of the usable
    screen area in AppKit coordinates (bottom-left origin).

    Returns (x, y, side): side is "right"/"left" of the window, "inside" its
    right edge when neither fits, or None when there's no window to follow.
    """
    vx, vy, vw, vh = visible
    if bounds is None:
        return vx + vw - w - 24, vy + vh - h - 24, None
    bx, by, bw, bh = bounds
    if bx + bw + GAP + w <= vx + vw:
        x, side = bx + bw + GAP, "right"
    elif bx - GAP - w >= vx:
        x, side = bx - GAP - w, "left"
    else:
        x, side = bx + bw - w - 16, "inside"
    y = primary_h - by - TOP_INSET - h  # flip from top-left to bottom-left origin
    y = max(vy, min(y, vy + vh - h))
    return x, y, side


def _overlaps(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def clear_of(card, other, visible, gap=GAP):
    """New origin for window ``other`` so the docked ``card`` doesn't cover it, or None.

    On smaller screens there isn't always room for System Settings, the card
    and the setup guide side by side. We can't move Settings (that would need
    the very permission we're asking for), but the guide is ours: slide it
    below the card, or above if that doesn't fit. Rects are (x, y, w, h) in
    AppKit coordinates.
    """
    if not _overlaps(card, other):
        return None
    vx, vy, vw, vh = visible
    cx, cy, cw, ch = card
    ox, oy, ow, oh = other
    if cy - gap - oh >= vy:
        return ox, cy - gap - oh
    if cy + ch + gap + oh <= vy + vh:
        return ox, cy + ch + gap
    return None


class _DragTile(NSView):
    """Icon + name of the binary macOS tracks permissions for, draggable into Settings lists."""

    def mouseDown_(self, event):
        path = permissions.responsible_binary()
        item = NSDraggingItem.alloc().initWithPasteboardWriter_(NSURL.fileURLWithPath_(path))
        item.setDraggingFrame_contents_(self.bounds(), self._icon)
        self.beginDraggingSessionWithItems_event_source_([item], event, self)

    def draggingSession_sourceOperationMaskForDraggingContext_(self, _session, _context):
        return _DRAG_OP_COPY


def _drag_hint_text(name):
    if name == "Wisper":
        return "Not in the list? Drag this into it:"
    # Not launched through Wisper.app, so macOS lists the Python interpreter.
    return f"Not in the list? Drag this in — it shows up as “{name}”:"


def create_settings_guide(on_done=None) -> "SettingsGuide":
    """``on_done()`` runs once the card has shown its success state and closed."""
    obj = SettingsGuide.alloc().init()
    obj._on_done = on_done or (lambda: None)
    obj._panel = None
    obj._pane = None
    obj._timer = None
    obj._bounds = object()  # sentinel: never equal to real bounds → first follow positions
    obj._side = None
    obj._companion = None  # the setup guide window, kept clear of the card
    obj._companion_home = None  # where it was before we moved it
    obj._step_labels = []
    obj._drop_views = []
    return obj


class SettingsGuide(NSObject):
    # ---------------------------------------------------------------- public

    @objc.python_method
    def show_for(self, pane):
        """Show the card for Privacy & Security → ``pane`` and start following Settings."""
        self._pane = pane if pane in _PANES else "Accessibility"
        self._build()
        self._bounds = object()
        self.follow_(None)
        self._panel.orderFrontRegardless()
        if self._timer is None:
            self._timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                0.25, self, "follow:", None, True
            )

    @objc.python_method
    def mark_done(self):
        """Show "Wisper is on ✓" briefly, then close and call on_done()."""
        if self._panel is None or not self._panel.isVisible():
            return
        self._title.setStringValue_("Wisper is on ✓")
        self._title.setTextColor_(NSColor.systemGreenColor())
        for view in self._step_labels + self._drop_views:
            view.setHidden_(True)
        self.performSelector_withObject_afterDelay_("finishDone:", None, DONE_LINGER_S)

    @objc.python_method
    def is_showing(self, pane=None):
        if self._panel is None or not self._panel.isVisible():
            return False
        return pane is None or pane == self._pane

    def hide_(self, _):
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None
        if self._panel is not None:
            self._panel.orderOut_(None)
        if self._companion_home is not None:  # put the setup guide back where it was
            self._companion.setFrameOrigin_(self._companion_home)
            self._companion_home = None

    def finishDone_(self, _):
        self.hide_(None)
        self._on_done()

    def follow_(self, _timer):
        """Keep the card docked beside System Settings as it moves."""
        bounds = permissions.settings_window_bounds()
        if bounds == self._bounds:
            return
        self._bounds = bounds
        screen = NSScreen.mainScreen()
        screens = NSScreen.screens()
        if screen is None or not screens:
            return
        vf = screen.visibleFrame()
        visible = (vf.origin.x, vf.origin.y, vf.size.width, vf.size.height)
        frame = self._panel.frame()
        x, y, side = dock_origin(
            bounds, screens[0].frame().size.height, visible, frame.size.width, frame.size.height
        )
        self._panel.setFrameOrigin_((x, y))
        companion = self._companion
        if companion is not None and companion.isVisible():
            cf = companion.frame()
            moved = clear_of(
                (x, y, frame.size.width, frame.size.height),
                (cf.origin.x, cf.origin.y, cf.size.width, cf.size.height),
                visible,
            )
            if moved is not None:
                if self._companion_home is None:
                    self._companion_home = (cf.origin.x, cf.origin.y)
                companion.setFrameOrigin_(moved)
        if side != self._side:
            self._side = side
            self._step_labels[0].setStringValue_(f"1   {_PANES[self._pane][0][0]}{_ARROWS[side]}")

    def windowWillClose_(self, _notification):
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None

    # --------------------------------------------------------------- build

    @objc.python_method
    def _build(self):
        """(Re)build the card's contents for the current pane."""
        steps, droppable = _PANES[self._pane]
        h = guide_height(self._pane)
        if self._panel is None:
            panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, GUIDE_W, h),
                _TITLED | _CLOSABLE | _UTILITY | _NONACTIVATING,
                NSBackingStoreBuffered,
                False,
            )
            panel.setTitle_("Wisper setup")
            panel.setFloatingPanel_(True)
            panel.setLevel_(_FLOATING_LEVEL)
            # Settings will be the active app; a panel hides on deactivate by default.
            panel.setHidesOnDeactivate_(False)
            panel.setBecomesKeyOnlyIfNeeded_(True)
            panel.setCollectionBehavior_(NSWindowCollectionBehaviorMoveToActiveSpace)
            panel.setReleasedWhenClosed_(False)
            panel.setDelegate_(self)
            self._panel = panel
        self._panel.setContentSize_((GUIDE_W, h))

        content = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, GUIDE_W, h))

        def place(view, x, top, w, vh):
            view.setFrame_(NSMakeRect(x, h - top - vh, w, vh))
            content.addSubview_(view)
            return view

        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 32, 32))
        icon.setImage_(wisper_icon())
        place(icon, 16, 14, 32, 32)
        self._title = place(_label("Turn on Wisper", 16, bold=True), 56, 14, GUIDE_W - 72, 22)
        place(_label(f"Privacy & Security → {self._pane}", 11, secondary=True), 56, 36, 220, 16)

        self._step_labels = []
        top = 64
        for i, text in enumerate(steps, start=1):
            self._step_labels.append(place(_label(f"{i}   {text}", 13), 20, top, GUIDE_W - 36, 20))
            top += 26

        self._drop_views = []
        if droppable:
            name = permissions.responsible_name()
            hint = place(
                _label(_drag_hint_text(name), 11, secondary=True, lines=2),
                20,
                top + 10,
                GUIDE_W - 20 - 92,
                30,
            )
            tile = _DragTile.alloc().initWithFrame_(NSMakeRect(0, 0, 72, 60))
            tile_icon = wisper_icon()
            tile_icon.setSize_((40, 40))
            tile._icon = tile_icon
            tile_view = NSImageView.alloc().initWithFrame_(NSMakeRect(16, 16, 40, 40))
            tile_view.setImage_(tile_icon)
            tile.addSubview_(tile_view)
            caption = _label(name, 10, secondary=True, center=True)
            caption.setFrame_(NSMakeRect(0, 0, 72, 14))
            tile.addSubview_(caption)
            tile.setToolTip_(f"Drag into the {self._pane} list in System Settings")
            place(tile, GUIDE_W - 16 - 72, top + 4, 72, 60)
            self._drop_views = [hint, tile]

        self._panel.setContentView_(content)
        self._side = object()  # force the step-1 arrow to redraw on the next follow
