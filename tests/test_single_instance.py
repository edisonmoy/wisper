import os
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
        with patch.object(app_mod, "stop_other_instances"):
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


# ---------------------------------------------------------------------------
# Stopping copies from builds that predate the lock
# ---------------------------------------------------------------------------

PS_OUTPUT = """\
  101 /Users/me/code/wisper/Wisper.app/Contents/MacOS/Wisper
  102 Wisper ptr_munge=
  103 /Users/me/old/wisper/.venv/bin/python3 /Users/me/old/wisper/app.py
  104 /Applications/Wispr Flow.app/Contents/MacOS/Wispr Flow
  105 /usr/bin/python3 /Users/me/otherproject/app.py
  106 vim /Users/me/code/wisper/app.py
  107 /bin/zsh
  108 /Users/me/My Apps/wisper/Wisper.app/Contents/MacOS/Wisper
  109 /Users/me/My Apps/wisper/.venv/bin/python3.11 /Users/me/My Apps/wisper/app.py
  110 /usr/bin/python3 -m http.server
  200 /Users/me/code/wisper/Wisper.app/Contents/MacOS/Wisper
  201 Wisper
garbage line

"""


def test_find_other_instances_matches_launchers_titled_and_legacy_processes():
    assert single_instance.find_other_instances(PS_OUTPUT, {200, 201}) == [101, 102, 103, 108, 109]


def test_find_other_instances_ignores_blank_args():
    assert single_instance.find_other_instances("  5 \n", set()) == []


def _real_process():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])


def test_stop_other_instances_terminates_found_processes():
    proc = _real_process()
    try:
        with patch.object(single_instance, "find_other_instances", return_value=[proc.pid]):
            assert single_instance.stop_other_instances(timeout_s=5) == [proc.pid]
        assert proc.wait(timeout=5) == -15  # SIGTERM
    finally:
        proc.kill()


def test_stop_other_instances_kills_processes_that_ignore_sigterm(monkeypatch):
    monkeypatch.setattr(single_instance, "_RETRY_S", 0.01)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "print('ready', flush=True)\n"
            "time.sleep(30)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout.readline().strip() == "ready"
        with patch.object(single_instance, "find_other_instances", return_value=[proc.pid]):
            single_instance.stop_other_instances(timeout_s=0.1)
        assert proc.wait(timeout=5) == -9  # SIGKILL
    finally:
        proc.kill()


def test_stop_other_instances_tolerates_already_exited_and_foreign_pids(monkeypatch):
    monkeypatch.setattr(single_instance, "_RETRY_S", 0.01)

    def fake_kill(pid, sig):
        raise ProcessLookupError if pid == 1 else PermissionError

    monkeypatch.setattr(single_instance.os, "kill", fake_kill)
    with patch.object(single_instance, "find_other_instances", return_value=[1, 2]):
        assert single_instance.stop_other_instances(timeout_s=0.05) == [1, 2]


def test_stop_other_instances_survives_ps_failure():
    with patch.object(single_instance.subprocess, "run", side_effect=OSError("no ps")):
        assert single_instance.stop_other_instances() == []


def test_stop_other_instances_skips_self_and_own_launcher():
    out = f"{os.getpid()} Wisper\n{os.getppid()} /x/Wisper.app/Contents/MacOS/Wisper\n"
    with patch.object(single_instance.subprocess, "run", return_value=MagicMock(stdout=out)):
        with patch.object(single_instance.os, "kill") as mock_kill:
            assert single_instance.stop_other_instances() == []
    mock_kill.assert_not_called()


def test_main_stops_old_builds_after_taking_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "APP_DIR", tmp_path)
    order = []
    with patch.object(
        app_mod, "acquire_instance_lock", side_effect=lambda p: order.append("lock") or object()
    ):
        with patch.object(
            app_mod, "stop_other_instances", side_effect=lambda: order.append("stop")
        ):
            with patch.object(app_mod, "WisperApp"):
                app_mod.main()
    assert order == ["lock", "stop"]


def test_main_does_not_stop_anything_when_another_new_build_holds_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "APP_DIR", tmp_path)
    with patch.object(app_mod, "acquire_instance_lock", return_value=None):
        with patch.object(app_mod, "stop_other_instances") as mock_stop:
            with patch.object(app_mod, "WisperApp"):
                app_mod.main()
    mock_stop.assert_not_called()
