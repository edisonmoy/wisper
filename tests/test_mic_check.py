"""Tests for the setup guide's live microphone check (sounddevice is mocked)."""

import sys
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

import mic_check
from mic_check import HEARD_RMS, SILENCE_HINT_S, MicLevelMonitor


@pytest.fixture
def sd():
    mock = MagicMock()
    with patch.dict(sys.modules, {"sounddevice": mock}):
        yield mock


def _block(rms):
    return np.full((512, 1), rms, dtype="float32")


def test_initial_state():
    m = MicLevelMonitor()
    assert m.running is False
    assert m.level == 0.0
    assert m.heard is False
    assert m.silent_too_long is False


def test_start_opens_default_input(sd):
    m = MicLevelMonitor()
    m.start()
    assert m.running
    assert sd.InputStream.call_args.kwargs["device"] is None
    sd.InputStream.return_value.start.assert_called_once()
    m.start()  # already running → no second stream
    assert sd.InputStream.call_count == 1


def test_start_prefers_chosen_device_then_falls_back(sd):
    good = MagicMock()
    sd.InputStream.side_effect = [RuntimeError("gone"), good]
    m = MicLevelMonitor()
    m.device = "USB Mic"
    m.start()
    assert [c.kwargs["device"] for c in sd.InputStream.call_args_list] == ["USB Mic", None]
    assert m._stream is good
    assert m.error is None


def test_start_reports_error_when_no_input_opens(sd):
    sd.InputStream.side_effect = RuntimeError("no input device")
    m = MicLevelMonitor()
    m.start()
    assert m.running is False
    assert m.error == "no input device"
    assert m.silent_too_long is False


def test_callback_tracks_level_and_heard():
    m = MicLevelMonitor()
    m._callback(_block(HEARD_RMS / 4), 512, None, None)
    assert 0 < m.level < 1
    assert m.heard is False
    m._callback(_block(0.5), 512, None, None)
    assert m.level == 1.0
    assert m.heard is True
    loud = m._level
    m._callback(_block(0.0), 512, None, None)
    assert 0 < m._level < loud  # decays instead of dropping to zero


def test_silent_too_long(sd):
    m = MicLevelMonitor()
    with patch("mic_check.time.monotonic", return_value=100.0):
        m.start()
    with patch("mic_check.time.monotonic", return_value=100.0 + SILENCE_HINT_S + 1):
        assert m.silent_too_long is True
        m.heard = True
        assert m.silent_too_long is False


def test_stop_closes_stream_and_resets(sd):
    m = MicLevelMonitor()
    m.start()
    stream = m._stream
    m._level = 0.3
    m.stop()
    stream.stop.assert_called_once()
    stream.close.assert_called_once()
    assert m.running is False
    assert m.level == 0.0
    m.stop()  # idempotent


def test_stop_tolerates_close_errors(sd):
    m = MicLevelMonitor()
    m.start()
    m._stream.stop.side_effect = RuntimeError("device vanished")
    m.stop()
    assert m.running is False


def test_device_name_default_and_chosen(sd):
    sd.query_devices.return_value = {"name": "MacBook Pro Microphone"}
    m = MicLevelMonitor()
    assert m.device_name() == "MacBook Pro Microphone"
    sd.query_devices.assert_called_with(kind="input")
    m.device = "USB Mic"
    m.device_name()
    sd.query_devices.assert_called_with("USB Mic")


def test_device_name_fallback(sd):
    sd.query_devices.side_effect = RuntimeError()
    assert MicLevelMonitor().device_name() == "your microphone"


def test_module_constants_sane():
    assert 0 < mic_check.HEARD_RMS < 0.1
