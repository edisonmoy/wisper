import subprocess
import sys
import textwrap
import threading
import time
from unittest.mock import MagicMock, patch

import app as app_mod
import single_instance
from single_instance import acquire_instance_lock


def test_first_instance_gets_lock_and_creates_dir(tmp_path):
    lock = acquire_instance_lock(tmp_path / "sub" / "wisper.lock", wait_s=0)
    assert lock is not None
    lock.close()


def test_second_instance_is_refused_while_first_runs(tmp_path):
    path = tmp_path / "wisper.lock"
    first = acquire_instance_lock(path, wait_s=0)
    assert acquire_instance_lock(path, wait_s=0) is None
    first.close()


def test_lock_is_free_again_after_first_instance_exits(tmp_path):
    path = tmp_path / "wisper.lock"
    first = acquire_instance_lock(path, wait_s=0)
    first.close()
    second = acquire_instance_lock(path, wait_s=0)
    assert second is not None
    second.close()


def test_waits_for_previous_instance_to_quit(tmp_path, monkeypatch):
    """Updater fallback relaunch: the old process quits shortly after the new one starts."""
    monkeypatch.setattr(single_instance, "_RETRY_S", 0.01)
    path = tmp_path / "wisper.lock"
    old = acquire_instance_lock(path, wait_s=0)
    threading.Timer(0.1, old.close).start()
    new = acquire_instance_lock(path, wait_s=5)
    assert new is not None
    new.close()


def test_separate_process_is_refused(tmp_path):
    path = tmp_path / "wisper.lock"
    held = acquire_instance_lock(path, wait_s=0)
    code = textwrap.dedent(f"""
        from pathlib import Path
        from single_instance import acquire_instance_lock
        print(acquire_instance_lock(Path({str(path)!r}), wait_s=0) is None)
    """)
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=app_mod.REPO_DIR
    )
    held.close()
    assert out.stdout.strip() == "True", out.stderr


def test_main_exits_without_starting_when_already_running(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "APP_DIR", tmp_path)
    with patch.object(app_mod, "acquire_instance_lock", return_value=None):
        with patch.object(app_mod, "WisperApp") as mock_app:
            assert app_mod.main() == 0
    mock_app.assert_not_called()


def test_main_runs_app_when_lock_acquired(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "APP_DIR", tmp_path)
    with patch.object(app_mod, "acquire_instance_lock", return_value=MagicMock()) as mock_lock:
        with patch.object(app_mod, "WisperApp") as mock_app:
            assert app_mod.main() == 0
    mock_lock.assert_called_once_with(tmp_path / "wisper.lock")
    mock_app.return_value.run.assert_called_once()


def test_lock_wait_gives_up_after_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(single_instance, "_RETRY_S", 0.01)
    path = tmp_path / "wisper.lock"
    held = acquire_instance_lock(path, wait_s=0)
    t0 = time.monotonic()
    assert acquire_instance_lock(path, wait_s=0.05) is None
    assert time.monotonic() - t0 >= 0.05
    held.close()
