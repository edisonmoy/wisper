"""Make sure only one Wisper process is running at a time.

The login agent starts the launcher binary directly, so macOS doesn't know
Wisper.app is already open: double-clicking the app, opening it from
Spotlight, or `open Wisper.app` starts a second copy. Each copy has its own
hotkey listener, so both record, both transcribe and both paste — the same
dictation lands twice.
"""

import fcntl
import logging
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
