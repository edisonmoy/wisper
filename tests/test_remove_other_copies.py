"""remove_other_copies.sh: what install.sh uses to make sure only one Wisper runs.

Runs the real script with HOME pointed at a temp dir and fake brew/launchctl
on PATH that record how they were called.
"""

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "remove_other_copies.sh"

FAKE_BREW = """#!/bin/bash
echo "brew $*" >> "$CALLS"
case "$1 $2" in
  "list --formula") printf 'git\\nwisper\\n' ;;
  "list --cask") printf 'wispr-flow\\n' ;;
  "uninstall --formula") exit "${BREW_UNINSTALL_EXIT:-0}" ;;
esac
"""
FAKE_LAUNCHCTL = '#!/bin/bash\necho "launchctl $*" >> "$CALLS"\n'


def _plist(program: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
        f"<key>ProgramArguments</key><array><string>{program}</string></array>"
        "</dict></plist>\n"
    )


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    (home / "Library" / "LaunchAgents").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("brew", FAKE_BREW), ("launchctl", FAKE_LAUNCHCTL)):
        p = bin_dir / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    calls = tmp_path / "calls.log"
    calls.touch()
    return {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
    }


def _run(env, **extra):
    return subprocess.run(
        ["bash", str(SCRIPT)], env={**env, **extra}, capture_output=True, text=True, timeout=30
    )


def _calls(env):
    return Path(env["CALLS"]).read_text().splitlines()


def test_uninstalls_homebrew_copy_named_exactly_wisper(env):
    out = _run(env)
    assert out.returncode == 0
    assert "Removed an old Homebrew copy of Wisper" in out.stdout
    calls = _calls(env)
    assert "brew services stop wisper" in calls
    assert "brew uninstall --formula wisper" in calls
    assert not any("wispr-flow" in c for c in calls if c.startswith("brew uninstall"))


def test_warns_when_homebrew_uninstall_fails(env):
    out = _run(env, BREW_UNINSTALL_EXIT="1")
    assert out.returncode == 0
    assert "WARN: Couldn't remove the Homebrew copy of Wisper" in out.stdout


def test_without_homebrew_does_nothing(env, tmp_path):
    os.remove(tmp_path / "bin" / "brew")
    out = _run(env, PATH=f"{tmp_path / 'bin'}:/usr/bin:/bin")
    assert out.returncode == 0
    assert "Homebrew" not in out.stdout


def test_removes_other_login_items_that_start_it(env):
    agents = Path(env["HOME"]) / "Library" / "LaunchAgents"
    (agents / "com.wisper.app.plist").write_text(
        _plist("/Users/me/new/Wisper.app/Contents/MacOS/Wisper")
    )
    (agents / "com.wisper.old.plist").write_text(
        _plist("/Users/me/old/Wisper.app/Contents/MacOS/Wisper")
    )
    (agents / "homebrew.mxcl.wisper.plist").write_text(
        _plist("/opt/homebrew/Cellar/wisper/0.3/bin/wisper")
    )
    (agents / "legacy.plist").write_text(_plist("/Users/me/Wisper/app.py"))
    (agents / "com.wisprflow.plist").write_text(
        _plist("/Applications/Wispr Flow.app/Contents/MacOS/Wispr Flow")
    )
    (agents / "com.example.backup.plist").write_text(_plist("/usr/local/bin/backup"))

    out = _run(env)

    assert out.returncode == 0
    left = sorted(p.name for p in agents.iterdir())
    assert left == ["com.example.backup.plist", "com.wisper.app.plist", "com.wisprflow.plist"]
    for name in ("com.wisper.old.plist", "homebrew.mxcl.wisper.plist", "legacy.plist"):
        assert f"launchctl unload {agents / name}" in _calls(env)
        assert f"({name})" in out.stdout


def test_nothing_to_do_prints_nothing(env, tmp_path):
    os.remove(tmp_path / "bin" / "brew")
    out = _run(env, PATH=f"{tmp_path / 'bin'}:/usr/bin:/bin")
    assert out.returncode == 0
    assert out.stdout == ""


@pytest.mark.skipif(
    sys.platform == "darwin", reason="would also stop the developer's own running Wisper"
)
def test_stops_running_copies_and_leaves_lookalikes(env, tmp_path):
    launcher = tmp_path / "x" / "Wisper.app" / "Contents" / "MacOS" / "Wisper"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("while :; do sleep 0.2; done\n")
    legacy = tmp_path / "wisper-old" / "app.py"
    legacy.parent.mkdir()
    legacy.write_text("import time\ntime.sleep(60)\n")
    other = tmp_path / "someproject" / "app.py"
    other.parent.mkdir()
    other.write_text("import time\ntime.sleep(60)\n")

    def spawn(cmd):
        return subprocess.Popen(cmd, start_new_session=True)

    wisper = [
        spawn(["bash", str(launcher)]),  # "bash …/Wisper.app/Contents/MacOS/Wisper"
        spawn(["bash", "-c", "exec -a Wisper sleep 60"]),  # setproctitle'd app.py
        spawn([sys.executable, str(legacy)]),  # older build
    ]
    lookalikes = [
        spawn(["bash", "-c", "exec -a 'Wispr Flow' sleep 60"]),
        spawn([sys.executable, str(other)]),
    ]
    try:
        time.sleep(0.5)  # let exec -a take effect
        out = _run(env)
        assert out.returncode == 0
        assert "Stopped 3 other running Wisper process(es)" in out.stdout
        for p in wisper:
            assert p.wait(timeout=5) is not None
        for p in lookalikes:
            assert p.poll() is None
    finally:
        for p in wisper + lookalikes:
            p.kill()
