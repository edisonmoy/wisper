"""Make sure only one Wisper process is running at a time.

The login agent starts the launcher binary directly, so macOS doesn't know
Wisper.app is already open: double-clicking the app, opening it from
Spotlight, or `open Wisper.app` starts a second copy. Each copy has its own
hotkey listener, so both record, both transcribe and both paste — the same
dictation lands twice.

The first new-style copy takes a lock and later ones exit. Builds from before
the lock existed don't take it, so the lock holder also stops any other Wisper
process it finds at startup.
"""

import contextlib
import fcntl
import logging
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import IO

logger = logging.getLogger("wisper")

# The updater's fallback relaunch starts the new process a moment before the
# old one quits, so wait a little for the lock before giving up.
DEFAULT_WAIT_S = 10.0
_RETRY_S = 0.2


def acquire_instance_lock(lock_path: Path, wait_s: float = DEFAULT_WAIT_S) -> IO | None:
    """Take an exclusive lock on lock_path, waiting up to wait_s for it.

    Returns the open lock file, which must stay referenced for the life of the
    process (the OS releases the lock when the process exits, even on a crash).
    Returns None if another Wisper still holds it.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a")  # noqa: SIM115 — held open for the process lifetime
    deadline = time.monotonic() + wait_s
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            if time.monotonic() >= deadline:
                f.close()
                return None
            time.sleep(_RETRY_S)


# How Wisper processes show up in `ps -xo pid=,args=`:
#   /…/Wisper.app/Contents/MacOS/Wisper    the native launcher
#   Wisper …                               app.py after setproctitle("Wisper")
#   /…/python3 /…/wisper/app.py            older builds, or run from a terminal
_LAUNCHER_SUFFIX = "/Wisper.app/Contents/MacOS/Wisper"


# A Python running some …wisper…/app.py (the path may contain spaces).
_LEGACY_RE = re.compile(r"(?:^|/)python[\d.]*\s.*wisper.*/app\.py$", re.IGNORECASE)


def _is_wisper(args: str) -> bool:
    return (
        args.endswith(_LAUNCHER_SUFFIX)
        or args == "Wisper"
        or args.startswith("Wisper ")
        or bool(_LEGACY_RE.search(args))
    )


def find_other_instances(ps_output: str, exclude: set[int]) -> list[int]:
    """PIDs of Wisper processes in `ps -xo pid=,args=` output, minus exclude."""
    pids = []
    for line in ps_output.splitlines():
        pid_str, _, args = line.strip().partition(" ")
        if not pid_str.isdigit():
            continue
        pid = int(pid_str)
        if pid not in exclude and _is_wisper(args.strip()):
            pids.append(pid)
    return pids


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def stop_other_instances(timeout_s: float = 3.0) -> list[int]:
    """Stop every other Wisper process; returns the PIDs that were signalled.

    Call only while holding the instance lock: any other Wisper still running
    then is an older build that predates the lock, still listening for the
    hotkey and pasting every dictation a second time.
    """
    try:
        out = subprocess.run(
            [
                "ps",
                "-xo",
                "pid=,args=",
            ]  # this user's processes only, capture_output=True, text=True, timeout=5
        ).stdout
    except Exception as exc:
        logger.error("Could not list processes to find other Wisper copies: %s", exc)
        return []
    pids = find_other_instances(out, {os.getpid(), os.getppid()})
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout_s
    while any(_alive(p) for p in pids) and time.monotonic() < deadline:
        time.sleep(_RETRY_S)
    for pid in pids:
        if _alive(pid):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
    if pids:
        logger.warning("Stopped %d other Wisper process(es): %s", len(pids), pids)
    return pids
