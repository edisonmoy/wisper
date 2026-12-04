"""Tests for the first-run setup guide window.

AppKit / Foundation / objc are stubbed by conftest.py on Linux, so every
AppKit object here is a MagicMock and we assert on the calls made to it.
"""

from unittest.mock import MagicMock, patch

import pytest

import setup_window
from setup_window import (
    _ALL_SET,
    _DRAG_OP_COPY,
    _INTRO,
    PAGES,
    _dots,
    _drag_hint_text,
    _DragTile,
    _wisper_icon,
    create_setup_window,
)

GRANTED = {"mic": "granted", "ax": "granted"}
MISSING = {"mic": "missing", "ax": "missing"}


@pytest.fixture
def statuses():
    """Mutable permission + Globe-key state read by the controller on each refresh."""
    state = dict(MISSING)
    state["fn_conflict"] = False
    with (
        patch("permissions.microphone_status", side_effect=lambda: state["mic"]),
        patch("permissions.accessibility_status", side_effect=lambda: state["ax"]),
        patch("permissions.fn_key_conflict", side_effect=lambda: state["fn_conflict"]),
    ):
        yield state


def _fresh_mock(*_a, **_kw):
    return MagicMock()


@pytest.fixture
def env():
    """Mutable app state exposed to the window through its callables."""
    return {"hotkey": "fn", "model_ready": False}


@pytest.fixture
def ctl(statuses, env):
    # Give every created view its own mock so per-view assertions are meaningful
    # (a plain MagicMock factory would return the same object every time).
    def fresh_cls():
        cls = MagicMock()
        cls.alloc.return_value.initWithFrame_.side_effect = _fresh_mock
        return cls

    with (
        patch("setup_window.NSButton") as button_cls,
        patch("setup_window.NSTextField") as text_cls,
        patch("setup_window.NSImageView", fresh_cls()),
        patch("setup_window.NSView", fresh_cls()),
        patch("setup_window._DragTile", fresh_cls()),
        patch("setup_window.NSWindow"),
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
        )
        obj._on_change_mock = on_change
        obj._on_finish_mock = on_finish
        yield obj


def _shown(ctl, page=None):
    with patch("setup_window.NSTimer") as timer_cls:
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
    assert ctl._drag_hint == []
    assert ctl._page == "welcome"
    assert ctl.wants_transcript() is False


def test_factory_defaults():
    with patch("setup_window.SetupWindowController") as cls:
        obj = create_setup_window(MagicMock())
    obj = cls.alloc.return_value.init.return_value
    assert obj._on_finish() is None
    assert obj._hotkey_label() == "fn"
    assert obj._model_ready() is True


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
    assert len(ctl._drag_hint) == 2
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


def test_show_hides_drag_hint(ctl):
    _shown(ctl)
    for view in ctl._drag_hint:
        view.setHidden_.assert_called_with(True)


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


# -------------------------------------------------------------- permissions


def test_mic_click_requests_microphone(ctl):
    with patch("permissions.request_microphone") as req:
        ctl.micClicked_(None)
    req.assert_called_once()


def test_ax_click_requests_accessibility_and_reveals_drag_hint(ctl):
    _shown(ctl)
    with patch("permissions.request_accessibility") as req:
        ctl.axClicked_(None)
    req.assert_called_once()
    for view in ctl._drag_hint:
        view.setHidden_.assert_called_with(False)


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


def test_refresh_skips_when_unchanged(ctl):
    _shown(ctl)
    ctl._on_change_mock.reset_mock()
    ctl._intro.reset_mock()
    ctl.tick_(None)
    ctl._on_change_mock.assert_not_called()
    ctl._intro.setStringValue_.assert_not_called()


def test_forced_refresh_without_change_does_not_notify(ctl):
    _shown(ctl)
    ctl._on_change_mock.reset_mock()
    _shown(ctl)
    ctl._on_change_mock.assert_not_called()


def test_refresh_all_granted(ctl, statuses):
    statuses.update(GRANTED)
    _shown(ctl, "permissions")
    ctl._intro.setStringValue_.assert_called_with(_ALL_SET)
    for row in ctl._rows.values():
        row["button"].setHidden_.assert_called_with(True)
        row["detail"].setStringValue_.assert_called_with("Enabled")


def test_refresh_missing_shows_step_buttons(ctl):
    _shown(ctl, "permissions")
    ctl._intro.setStringValue_.assert_called_with(_INTRO)
    ctl._rows["mic"]["button"].setTitle_.assert_called_with("Allow")
    ctl._rows["ax"]["button"].setTitle_.assert_called_with("Open Settings")
    ctl._rows["mic"]["button"].setHidden_.assert_called_with(False)


def test_refresh_denied_mic_points_to_settings(ctl, statuses):
    statuses["mic"] = "denied"
    _shown(ctl)
    row = ctl._rows["mic"]
    row["button"].setTitle_.assert_called_with("Open Settings")
    assert "Settings" in _last(row["detail"].setStringValue_)


def test_refresh_hides_drag_hint_once_accessibility_granted(ctl, statuses):
    _shown(ctl)
    with patch("permissions.request_accessibility"):
        ctl.axClicked_(None)
    statuses["ax"] = "granted"
    ctl.tick_(None)
    for view in ctl._drag_hint:
        view.setHidden_.assert_called_with(True)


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


# ---------------------------------------------------------------- drag tile


def test_wisper_icon_prefers_generated_icns(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "wisper.icns").write_bytes(b"x")
    with (
        patch("setup_window.REPO_DIR", tmp_path),
        patch("setup_window.NSImage") as ns_image,
    ):
        icon = _wisper_icon()
    ns_image.alloc.return_value.initWithContentsOfFile_.assert_called_once_with(
        str(tmp_path / "assets" / "wisper.icns")
    )
    assert icon is ns_image.alloc.return_value.initWithContentsOfFile_.return_value


def test_wisper_icon_falls_back_to_binary_icon(tmp_path):
    with (
        patch("setup_window.REPO_DIR", tmp_path),
        patch("setup_window.NSWorkspace") as ws,
        patch("permissions.responsible_binary", return_value="/bin/python3.11"),
    ):
        icon = _wisper_icon()
    ws.sharedWorkspace.return_value.iconForFile_.assert_called_once_with("/bin/python3.11")
    assert icon is ws.sharedWorkspace.return_value.iconForFile_.return_value


def test_drag_tile_drags_responsible_binary_file_url():
    tile = _DragTile.__new__(_DragTile)
    tile._icon = MagicMock()
    tile.bounds = MagicMock()
    tile.beginDraggingSessionWithItems_event_source_ = MagicMock()
    event = MagicMock()
    with (
        patch("setup_window.NSDraggingItem") as drag_item,
        patch("setup_window.NSURL") as ns_url,
        patch("permissions.responsible_binary", return_value="/bin/python3.11"),
    ):
        tile.mouseDown_(event)
    ns_url.fileURLWithPath_.assert_called_once_with("/bin/python3.11")
    item = drag_item.alloc.return_value.initWithPasteboardWriter_.return_value
    item.setDraggingFrame_contents_.assert_called_once_with(tile.bounds.return_value, tile._icon)
    tile.beginDraggingSessionWithItems_event_source_.assert_called_once_with([item], event, tile)


def test_drag_tile_offers_copy_operation():
    tile = _DragTile.__new__(_DragTile)
    assert tile.draggingSession_sourceOperationMaskForDraggingContext_(None, 0) == _DRAG_OP_COPY


def test_drag_hint_text_for_wisper_bundle():
    assert _drag_hint_text("Wisper") == "Turn on Wisper. Not listed? Drag this in:"


def test_drag_hint_text_explains_interpreter_name():
    assert "python3.11 (that's Wisper)" in _drag_hint_text("python3.11")
