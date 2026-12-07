"""Comprehensive tests for WisperApp and supporting classes.

AppKit / Foundation / objc / rumps / setproctitle are stubbed by conftest.py
on Linux, allowing the full app module to be imported and exercised without a
real macOS display or hardware keyboard.
"""

import sys
import threading
import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

import app as app_mod
import config as config_module
import permissions
from app import (
    _CLEANUP_LABELS,
    _HOTKEY_PRESETS,
    VERSION,
    HotkeyPreset,
    UpdateManager,
    WisperApp,
    _checked_title,
    _clear_menu,
    _get_input_devices,
    _make_menubar_image,
)
from config import Config

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_app_dir(tmp_path, monkeypatch):
    """Redirect APP_DIR to a temp directory so tests don't touch ~/.wisper.

    Also redirects config.py's own APP_DIR/CONFIG_FILE globals — Config.load()/
    save() read those directly, not app.APP_DIR, so both must be patched or
    WisperApp() would read and overwrite the real ~/.wisper/config.json.
    """
    monkeypatch.setattr(app_mod, "APP_DIR", tmp_path)
    monkeypatch.setattr(config_module, "APP_DIR", tmp_path)
    monkeypatch.setattr(config_module, "CONFIG_FILE", tmp_path / "config.json")
    return tmp_path


@pytest.fixture
def wa(tmp_app_dir):
    """WisperApp instance with all macOS side-effects suppressed.

    Patches applied for the lifetime of each test:
    - create_recording_overlay → MagicMock (no real NSPanel)
    - Transcriber.preload → no-op (no model download threads)
    - threading.Timer → MagicMock (no background threads at startup)
    - rumps.quit_application → MagicMock (would terminate the process on macOS)
    - rumps.notification → MagicMock (would show OS dialogs on macOS)
    - app.AppKit → MagicMock (real NSPasteboard is not patchable on macOS)
    - create_setup_window → MagicMock (no real NSWindow)
    - live all_granted() / accessibility_status → granted (no real TCC lookups)
    - _send_cmd_v → True (no synthetic keystrokes)
    """
    setup_window = MagicMock()
    setup_window.wants_transcript.return_value = False
    with (
        patch.object(app_mod, "create_setup_window", return_value=setup_window),
        # Live check → granted; an explicit status dict is evaluated for real.
        patch.object(
            app_mod,
            "all_granted",
            side_effect=lambda statuses=None: statuses is None or permissions.all_granted(statuses),
        ),
        patch.object(app_mod, "accessibility_status", return_value="granted"),
        patch.object(app_mod, "_send_cmd_v", return_value=True),
        patch.object(app_mod, "create_recording_overlay", return_value=MagicMock()),
    ):
        with patch.object(app_mod.Transcriber, "preload"):
            with patch("app.threading.Timer", return_value=MagicMock()):
                with (
                    patch.object(app_mod.rumps, "quit_application") as _mock_quit,
                    patch.object(app_mod.rumps, "notification") as _mock_notif,
                    patch("app.AppKit") as _mock_appkit,
                ):
                    instance = WisperApp()
                    instance._mock_quit = _mock_quit
                    instance._mock_notification = _mock_notif
                    instance._mock_appkit = _mock_appkit
                    yield instance


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def test_make_menubar_image_returns_something():
    """_make_menubar_image must not raise with mocked AppKit."""
    result = _make_menubar_image()
    assert result is not None


def test_version_constant_is_string():
    assert isinstance(VERSION, str)
    assert len(VERSION) > 0


def test_checked_title_checked():
    assert _checked_title("fn", True) == "✓ fn"


def test_checked_title_unchecked():
    assert _checked_title("fn", False) == "   fn"


def test_clear_menu_removes_all_keys(wa):
    wa.history_menu["_test"] = app_mod.rumps.MenuItem("Test")
    _clear_menu(wa.history_menu)
    assert list(wa.history_menu.keys()) == []


def test_cleanup_labels_covers_all_modes():
    from config import CLEANUP_MODES

    assert set(_CLEANUP_LABELS.keys()) == set(CLEANUP_MODES)


def test_hotkey_preset_is_named_tuple():
    p = _HOTKEY_PRESETS[0]
    assert isinstance(p, HotkeyPreset)
    assert hasattr(p, "label") and hasattr(p, "vk") and hasattr(p, "key_name")


# ---------------------------------------------------------------------------
# WisperApp initialisation
# ---------------------------------------------------------------------------


def test_init_creates_recorder(wa):
    assert wa.recorder is not None


def test_init_creates_transcriber(wa):
    assert wa.transcriber is not None


def test_init_creates_db(wa):
    assert wa.db is not None


def test_init_update_state_is_none(wa):
    assert wa._update_state is None


def test_init_sets_nsapp_configured_false(wa):
    assert wa._nsapp_configured is False


# ---------------------------------------------------------------------------
# _update_state property (thread-safe)
# ---------------------------------------------------------------------------


def test_update_state_setter_and_getter(wa):
    wa._update_state = "checking"
    assert wa._update_state == "checking"


def test_update_state_setter_from_thread(wa):
    results = []

    def _set():
        wa._update_state = 42
        results.append(wa._update_state)

    t = threading.Thread(target=_set)
    t.start()
    t.join(timeout=2)
    assert results == [42]


# ---------------------------------------------------------------------------
# Menu building
# ---------------------------------------------------------------------------


def test_build_menu_creates_status_item(wa):
    assert wa.status_item is not None
    assert wa._hotkey_label() in wa.status_item.title


def test_build_menu_creates_history_menu(wa):
    assert wa.history_menu is not None


def test_build_menu_creates_model_items_for_all_models(wa):
    from config import MODELS

    assert set(wa.model_items.keys()) == set(MODELS)


def test_build_menu_creates_cleanup_items_for_all_modes(wa):
    from config import CLEANUP_MODES

    assert set(wa.cleanup_items.keys()) == set(CLEANUP_MODES)


def test_build_menu_has_update_item(wa):
    assert wa.update_item is not None


def test_version_constant_present_in_app_module():
    """VERSION is accessible and non-empty (menu item is built from it in _build_menu)."""
    assert VERSION and VERSION[0].isdigit()


# ---------------------------------------------------------------------------
# Checkmarks
# ---------------------------------------------------------------------------


def test_sync_model_checkmarks_marks_current_model(wa):
    from config import MODELS

    wa.config.model = MODELS[0]
    wa._sync_model_checkmarks()
    assert wa.model_items[MODELS[0]].title.startswith("✓")
    for m in MODELS[1:]:
        assert not wa.model_items[m].title.startswith("✓")


def test_sync_cleanup_checkmarks_marks_current_mode(wa):
    wa.config.cleanup_mode = "regex"
    wa._sync_cleanup_checkmarks()
    assert wa.cleanup_items["regex"].title.startswith("✓")
    assert not wa.cleanup_items["none"].title.startswith("✓")
    assert not wa.cleanup_items["ai"].title.startswith("✓")


def test_set_cleanup_updates_mode_and_saves(wa):
    wa._set_cleanup("none")
    assert wa.config.cleanup_mode == "none"
    assert wa.cleanup_items["none"].title.startswith("✓")


# ---------------------------------------------------------------------------
# _configure_nsapp
# ---------------------------------------------------------------------------


def test_configure_nsapp_calls_set_image_when_button_present(wa):
    btn = MagicMock()
    wa._nsapp = MagicMock()
    wa._nsapp.nsstatusitem.button.return_value = btn
    wa._nsapp.nsstatusitem.menu.return_value = None
    wa._configure_nsapp()
    btn.setImage_.assert_called_once()
    btn.setTitle_.assert_called_once_with("")


def test_configure_nsapp_returns_true_when_button_present(wa):
    wa._nsapp = MagicMock()
    wa._nsapp.nsstatusitem.button.return_value = MagicMock()
    assert wa._configure_nsapp() is True


def test_configure_nsapp_skips_image_when_no_button(wa):
    wa._nsapp = MagicMock()
    wa._nsapp.nsstatusitem.button.return_value = None
    wa._configure_nsapp()  # must not raise


def test_configure_nsapp_returns_false_when_no_button(wa):
    wa._nsapp = MagicMock()
    wa._nsapp.nsstatusitem.button.return_value = None
    assert wa._configure_nsapp() is False


# ---------------------------------------------------------------------------
# _ui_tick
# ---------------------------------------------------------------------------


def test_ui_tick_calls_configure_nsapp_on_first_tick(wa):
    wa._nsapp_configured = False
    with patch.object(wa, "_configure_nsapp", return_value=True) as mock_cfg:
        with patch.object(wa, "_watchdog"):
            wa._ui_tick(None)
    mock_cfg.assert_called_once()
    assert wa._nsapp_configured is True


def test_ui_tick_does_not_reconfigure_after_first_tick(wa):
    wa._nsapp_configured = True
    with patch.object(wa, "_configure_nsapp") as mock_cfg:
        with patch.object(wa, "_watchdog"):
            wa._ui_tick(None)
    mock_cfg.assert_not_called()


def test_ui_tick_retries_configure_nsapp_when_button_not_yet_ready(wa):
    """If the status item button isn't ready on the first tick, later ticks retry
    instead of permanently leaving the menu bar icon blank."""
    wa._nsapp_configured = False
    with patch.object(wa, "_configure_nsapp", return_value=False) as mock_cfg:
        with patch.object(wa, "_watchdog"):
            wa._ui_tick(None)
    assert wa._nsapp_configured is False
    mock_cfg.assert_called_once()

    with patch.object(wa, "_configure_nsapp", return_value=True) as mock_cfg2:
        with patch.object(wa, "_watchdog"):
            wa._ui_tick(None)
    assert wa._nsapp_configured is True
    mock_cfg2.assert_called_once()


def test_ui_tick_quits_when_restarting(wa):
    wa._update_state = "restarting"
    wa._nsapp_configured = True
    wa._ui_tick(None)
    wa._mock_quit.assert_called()


def test_ui_tick_refreshes_history_when_flagged(wa):
    wa._nsapp_configured = True
    wa._update_state = None
    wa._needs_history_refresh = True
    with patch.object(wa, "_refresh_history") as mock_refresh:
        with patch.object(wa, "_watchdog"):
            wa._ui_tick(None)
    mock_refresh.assert_called_once()
    assert wa._needs_history_refresh is False


def _pending(change_count=7, due_at=0.0, items=None):
    return app_mod.PendingRestore(items or [{"text/plain": b"hello"}], change_count, due_at)


def _tick(wa):
    wa._nsapp_configured = True
    wa._update_state = None
    with patch.object(wa, "_watchdog"):
        wa._ui_tick(None)


def test_ui_tick_restores_clipboard_once_due(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.changeCount.return_value = 7
    wa._pending_restore = _pending()
    with patch.object(wa, "_restore_clipboard") as mock_restore:
        _tick(wa)
    mock_restore.assert_called_once_with([{"text/plain": b"hello"}])
    assert wa._pending_restore is None


def test_ui_tick_waits_until_paste_has_landed(wa):
    """Restoring before the target app reads the clipboard pastes the old contents."""
    wa._pending_restore = _pending(due_at=time.monotonic() + 60)
    with patch.object(wa, "_restore_clipboard") as mock_restore:
        _tick(wa)
    mock_restore.assert_not_called()
    assert wa._pending_restore is not None


def test_ui_tick_skips_restore_while_paste_in_progress(wa):
    wa._pending_restore = _pending()
    with wa._paste_lock:
        with patch.object(wa, "_restore_clipboard") as mock_restore:
            _tick(wa)
    mock_restore.assert_not_called()
    assert wa._pending_restore is not None


def test_ui_tick_skips_restore_replaced_by_newer_paste(wa):
    """A paste that finished between the check and taking the lock wins."""
    newer = _pending(change_count=8)
    wa._pending_restore = _pending()

    class _SwapLock:
        def acquire(self, blocking=True):
            wa._pending_restore = newer
            return True

        def release(self):
            pass

    wa._paste_lock = _SwapLock()
    with patch.object(wa, "_restore_clipboard") as mock_restore:
        _tick(wa)
    mock_restore.assert_not_called()
    assert wa._pending_restore is newer


def test_ui_tick_does_not_clobber_clipboard_changed_after_paste(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.changeCount.return_value = 9
    wa._pending_restore = _pending(change_count=7)
    with patch.object(wa, "_restore_clipboard") as mock_restore:
        _tick(wa)
    mock_restore.assert_not_called()
    assert wa._pending_restore is None


# ---------------------------------------------------------------------------
# _restore_clipboard
# ---------------------------------------------------------------------------


def test_restore_clipboard_calls_write_objects(wa):
    items = [{"public.utf8-plain-text": b"hello"}]
    mock_pb = MagicMock()
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value = mock_pb
    wa._restore_clipboard(items)
    mock_pb.writeObjects_.assert_called_once()


def test_restore_clipboard_empty_items_no_write(wa):
    """Empty saved_items list: clearContents is called but writeObjects_ is not."""
    mock_pb = MagicMock()
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value = mock_pb
    wa._restore_clipboard([])
    mock_pb.writeObjects_.assert_not_called()


def test_restore_clipboard_exception_triggers_notification(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.side_effect = RuntimeError("boom")
    wa._restore_clipboard([{"x": b"y"}])
    wa._mock_notification.assert_called()
    wa._mock_appkit.NSPasteboard.generalPasteboard.side_effect = None


# ---------------------------------------------------------------------------
# _watchdog
# ---------------------------------------------------------------------------


def test_watchdog_no_action_when_states_match(wa):
    wa.recorder._recording = False
    wa.hotkey._recording = False
    wa._mismatch_ticks = 0
    with patch.object(wa, "_emergency_reset") as mock_reset:
        wa._watchdog()
    mock_reset.assert_not_called()
    assert wa._mismatch_ticks == 0


def test_watchdog_increments_mismatch_ticks_on_divergence(wa):
    wa.recorder._recording = True
    wa.hotkey._recording = False
    wa._mismatch_ticks = 0
    with patch.object(wa, "_emergency_reset"):
        wa._watchdog()
    assert wa._mismatch_ticks == 1


def test_watchdog_triggers_emergency_reset_after_grace_ticks(wa):
    wa.recorder._recording = True
    wa.hotkey._recording = False
    wa._mismatch_ticks = wa._MISMATCH_GRACE
    with patch.object(wa, "_emergency_reset") as mock_reset:
        wa._watchdog()
    mock_reset.assert_called_once()


def test_watchdog_resets_mismatch_ticks_when_aligned(wa):
    wa.recorder._recording = False
    wa.hotkey._recording = False
    wa._mismatch_ticks = 2
    with patch.object(wa, "_emergency_reset"):
        wa._watchdog()
    assert wa._mismatch_ticks == 0


def test_watchdog_emergency_reset_on_max_duration(wa):
    wa.recorder._recording = True
    wa.hotkey._recording = True
    wa._recording_started_at = time.monotonic() - (wa._MAX_RECORDING_S + 1)
    with patch.object(wa, "_emergency_reset") as mock_reset:
        wa._watchdog()
    mock_reset.assert_called_once()


def test_watchdog_no_reset_within_max_duration(wa):
    wa.recorder._recording = True
    wa.hotkey._recording = True
    wa._recording_started_at = time.monotonic() - 10
    with patch.object(wa, "_emergency_reset") as mock_reset:
        wa._watchdog()
    mock_reset.assert_not_called()


def test_watchdog_no_reset_when_recording_started_at_is_none(wa):
    wa.recorder._recording = True
    wa.hotkey._recording = True
    wa._recording_started_at = None
    with patch.object(wa, "_emergency_reset") as mock_reset:
        wa._watchdog()
    mock_reset.assert_not_called()


# ---------------------------------------------------------------------------
# _emergency_reset
# ---------------------------------------------------------------------------


def test_emergency_reset_stops_recorder(wa):
    with patch.object(wa.recorder, "stop") as mock_stop:
        wa._emergency_reset("test")
    mock_stop.assert_called_once()


def test_emergency_reset_forces_hotkey_reset(wa):
    with patch.object(wa.hotkey, "force_reset") as mock_fr:
        wa._emergency_reset()
    mock_fr.assert_called_once()


def test_emergency_reset_clears_state_flags(wa):
    wa._recording_started_at = 123.0
    wa._mismatch_ticks = 5
    wa._emergency_reset()
    assert wa._recording_started_at is None
    assert wa._mismatch_ticks == 0


def test_emergency_reset_updates_status_title(wa):
    wa._emergency_reset()
    assert wa.status_item.title == wa._idle_title()


def test_emergency_reset_hides_overlay(wa):
    wa._emergency_reset()
    wa.overlay.performSelectorOnMainThread_withObject_waitUntilDone_.assert_called()


# ---------------------------------------------------------------------------
# _sync_update_item
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "state,expected_title",
    [
        (None, "Check for Updates"),
        ("checking", "Checking for updates…"),
        (0, "Up to date ✓"),
        (3, "Update Available — Install"),
        ("installing", "Installing update…"),
        ("restarting", "Restarting…"),
        ("error", "Update check failed — retry"),
    ],
)
def test_sync_update_item_titles(wa, state, expected_title):
    wa._update_state = state
    wa._sync_update_item()
    assert wa.update_item.title == expected_title


# ---------------------------------------------------------------------------
# _refresh_history
# ---------------------------------------------------------------------------


def test_refresh_history_empty_shows_placeholder(wa):
    wa._refresh_history()
    assert "_empty" in wa.history_menu


def test_refresh_history_populated_shows_items(wa, tmp_app_dir):
    wa.db.add("hello world", audio_ms=1000, model="base.en", latency_ms=800)
    wa._refresh_history()
    assert "_empty" not in wa.history_menu
    assert "_clear" in wa.history_menu


def test_refresh_history_long_text_truncated(wa):
    long_text = "a" * 100
    wa.db.add(long_text, audio_ms=1000, model="base.en", latency_ms=800)
    wa._refresh_history()
    keys = wa.history_menu.keys()
    labels = [wa.history_menu[k].title for k in keys if k not in ("_clear",)]
    assert any("…" in lbl for lbl in labels)


def test_refresh_history_clears_old_items(wa):
    wa.db.add("item one", audio_ms=500, model="base.en", latency_ms=400)
    wa._refresh_history()
    wa.db.clear()
    wa._refresh_history()
    assert "_empty" in wa.history_menu


# ---------------------------------------------------------------------------
# _check_permissions
# ---------------------------------------------------------------------------


def test_check_permissions_silent_when_onboarded_and_granted(wa):
    wa.config.onboarded = True
    wa._show_setup_pending = None
    with patch.object(app_mod, "all_granted", return_value=True):
        wa._check_permissions()
    assert wa._show_setup_pending is None
    assert wa._hotkey_label() in wa.status_item.title


def test_check_permissions_first_run_queues_welcome(wa):
    wa.config.onboarded = False
    wa._show_setup_pending = None
    with patch.object(app_mod, "all_granted", return_value=True):
        wa._check_permissions()
    assert wa._show_setup_pending == "welcome"
    assert wa.config.onboarded is False


def test_check_permissions_first_run_missing_permissions_still_starts_at_welcome(wa):
    wa.config.onboarded = False
    with patch.object(app_mod, "all_granted", return_value=False):
        wa._check_permissions()
    assert wa._show_setup_pending == "welcome"
    assert wa.status_item.title.startswith("⚠")


def test_check_permissions_existing_user_skips_welcome(wa, tmp_app_dir):
    wa.config.onboarded = None
    wa._show_setup_pending = None
    wa.db.add("earlier dictation", audio_ms=500, model="base.en", latency_ms=100)
    with patch.object(app_mod, "all_granted", return_value=True):
        wa._check_permissions()
    assert wa._show_setup_pending is None
    assert wa.config.onboarded is True
    assert Config.load().onboarded is True


def test_check_permissions_explicit_reset_replays_guide_for_existing_user(wa):
    wa.config.onboarded = False  # as written by reset_setup.sh
    wa._show_setup_pending = None
    wa.db.add("earlier dictation", audio_ms=500, model="base.en", latency_ms=100)
    with patch.object(app_mod, "all_granted", return_value=True):
        wa._check_permissions()
    assert wa._show_setup_pending == "welcome"


def test_check_permissions_warns_and_queues_permissions_when_missing(wa):
    wa.config.onboarded = True
    wa._show_setup_pending = None
    with patch.object(app_mod, "all_granted", return_value=False):
        wa._check_permissions()
    assert wa._show_setup_pending == "permissions"
    assert wa.status_item.title.startswith("⚠")
    wa.status_item.callback(wa.status_item)
    wa.setup_window.showPage_.assert_called_once_with("permissions")


def test_ui_tick_opens_pending_setup_page_once(wa):
    wa._show_setup_pending = "welcome"
    wa._ui_tick(None)
    wa._ui_tick(None)
    wa.setup_window.showPage_.assert_called_once_with("welcome")
    assert wa._show_setup_pending is None


def test_permissions_menu_item_opens_permissions_page(wa):
    item = next(i for i in wa.menu if getattr(i, "title", None) == "Permissions…")
    item.callback(item)
    wa.setup_window.showPage_.assert_called_once_with("permissions")


def test_setup_guide_menu_item_opens_welcome_page(wa):
    item = next(i for i in wa.menu if getattr(i, "title", None) == "Setup Guide…")
    item.callback(item)
    wa.setup_window.showPage_.assert_called_once_with("welcome")


def test_setup_finished_marks_onboarded(wa, tmp_app_dir):
    wa._on_setup_finished()
    assert wa.config.onboarded is True
    assert Config.load().onboarded is True


def test_setup_window_wired_to_app_state():
    """create_setup_window receives callables that read live app state."""
    captured = {}

    def fake_create(on_change, **kwargs):
        captured.update(kwargs, on_change=on_change)
        m = MagicMock()
        m.wants_transcript.return_value = False
        return m

    with (
        patch.object(app_mod, "create_setup_window", side_effect=fake_create),
        patch.object(app_mod, "all_granted", return_value=True),
        patch.object(app_mod, "accessibility_status", return_value="granted"),
        patch.object(app_mod, "create_recording_overlay", return_value=MagicMock()),
        patch.object(app_mod.Transcriber, "preload"),
        patch("app.threading.Timer", return_value=MagicMock()),
    ):
        instance = WisperApp()
    assert captured["hotkey_label"]() == instance._hotkey_label()
    assert captured["model_ready"]() is False
    instance.transcriber._model = MagicMock()
    assert captured["model_ready"]() is True
    assert captured["mic_device"]() is None
    instance.config.mic_name = "USB Mic"
    assert captured["mic_device"]() == "USB Mic"


def test_permissions_changed_restarts_hotkey_when_accessibility_turns_on(wa):
    wa._ax_granted = False
    with patch.object(wa, "_setup_hotkey") as mock_setup:
        wa._on_permissions_changed({"mic": "granted", "ax": "granted"})
        wa._on_permissions_changed({"mic": "granted", "ax": "granted"})
    mock_setup.assert_called_once()
    assert wa._ax_granted is True


def test_permissions_changed_all_granted_restores_idle_status(wa):
    wa._show_permission_warning()
    wa._on_permissions_changed({"mic": "granted", "ax": "granted"})
    assert wa.status_item.title == wa._idle_title()
    assert wa.status_item.callback is None


def test_permissions_changed_missing_keeps_warning(wa):
    with patch.object(wa, "_setup_hotkey") as mock_setup:
        wa._on_permissions_changed({"mic": "missing", "ax": "missing"})
    mock_setup.assert_not_called()
    assert wa._ax_granted is False
    assert wa.status_item.title.startswith("⚠")


# ---------------------------------------------------------------------------
# _on_fn_down / _on_fn_up
# ---------------------------------------------------------------------------


def test_on_fn_down_starts_recording(wa):
    with patch.object(wa.recorder, "start") as mock_start:
        wa._on_fn_down()
    mock_start.assert_called_once()


def test_on_fn_down_sets_status_title(wa):
    with patch.object(wa.recorder, "start"):
        wa._on_fn_down()
    assert "Recording" in wa.status_item.title


def test_on_fn_down_records_start_time(wa):
    with patch.object(wa.recorder, "start"):
        wa._on_fn_down()
    assert wa._recording_started_at is not None


def test_on_fn_down_shows_overlay(wa):
    with patch.object(wa.recorder, "start"):
        wa._on_fn_down()
    wa.overlay.performSelectorOnMainThread_withObject_waitUntilDone_.assert_called()


def test_on_fn_down_notifies_and_reraises_on_error(wa):
    with patch.object(wa.recorder, "start", side_effect=RuntimeError("mic fail")):
        with pytest.raises(RuntimeError):
            wa._on_fn_down()
    wa._mock_notification.assert_called()


def test_on_fn_up_with_short_audio_skips_transcription(wa):
    wa.recorder._recording = False
    with patch.object(wa.recorder, "duration_ms", return_value=100):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(100)):
            with patch.object(wa.transcriber, "transcribe") as mock_tx:
                wa._on_fn_up()
    mock_tx.assert_not_called()


def test_on_fn_up_with_none_audio_skips_transcription(wa):
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=None):
            with patch.object(wa.transcriber, "transcribe") as mock_tx:
                wa._on_fn_up()
    mock_tx.assert_not_called()


def test_on_fn_up_transcription_failure_shows_notification(wa):
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(16000)):
            with patch.object(wa.transcriber, "transcribe", side_effect=RuntimeError("GPU OOM")):
                wa._on_fn_up()
    wa._mock_notification.assert_called()
    assert wa.status_item.title == wa._idle_title()


def test_on_fn_up_empty_text_skips_paste(wa):
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(16000)):
            with patch.object(wa.transcriber, "transcribe", return_value=""):
                with patch.object(wa, "_paste") as mock_paste:
                    wa._on_fn_up()
    mock_paste.assert_not_called()


def test_on_fn_up_successful_transcription_pastes_and_saves(wa):
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(16000)):
            with patch.object(wa.transcriber, "transcribe", return_value="hello"):
                with patch.object(wa.postprocessor, "clean", return_value="hello"):
                    with patch.object(wa, "_paste") as mock_paste:
                        with patch.object(wa.db, "add") as mock_add:
                            wa._on_fn_up()
    mock_paste.assert_called_once_with("hello")
    mock_add.assert_called_once()
    assert wa._needs_history_refresh is True


def test_on_fn_up_during_setup_practice_shows_text_in_guide_instead_of_pasting(wa):
    wa.setup_window.wants_transcript.return_value = True
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(16000)):
            with patch.object(wa.transcriber, "transcribe", return_value="hello"):
                with patch.object(wa.postprocessor, "clean", return_value="Hello."):
                    with patch.object(wa, "_paste") as mock_paste:
                        with patch.object(wa.db, "add") as mock_add:
                            wa._on_fn_up()
    mock_paste.assert_not_called()
    mock_add.assert_not_called()
    wa.setup_window.performSelectorOnMainThread_withObject_waitUntilDone_.assert_called_once_with(
        "receiveTranscript:", "Hello.", False
    )


def test_on_fn_up_resets_recording_started_at(wa):
    wa._recording_started_at = 999.0
    with patch.object(wa.recorder, "duration_ms", return_value=100):
        with patch.object(wa.recorder, "stop", return_value=None):
            wa._on_fn_up()
    assert wa._recording_started_at is None


# ---------------------------------------------------------------------------
# _paste
# ---------------------------------------------------------------------------


def test_paste_calls_pbcopy(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.pasteboardItems.return_value = []
    with patch("app.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        wa._paste("hello")
    calls = [c[0][0] for c in mock_run.call_args_list]
    assert any(c[0] == "pbcopy" for c in calls)


def test_paste_releases_lock_after_completion(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.pasteboardItems.return_value = []
    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("test")
    assert not wa._paste_lock.locked()


def test_paste_schedules_restore_after_delay_with_own_change_count(wa):
    pb = wa._mock_appkit.NSPasteboard.generalPasteboard.return_value
    pb.pasteboardItems.return_value = []
    pb.changeCount.return_value = 42
    before = time.monotonic()
    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("test")
    assert wa._pending_restore.change_count == 42
    assert wa._pending_restore.due_at >= before + app_mod.CLIPBOARD_RESTORE_DELAY_S


def test_back_to_back_pastes_keep_users_original_clipboard(wa):
    """Second dictation before the first restore ran: the clipboard still holds
    dictation #1. It must not be saved as "the user's clipboard", or it gets
    restored and pasted again later."""
    pb = wa._mock_appkit.NSPasteboard.generalPasteboard.return_value
    pb.changeCount.return_value = 7
    wa._pending_restore = _pending(change_count=7, items=[{"t": b"user's own"}])
    pb.pasteboardItems.return_value = [MagicMock()]  # would be dictation #1
    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("dictation 2")
    assert wa._pending_restore.items == [{"t": b"user's own"}]
    pb.pasteboardItems.assert_not_called()


def test_paste_resnapshots_if_user_copied_since_previous_paste(wa):
    pb = wa._mock_appkit.NSPasteboard.generalPasteboard.return_value
    pb.changeCount.return_value = 9
    wa._pending_restore = _pending(change_count=7, items=[{"t": b"stale"}])
    item = MagicMock()
    item.types.return_value = ["t"]
    item.dataForType_.return_value = b"freshly copied"
    pb.pasteboardItems.return_value = [item]
    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("dictation 2")
    assert wa._pending_restore.items == [{"t": b"freshly copied"}]


def test_concurrent_pastes_do_not_interleave(wa):
    """Two transcriptions finishing together must each paste their own text."""
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.pasteboardItems.return_value = []
    clipboard = {"text": ""}
    pasted = []
    first_copied = threading.Event()

    def fake_run(cmd, input=None, check=False):
        clipboard["text"] = input.decode()
        if input == b"A":
            first_copied.set()
            time.sleep(0.05)  # give B every chance to slip in here
        return MagicMock(returncode=0)

    def fake_cmd_v():
        pasted.append(clipboard["text"])
        return True

    with patch("app.subprocess.run", side_effect=fake_run):
        with patch("app._send_cmd_v", side_effect=fake_cmd_v):
            t = threading.Thread(target=wa._paste, args=("A",))
            t.start()
            first_copied.wait(1)
            wa._paste("B")
            t.join()
    assert pasted == ["A", "B"]


def test_paste_sets_pending_restore(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.pasteboardItems.return_value = []
    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("test")
    assert wa._pending_restore is not None


def test_paste_snapshots_nonempty_clipboard_items(wa):
    """_paste captures clipboard item data into _pending_restore."""
    mock_item = MagicMock()
    mock_item.types.return_value = ["public.utf8-plain-text"]
    mock_item.dataForType_.return_value = b"previous text"

    mock_pb = wa._mock_appkit.NSPasteboard.generalPasteboard.return_value
    mock_pb.pasteboardItems.return_value = [mock_item]

    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("new text")

    assert wa._pending_restore.items == [{"public.utf8-plain-text": b"previous text"}]


def test_paste_skips_types_with_no_data(wa):
    """_paste omits clipboard types whose dataForType_ returns falsy."""
    mock_item = MagicMock()
    mock_item.types.return_value = ["public.utf8-plain-text", "public.html"]

    def _data(t):
        return b"text" if t == "public.utf8-plain-text" else None

    mock_item.dataForType_.side_effect = _data

    mock_pb = wa._mock_appkit.NSPasteboard.generalPasteboard.return_value
    mock_pb.pasteboardItems.return_value = [mock_item]

    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("new text")

    assert wa._pending_restore.items == [{"public.utf8-plain-text": b"text"}]


def test_paste_skips_items_where_all_types_have_no_data(wa):
    """_paste skips entire clipboard items when all types have falsy data."""
    mock_item = MagicMock()
    mock_item.types.return_value = ["public.pdf"]
    mock_item.dataForType_.return_value = None

    mock_pb = wa._mock_appkit.NSPasteboard.generalPasteboard.return_value
    mock_pb.pasteboardItems.return_value = [mock_item]

    with patch("app.subprocess.run", return_value=MagicMock(returncode=0)):
        wa._paste("new text")

    assert wa._pending_restore.items == []


# ---------------------------------------------------------------------------
# _recopy
# ---------------------------------------------------------------------------


def test_recopy_calls_pbcopy_with_text(wa):
    with patch("app.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        wa._recopy("copied text")
    mock_run.assert_called_once()
    assert mock_run.call_args[0][0] == ["pbcopy"]
    assert mock_run.call_args[1]["input"] == b"copied text"


# ---------------------------------------------------------------------------
# _set_model / _clear_history
# ---------------------------------------------------------------------------


def test_set_model_updates_config(wa):
    from config import MODELS

    new_model = MODELS[-1]
    with patch.object(wa.transcriber, "set_model"):
        wa._set_model(new_model)
    assert wa.config.model == new_model


def test_set_model_reloads_transcriber(wa):
    from config import MODELS

    with patch.object(wa.transcriber, "set_model") as mock_sm:
        wa._set_model(MODELS[0])
    mock_sm.assert_called_once_with(MODELS[0])


def test_set_model_updates_checkmarks(wa):
    from config import MODELS

    with patch.object(wa.transcriber, "set_model"):
        wa._set_model(MODELS[0])
    assert wa.model_items[MODELS[0]].title.startswith("✓")


def test_clear_history_sets_refresh_flag(wa):
    wa._needs_history_refresh = False
    wa._clear_history(None)
    assert wa._needs_history_refresh is True


def test_clear_history_empties_db(wa):
    wa.db.add("text", audio_ms=1000, model="base.en", latency_ms=800)
    wa._clear_history(None)
    assert wa.db.get_recent(10) == []


# ---------------------------------------------------------------------------
# Update flow
# ---------------------------------------------------------------------------


def test_update_action_starts_check_when_state_is_none(wa):
    wa._update_state = None
    with patch("app.threading.Timer", return_value=MagicMock()):
        with patch("app.threading.Thread") as mock_thread:
            wa._update_action(None)
    assert wa._update_state == "checking"
    mock_thread.assert_called()


def test_update_action_starts_check_when_state_is_zero(wa):
    wa._update_state = 0
    with patch("app.threading.Timer", return_value=MagicMock()):
        with patch("app.threading.Thread"):
            wa._update_action(None)
    assert wa._update_state == "checking"


def test_update_action_starts_check_when_state_is_error(wa):
    wa._update_state = "error"
    with patch("app.threading.Timer", return_value=MagicMock()):
        with patch("app.threading.Thread"):
            wa._update_action(None)
    assert wa._update_state == "checking"


def test_update_action_starts_install_when_updates_available(wa):
    wa._update_state = 3
    with patch("app.threading.Thread") as mock_thread:
        wa._update_action(None)
    assert wa._update_state == "installing"
    mock_thread.assert_called()


def test_update_action_noop_when_checking(wa):
    wa._update_state = "checking"
    with patch("app.threading.Thread") as mock_thread:
        wa._update_action(None)
    mock_thread.assert_not_called()


def test_update_action_noop_when_installing(wa):
    wa._update_state = "installing"
    with patch("app.threading.Thread") as mock_thread:
        wa._update_action(None)
    mock_thread.assert_not_called()


def test_unblock_menu_is_noop(wa):
    wa._unblock_menu()  # must not raise


def test_run_update_check_auto_installs_when_updates_available(wa):
    with patch("app.check_for_updates", return_value=5):
        with patch.object(wa, "_run_install") as mock_install:
            wa._run_update_check()
    assert wa._update_state == "installing"
    mock_install.assert_called_once()


def test_run_update_check_sets_error_on_failure(wa):
    with patch("app.check_for_updates", return_value=-1):
        wa._run_update_check()
    assert wa._update_state == "error"


def test_run_update_check_zero_schedules_reset_timer(wa):
    with patch("app.check_for_updates", return_value=0):
        with patch("app.threading.Timer", return_value=MagicMock()) as mock_timer:
            wa._run_update_check()
    mock_timer.assert_called()


def test_run_update_check_nonzero_does_not_schedule_reset(wa):
    with patch("app.check_for_updates", return_value=2):
        with patch("app.threading.Timer", return_value=MagicMock()) as mock_timer:
            with patch.object(wa, "_run_install"):
                wa._run_update_check()
    mock_timer.assert_not_called()


def test_reset_update_state_clears_zero(wa):
    wa._update_state = 0
    wa._reset_update_state()
    assert wa._update_state is None


def test_reset_update_state_noop_when_not_zero(wa):
    wa._update_state = 5
    wa._reset_update_state()
    assert wa._update_state == 5


def test_run_install_sets_error_on_failure(wa):
    with patch("app.install_update", return_value=False):
        wa._run_install()
    assert wa._update_state == "error"


def test_run_install_success_launchctl_succeeds(wa):
    r = MagicMock()
    r.returncode = 0
    with patch("app.install_update", return_value=True):
        with patch.object(wa.hotkey, "stop"):
            with patch("app.subprocess.run", return_value=r):
                wa._run_install()
    assert wa._update_state == "restarting"


def test_run_install_success_launcher_exists(wa, tmp_app_dir):
    r_fail = MagicMock(returncode=1)
    launcher = tmp_app_dir.parent / "Wisper.app" / "Contents" / "MacOS" / "Wisper"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.touch()
    with patch("app.install_update", return_value=True):
        with patch.object(wa.hotkey, "stop"):
            with patch("app.subprocess.run", return_value=r_fail):
                with patch("app.subprocess.Popen") as mock_popen:
                    with patch("app.REPO_DIR", tmp_app_dir.parent):
                        wa._run_install()
    mock_popen.assert_called_once()
    assert wa._update_state == "restarting"


def test_run_install_success_launcher_missing_no_popen(wa, tmp_app_dir):
    r_fail = MagicMock(returncode=1)
    with patch("app.install_update", return_value=True):
        with patch.object(wa.hotkey, "stop"):
            with patch("app.subprocess.run", return_value=r_fail):
                with patch("app.subprocess.Popen") as mock_popen:
                    with patch("app.REPO_DIR", tmp_app_dir / "nonexistent"):
                        wa._run_install()
    mock_popen.assert_not_called()
    assert wa._update_state == "restarting"


# ---------------------------------------------------------------------------
# _quit
# ---------------------------------------------------------------------------


def test_quit_stops_hotkey(wa):
    with patch.object(wa.hotkey, "stop") as mock_stop:
        wa._quit(None)
    mock_stop.assert_called_once()


def test_quit_calls_quit_application(wa):
    wa._quit(None)
    wa._mock_quit.assert_called()


# ---------------------------------------------------------------------------
# hotkey preset submenu
# ---------------------------------------------------------------------------


def test_hotkey_label_reflects_config(wa):
    from hotkey import key_display_name

    assert wa._hotkey_label() == key_display_name(wa.config.hotkey_vk, wa.config.hotkey_key)


def test_idle_title_contains_hotkey_label(wa):
    assert wa._hotkey_label() in wa._idle_title()


def test_hotkey_menu_has_preset_items(wa):
    """Hotkey submenu contains all presets."""
    assert len(wa.hotkey_preset_items) == len(_HOTKEY_PRESETS)


def test_hotkey_checkmarks_show_current(wa):
    """The preset matching the current config has a checkmark."""
    wa.config.hotkey_vk = 63
    wa.config.hotkey_key = ""
    wa._sync_hotkey_checkmarks()
    item, name = wa.hotkey_preset_items[(63, "")]
    assert item.title.startswith("✓")


def test_hotkey_checkmarks_clear_others(wa):
    """Only the active preset has a checkmark; all others start with spaces."""
    wa.config.hotkey_vk = 63
    wa.config.hotkey_key = ""
    wa._sync_hotkey_checkmarks()
    for (vk, key_name), (item, name) in wa.hotkey_preset_items.items():
        if (vk, key_name) == (63, ""):
            assert item.title.startswith("✓")
        else:
            assert item.title.startswith(" ")


def test_set_hotkey_saves_and_reloads(wa):
    with patch.object(wa, "_setup_hotkey") as mock_setup:
        wa._set_hotkey(0, "alt_r")
    assert wa.config.hotkey_key == "alt_r"
    assert wa.config.hotkey_vk == 0
    mock_setup.assert_called_once()


def test_hotkey_menu_title_updates(wa):
    wa._set_hotkey(63, "")
    assert "fn" in wa.hotkey_menu.title.lower()


# ---------------------------------------------------------------------------
# microphone submenu
# ---------------------------------------------------------------------------


def test_build_menu_creates_mic_menu(wa):
    assert wa.mic_menu is not None


def test_mic_menu_has_system_default_item(wa):
    assert "" in wa.mic_items


def test_mic_label_system_default(wa):
    wa.config.mic_name = ""
    assert wa._mic_label() == "Microphone: System Default"


def test_mic_label_named_device(wa):
    wa.config.mic_name = "AirPods Pro"
    assert wa._mic_label() == "Microphone: AirPods Pro"


def test_sync_mic_checkmarks_marks_system_default(wa):
    wa.config.mic_name = ""
    wa._sync_mic_checkmarks()
    assert wa.mic_items[""].title.startswith("✓")


def test_sync_mic_checkmarks_clears_others(wa):
    with patch("app._get_input_devices", return_value=["Built-in Mic", "AirPods"]):
        wa._build_mic_submenu()
    wa.config.mic_name = ""
    wa._sync_mic_checkmarks()
    assert not wa.mic_items["Built-in Mic"].title.startswith("✓")
    assert not wa.mic_items["AirPods"].title.startswith("✓")


def test_sync_mic_checkmarks_marks_named_device(wa):
    with patch("app._get_input_devices", return_value=["Built-in Mic"]):
        wa._build_mic_submenu()
    wa.config.mic_name = "Built-in Mic"
    wa._sync_mic_checkmarks()
    assert wa.mic_items["Built-in Mic"].title.startswith("✓")
    assert not wa.mic_items[""].title.startswith("✓")


def test_set_mic_updates_config(wa):
    wa._set_mic("AirPods Pro")
    assert wa.config.mic_name == "AirPods Pro"


def test_set_mic_updates_recorder_device(wa):
    wa._set_mic("AirPods Pro")
    assert wa.recorder.device == "AirPods Pro"


def test_set_mic_system_default_sets_device_none(wa):
    wa.recorder.device = "AirPods Pro"
    wa._set_mic("")
    assert wa.recorder.device is None


def test_set_mic_saves_config(wa):
    with patch.object(wa.config, "save") as mock_save:
        wa._set_mic("Built-in Mic")
    mock_save.assert_called_once()


def test_build_mic_submenu_populates_input_devices(wa):
    with patch("app._get_input_devices", return_value=["Mic A", "Mic B"]):
        wa._build_mic_submenu()
    assert "Mic A" in wa.mic_items
    assert "Mic B" in wa.mic_items


def test_build_mic_submenu_always_has_system_default(wa):
    with patch("app._get_input_devices", return_value=[]):
        wa._build_mic_submenu()
    assert "" in wa.mic_items


def test_build_mic_submenu_clears_stale_items(wa):
    with patch("app._get_input_devices", return_value=["Old Mic"]):
        wa._build_mic_submenu()
    with patch("app._get_input_devices", return_value=["New Mic"]):
        wa._build_mic_submenu()
    assert "Old Mic" not in wa.mic_items
    assert "New Mic" in wa.mic_items


def test_recorder_device_applied_on_init(tmp_app_dir):
    """Stored mic_name is applied to recorder.device at startup."""
    import config as config_module

    cfg = config_module.Config(mic_name="AirPods Pro")
    with patch.object(app_mod, "create_recording_overlay", return_value=MagicMock()):
        with patch.object(app_mod.Transcriber, "preload"):
            with patch("app.threading.Timer", return_value=MagicMock()):
                with patch.object(app_mod.rumps, "quit_application"):
                    with patch.object(app_mod.rumps, "notification"):
                        with patch("app.AppKit"):
                            with patch.object(app_mod.Config, "load", return_value=cfg):
                                instance = WisperApp()
    assert instance.recorder.device == "AirPods Pro"


def test_get_input_devices_returns_list_on_sounddevice_error():
    """If sounddevice is unavailable, _get_input_devices returns []."""
    import sys

    with patch.dict(sys.modules, {"sounddevice": None}):
        result = _get_input_devices()
    assert result == []


# ---------------------------------------------------------------------------
# _notify
# ---------------------------------------------------------------------------


def test_notify_calls_rumps_notification(wa):
    wa._notify("title", "body")
    wa._mock_notification.assert_called_once_with("Wisper", "title", "body", sound=False)


# ---------------------------------------------------------------------------
# _paste — ⌘V delivery
# ---------------------------------------------------------------------------


def test_paste_logs_and_notifies_when_cmd_v_not_sent(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.pasteboardItems.return_value = []
    with (
        patch("app.subprocess.run", return_value=MagicMock(returncode=0)),
        patch("app._send_cmd_v", return_value=False),
    ):
        wa._paste("hello")
    wa._mock_notification.assert_called()


def test_paste_does_not_notify_when_cmd_v_sent(wa):
    wa._mock_appkit.NSPasteboard.generalPasteboard.return_value.pasteboardItems.return_value = []
    with (
        patch("app.subprocess.run", return_value=MagicMock(returncode=0)),
        patch("app._send_cmd_v", return_value=True) as mock_send,
    ):
        wa._paste("hello")
    mock_send.assert_called_once()
    wa._mock_notification.assert_not_called()


def test_send_cmd_v_skips_without_accessibility():
    quartz = MagicMock()
    with (
        patch.object(app_mod, "accessibility_status", return_value="missing"),
        patch.dict(sys.modules, {"Quartz": quartz}),
    ):
        assert app_mod._send_cmd_v() is False
    quartz.CGEventPost.assert_not_called()


def test_send_cmd_v_posts_key_down_and_up_with_command_flag():
    quartz = MagicMock()
    with (
        patch.object(app_mod, "accessibility_status", return_value="granted"),
        patch.dict(sys.modules, {"Quartz": quartz}),
    ):
        assert app_mod._send_cmd_v() is True
    downs = [c.args[2] for c in quartz.CGEventCreateKeyboardEvent.call_args_list]
    assert downs == [True, False]
    assert all(c.args[1] == 9 for c in quartz.CGEventCreateKeyboardEvent.call_args_list)
    assert quartz.CGEventSetFlags.call_count == 2
    quartz.CGEventSetFlags.assert_called_with(
        quartz.CGEventCreateKeyboardEvent.return_value, quartz.kCGEventFlagMaskCommand
    )
    assert quartz.CGEventPost.call_count == 2


# ---------------------------------------------------------------------------
# UpdateManager
# ---------------------------------------------------------------------------


def test_update_manager_initial_state_is_none():
    mgr = UpdateManager()
    assert mgr.state is None


def test_update_manager_state_roundtrip():
    mgr = UpdateManager()
    mgr.state = "checking"
    assert mgr.state == "checking"


def test_update_manager_state_thread_safe():
    mgr = UpdateManager()
    results = []

    def _set():
        mgr.state = "installing"
        results.append(mgr.state)

    t = threading.Thread(target=_set)
    t.start()
    t.join(timeout=2)
    assert results == ["installing"]


@pytest.mark.parametrize(
    "state,expected_title,expected_enabled",
    [
        (None, "Check for Updates", True),
        ("checking", "Checking for updates…", False),
        (0, "Up to date ✓", True),
        (3, "Update Available — Install", True),
        ("installing", "Installing update…", False),
        ("restarting", "Restarting…", False),
        ("error", "Update check failed — retry", True),
    ],
)
def test_update_manager_menu_item_config(state, expected_title, expected_enabled):
    mgr = UpdateManager()
    mgr.state = state
    title, enabled = mgr.menu_item_config()
    assert title == expected_title
    assert enabled == expected_enabled


def test_update_state_property_delegates_to_manager(wa):
    wa.update_manager.state = "checking"
    assert wa._update_state == "checking"


def test_update_state_setter_delegates_to_manager(wa):
    wa._update_state = "error"
    assert wa.update_manager.state == "error"


# ---------------------------------------------------------------------------
# _get_input_devices (continued)
# ---------------------------------------------------------------------------


def test_get_input_devices_returns_input_device_names():
    """When sounddevice is available, return names of devices with input channels."""
    fake_sd = MagicMock()
    fake_sd.query_devices.return_value = [
        {"name": "Built-in Mic", "max_input_channels": 1},
        {"name": "Speakers", "max_input_channels": 0},
        {"name": "AirPods", "max_input_channels": 2},
    ]
    import sys

    with patch.dict(sys.modules, {"sounddevice": fake_sd}):
        result = _get_input_devices()
    assert result == ["Built-in Mic", "AirPods"]


# ---------------------------------------------------------------------------
# dictionary submenu
# ---------------------------------------------------------------------------


def _patch_window(clicked: bool, text: str = ""):
    """Patch rumps.Window so `.run()` returns a response with the given clicked/text."""
    resp = MagicMock()
    resp.clicked = clicked
    resp.text = text
    window_instance = MagicMock()
    window_instance.run.return_value = resp
    return patch.object(app_mod.rumps, "Window", return_value=window_instance)


def test_build_menu_creates_dictionary_menu(wa):
    assert wa.dictionary_menu is not None


def test_dictionary_menu_has_add_item(wa):
    assert "__add__" in wa.dictionary_menu.keys()


def test_dictionary_menu_starts_empty(wa):
    assert wa.dictionary_items == {}


def test_dictionary_menu_has_no_clear_item_when_empty(wa):
    assert "__clear__" not in wa.dictionary_menu.keys()


def test_build_dictionary_menu_populates_items_from_config(wa):
    wa.config.dictionary = ["Anthropic", "faster-whisper"]
    wa._build_dictionary_menu()
    assert set(wa.dictionary_items.keys()) == {"Anthropic", "faster-whisper"}


def test_build_dictionary_menu_shows_clear_item_when_nonempty(wa):
    wa.config.dictionary = ["Anthropic"]
    wa._build_dictionary_menu()
    assert "__clear__" in wa.dictionary_menu.keys()


def test_build_dictionary_menu_clears_stale_items(wa):
    wa.config.dictionary = ["Old Word"]
    wa._build_dictionary_menu()
    wa.config.dictionary = ["New Word"]
    wa._build_dictionary_menu()
    assert "Old Word" not in wa.dictionary_items
    assert "New Word" in wa.dictionary_items


def test_add_dictionary_word_cancelled_does_nothing(wa):
    with _patch_window(False, "Anthropic"):
        wa._add_dictionary_word(None)
    assert wa.config.dictionary == []


def test_add_dictionary_word_blank_text_ignored(wa):
    with _patch_window(True, "   "):
        wa._add_dictionary_word(None)
    assert wa.config.dictionary == []


def test_add_dictionary_word_appends_and_saves(wa):
    with _patch_window(True, "Anthropic"):
        with patch.object(wa.config, "save") as mock_save:
            wa._add_dictionary_word(None)
    assert wa.config.dictionary == ["Anthropic"]
    mock_save.assert_called_once()
    assert "Anthropic" in wa.dictionary_items


def test_add_dictionary_word_strips_whitespace(wa):
    with _patch_window(True, "  Claude  "):
        wa._add_dictionary_word(None)
    assert wa.config.dictionary == ["Claude"]


def test_add_dictionary_word_rejects_case_insensitive_duplicate(wa):
    wa.config.dictionary = ["Anthropic"]
    with _patch_window(True, "anthropic"):
        wa._add_dictionary_word(None)
    assert wa.config.dictionary == ["Anthropic"]


def test_remove_dictionary_word_removes_only_matching_word(wa):
    wa.config.dictionary = ["Anthropic", "Claude"]
    wa._build_dictionary_menu()
    wa._remove_dictionary_word("Anthropic")
    assert wa.config.dictionary == ["Claude"]
    assert "Anthropic" not in wa.dictionary_items
    assert "Claude" in wa.dictionary_items


def test_remove_dictionary_word_saves_config(wa):
    wa.config.dictionary = ["Anthropic"]
    with patch.object(wa.config, "save") as mock_save:
        wa._remove_dictionary_word("Anthropic")
    mock_save.assert_called_once()


def test_clear_dictionary_empties_list_and_saves(wa):
    wa.config.dictionary = ["Anthropic", "Claude"]
    wa._build_dictionary_menu()
    with patch.object(wa.config, "save") as mock_save:
        wa._clear_dictionary(None)
    assert wa.config.dictionary == []
    assert wa.dictionary_items == {}
    mock_save.assert_called_once()


def test_on_fn_up_passes_dictionary_as_hotwords(wa):
    wa.config.dictionary = ["Anthropic", "Claude"]
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(16000)):
            with patch.object(wa.transcriber, "transcribe", return_value="hi") as mock_tx:
                with patch.object(wa.postprocessor, "clean", return_value="hi"):
                    with patch.object(wa, "_paste"):
                        with patch.object(wa.db, "add"):
                            wa._on_fn_up()
    kwargs = mock_tx.call_args[1]
    assert kwargs["hotwords"] == "Anthropic, Claude"


def test_on_fn_up_passes_empty_hotwords_when_dictionary_empty(wa):
    with patch.object(wa.recorder, "duration_ms", return_value=1000):
        with patch.object(wa.recorder, "stop", return_value=np.zeros(16000)):
            with patch.object(wa.transcriber, "transcribe", return_value="hi") as mock_tx:
                with patch.object(wa.postprocessor, "clean", return_value="hi"):
                    with patch.object(wa, "_paste"):
                        with patch.object(wa.db, "add"):
                            wa._on_fn_up()
    kwargs = mock_tx.call_args[1]
    assert kwargs["hotwords"] == ""
