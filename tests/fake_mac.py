"""A tiny simulated Mac for end-to-end tests of the setup flow on Linux CI.

Two halves:

* ``FakeAppKit`` — stand-ins for the AppKit classes the setup guide and the
  System Settings card use. Views remember what a user would see (text,
  frame, font, hidden, enabled, symbol, color) and their parent, so a test
  can ask "is this text on screen?" or "click the button titled X". Frames
  are real (x, y, w, h) tuples, so screens can also be rendered to an image
  (see tests/render_setup_screens.py).

* ``FakeMacOS`` — the OS behind permissions.py: the privacy database (TCC),
  the native microphone prompt, System Settings (which pane is open, where
  its window is, the Accessibility switch), the Globe key setting, and
  ``tccutil``. Installed by swapping the macOS-only modules permissions.py
  imports (AVFoundation, ApplicationServices, Quartz) and its subprocess.
"""

import sys
import types
from unittest.mock import MagicMock

# --------------------------------------------------------------------- views


class FakeView:
    """Generic AppKit view: any ``setFoo_(v)`` call is stored as ``props["foo"]``."""

    def __init__(self, kind, text="", frame=None, **props):
        self.kind = kind
        self.frame = frame
        self.parent = None
        self.window = None  # set on a window's root view
        self.children = []
        self.props = {"stringValue": text, "title": text, "hidden": False, "enabled": True}
        self.props.update(props)
        self.target = None
        self.action = None
        self._layer = MagicMock()
        self._cell = MagicMock()

    def __getattr__(self, name):
        if name.startswith("set") and name.endswith("_") and len(name) > 4:
            key = name[3].lower() + name[4:-1]

            def setter(value, _key=key):
                self.props[_key] = value

            return setter
        raise AttributeError(name)

    # Explicit selectors with behavior beyond "store it".
    def setFrame_(self, frame):
        self.frame = frame

    def addSubview_(self, view):
        view.parent = self
        self.children.append(view)

    def layer(self):
        return self._layer

    def cell(self):
        return self._cell

    def stringValue(self):
        return self.props["stringValue"]

    # Queries used by tests.
    @property
    def text(self):
        return self.props.get("stringValue") or ""

    def on_screen(self):
        node = self
        while node is not None:
            if node.props.get("hidden"):
                return False
            if node.window is not None:
                return node.window.visible
            node = node.parent
        return False

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


class FakeWindow:
    """NSWindow / NSPanel: a frame, a visible flag and a root content view."""

    def __init__(self, kind, frame):
        self.kind = kind
        self.width, self.height = frame[2], frame[3]
        self.origin = (0, 0)
        self.visible = False
        self.key = False
        self.props = {}
        self.delegate = None
        self._content = FakeView("content", frame=(0, 0, self.width, self.height))
        self._content.window = self

    def __getattr__(self, name):
        if name.startswith("set") and name.endswith("_"):
            key = name[3].lower() + name[4:-1]
            return lambda value, _key=key: self.props.__setitem__(_key, value)
        raise AttributeError(name)

    def contentView(self):
        return self._content

    def setContentView_(self, view):
        self._content.window = None
        self._content = view
        view.window = self

    def setContentSize_(self, size):
        self.width, self.height = size

    def setDelegate_(self, delegate):
        self.delegate = delegate

    def setFrameOrigin_(self, origin):
        self.origin = tuple(origin)

    def frame(self):
        f = MagicMock()
        f.size.width, f.size.height = self.width, self.height
        f.origin.x, f.origin.y = self.origin
        return f

    def isVisible(self):
        return self.visible

    def makeKeyAndOrderFront_(self, _):
        self.visible = self.key = True

    def orderFrontRegardless(self):
        self.visible = True

    def orderOut_(self, _):
        self.visible = self.key = False

    def close(self):
        self.orderOut_(None)
        if self.delegate is not None:
            self.delegate.windowWillClose_(None)


class _Alloc:
    """``Cls.alloc().initWithFrame_(rect)`` → a fresh FakeView of ``kind``."""

    def __init__(self, kind, registry):
        self.kind, self.registry = kind, registry

    def alloc(self):
        return self

    def initWithFrame_(self, frame):
        view = FakeView(self.kind, frame=frame)
        self.registry.append(view)
        return view


class FakeTimers:
    """NSTimer stand-in: timers fire only when a test calls ``fire_all()``."""

    def __init__(self):
        self.live = []

    def scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        self, interval, target, selector, _info, _repeats
    ):
        timer = MagicMock()
        timer.interval, timer.target, timer.selector = interval, target, selector
        timer.invalidate.side_effect = lambda: self.live.remove(timer)
        self.live.append(timer)
        return timer

    def fire_all(self, selector=None):
        for timer in list(self.live):
            if timer in self.live and (selector is None or timer.selector == selector):
                getattr(timer.target, timer.selector.replace(":", "_"))(timer)


class FakeAppKit:
    """Patches the AppKit names used by setup_window and settings_guide."""

    SCREEN = (0, 0, 1512, 982)  # 14" MacBook Pro, points
    MENU_BAR = 37

    def __init__(self):
        self.views = []
        self.windows = []
        self.timers = FakeTimers()
        self.app_active = False

        appkit = self

        class Fonts:
            @staticmethod
            def systemFontOfSize_(size):
                return ("font", size, False)

            @staticmethod
            def boldSystemFontOfSize_(size):
                return ("font", size, True)

        class Color(str):
            def CGColor(self):
                return self

            def colorWithAlphaComponent_(self, alpha):
                return Color(f"{self}@{alpha}")

        class Colors:
            def __getattr__(self, name):
                return lambda: Color(name)

        class Images:
            @staticmethod
            def imageWithSystemSymbolName_accessibilityDescription_(name, _desc):
                return ("symbol", name)

            @staticmethod
            def alloc():
                img = MagicMock()
                img.initWithContentsOfFile_.side_effect = lambda path: FakeView("icon")
                return img

        class Labels:
            @staticmethod
            def labelWithString_(text):
                view = FakeView("label", text)
                appkit.views.append(view)
                return view

            @staticmethod
            def textFieldWithString_(text):
                view = FakeView("textfield", text)
                appkit.views.append(view)
                return view

        class Buttons:
            @staticmethod
            def buttonWithTitle_target_action_(title, target, action):
                view = FakeView("button", title)
                view.props["title"] = title
                view.target, view.action = target, action
                appkit.views.append(view)
                return view

        class Windows:
            def __init__(self, kind):
                self.kind = kind

            def alloc(self):
                return self

            def initWithContentRect_styleMask_backing_defer_(self, frame, *_):
                win = FakeWindow(self.kind, frame)
                appkit.windows.append(win)
                return win

        class Screen:
            def __init__(self):
                x, y, w, h = FakeAppKit.SCREEN
                self._frame = MagicMock()
                self._frame.size.width, self._frame.size.height = w, h
                self._visible = MagicMock()
                self._visible.origin.x, self._visible.origin.y = x, y
                self._visible.size.width = w
                self._visible.size.height = h - FakeAppKit.MENU_BAR

            def frame(self):
                return self._frame

            def visibleFrame(self):
                return self._visible

        screen = Screen()

        class Screens:
            @staticmethod
            def mainScreen():
                return screen

            @staticmethod
            def screens():
                return [screen]

        class App:
            @staticmethod
            def activateIgnoringOtherApps_(_flag):
                appkit.app_active = True

        self.names = {
            "NSFont": Fonts,
            "NSColor": Colors(),
            "NSImage": Images,
            "NSTextField": Labels,
            "NSButton": Buttons,
            "NSView": _Alloc("view", self.views),
            "NSImageView": _Alloc("image", self.views),
            "NSLevelIndicator": _Alloc("meter", self.views),
            "NSBox": _Alloc("card", self.views),
            "_DragTile": _Alloc("dragtile", self.views),
            "NSWindow": Windows("window"),
            "NSPanel": Windows("panel"),
            "NSScreen": Screens,
            "NSApp": App,
            "NSTimer": self.timers,
            "NSMakeRect": lambda x, y, w, h: (x, y, w, h),
            "NSImageSymbolConfiguration": MagicMock(),
            "wisper_icon": lambda: FakeView("icon"),
        }

    def install(self, monkeypatch, *modules):
        for module in modules:
            for name, value in self.names.items():
                if hasattr(module, name):
                    monkeypatch.setattr(module, name, value)

    # -------------------------------------------------------------- queries

    def window(self, kind):
        return next(w for w in self.windows if w.kind == kind)

    def visible_texts(self, win):
        return [
            v.props.get("title") if v.kind == "button" else v.text
            for v in win.contentView().walk()
            if v.on_screen() and v.kind in ("label", "textfield", "button")
        ]

    def screen_text(self, win):
        return "\n".join(t for t in self.visible_texts(win) if t)

    def button(self, win, title):
        matches = [
            v
            for v in win.contentView().walk()
            if v.kind == "button" and v.props.get("title") == title and v.on_screen()
        ]
        assert matches, f"no visible button {title!r}; screen shows:\n{self.screen_text(win)}"
        return matches[0]

    def click(self, win, title):
        button = self.button(win, title)
        assert button.props.get("enabled", True), f"button {title!r} is disabled"
        getattr(button.target, button.action.replace(":", "_"))(button)


# ------------------------------------------------------------------------ OS

AV_NOT_DETERMINED, AV_DENIED, AV_AUTHORIZED = 0, 2, 3


class FakeMacOS:
    """The macOS side of permissions: TCC, prompts, System Settings, Globe key."""

    def __init__(self):
        self.mic = AV_NOT_DETERMINED
        self.mic_prompt = None  # completion handler while the "Allow?" prompt is up
        self.ax_listed = False  # Wisper's row exists in Privacy → Accessibility
        self.ax_switch = False  # …and its switch is on
        self.ax_stale = False  # entry from an older signature: on, but not honored
        self.settings_pane = None  # URL of the open System Settings pane
        self.settings_bounds = (520, 140, 715, 630)  # Quartz coords, top-left origin
        self.fn_usage = 2  # "Show Emoji & Symbols" — the macOS default
        self.opened = []
        self.tccutil_calls = []

    # Things the user does in macOS.
    def click_allow_in_mic_prompt(self, allow=True):
        assert self.mic_prompt is not None, "no microphone prompt is showing"
        self.mic = AV_AUTHORIZED if allow else AV_DENIED
        handler, self.mic_prompt = self.mic_prompt, None
        handler(allow)

    def flip_accessibility_switch(self):
        assert self.settings_pane and "Accessibility" in self.settings_pane, (
            "System Settings isn't showing the Accessibility list"
        )
        assert self.ax_listed, "Wisper isn't in the Accessibility list"
        self.ax_switch = True

    def flip_mic_switch(self):
        assert self.settings_pane and "Microphone" in self.settings_pane
        self.mic = AV_AUTHORIZED

    def set_globe_key_to_do_nothing(self):
        assert self.settings_pane and "Keyboard" in self.settings_pane
        self.fn_usage = 0

    # Installation.
    def install(self, monkeypatch, permissions_module):
        os_ = self

        av = types.ModuleType("AVFoundation")
        av.AVMediaTypeAudio = "soun"
        av.AVCaptureDevice = types.SimpleNamespace(
            authorizationStatusForMediaType_=lambda _t: os_.mic,
            requestAccessForMediaType_completionHandler_=os_._request_mic,
        )

        ax = types.ModuleType("ApplicationServices")
        ax.kAXTrustedCheckOptionPrompt = "AXTrustedCheckOptionPrompt"
        ax.AXIsProcessTrusted = lambda: os_.ax_switch and not os_.ax_stale
        ax.AXIsProcessTrustedWithOptions = os_._ax_prompt

        quartz = types.ModuleType("Quartz")
        quartz.kCGWindowListOptionOnScreenOnly = 1
        quartz.kCGWindowListExcludeDesktopElements = 16
        quartz.kCGNullWindowID = 0
        quartz.CGWindowListCopyWindowInfo = lambda *_: os_._window_list()

        for name, mod in (("AVFoundation", av), ("ApplicationServices", ax), ("Quartz", quartz)):
            monkeypatch.setitem(sys.modules, name, mod)
        monkeypatch.setattr(permissions_module.subprocess, "run", self._run)

    def _request_mic(self, _media, handler):
        if self.mic == AV_NOT_DETERMINED:
            self.mic_prompt = handler  # macOS shows "Wisper would like to access the microphone"
        else:
            handler(self.mic == AV_AUTHORIZED)

    def _ax_prompt(self, options):
        if options.get("AXTrustedCheckOptionPrompt"):
            self.ax_listed = True  # adds a (switched-off) row for Wisper
        return self.ax_switch and not self.ax_stale

    def _window_list(self):
        if self.settings_pane is None:
            return []
        x, y, w, h = self.settings_bounds
        return [
            {"kCGWindowOwnerName": "Control Center", "kCGWindowLayer": 25},
            {
                "kCGWindowOwnerName": "System Settings",
                "kCGWindowLayer": 0,
                "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h},
            },
        ]

    def _run(self, cmd, *_, **__):
        result = MagicMock(returncode=0, stdout="")
        if cmd[0] == "open":
            self.opened.append(cmd[1])
            self.settings_pane = cmd[1]
        elif cmd[:2] == ["defaults", "read"]:
            result.stdout = f"{self.fn_usage}\n"
        elif cmd[0] == "tccutil":
            self.tccutil_calls.append(cmd[1:])
            if cmd[2] == "Accessibility":
                self.ax_listed = self.ax_switch = self.ax_stale = False
        else:  # pragma: no cover — surfaces an unexpected command in a failing test
            raise AssertionError(f"unexpected command {cmd}")
        return result


class FakeSoundDevice:
    """sounddevice stand-in: tests push audio into whatever stream is open."""

    def __init__(self, input_name="MacBook Pro Microphone"):
        self.input_name = input_name
        self.streams = []

    def module(self):
        mod = types.ModuleType("sounddevice")
        mod.InputStream = self._open
        mod.query_devices = lambda *a, **kw: {"name": self.input_name}
        return mod

    def _open(self, callback=None, **_kw):
        stream = MagicMock()
        stream.callback = callback
        stream.closed = False
        stream.close.side_effect = lambda: setattr(stream, "closed", True)
        self.streams.append(stream)
        return stream

    @property
    def open_stream(self):
        live = [s for s in self.streams if not s.closed]
        return live[-1] if live else None

    def speak(self, rms=0.05, blocks=3):
        import numpy as np

        for _ in range(blocks):
            self.open_stream.callback(np.full((512, 1), rms, dtype="float32"), 512, None, None)
