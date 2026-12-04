"""End-to-end: a new user's first run, on a simulated Mac.

Runs the real WisperApp, setup guide, System Settings card, mic check and
permissions module against tests/fake_mac.py — a fake macOS (privacy
database, mic prompt, System Settings, Globe key setting, a microphone) and
a fake AppKit that records what's on screen. The tests click buttons by
their visible titles and check what the user would read.

Set WISPER_SNAPSHOT_DIR=some/dir to also dump every step's screen as JSON;
tests/render_setup_screens.py turns those into PNG wireframes.
"""

import json
import os
import types
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

import app as app_mod
import config as config_module
import mic_check
import permissions
import settings_guide
import setup_window
from config import Config
from tests.fake_mac import AV_DENIED, FakeAppKit, FakeMacOS, FakeSoundDevice


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """A fresh simulated Mac with Wisper.app installed but never launched."""
    appkit = FakeAppKit()
    appkit.install(monkeypatch, setup_window, settings_guide)
    macos = FakeMacOS()
    macos.install(monkeypatch, permissions)
    sound = FakeSoundDevice()
    monkeypatch.setitem(__import__("sys").modules, "sounddevice", sound.module())

    clock = Clock()
    fake_time = types.SimpleNamespace(monotonic=clock)
    monkeypatch.setattr(setup_window, "time", fake_time)
    monkeypatch.setattr(mic_check, "time", fake_time)

    bundle = tmp_path / "Wisper.app"
    bundle.mkdir()
    monkeypatch.setenv("WISPER_APP_BUNDLE", str(bundle))  # launched via the native launcher
    data = tmp_path / "data"
    monkeypatch.setattr(app_mod, "APP_DIR", data)
    monkeypatch.setattr(config_module, "APP_DIR", data)
    monkeypatch.setattr(config_module, "CONFIG_FILE", data / "config.json")

    return types.SimpleNamespace(
        appkit=appkit, os=macos, sound=sound, clock=clock, snaps=[], snap_dir=None
    )


def launch(mac):
    """Start Wisper the way launchd does, and let the run loop spin once."""
    with (
        patch.object(app_mod, "create_recording_overlay", return_value=MagicMock()),
        patch.object(app_mod.Transcriber, "preload"),
        patch("app.threading.Timer", return_value=MagicMock()),
        patch.object(app_mod.rumps, "notification"),
        patch("app.AppKit"),
    ):
        wisper = app_mod.WisperApp()
    guide = wisper.setup_window

    # The main-thread hops AppKit would do for us.
    guide.performSelectorOnMainThread_withObject_waitUntilDone_ = lambda sel, obj, _w: getattr(
        guide, sel.replace(":", "_")
    )(obj)
    mac.delayed = []
    guide._guide.performSelector_withObject_afterDelay_ = lambda sel, obj, _d: mac.delayed.append(
        (guide._guide, sel, obj)
    )
    wisper._ui_tick(None)
    return wisper


def tick(mac, seconds=1.0):
    """Let ``seconds`` pass: the guide's 1 s poll and the mic meter both fire."""
    mac.clock.now += seconds
    mac.appkit.timers.fire_all("meterTick:")
    mac.appkit.timers.fire_all("tick:")
    mac.appkit.timers.fire_all("follow:")


def run_delayed(mac):
    pending, mac.delayed = mac.delayed, []
    for target, sel, obj in pending:
        getattr(target, sel.replace(":", "_"))(obj)


def screen(mac, kind="window"):
    return mac.appkit.screen_text(mac.appkit.window(kind))


def click(mac, title, kind="window"):
    mac.appkit.click(mac.appkit.window(kind), title)


def snap(mac, name):
    """Record what's on screen (for the PNG renderer) when WISPER_SNAPSHOT_DIR is set."""
    out = os.environ.get("WISPER_SNAPSHOT_DIR")
    if not out:
        return
    windows = []
    for win in mac.appkit.windows:
        if not win.visible:
            continue
        views = []

        def collect(view, ox, oy):
            x, y, w, h = view.frame or (0, 0, win.width, win.height)
            ax, ay = ox + x, oy + y
            if view.props.get("hidden"):
                return
            if view.kind not in ("content", "view") or view.props.get("wantsLayer"):
                views.append(
                    {
                        "kind": view.kind,
                        "frame": [ax, ay, w, h],
                        "text": view.props.get("title")
                        if view.kind == "button"
                        else view.props.get("stringValue"),
                        "font": view.props.get("font"),
                        "image": view.props.get("image"),
                        "tint": view.props.get("contentTintColor"),
                        "color": view.props.get("textColor"),
                        "bezel": view.props.get("bezelColor"),
                        "enabled": view.props.get("enabled", True),
                        "align": view.props.get("alignment"),
                        "value": view.props.get("doubleValue"),
                        "placeholder": view.props.get("placeholderString"),
                    }
                )
            for child in view.children:
                collect(child, ax, ay)

        collect(win.contentView(), 0, 0)
        windows.append(
            {
                "kind": win.kind,
                "origin": list(win.origin),
                "size": [win.width, win.height],
                "title": win.props.get("title"),
                "views": views,
            }
        )
    state = {
        "name": name,
        "screen": list(FakeAppKit.SCREEN),
        "menu_bar": FakeAppKit.MENU_BAR,
        "settings": list(mac.os.settings_bounds) if mac.os.settings_pane else None,
        "settings_pane": mac.os.settings_pane,
        "mic_prompt": mac.os.mic_prompt is not None,
        "ax_listed": mac.os.ax_listed,
        "ax_switch": mac.os.ax_switch,
        "windows": windows,
    }
    os.makedirs(out, exist_ok=True)
    index = len([f for f in os.listdir(out) if f.endswith(".json")])
    with open(os.path.join(out, f"{index:02d}-{name}.json"), "w") as f:
        json.dump(state, f, indent=1, default=str)


def overlaps(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def settings_rect_cocoa(mac):
    x, y, w, h = mac.os.settings_bounds
    return (x, FakeAppKit.SCREEN[3] - y - h, w, h)


def window_rect(win):
    return (*win.origin, win.width, win.height)


# ---------------------------------------------------------------- the journey


def test_first_run_happy_path(mac):
    wisper = launch(mac)
    win = mac.appkit.window("window")

    # 1. Welcome — opens by itself on first launch.
    assert win.visible
    assert "Welcome to Wisper" in screen(mac)
    assert wisper.status_item.title.startswith("⚠")
    snap(mac, "welcome")
    click(mac, "Get started")

    # 2. Permissions — one highlighted step at a time.
    text = screen(mac)
    assert "Two quick permissions" in text
    assert "macOS will ask — click Allow." in text
    assert "Private by design" in text
    assert mac.appkit.button(win, "Allow").props["bezelColor"] == "controlAccentColor"
    assert mac.appkit.button(win, "Open Settings").props["bezelColor"] is None
    assert not mac.appkit.button(win, "Continue").props["enabled"]
    snap(mac, "permissions")

    # 2a. Microphone: native prompt → Allow.
    click(mac, "Allow")
    assert mac.os.mic_prompt is not None
    snap(mac, "mic-prompt")
    mac.os.click_allow_in_mic_prompt()
    tick(mac)
    assert "Now say something to check it works" in screen(mac)
    meter = next(v for v in mac.appkit.views if v.kind == "meter")
    assert meter.on_screen()
    assert mac.sound.open_stream is not None  # actually listening
    mac.sound.speak(rms=0.006, blocks=1)  # a murmur: shows on the meter, not "heard"
    tick(mac, 0.1)
    assert 0 < meter.props["doubleValue"] < 1
    snap(mac, "mic-listening")

    mac.sound.speak(rms=0.05)
    tick(mac, 0.1)
    assert "Working — heard you on MacBook Pro Microphone." in screen(mac)
    assert mac.sound.open_stream is None  # stopped listening once confirmed
    assert not meter.on_screen()
    # The highlight moved on to the next thing to do.
    assert mac.appkit.button(win, "Open Settings").props["bezelColor"] == "controlAccentColor"
    snap(mac, "mic-heard")

    # 2b. Accessibility: Settings opens with the card docked beside it.
    guide_home = win.origin
    click(mac, "Open Settings")
    assert "Privacy_Accessibility" in mac.os.settings_pane
    assert mac.os.ax_listed  # Wisper's row was added to the list for the user
    tick(mac)
    panel = mac.appkit.window("panel")
    assert panel.visible
    card = screen(mac, "panel")
    assert "Turn on Wisper" in card
    assert "Not in the list? Drag this into it:" in card
    drag_tile = next(v for v in mac.appkit.views if v.kind == "dragtile")
    assert drag_tile.on_screen()
    assert "Waiting for you to switch on Wisper" in screen(mac)
    # Docked next to System Settings, not on top of it or of the setup guide.
    assert not overlaps(window_rect(panel), settings_rect_cocoa(mac))
    assert not overlaps(window_rect(panel), window_rect(win))
    side = "←" if panel.origin[0] > mac.os.settings_bounds[0] else "→"
    assert f"1   Find Wisper in the list {side}" in card
    snap(mac, "accessibility-settings")

    # The card follows the Settings window when it's dragged.
    mac.os.settings_bounds = (700, 200, 715, 630)
    tick(mac, 0.25)
    assert not overlaps(window_rect(panel), settings_rect_cocoa(mac))

    mac.os.flip_accessibility_switch()
    hotkey_before = wisper.hotkey
    tick(mac)
    assert "Wisper is on ✓" in screen(mac, "panel")
    snap(mac, "accessibility-done")
    run_delayed(mac)
    assert not panel.visible
    assert win.key  # back in the setup guide
    assert win.origin == guide_home  # …which slid aside for the card and is back in place
    assert "You're all set" in screen(mac)
    assert mac.appkit.button(win, "Continue").props["enabled"]
    assert wisper.hotkey is not hotkey_before  # listener restarted with Accessibility on
    assert not wisper.status_item.title.startswith("⚠")
    snap(mac, "permissions-done")
    click(mac, "Continue")

    # 3. Hotkey: the Globe key opens emoji by default → one quick fix.
    text = screen(mac)
    assert "Hold fn to talk" in text
    assert "One quick fix" in text
    snap(mac, "hotkey-conflict")
    click(mac, "Open Settings")
    assert "Keyboard" in mac.os.settings_pane
    mac.os.set_globe_key_to_do_nothing()
    tick(mac)
    assert "Ready to go" in screen(mac)
    snap(mac, "hotkey-ready")
    click(mac, "Continue")

    # 4. Try it: model still downloading, then ready, then a real dictation.
    assert "Getting the speech model ready" in screen(mac)
    snap(mac, "try-downloading")
    wisper.transcriber._model = MagicMock()
    tick(mac)
    assert "Ready when you are." in screen(mac)
    with (
        patch.object(wisper.recorder, "duration_ms", return_value=1800),
        patch.object(wisper.recorder, "stop", return_value=np.zeros(28800)),
        patch.object(
            wisper.transcriber, "transcribe", return_value="um hey this is way faster than typing"
        ),
        patch.object(wisper, "_paste") as paste,
    ):
        wisper._on_fn_up()
    paste.assert_not_called()  # practice text goes to the guide, not the frontmost app
    text = screen(mac)
    assert "hey this is way faster than typing" in text
    assert "um " not in text  # the user's cleanup setting applied
    snap(mac, "try-transcribed")
    click(mac, "Start using Wisper")

    # Done: guide closed, remembered across launches.
    assert not win.visible
    assert Config.load().onboarded is True
    relaunched = launch(mac)
    assert relaunched._show_setup_pending is None
    assert not [w for w in mac.appkit.windows if w.visible]


def test_switch_on_but_stale_entry_offers_reset(mac):
    """Upgraded install: Wisper's Accessibility switch is on, but for an old signature."""
    mac.os.ax_listed = mac.os.ax_switch = mac.os.ax_stale = True
    mac.os.mic = 3
    launch(mac)
    click(mac, "Get started")
    mac.sound.speak()
    tick(mac, 0.1)

    click(mac, "Open Settings")
    tick(mac, 10)
    assert "Waiting for you to switch on Wisper" in screen(mac)
    tick(mac, 11)  # > 20 s and still not trusted
    assert "macOS may be holding an old entry" in screen(mac)
    snap(mac, "accessibility-stale")
    click(mac, "Reset & Retry")
    assert ["reset", "Accessibility", "com.wisper.app"] in mac.os.tccutil_calls
    assert mac.os.ax_listed  # re-added fresh, switched off
    assert "Waiting for you to switch on Wisper" in screen(mac)
    mac.os.flip_accessibility_switch()
    tick(mac)
    assert "Enabled — Wisper can see your hotkey and paste." in screen(mac)


def test_mic_previously_denied_goes_through_settings_card(mac):
    mac.os.mic = AV_DENIED
    launch(mac)
    click(mac, "Get started")
    assert "Microphone access is turned off" in screen(mac)
    click(mac, "Open Settings")
    assert "Privacy_Microphone" in mac.os.settings_pane
    card = screen(mac, "panel")
    assert "Find Wisper in the list" in card
    assert "Drag" not in card  # the Microphone list doesn't accept dropped apps
    snap(mac, "mic-denied-settings")
    mac.os.flip_mic_switch()
    tick(mac)
    assert "Wisper is on ✓" in screen(mac, "panel")
    run_delayed(mac)
    assert "Now say something to check it works" in screen(mac)


def test_silent_mic_points_to_sound_settings(mac):
    mac.os.mic = 3
    launch(mac)
    click(mac, "Get started")
    mac.sound.speak(rms=0.0)
    tick(mac, 8)
    assert "it's silent on MacBook Pro Microphone" in screen(mac)
    snap(mac, "mic-silent")
    click(mac, "Sound Settings")
    assert "sound" in mac.os.settings_pane


def test_closing_guide_midway_resumes_next_launch(mac):
    wisper = launch(mac)
    click(mac, "Get started")
    mac.appkit.window("window").close()
    assert Config.load().onboarded is not True
    wisper2 = launch(mac)
    assert wisper2._show_setup_pending is None  # already opened on launch…
    assert mac.appkit.windows[-1].visible  # …the second instance's guide is up
    assert "Welcome to Wisper" in mac.appkit.screen_text(mac.appkit.windows[-1])
    del wisper
