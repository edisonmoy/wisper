import logging
import logging.handlers
import os
import subprocess
import threading
import time
from typing import Literal, NamedTuple

import AppKit
import rumps
import setproctitle

setproctitle.setproctitle("Wisper")

# Hide from Dock while keeping the menu bar status item. Must be set before
# rumps touches NSApplication. The Info.plist LSUIElement key is ignored
# because NSBundle.mainBundle() resolves to the Python framework, not
# Wisper.app, with a shell launcher. Prohibited (rather than Accessory) also
# suppresses the NSStatusItem, so it must not be used here.
AppKit.NSApplication.sharedApplication().setActivationPolicy_(
    AppKit.NSApplicationActivationPolicyAccessory
)

from config import APP_DIR, CLEANUP_MODES, MODELS, REPO_DIR, Config
from history import HistoryDB
from hotkey import HotkeyManager, key_display_name
from overlay import create_recording_overlay
from permissions import accessibility_status, all_granted
from postprocessor import PostProcessor
from recorder import AudioRecorder
from setup_window import create_setup_window
from single_instance import acquire_instance_lock, stop_other_instances
from transcriber import Transcriber
from updater import check_for_updates, install_update
from utils import format_age

logger = logging.getLogger("wisper")

MIN_AUDIO_MS = 300  # ignore taps shorter than this
# How long to leave the dictated text on the clipboard before putting the
# user's own clipboard back. The synthetic ⌘V is delivered asynchronously, and
# a busy app (Electron, browsers) can take a few hundred ms to read the
# clipboard; restoring sooner makes it paste the old contents instead.
CLIPBOARD_RESTORE_DELAY_S = 1.0
VERSION = "1.0.0"

# Type alias for the update state machine value.
UpdateStateValue = None | int | Literal["checking", "installing", "restarting", "error"]

# Human-readable labels for cleanup modes — shared by _build_menu and _sync_cleanup_checkmarks.
_CLEANUP_LABELS: dict[str, str] = {
    "none": "None",
    "regex": "Basic (remove um/uh)",
    "ai": "AI — Polish & rewrite (Apple Silicon)",
}


class HotkeyPreset(NamedTuple):
    label: str
    vk: int
    key_name: str


_HOTKEY_PRESETS: list[HotkeyPreset] = [
    HotkeyPreset("fn  (built-in Globe key)", 63, ""),
    HotkeyPreset("Right ⌥  Option", 0, "alt_r"),
    HotkeyPreset("Left ⌥  Option", 0, "alt_l"),
    HotkeyPreset("Right ⌃  Control", 0, "ctrl_r"),
    HotkeyPreset("Left ⌃  Control", 0, "ctrl_l"),
    HotkeyPreset("Caps Lock", 0, "caps_lock"),
    HotkeyPreset("F13", 0, "f13"),
    HotkeyPreset("F14", 0, "f14"),
    HotkeyPreset("F15", 0, "f15"),
    HotkeyPreset("F16", 0, "f16"),
]


def _checked_title(label: str, checked: bool) -> str:
    """Prefix label with a checkmark (✓) or indent spaces for menu alignment."""
    return ("✓ " if checked else "   ") + label


def _clear_menu(menu: rumps.MenuItem) -> None:
    """Remove all entries from a rumps MenuItem submenu."""
    for key in list(menu.keys()):
        del menu[key]


def _get_input_devices() -> list[str]:
    """Return names of available input devices; returns [] if sounddevice is unavailable."""
    try:
        import sounddevice as sd

        return [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0]
    except Exception:
        return []


def _make_menubar_image():
    """Draw a 5-bar waveform as a black-on-transparent template NSImage.

    macOS template images are automatically rendered white on dark menu bars
    and black on light ones, matching all other system status icons.
    """
    from Foundation import NSMakeRect

    size = 22.0  # standard menu-bar icon point size
    img = AppKit.NSImage.alloc().initWithSize_((size, size))
    img.lockFocus()
    bar_w, gap = 3.0, 1.0
    heights = [7.0, 13.0, 19.0, 13.0, 7.0]
    total_w = len(heights) * (bar_w + gap) - gap
    x0 = (size - total_w) / 2
    AppKit.NSColor.blackColor().setFill()
    for i, h in enumerate(heights):
        x = x0 + i * (bar_w + gap)
        y = (size - h) / 2
        path = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x, y, bar_w, h), 1.0, 1.0
        )
        path.fill()
    img.unlockFocus()
    img.setTemplate_(True)
    return img


_KVK_ANSI_V = 9


def _snapshot_pasteboard(pb) -> list[dict[str, bytes]]:
    """Copy every item on the pasteboard (all types, including images) as raw bytes."""
    saved_items: list[dict[str, bytes]] = []
    for item in pb.pasteboardItems() or []:
        saved_data: dict[str, bytes] = {}
        for ptype in item.types():
            data = item.dataForType_(ptype)
            if data:
                saved_data[ptype] = bytes(data)
        if saved_data:
            saved_items.append(saved_data)
    return saved_items


def _send_cmd_v() -> bool:
    """Post a synthetic ⌘V to the frontmost app.

    Uses CGEventPost directly rather than AppleScript's System Events, which
    needs a separate Automation permission on top of Accessibility. macOS
    silently drops posted events from untrusted processes, so report failure
    based on the Accessibility status.
    """
    if accessibility_status() != "granted":
        return False
    import Quartz  # type: ignore  # macOS-only

    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateCombinedSessionState)
    for key_down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(source, _KVK_ANSI_V, key_down)
        # Set (not OR) the flags so a still-held hotkey modifier doesn't leak in.
        Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
    return True


class PendingRestore(NamedTuple):
    """Clipboard contents to put back once a paste has landed."""

    items: list[dict[str, bytes]]
    change_count: int  # NSPasteboard changeCount right after our own write
    due_at: float  # time.monotonic() after which the restore may run


class UpdateManager:
    """Thread-safe update state machine and menu-item renderer.

    Owns the lock and state value so WisperApp doesn't need to manage them
    directly. WisperApp delegates _update_state reads/writes here and calls
    menu_item_config() to render the update menu item each tick.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.__state: UpdateStateValue = None

    @property
    def state(self) -> UpdateStateValue:
        with self._lock:
            return self.__state

    @state.setter
    def state(self, value: UpdateStateValue) -> None:
        with self._lock:
            self.__state = value

    def menu_item_config(self) -> tuple[str, bool]:
        """Return (title, enabled) for the update menu item based on current state."""
        s = self.state
        if s is None:
            return "Check for Updates", True
        if s == "checking":
            return "Checking for updates…", False
        if s == 0:
            return "Up to date ✓", True
        if isinstance(s, int):
            return "Update Available — Install", True
        if s == "installing":
            return "Installing update…", False
        if s == "restarting":
            return "Restarting…", False
        return "Update check failed — retry", True  # "error"


class WisperApp(rumps.App):
    def __init__(self):
        super().__init__("Wisper", quit_button=None)
        self.config = Config.load()

        # Configure rotating log file.
        APP_DIR.mkdir(exist_ok=True)
        _handler = logging.handlers.RotatingFileHandler(
            APP_DIR / "wisper.log", maxBytes=1_000_000, backupCount=3
        )
        _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(_handler)
        logger.setLevel(logging.INFO)

        self.recorder = AudioRecorder()
        self.recorder.device = self.config.mic_name or None
        self.transcriber = Transcriber(self.config.model)
        self.postprocessor = PostProcessor(self.config)
        self.db = HistoryDB(APP_DIR / "history.db")
        self.overlay = create_recording_overlay(self.recorder.get_waveform)

        # Flags set by background threads; consumed by main-thread _ui_tick.
        self._needs_history_refresh = False
        self._pending_restore: PendingRestore | None = None
        # Serialises pastes with each other and with the main-thread restore.
        self._paste_lock = threading.Lock()

        # Watchdog state
        self._recording_started_at: float | None = None
        self._mismatch_ticks = 0

        # Update state machine — thread-safe state + menu rendering.
        self.update_manager = UpdateManager()

        # _nsapp (rumps internals) is only created inside run(); defer NSStatusItem
        # customisation to the first _ui_tick so the run loop has already started.
        self._nsapp_configured = False

        self.setup_window = create_setup_window(
            self._on_permissions_changed,
            on_finish=self._on_setup_finished,
            hotkey_label=self._hotkey_label,
            model_ready=lambda: self.transcriber.is_loaded,
            mic_device=lambda: self.config.mic_name or None,
        )
        self._ax_granted = accessibility_status() == "granted"
        self._show_setup_pending: str | None = None  # setup-guide page to open on first tick

        self._build_menu()
        self._setup_hotkey()
        self._check_permissions()

        # Pump UI updates on the main thread so we never touch NSMenu from a
        # background thread (AppKit requirement).
        self._timer = rumps.Timer(self._ui_tick, 0.3)
        self._timer.start()

        self.transcriber.preload()

        # Background update check 5s after launch (non-blocking).
        threading.Timer(5.0, self._run_update_check).start()

    # ------------------------------------------------------------------ update state

    @property
    def _update_state(self) -> UpdateStateValue:
        return self.update_manager.state

    @_update_state.setter
    def _update_state(self, value: UpdateStateValue) -> None:
        self.update_manager.state = value

    # ------------------------------------------------------------------ menu

    def _hotkey_label(self) -> str:
        return key_display_name(self.config.hotkey_vk, self.config.hotkey_key)

    def _idle_title(self) -> str:
        return f"Tap {self._hotkey_label()} to record"

    def _build_menu(self):
        self.status_item = rumps.MenuItem(self._idle_title())

        self.history_menu = rumps.MenuItem("History")
        self._refresh_history()

        self.model_items: dict[str, rumps.MenuItem] = {}
        model_menu = rumps.MenuItem("Model")
        for m in MODELS:
            item = rumps.MenuItem(m, callback=lambda _, model=m: self._set_model(model))
            model_menu[m] = item
            self.model_items[m] = item
        self._sync_model_checkmarks()

        self.cleanup_items: dict[str, rumps.MenuItem] = {}
        cleanup_menu = rumps.MenuItem("Text Cleanup")
        for mode in CLEANUP_MODES:
            item = rumps.MenuItem(
                _CLEANUP_LABELS[mode], callback=lambda _, m=mode: self._set_cleanup(m)
            )
            cleanup_menu[mode] = item
            self.cleanup_items[mode] = item
        self._sync_cleanup_checkmarks()

        hotkey_menu = rumps.MenuItem(f"Hotkey: {self._hotkey_label()}")
        self.hotkey_preset_items: dict[tuple, tuple] = {}
        for preset in _HOTKEY_PRESETS:
            item = rumps.MenuItem(
                preset.label,
                callback=lambda _, p=preset: self._set_hotkey(p.vk, p.key_name),
            )
            hotkey_menu[preset.label] = item
            self.hotkey_preset_items[(preset.vk, preset.key_name)] = (item, preset.label)
        self.hotkey_menu = hotkey_menu
        self._sync_hotkey_checkmarks()

        self.mic_items: dict[str, rumps.MenuItem] = {}
        self.mic_menu = rumps.MenuItem(self._mic_label())
        self._build_mic_submenu()

        self.dictionary_items: dict[str, rumps.MenuItem] = {}
        self.dictionary_menu = rumps.MenuItem("Dictionary")
        self._build_dictionary_menu()

        self.update_item = rumps.MenuItem("Check for Updates", callback=self._update_action)

        self.menu = [
            self.status_item,
            None,
            self.history_menu,
            model_menu,
            cleanup_menu,
            self.dictionary_menu,
            self.hotkey_menu,
            self.mic_menu,
            None,
            rumps.MenuItem("Setup Guide…", callback=self._open_setup_guide),
            rumps.MenuItem("Permissions…", callback=self._open_setup),
            self.update_item,
            rumps.MenuItem("Quit Wisper", callback=self._quit),
        ]

    def _sync_model_checkmarks(self):
        for m, item in self.model_items.items():
            item.title = _checked_title(m, m == self.config.model)

    def _sync_cleanup_checkmarks(self):
        for mode, item in self.cleanup_items.items():
            item.title = _checked_title(_CLEANUP_LABELS[mode], mode == self.config.cleanup_mode)

    def _set_cleanup(self, mode: str):
        self.config.cleanup_mode = mode
        self.config.save()
        self.postprocessor.set_mode(mode)
        self._sync_cleanup_checkmarks()

    def _configure_nsapp(self) -> bool:
        """Deferred setup that requires the NSApp run loop to be running.

        Returns whether it actually configured the icon. The status item's
        button can be momentarily unavailable (e.g. still negotiating space
        in a crowded menu bar) on the very first tick — _ui_tick retries on
        later ticks instead of giving up, or the icon stays blank forever.
        """
        nssi = self._nsapp.nsstatusitem
        btn = nssi.button()
        if btn is None:
            return False
        btn.setImage_(_make_menubar_image())
        btn.setTitle_("")
        return True

    def _ui_tick(self, _):
        if not self._nsapp_configured:
            self._nsapp_configured = self._configure_nsapp()
        # Windows can only be brought forward once the run loop is going.
        if self._show_setup_pending:
            page, self._show_setup_pending = self._show_setup_pending, None
            self.setup_window.showPage_(page)
        # Quit must happen on the main thread; background install sets this state.
        if self._update_state == "restarting":
            rumps.quit_application()
            return
        if self._needs_history_refresh:
            self._needs_history_refresh = False
            self._refresh_history()
        self._sync_update_item()
        self._maybe_restore_clipboard()
        self._watchdog()

    def _maybe_restore_clipboard(self):
        """Put the user's clipboard back once the last paste has had time to land.

        Runs on the main thread (NSPasteboard writes require it).
        """
        pending = self._pending_restore
        if pending is None or time.monotonic() < pending.due_at:
            return
        # A paste is in progress on a background thread; try again next tick.
        if not self._paste_lock.acquire(blocking=False):
            return
        try:
            if self._pending_restore is not pending:
                return
            self._pending_restore = None
            pb = AppKit.NSPasteboard.generalPasteboard()
            if pb.changeCount() != pending.change_count:
                # Something else was copied since our paste (the user, or a
                # history re-copy); don't clobber it.
                return
            self._restore_clipboard(pending.items)
        finally:
            self._paste_lock.release()

    def _restore_clipboard(self, saved_items: list[dict[str, bytes]]):
        try:
            pb = AppKit.NSPasteboard.generalPasteboard()
            pb.clearContents()
            ns_items = []
            for saved_data in saved_items:
                item = AppKit.NSPasteboardItem.new()
                for ptype, raw in saved_data.items():
                    ns_data = AppKit.NSData.dataWithBytes_length_(raw, len(raw))
                    item.setData_forType_(ns_data, ptype)
                ns_items.append(item)
            if ns_items:
                pb.writeObjects_(ns_items)
        except Exception as exc:
            logger.error("Clipboard restore failed: %s", exc)
            self._notify("Clipboard restore failed", str(exc))

    # ------------------------------------------------------------- watchdog

    _MAX_RECORDING_S = 300  # 5 minutes — auto-stop if stuck this long
    _MISMATCH_GRACE = 3  # ticks (~0.9 s) before treating divergence as stuck

    def _watchdog(self):
        recorder_on = self.recorder.is_recording
        hotkey_on = self.hotkey.is_recording

        # Detect divergence between the two state machines.
        if recorder_on != hotkey_on:
            self._mismatch_ticks += 1
            if self._mismatch_ticks >= self._MISMATCH_GRACE:
                self._emergency_reset("state mismatch")
            return
        self._mismatch_ticks = 0

        # Enforce maximum recording duration.
        if recorder_on and self._recording_started_at is not None:
            if time.monotonic() - self._recording_started_at > self._MAX_RECORDING_S:
                self._emergency_reset("max duration exceeded")

    def _emergency_reset(self, reason: str = ""):
        self.recorder.stop()
        self.hotkey.force_reset()
        self._recording_started_at = None
        self._mismatch_ticks = 0
        self.status_item.title = self._idle_title()
        self.overlay.performSelectorOnMainThread_withObject_waitUntilDone_("hide:", None, False)

    def _sync_update_item(self):
        title, enabled = self.update_manager.menu_item_config()
        self.update_item.title = title
        self.update_item._menuitem.setEnabled_(enabled)

    def _refresh_history(self):
        """Must be called on the main thread (AppKit constraint)."""
        _clear_menu(self.history_menu)

        items = self.db.get_recent(self.config.history_limit)
        if not items:
            self.history_menu["_empty"] = rumps.MenuItem("(empty)")
            return

        for item in items:
            snippet = item["text"][:38] + ("…" if len(item["text"]) > 38 else "")
            model = item["model"] or "?"
            secs = item["latency_ms"] / 1000
            age = format_age(item["created_at"])
            label = f"{snippet}    {age}  ·  {model}  {secs:.1f}s"
            text = item["text"]
            mi = rumps.MenuItem(label, callback=lambda _, t=text: self._recopy(t))
            self.history_menu[str(item["id"])] = mi

        # Separator via a disabled, untitled item — avoids None dict-key ambiguity.
        self.history_menu["_clear"] = rumps.MenuItem(
            "— Clear History", callback=self._clear_history
        )

    # ---------------------------------------------------------- permissions

    def _check_permissions(self):
        """On launch, open the setup guide for new users or when a permission is missing."""
        granted = all_granted()
        if not self.config.onboarded:
            if self.config.onboarded is None and granted and self.db.get_recent(1):
                # Used Wisper before the setup guide existed — don't greet them again.
                # (An explicit False, e.g. from reset_setup.sh, always shows the guide.)
                self._on_setup_finished()
            else:
                logger.info("First run; showing setup guide")
                self._show_setup_pending = "welcome"
        if granted:
            return
        logger.warning("Permissions missing; showing setup guide")
        self._show_permission_warning()
        self._show_setup_pending = self._show_setup_pending or "permissions"

    def _on_setup_finished(self):
        self.config.onboarded = True
        self.config.save()

    def _show_permission_warning(self):
        self.status_item.title = "⚠ Finish setup — grant permissions"
        self.status_item.set_callback(self._open_setup)

    def _open_setup(self, _sender=None):
        self.setup_window.showPage_("permissions")

    def _open_setup_guide(self, _sender=None):
        self.setup_window.showPage_("welcome")

    def _on_permissions_changed(self, statuses: dict[str, str]):
        """Called on the main thread by the checklist whenever a status flips."""
        ax_granted = statuses.get("ax") == "granted"
        if ax_granted and not self._ax_granted:
            # The keyboard event tap fails to attach without Accessibility and
            # pynput doesn't retry, so start a fresh listener now that it's on.
            logger.info("Accessibility granted; restarting hotkey listener")
            self._setup_hotkey()
        self._ax_granted = ax_granted

        if all_granted(statuses):
            self.status_item.title = self._idle_title()
            self.status_item.set_callback(None)
        else:
            self._show_permission_warning()

    # --------------------------------------------------------------- hotkey

    def _setup_hotkey(self):
        if hasattr(self, "hotkey"):
            self.hotkey.stop()
        self.hotkey = HotkeyManager(
            on_start=self._on_fn_down,
            on_stop=self._on_fn_up,
            vk=self.config.hotkey_vk,
            key_name=self.config.hotkey_key,
        )
        self.hotkey.start()

    def _sync_hotkey_checkmarks(self):
        for (vk, key_name), (item, name) in self.hotkey_preset_items.items():
            current = self.config.hotkey_vk == vk and self.config.hotkey_key == key_name
            item.title = _checked_title(name, current)
        self.hotkey_menu.title = f"Hotkey: {self._hotkey_label()}"

    def _set_hotkey(self, vk: int, key_name: str):
        self.config.hotkey_vk = vk
        self.config.hotkey_key = key_name
        self.config.save()
        self._sync_hotkey_checkmarks()
        self._setup_hotkey()
        logger.info("Hotkey changed to: %s", self._hotkey_label())

    def _mic_label(self) -> str:
        return f"Microphone: {self.config.mic_name or 'System Default'}"

    def _build_mic_submenu(self):
        _clear_menu(self.mic_menu)
        self.mic_items = {}

        item = rumps.MenuItem("System Default", callback=lambda _: self._set_mic(""))
        self.mic_menu["__system__"] = item
        self.mic_items[""] = item

        for name in _get_input_devices():
            i = rumps.MenuItem(name, callback=lambda _, n=name: self._set_mic(n))
            self.mic_menu[name] = i
            self.mic_items[name] = i

        self.mic_menu["__refresh__"] = rumps.MenuItem(
            "— Refresh Device List", callback=lambda _: self._build_mic_submenu()
        )
        self._sync_mic_checkmarks()

    def _sync_mic_checkmarks(self):
        current = self.config.mic_name
        for name, item in self.mic_items.items():
            label = "System Default" if name == "" else name
            item.title = _checked_title(label, name == current)
        self.mic_menu.title = self._mic_label()

    def _set_mic(self, name: str):
        self.config.mic_name = name
        self.config.save()
        self.recorder.device = name or None
        self._sync_mic_checkmarks()
        logger.info("Microphone changed to: %s", name or "System Default")

    # ---------------------------------------------------------- dictionary

    def _build_dictionary_menu(self):
        _clear_menu(self.dictionary_menu)
        self.dictionary_items = {}

        self.dictionary_menu["__add__"] = rumps.MenuItem(
            "Add Word…", callback=self._add_dictionary_word
        )

        for word in self.config.dictionary:
            item = rumps.MenuItem(word, callback=lambda _, w=word: self._remove_dictionary_word(w))
            self.dictionary_menu[f"word:{word}"] = item
            self.dictionary_items[word] = item

        if self.config.dictionary:
            self.dictionary_menu["__clear__"] = rumps.MenuItem(
                "— Clear Dictionary", callback=self._clear_dictionary
            )

    def _add_dictionary_word(self, _):
        resp = rumps.Window(
            message="Word or phrase to help Wisper recognize (e.g. a name, acronym, or jargon term).",  # noqa: E501
            title="Add to Dictionary",
            ok="Add",
            cancel="Cancel",
            dimensions=(240, 20),
        ).run()
        if not resp.clicked:
            return
        word = resp.text.strip()
        if not word or any(w.lower() == word.lower() for w in self.config.dictionary):
            return
        self.config.dictionary.append(word)
        self.config.save()
        self._build_dictionary_menu()
        logger.info("Dictionary: added %r", word)

    def _remove_dictionary_word(self, word: str):
        self.config.dictionary = [w for w in self.config.dictionary if w != word]
        self.config.save()
        self._build_dictionary_menu()
        logger.info("Dictionary: removed %r", word)

    def _clear_dictionary(self, _):
        self.config.dictionary = []
        self.config.save()
        self._build_dictionary_menu()
        logger.info("Dictionary: cleared")

    # ------------------------------------------------------------ recording

    def _on_fn_down(self):
        try:
            self.recorder.start()
        except Exception as exc:
            logger.error("Could not start recording: %s", exc)
            self._notify("Could not start recording", str(exc))
            raise  # re-raise so HotkeyManager rolls back _recording = False
        self._recording_started_at = time.monotonic()
        logger.info("Recording started")
        self.status_item.title = f"Recording… tap {self._hotkey_label()} to stop"
        self.overlay.performSelectorOnMainThread_withObject_waitUntilDone_("show:", None, False)

    def _on_fn_up(self):
        self._recording_started_at = None
        audio_ms = self.recorder.duration_ms()
        audio = self.recorder.stop()
        self.overlay.performSelectorOnMainThread_withObject_waitUntilDone_("hide:", None, False)

        self.status_item.title = self._idle_title()

        if audio is None or audio_ms < MIN_AUDIO_MS:
            return

        self.status_item.title = "Transcribing…"

        try:
            t0 = time.monotonic()
            hotwords = ", ".join(self.config.dictionary)
            text = self.transcriber.transcribe(audio, hotwords=hotwords)
            latency_ms = int((time.monotonic() - t0) * 1000)
            logger.info("Transcribed %d ms audio in %d ms", audio_ms, latency_ms)
        except Exception as exc:
            logger.error("Transcription failed: %s", exc)
            self._notify("Transcription failed", str(exc))
            self.status_item.title = self._idle_title()
            return

        self.status_item.title = self._idle_title()

        if not text:
            return

        text = self.postprocessor.clean(text)
        if self.setup_window.wants_transcript():
            # Practice run in the setup guide: show it there instead of pasting.
            self.setup_window.performSelectorOnMainThread_withObject_waitUntilDone_(
                "receiveTranscript:", text, False
            )
            return
        self._paste(text)
        self.db.add(text, audio_ms=audio_ms, model=self.config.model, latency_ms=latency_ms)
        self._needs_history_refresh = True

    # -------------------------------------------------------------- output

    def _notify(self, title: str, body: str) -> None:
        rumps.notification("Wisper", title, body, sound=False)

    def _paste(self, text: str):
        # Held for the whole write→⌘V sequence so two transcriptions finishing
        # together can't interleave (A copied, B copied, ⌘V, ⌘V pastes B twice),
        # and so the main-thread restore can't run in the middle of it.
        with self._paste_lock:
            pb = AppKit.NSPasteboard.generalPasteboard()
            pending, self._pending_restore = self._pending_restore, None
            if pending is not None and pb.changeCount() == pending.change_count:
                # The previous paste hasn't been restored yet, so the clipboard
                # still holds that dictation. Carry the user's real clipboard
                # forward rather than snapshotting our own text — otherwise the
                # old dictation becomes "the user's clipboard" and gets pasted
                # again later.
                saved_items = pending.items
            else:
                saved_items = _snapshot_pasteboard(pb)

            subprocess.run(["pbcopy"], input=text.encode(), check=True)
            change_count = pb.changeCount()
            pasted = _send_cmd_v()
            # Reading NSPasteboard is safe from any thread; writing requires the
            # main thread, so the restore is deferred to _ui_tick.
            self._pending_restore = PendingRestore(
                saved_items, change_count, time.monotonic() + CLIPBOARD_RESTORE_DELAY_S
            )
        logger.info("Pasted %d chars (pid %d)", len(text), os.getpid())
        if not pasted:
            logger.error("Paste failed: Accessibility permission not granted")
            self._notify("Paste failed", "Could not paste text — check Accessibility permission")

    def _recopy(self, text: str):
        subprocess.run(["pbcopy"], input=text.encode(), check=True)

    # --------------------------------------------------------- menu actions

    def _set_model(self, model: str):
        self.config.model = model
        self.config.save()
        self.transcriber.set_model(model)
        self._sync_model_checkmarks()

    def _clear_history(self, _):
        self.db.clear()
        self._needs_history_refresh = True

    # ------------------------------------------------------------ updates

    def _update_action(self, _):
        s = self._update_state
        if s in (None, 0, "error"):
            self._update_state = "checking"
            # Safety release so a hung network can't trap the menu forever.
            threading.Timer(15.0, self._unblock_menu).start()
            threading.Thread(target=self._run_update_check, daemon=True).start()
        elif isinstance(s, int) and s > 0:
            self._update_state = "installing"
            threading.Thread(target=self._run_install, daemon=True).start()

    def _unblock_menu(self):
        pass  # No delegate to unblock; kept for _run_update_check compatibility.

    def _run_update_check(self):
        n = check_for_updates(REPO_DIR)
        self._unblock_menu()
        if n < 0:
            self._update_state = "error"
        elif n == 0:
            self._update_state = 0
            threading.Timer(4.0, self._reset_update_state).start()
        else:
            # Updates found — install and restart without requiring a second click.
            logger.info("Update check: %d update(s) available, installing", n)
            self._update_state = "installing"
            self._run_install()

    def _reset_update_state(self):
        if self._update_state == 0:
            self._update_state = None

    def _run_install(self):
        ok = install_update(REPO_DIR)
        if not ok:
            logger.error("Update install failed; leaving running instance untouched")
            self._update_state = "error"
            return

        self.hotkey.stop()

        # Try launchctl kickstart first — this handles the normal launchd-managed
        # case and starts the new process before this one exits.
        r = subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/com.wisper.app"],
            capture_output=True,
        )
        if r.returncode != 0:
            logger.warning(
                "launchctl kickstart failed (%s); falling back to direct relaunch",
                r.stderr.decode(errors="replace").strip(),
            )
            # Not managed by launchd (e.g. started from terminal) — spawn directly.
            launcher = REPO_DIR / "Wisper.app" / "Contents" / "MacOS" / "Wisper"
            if launcher.exists():
                subprocess.Popen(
                    [str(launcher)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,  # detach so it survives this process exiting
                )
            else:
                logger.error("Update install: no launcher found at %s; cannot relaunch", launcher)
        else:
            logger.info("Update install: relaunched via launchctl kickstart")

        # Signal _ui_tick to call rumps.quit_application() on the main thread.
        # Calling it directly here (background thread) causes an unclean exit
        # that makes launchd throttle the restart.
        self._update_state = "restarting"

    # --------------------------------------------------------------- quit

    def _quit(self, _):
        self.hotkey.stop()
        rumps.quit_application()


def main() -> int:
    # Held (and referenced) until the process exits; see single_instance.py.
    lock = acquire_instance_lock(APP_DIR / "wisper.lock")
    if lock is None:
        logger.warning("Another Wisper is already running; exiting")
        return 0
    stop_other_instances()
    WisperApp().run()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
