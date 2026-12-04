"""Tests for the floating "turn on Wisper" card docked beside System Settings."""

from unittest.mock import MagicMock, patch

import pytest

import settings_guide
from settings_guide import (
    _DRAG_OP_COPY,
    GAP,
    GUIDE_W,
    TOP_INSET,
    _drag_hint_text,
    _DragTile,
    create_settings_guide,
    dock_origin,
    guide_height,
    wisper_icon,
)

SCREEN_H = 1000
VISIBLE = (0, 0, 1600, 975)  # below a 25 pt menu bar


def _fresh(*_a, **_kw):
    return MagicMock()


def _fresh_cls():
    cls = MagicMock()
    cls.alloc.return_value.initWithFrame_.side_effect = _fresh
    return cls


@pytest.fixture
def bounds():
    """Mutable System Settings window bounds (Quartz coords) seen by the guide."""
    state = {"value": (300, 100, 700, 600)}
    with patch("permissions.settings_window_bounds", side_effect=lambda: state["value"]):
        yield state


@pytest.fixture
def screen():
    main = MagicMock()
    vf = main.visibleFrame.return_value
    vf.origin.x, vf.origin.y = VISIBLE[0], VISIBLE[1]
    vf.size.width, vf.size.height = VISIBLE[2], VISIBLE[3]
    primary = MagicMock()
    primary.frame.return_value.size.height = SCREEN_H
    with patch("settings_guide.NSScreen") as ns_screen:
        ns_screen.mainScreen.return_value = main
        ns_screen.screens.return_value = [primary]
        yield ns_screen


@pytest.fixture
def guide(bounds, screen):
    with (
        patch("settings_guide.NSPanel") as panel_cls,
        patch("settings_guide.NSTextField") as text_cls,
        patch("settings_guide.NSView", _fresh_cls()),
        patch("settings_guide.NSImageView", _fresh_cls()),
        patch("settings_guide._DragTile", _fresh_cls()),
        patch("settings_guide.NSTimer") as timer_cls,
        patch("permissions.responsible_name", return_value="Wisper"),
    ):
        text_cls.labelWithString_.side_effect = _fresh
        panel = (
            panel_cls.alloc.return_value.initWithContentRect_styleMask_backing_defer_.return_value
        )
        panel.frame.return_value.size.width = GUIDE_W
        panel.frame.return_value.size.height = 200
        panel.isVisible.return_value = True
        on_done = MagicMock()
        obj = create_settings_guide(on_done)
        obj._on_done_mock = on_done
        obj._timer_cls = timer_cls
        obj._panel_mock = panel
        obj.performSelector_withObject_afterDelay_ = MagicMock()
        yield obj


# ---------------------------------------------------------------- docking


def test_dock_right_of_settings_when_room():
    x, y, side = dock_origin((300, 100, 700, 600), SCREEN_H, VISIBLE, 290, 200)
    assert side == "right"
    assert x == 300 + 700 + GAP
    assert y == SCREEN_H - 100 - TOP_INSET - 200


def test_dock_left_when_settings_hugs_right_edge():
    x, _, side = dock_origin((1000, 100, 580, 600), SCREEN_H, VISIBLE, 290, 200)
    assert side == "left"
    assert x == 1000 - GAP - 290


def test_dock_inside_when_settings_fills_screen():
    x, _, side = dock_origin((10, 100, 1580, 600), SCREEN_H, VISIBLE, 290, 200)
    assert side == "inside"
    assert x == 10 + 1580 - 290 - 16


def test_dock_clamps_vertically_onto_screen():
    _, y, _ = dock_origin((300, 950, 700, 40), SCREEN_H, VISIBLE, 290, 200)
    assert y == 0
    _, y, _ = dock_origin((300, -500, 700, 600), SCREEN_H, VISIBLE, 290, 200)
    assert y == 975 - 200


def test_dock_without_settings_window_uses_top_right_corner():
    x, y, side = dock_origin(None, SCREEN_H, VISIBLE, 290, 200)
    assert side is None
    assert (x, y) == (1600 - 290 - 24, 975 - 200 - 24)


def test_guide_height_grows_with_drop_target():
    assert guide_height("Accessibility") > guide_height("Microphone")


# ------------------------------------------------------------------- show


def test_show_for_accessibility_builds_steps_and_drag_tile(guide):
    guide.show_for("Accessibility")
    assert guide._pane == "Accessibility"
    assert len(guide._step_labels) == 3
    assert len(guide._drop_views) == 2
    guide._panel_mock.setHidesOnDeactivate_.assert_called_once_with(False)
    guide._panel_mock.orderFrontRegardless.assert_called_once()
    guide._timer_cls.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_.assert_called_once()
    assert guide.is_showing("Accessibility")
    assert not guide.is_showing("Microphone")
    assert guide.is_showing()


def test_show_for_microphone_has_no_drag_tile(guide):
    guide.show_for("Microphone")
    assert len(guide._step_labels) == 2
    assert guide._drop_views == []


def test_show_for_unknown_pane_falls_back(guide):
    guide.show_for("Bluetooth")
    assert guide._pane == "Accessibility"


def test_reshow_reuses_panel_and_timer(guide):
    guide.show_for("Accessibility")
    panel = guide._panel
    guide.show_for("Microphone")
    assert guide._panel is panel
    guide._timer_cls.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_.assert_called_once()


def test_show_docks_and_points_arrow_at_settings(guide):
    guide.show_for("Accessibility")
    guide._panel_mock.setFrameOrigin_.assert_called_with(
        (300 + 700 + GAP, SCREEN_H - 100 - TOP_INSET - 200)
    )
    guide._step_labels[0].setStringValue_.assert_called_with("1   Find Wisper in the list ←")


# ----------------------------------------------------------------- follow


def test_follow_tracks_moves_only(guide, bounds):
    guide.show_for("Accessibility")
    guide._panel_mock.setFrameOrigin_.reset_mock()
    guide.follow_(None)  # unchanged
    guide._panel_mock.setFrameOrigin_.assert_not_called()

    bounds["value"] = (1000, 100, 580, 600)  # dragged to the right edge
    guide.follow_(None)
    guide._panel_mock.setFrameOrigin_.assert_called_once()
    guide._step_labels[0].setStringValue_.assert_called_with("1   Find Wisper in the list →")

    guide._step_labels[0].reset_mock()
    bounds["value"] = (1000, 200, 580, 600)  # same side → arrow untouched
    guide.follow_(None)
    guide._step_labels[0].setStringValue_.assert_not_called()


def test_follow_without_screens_does_nothing(guide, screen, bounds):
    guide.show_for("Accessibility")
    guide._panel_mock.setFrameOrigin_.reset_mock()
    screen.screens.return_value = []
    bounds["value"] = (0, 0, 800, 600)
    guide.follow_(None)
    guide._panel_mock.setFrameOrigin_.assert_not_called()
    screen.mainScreen.return_value = None
    bounds["value"] = (5, 0, 800, 600)
    guide.follow_(None)
    guide._panel_mock.setFrameOrigin_.assert_not_called()


# ------------------------------------------------------------- done / hide


def test_mark_done_celebrates_then_closes(guide):
    guide.show_for("Accessibility")
    guide.mark_done()
    guide._title.setStringValue_.assert_called_with("Wisper is on ✓")
    for view in guide._step_labels + guide._drop_views:
        view.setHidden_.assert_called_with(True)
    guide.performSelector_withObject_afterDelay_.assert_called_once_with(
        "finishDone:", None, settings_guide.DONE_LINGER_S
    )
    timer = guide._timer
    guide.finishDone_(None)
    timer.invalidate.assert_called_once()
    guide._panel_mock.orderOut_.assert_called_with(None)
    guide._on_done_mock.assert_called_once_with()


def test_mark_done_when_not_showing_is_noop(guide):
    guide.mark_done()  # never shown
    guide.show_for("Microphone")
    guide._panel_mock.isVisible.return_value = False
    guide.mark_done()
    guide.performSelector_withObject_afterDelay_.assert_not_called()
    assert not guide.is_showing()


def test_hide_before_show_is_safe(guide):
    guide.hide_(None)
    assert guide._timer is None


def test_user_closing_panel_stops_following(guide):
    guide.show_for("Accessibility")
    timer = guide._timer
    guide.windowWillClose_(None)
    timer.invalidate.assert_called_once()
    assert guide._timer is None
    guide.windowWillClose_(None)  # already stopped


def test_default_on_done():
    with patch("settings_guide.SettingsGuide") as cls:
        create_settings_guide()
    assert cls.alloc.return_value.init.return_value._on_done() is None


# ---------------------------------------------------------------- drag tile


def test_wisper_icon_prefers_generated_icns(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "wisper.icns").write_bytes(b"x")
    with (
        patch("settings_guide.REPO_DIR", tmp_path),
        patch("settings_guide.NSImage") as ns_image,
    ):
        icon = wisper_icon()
    assert icon is ns_image.alloc.return_value.initWithContentsOfFile_.return_value


def test_wisper_icon_falls_back_to_binary_icon(tmp_path):
    with (
        patch("settings_guide.REPO_DIR", tmp_path),
        patch("settings_guide.NSWorkspace") as ws,
        patch("permissions.responsible_binary", return_value="/bin/python3.11"),
    ):
        icon = wisper_icon()
    ws.sharedWorkspace.return_value.iconForFile_.assert_called_once_with("/bin/python3.11")
    assert icon is ws.sharedWorkspace.return_value.iconForFile_.return_value


def test_drag_tile_drags_responsible_binary_file_url():
    tile = _DragTile.__new__(_DragTile)
    tile._icon = MagicMock()
    tile.bounds = MagicMock()
    tile.beginDraggingSessionWithItems_event_source_ = MagicMock()
    event = MagicMock()
    with (
        patch("settings_guide.NSDraggingItem") as drag_item,
        patch("settings_guide.NSURL") as ns_url,
        patch("permissions.responsible_binary", return_value="/Apps/Wisper.app"),
    ):
        tile.mouseDown_(event)
    ns_url.fileURLWithPath_.assert_called_once_with("/Apps/Wisper.app")
    item = drag_item.alloc.return_value.initWithPasteboardWriter_.return_value
    tile.beginDraggingSessionWithItems_event_source_.assert_called_once_with([item], event, tile)


def test_drag_tile_offers_copy_operation():
    tile = _DragTile.__new__(_DragTile)
    assert tile.draggingSession_sourceOperationMaskForDraggingContext_(None, 0) == _DRAG_OP_COPY


def test_drag_hint_text():
    assert _drag_hint_text("Wisper") == "Not in the list? Drag this into it:"
    assert "“python3.11”" in _drag_hint_text("python3.11")


# ------------------------------------------------------- keeping the guide clear


def test_clear_of_leaves_non_overlapping_window_alone():
    assert settings_guide.clear_of((600, 500, 290, 200), (40, 200, 520, 460), VISIBLE) is None


def test_clear_of_slides_window_below_then_above():
    visible = (0, 0, 1512, 945)
    assert settings_guide.clear_of((216, 548, 290, 238), (40, 242, 520, 460), visible) == (
        40,
        548 - GAP - 460,
    )
    # No room below → above.
    assert settings_guide.clear_of((216, 100, 290, 238), (40, 50, 520, 460), visible) == (
        40,
        100 + 238 + GAP,
    )
    # Neither fits → leave it.
    assert settings_guide.clear_of((216, 300, 290, 400), (40, 200, 520, 460), visible) is None


def test_follow_moves_companion_out_from_under_card(guide, bounds):
    companion = MagicMock()
    companion.isVisible.return_value = True
    f = companion.frame.return_value
    f.origin.x, f.origin.y, f.size.width, f.size.height = 600, 300, 520, 460
    guide._companion = companion
    bounds["value"] = (1000, 100, 580, 600)  # card goes left of Settings, over the guide
    guide.show_for("Accessibility")
    x, y = guide._panel_mock.setFrameOrigin_.call_args.args[0]
    assert x == 1000 - GAP - GUIDE_W
    companion.setFrameOrigin_.assert_called_once_with((600, y - GAP - 460))

    bounds["value"] = (1000, 150, 580, 600)  # moved again: home is still the original spot
    guide.follow_(None)
    guide.hide_(None)
    companion.setFrameOrigin_.assert_called_with((600, 300))
    assert guide._companion_home is None


def test_follow_ignores_hidden_or_clear_companion(guide, bounds):
    companion = MagicMock()
    companion.isVisible.return_value = False
    guide._companion = companion
    guide.show_for("Accessibility")
    companion.frame.assert_not_called()
    companion.isVisible.return_value = True
    f = companion.frame.return_value
    f.origin.x, f.origin.y, f.size.width, f.size.height = 0, 0, 10, 10
    bounds["value"] = (300, 120, 700, 600)
    guide.follow_(None)
    companion.setFrameOrigin_.assert_not_called()
