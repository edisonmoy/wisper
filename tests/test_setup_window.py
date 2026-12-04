"""Tests for the first-run setup guide window.

AppKit / Foundation / objc are stubbed by conftest.py on Linux, so every
AppKit object here is a MagicMock and we assert on the calls made to it.
"""

from unittest.mock import MagicMock, patch

import pytest

import setup_window
from setup_window import (
    _ALL_SET,
    _INTRO,
    AX_STUCK_S,
    PAGES,
    RowState,
    _dots,
    ax_row_state,
    create_setup_window,
    mic_row_state,
)

GRANTED = {"mic": "granted", "ax": "granted"}
MISSING = {"mic": "missing", "ax": "missing"}


class FakeMic:
    """Stands in for mic_check.MicLevelMonitor; tests flip its attributes."""

    def __init__(self):
        self.device = None
        self.running = False
        self.heard = False
        self.error = None
        self.silent_too_long = False
        self.level = 0.0
        self.fail_to_start = False
        self.starts = 0

    def start(self):
        self.starts += 1
        if self.fail_to_start:
            self.error = "no input device"
        else:
            self.running = True

    def stop(self):
        self.running = False

    def device_name(self):
        return "MacBook Pro Microphone"


@pytest.fixture
def statuses():
    """Mutable permission + Globe-key state read by the controller on each refresh."""
    state = dict(MISSING)
    state["fn_conflict"] = False
    state["can_reset"] = True
    with (
        patch("permissions.microphone_status", side_effect=lambda: state["mic"]),
        patch("permissions.accessibility_status", side_effect=lambda: state["ax"]),
        patch("permissions.fn_key_conflict", side_effect=lambda: state["fn_conflict"]),
        patch("permissions.can_reset", side_effect=lambda: state["can_reset"]),
    ):
        yield state


def _fresh_mock(*_a, **_kw):
    return MagicMock()


@pytest.fixture
def env():
    """Mutable app state exposed to the window through its callables."""
    return {"hotkey": "fn", "model_ready": False, "mic_device": None}


@pytest.fixture
def ctl(statuses, env):
    # Give every created view its own mock so per-view assertions are meaningful
    # (a plain MagicMock factory would return the same object every time).
    def fresh_cls():
        cls = MagicMock()
        cls.alloc.return_value.initWithFrame_.side_effect = _fresh_mock
        return cls

    guide = MagicMock()
    guide.is_showing.return_value = False
    with (
        patch("setup_window.NSButton") as button_cls,
        patch("setup_window.NSTextField") as text_cls,
        patch("setup_window.NSImageView", fresh_cls()),
        patch("setup_window.NSView", fresh_cls()),
        patch("setup_window.NSLevelIndicator", fresh_cls()),
        patch("setup_window.NSWindow"),
        patch("setup_window.MicLevelMonitor", FakeMic),
        patch("setup_window.create_settings_guide", return_value=guide) as make_guide,
        patch("setup_window.wisper_icon"),
    ):
        button_cls.buttonWithTitle_target_action_.side_effect = _fresh_mock
        text_cls.labelWithString_.side_effect = _fresh_mock
        text_cls.textFieldWithString_.side_effect = _fresh_mock
        on_change = MagicMock()
        on_finish = MagicMock()
        obj = create_setup_window(
            on_change,
            on_finish=on_finish,
            hotkey_label=lambda: env["hotkey"],
            model_ready=lambda: env["model_ready"],
            mic_device=lambda: env["mic_device"],
        )
        obj._on_change_mock = on_change
        obj._on_finish_mock = on_finish
        obj._make_guide = make_guide
        yield obj


def _shown(ctl, page=None):
    with patch("setup_window.NSTimer") as timer_cls:
        timer_cls.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_.side_effect = (
            _fresh_mock
        )
        if page is None:
            ctl.show_(None)
        else:
            ctl.showPage_(page)
    return timer_cls


def _last(mock_method):
    return mock_method.call_args.args[0]


# ------------------------------------------------------------------ factory


def test_factory_initialises_state(ctl):
    assert ctl._window is None
    assert ctl._timer is None
    assert ctl._statuses == {}
    assert ctl._page == "welcome"
    assert ctl.wants_transcript() is False
    assert ctl._make_guide.call_args.kwargs["on_done"] == ctl._guide_done


def test_factory_defaults():
    with (
        patch("setup_window.SetupWindowController") as cls,
        patch("setup_window.create_settings_guide"),
        patch("setup_window.MicLevelMonitor"),
    ):
        create_setup_window(MagicMock())
    obj = cls.alloc.return_value.init.return_value
    assert obj._on_finish() is None
    assert obj._hotkey_label() == "fn"
    assert obj._model_ready() is True
    assert obj._mic_device() is None


def test_dots_marks_current_step():
    assert _dots("welcome") == "●  ○  ○  ○"
    assert _dots("try") == "○  ○  ○  ●"


# --------------------------------------------------------------------- show


def test_show_builds_window_once_and_starts_polling(ctl):
    timer_cls = _shown(ctl)
    window = ctl._window
    assert window is not None
    assert set(ctl._pages) == set(PAGES)
    assert set(ctl._rows) == {"mic", "ax"}
    window.makeKeyAndOrderFront_.assert_called_with(None)
    timer_cls.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_.assert_called_once()

    _shown(ctl)  # second show reuses the window and the running timer
    assert ctl._window is window


def test_show_starts_on_welcome_page(ctl):
    _shown(ctl)
    for name, view in ctl._pages.items():
        view.setHidden_.assert_called_with(name != "welcome")
    ctl._back.setHidden_.assert_called_with(True)
    ctl._primary.setTitle_.assert_called_with("Get started")
    ctl._dots.setStringValue_.assert_called_with(_dots("welcome"))


def test_show_page_jumps_to_named_page(ctl):
    _shown(ctl, "permissions")
    assert ctl._page == "permissions"
    ctl._pages["permissions"].setHidden_.assert_called_with(False)
    ctl._pages["welcome"].setHidden_.assert_called_with(True)
    ctl._back.setHidden_.assert_called_with(False)


def test_show_page_unknown_falls_back_to_welcome(ctl):
    _shown(ctl, "nope")
    assert ctl._page == "welcome"


def test_show_positions_window_on_left_of_main_screen(ctl):
    screen = MagicMock()
    vf = screen.visibleFrame.return_value
    vf.origin.x, vf.origin.y, vf.size.height = 0, 0, 1000
    with patch("setup_window.NSScreen") as ns_screen:
        ns_screen.mainScreen.return_value = screen
        _shown(ctl)
    ctl._window.setFrameOrigin_.assert_called_with((40, (1000 - setup_window.WIN_H) / 2))


def test_show_without_screen_skips_positioning(ctl):
    with patch("setup_window.NSScreen") as ns_screen:
        ns_screen.mainScreen.return_value = None
        _shown(ctl)
    ctl._window.setFrameOrigin_.assert_not_called()


def test_show_reports_initial_statuses(ctl):
    _shown(ctl)
    ctl._on_change_mock.assert_called_once_with(MISSING)


# --------------------------------------------------------------- navigation


def test_next_walks_through_pages_and_back_returns(ctl, statuses):
    _shown(ctl)
    visited = [ctl._page]
    for _ in range(len(PAGES) - 1):
        ctl.nextClicked_(None)
        visited.append(ctl._page)
    assert visited == list(PAGES)
    for expected in reversed(PAGES[:-1]):
        ctl.backClicked_(None)
        assert ctl._page == expected
    ctl.backClicked_(None)  # already on the first page
    assert ctl._page == "welcome"


def test_finish_on_last_page_reports_and_closes(ctl):
    _shown(ctl, "try")
    ctl.nextClicked_(None)
    ctl._on_finish_mock.assert_called_once_with()
    ctl._window.orderOut_.assert_called_once_with(None)
    assert ctl.wants_transcript() is False


# -------------------------------------------------------- row state (pure)


def test_mic_row_states():
    mic = FakeMic()
    assert mic_row_state("missing", None, mic).mode == "allow"
    assert mic_row_state("denied", None, mic).mode == "settings"
    assert mic_row_state("granted", None, mic) == RowState(
        "checkmark.circle.fill", "ok", "Allowed."
    )
    mic.running = True
    assert mic_row_state("granted", None, mic).tone == "wait"
    mic.silent_too_long = True
    state = mic_row_state("granted", None, mic)
    assert (state.mode, state.tone) == ("sound", "warn")
    assert "MacBook Pro Microphone" in state.detail
    mic.error = "boom"
    assert mic_row_state("granted", None, mic).mode == "retry"
    heard = mic_row_state("granted", "USB Mic", mic)
    assert heard.tone == "ok" and "USB Mic" in heard.detail and heard.button is None


def test_ax_row_states():
    assert ax_row_state("granted", None, 0, True).tone == "ok"
    assert ax_row_state("missing", None, 0, True).mode == "settings"
    waiting = ax_row_state("missing", 100.0, 105.0, True)
    assert (waiting.tone, waiting.mode) == ("wait", "settings")
    assert ax_row_state("missing", 100.0, 100.0 + AX_STUCK_S, True).mode == "reset"
    # Not running as Wisper.app → tccutil can't target us; keep waiting instead.
    assert ax_row_state("missing", 100.0, 100.0 + AX_STUCK_S, False).mode == "settings"


# -------------------------------------------------------------- permissions


def test_permissions_rows_render_and_highlight_next_step(ctl):
    _shown(ctl, "permissions")
    mic, ax = ctl._rows["mic"], ctl._rows["ax"]
    mic["button"].setTitle_.assert_called_with("Allow")
    ax["button"].setTitle_.assert_called_with("Open Settings")
    accent = setup_window.NSColor.controlAccentColor.return_value
    mic["button"].setBezelColor_.assert_called_with(accent)
    ax["button"].setBezelColor_.assert_called_with(None)
    ctl._intro.setStringValue_.assert_called_with(_INTRO)


def test_mic_allow_shows_native_prompt(ctl):
    _shown(ctl, "permissions")
    with patch("permissions.request_microphone") as req:
        ctl.micClicked_(None)
    req.assert_called_once()
    ctl._guide.show_for.assert_not_called()


def test_mic_denied_opens_settings_with_guide_card(ctl, statuses):
    statuses["mic"] = "denied"
    _shown(ctl, "permissions")
    with patch("permissions.open_settings") as open_settings:
        ctl.micClicked_(None)
    open_settings.assert_called_once_with("Microphone")
    ctl._guide.show_for.assert_called_once_with("Microphone")


def test_mic_granted_starts_live_check_and_meter(ctl, statuses, env):
    statuses["mic"] = "granted"
    env["mic_device"] = "USB Mic"
    timers = _shown(ctl, "permissions")
    assert ctl._mic.running and ctl._mic.device == "USB Mic"
    schedule = timers.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_
    selectors = [c.args[2] for c in schedule.call_args_list]
    assert "meterTick:" in selectors
    ctl._meter.setHidden_.assert_called_with(False)
    assert "say something" in ctl._row_states["mic"].detail


def test_meter_tick_drives_meter_until_voice_heard(ctl, statuses):
    statuses["mic"] = "granted"
    _shown(ctl, "permissions")
    meter_timer = ctl._meter_timer
    ctl._mic.level = 0.4
    ctl.meterTick_(None)
    ctl._meter.setDoubleValue_.assert_called_with(0.4)
    assert ctl._mic.running

    ctl._mic.heard = True
    ctl.meterTick_(None)
    assert ctl._mic.running is False
    meter_timer.invalidate.assert_called_once()
    assert ctl._meter_timer is None
    ctl._meter.setHidden_.assert_called_with(True)
    assert "heard you on MacBook Pro Microphone" in ctl._row_states["mic"].detail

    ctl.tick_(None)  # once heard, the check doesn't restart
    assert ctl._mic.starts == 1


def test_mic_silence_offers_sound_settings(ctl, statuses):
    statuses["mic"] = "granted"
    _shown(ctl, "permissions")
    ctl._mic.silent_too_long = True
    ctl.meterTick_(None)
    ctl._rows["mic"]["button"].setTitle_.assert_called_with("Sound Settings")
    with patch("permissions.open_sound_settings") as open_sound:
        ctl.micClicked_(None)
    open_sound.assert_called_once()


def test_mic_that_wont_start_offers_retry(ctl, statuses):
    statuses["mic"] = "granted"
    ctl._mic.fail_to_start = True
    _shown(ctl, "permissions")
    assert ctl._meter_timer is None
    ctl._rows["mic"]["button"].setTitle_.assert_called_with("Try Again")
    ctl.tick_(None)  # no automatic retry loop
    assert ctl._mic.starts == 1

    ctl._mic.fail_to_start = False
    with patch("setup_window.NSTimer"):
        ctl.micClicked_(None)
    assert ctl._mic.starts == 2
    assert ctl._mic.running


def test_mic_check_stops_when_leaving_page(ctl, statuses):
    statuses["mic"] = "granted"
    _shown(ctl, "permissions")
    with patch("setup_window.NSTimer"):
        ctl.nextClicked_(None)
    assert ctl._mic.running is False
    ctl._guide.hide_.assert_called_with(None)


def test_mic_check_stops_when_window_hidden(ctl, statuses):
    statuses["mic"] = "granted"
    _shown(ctl, "permissions")
    ctl._window.isVisible.return_value = False
    ctl.tick_(None)
    assert ctl._mic.running is False


def test_mic_check_not_run_on_other_pages(ctl, statuses):
    statuses["mic"] = "granted"
    _shown(ctl, "welcome")
    assert ctl._mic.starts == 0


def test_close_stops_mic_check_and_guide(ctl, statuses):
    statuses["mic"] = "granted"
    _shown(ctl, "permissions")
    ctl.close_(None)
    assert ctl._mic.running is False
    ctl._guide.hide_.assert_called_with(None)


def test_unknown_mic_mode_just_refreshes(ctl, statuses):
    statuses["mic"] = "granted"
    ctl._mic.fail_to_start = True  # keep the check from running
    _shown(ctl, "permissions")
    ctl._rows["mic"]["mode"] = None
    ctl.micClicked_(None)  # must not raise


def test_ax_click_opens_settings_with_guide_and_waits(ctl):
    _shown(ctl, "permissions")
    with (
        patch("permissions.request_accessibility") as req,
        patch("permissions.reset_permission") as reset,
    ):
        ctl.axClicked_(None)
    req.assert_called_once()
    reset.assert_not_called()
    ctl._guide.show_for.assert_called_once_with("Accessibility")
    assert ctl._row_states["ax"].tone == "wait"
    ctl._rows["ax"]["button"].setTitle_.assert_called_with("Show Me Again")


def test_ax_stuck_offers_reset_and_retry(ctl):
    _shown(ctl, "permissions")
    with patch("permissions.request_accessibility"):
        ctl.axClicked_(None)
    ctl._ax_requested_at -= AX_STUCK_S
    ctl.tick_(None)
    ctl._rows["ax"]["button"].setTitle_.assert_called_with("Reset & Retry")
    with (
        patch("permissions.request_accessibility") as req,
        patch("permissions.reset_permission") as reset,
    ):
        ctl.axClicked_(None)
    reset.assert_called_once_with("Accessibility")
    req.assert_called_once()
    assert ctl._row_states["ax"].mode == "settings"  # waiting again, fresh timer


def test_granting_while_card_up_celebrates_and_clears_wait(ctl, statuses):
    _shown(ctl, "permissions")
    with patch("permissions.request_accessibility"):
        ctl.axClicked_(None)
    ctl._guide.is_showing.side_effect = lambda pane=None: pane == "Accessibility"
    statuses["ax"] = "granted"
    ctl.tick_(None)
    ctl._guide.mark_done.assert_called_once()
    assert ctl._ax_requested_at is None
    assert ctl._row_states["ax"].tone == "ok"


def test_guide_done_brings_setup_window_back(ctl):
    ctl._guide_done()  # before the window exists: nothing to do
    _shown(ctl, "permissions")
    ctl._window.makeKeyAndOrderFront_.reset_mock()
    ctl._guide_done()
    ctl._window.makeKeyAndOrderFront_.assert_called_once_with(None)
    ctl._window.isVisible.return_value = False
    ctl._window.makeKeyAndOrderFront_.reset_mock()
    ctl._guide_done()
    ctl._window.makeKeyAndOrderFront_.assert_not_called()


def test_tick_refreshes(ctl, statuses):
    _shown(ctl)
    statuses["mic"] = "granted"
    ctl.tick_(None)
    ctl._on_change_mock.assert_called_with({"mic": "granted", "ax": "missing"})


def test_permissions_page_blocks_continue_until_granted(ctl, statuses):
    _shown(ctl, "permissions")
    ctl._primary.setEnabled_.assert_called_with(False)
    ctl._skip.setHidden_.assert_called_with(False)
    statuses.update(GRANTED)
    ctl.tick_(None)
    ctl._primary.setEnabled_.assert_called_with(True)
    ctl._skip.setHidden_.assert_called_with(True)


def test_skip_moves_on_without_permissions(ctl):
    _shown(ctl, "permissions")
    ctl.nextClicked_(None)
    assert ctl._page == "hotkey"


def test_refresh_skips_redraw_when_unchanged(ctl):
    _shown(ctl, "permissions")
    ctl._on_change_mock.reset_mock()
    ctl._intro.reset_mock()
    ctl._rows["mic"]["detail"].reset_mock()
    ctl.tick_(None)
    ctl._on_change_mock.assert_not_called()
    ctl._intro.setStringValue_.assert_not_called()
    ctl._rows["mic"]["detail"].setStringValue_.assert_not_called()


def test_forced_refresh_without_change_does_not_notify(ctl):
    _shown(ctl)
    ctl._on_change_mock.reset_mock()
    _shown(ctl)
    ctl._on_change_mock.assert_not_called()


def test_refresh_all_granted(ctl, statuses):
    statuses.update(GRANTED)
    ctl._mic_heard_on = "MacBook Pro Microphone"
    _shown(ctl, "permissions")
    ctl._intro.setStringValue_.assert_called_with(_ALL_SET)
    for row in ctl._rows.values():
        row["button"].setHidden_.assert_called_with(True)
        row["button"].setBezelColor_.assert_called_with(None)


# ------------------------------------------------------------------- hotkey


def test_hotkey_page_shows_current_key(ctl, env):
    env["hotkey"] = "Right ⌥"
    _shown(ctl, "hotkey")
    ctl._hotkey_title.setStringValue_.assert_called_with("Hold Right ⌥ to talk")
    ctl._keycap.setStringValue_.assert_called_with("Right ⌥")


def test_hotkey_page_flags_globe_conflict_and_clears_it_live(ctl, statuses):
    statuses["fn_conflict"] = True
    _shown(ctl, "hotkey")
    row = ctl._globe_row
    row["button"].setHidden_.assert_called_with(False)
    assert "Do Nothing" in _last(row["detail"].setStringValue_)

    row["detail"].reset_mock()
    ctl.tick_(None)  # unchanged → no redraw
    row["detail"].setStringValue_.assert_not_called()

    statuses["fn_conflict"] = False
    ctl.tick_(None)
    row["button"].setHidden_.assert_called_with(True)
    row["title"].setStringValue_.assert_called_with("Ready to go")


def test_hotkey_page_ignores_globe_setting_for_other_keys(ctl, statuses, env):
    statuses["fn_conflict"] = True
    env["hotkey"] = "F13"
    _shown(ctl, "hotkey")
    ctl._globe_row["button"].setHidden_.assert_called_with(True)


def test_globe_click_opens_keyboard_settings(ctl):
    with patch("permissions.open_keyboard_settings") as open_kb:
        ctl.globeClicked_(None)
    open_kb.assert_called_once()


# ------------------------------------------------------------------ try it


def test_try_page_captures_transcripts(ctl):
    _shown(ctl, "try")
    assert ctl.wants_transcript() is True
    assert "Hold fn" in _last(ctl._try_hint.setStringValue_)
    ctl._transcript_box.setStringValue_.assert_called_with("")


def test_other_pages_do_not_capture(ctl):
    _shown(ctl, "hotkey")
    assert ctl.wants_transcript() is False


def test_try_page_shows_model_download_then_ready(ctl, env):
    _shown(ctl, "try")
    assert "download" in _last(ctl._try_status.setStringValue_)
    ctl._try_status.reset_mock()
    ctl.tick_(None)  # unchanged → no redraw
    ctl._try_status.setStringValue_.assert_not_called()
    env["model_ready"] = True
    ctl.tick_(None)
    ctl._try_status.setStringValue_.assert_called_with("Ready when you are.")


def test_receive_transcript_shows_text_and_celebrates(ctl, env):
    _shown(ctl, "try")
    ctl.receiveTranscript_("Hey, this is fast.")
    ctl._transcript_box.setStringValue_.assert_called_with("Hey, this is fast.")
    assert "every app" in _last(ctl._try_status.setStringValue_)
    ctl._primary.setTitle_.assert_called_with("Start using Wisper")

    # The model-status poll must not overwrite the success message.
    ctl._try_status.reset_mock()
    env["model_ready"] = True
    ctl.tick_(None)
    ctl._try_status.setStringValue_.assert_not_called()


def test_receive_transcript_ignored_when_not_capturing(ctl):
    _shown(ctl, "welcome")
    ctl.receiveTranscript_("stray")
    assert ctl._got_transcript is False


def test_receive_transcript_ignores_empty_text(ctl):
    _shown(ctl, "try")
    ctl.receiveTranscript_("")
    assert ctl._got_transcript is False


def test_reopening_try_page_resets_practice(ctl):
    _shown(ctl, "try")
    ctl.receiveTranscript_("first go")
    ctl.backClicked_(None)
    ctl.nextClicked_(None)
    assert ctl._got_transcript is False
    ctl._transcript_box.setStringValue_.assert_called_with("")


# --------------------------------------------------------- close / polling


def test_close_without_window_is_noop(ctl):
    ctl.close_(None)


def test_close_stops_capturing(ctl):
    _shown(ctl, "try")
    ctl.close_(None)
    assert ctl.wants_transcript() is False


def test_close_hides_window_but_keeps_polling_while_missing(ctl):
    _shown(ctl)
    timer = ctl._timer
    ctl.close_(None)
    ctl._window.orderOut_.assert_called_once_with(None)
    assert ctl._timer is timer
    timer.invalidate.assert_not_called()


def test_window_close_stops_polling_once_all_granted(ctl, statuses):
    statuses.update(GRANTED)
    _shown(ctl, "try")
    timer = ctl._timer
    ctl.windowWillClose_(None)
    timer.invalidate.assert_called_once()
    assert ctl._timer is None
    assert ctl.wants_transcript() is False


def test_background_poll_stops_when_granted_while_hidden(ctl, statuses):
    _shown(ctl)
    ctl.close_(None)
    timer = ctl._timer
    ctl._window.isVisible.return_value = False
    statuses.update(GRANTED)
    ctl.tick_(None)
    timer.invalidate.assert_called_once()
    assert ctl._timer is None


def test_stop_timer_if_done_without_timer(ctl, statuses):
    statuses.update(GRANTED)
    _shown(ctl)
    ctl._timer = None
    ctl.close_(None)  # must not raise
