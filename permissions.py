"""macOS privacy-permission checks and requests used by the setup checklist.

Every function degrades gracefully when the relevant PyObjC framework is
missing (e.g. on Linux CI, or before an update has installed a new
dependency), so callers never need their own try/except.
"""

import os
import subprocess
import sys
from typing import Literal

# "missing" = not granted yet (never asked, or asked and the toggle is off).
# "denied"  = the user explicitly refused; only the Settings pane can fix it.
Status = Literal["granted", "missing", "denied"]

_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_{}"
_KEYBOARD_SETTINGS_URL = "x-apple.systempreferences:com.apple.Keyboard-Settings.extension"
_SOUND_INPUT_URL = "x-apple.systempreferences:com.apple.preference.sound?input"

BUNDLE_ID = "com.wisper.app"  # what build_app.sh signs Wisper.app as; TCC keys on it
_SETTINGS_APPS = ("System Settings", "System Preferences")

# com.apple.HIToolbox AppleFnUsageType — what pressing the Globe/fn key alone does.
# 0 = Do Nothing; anything else (input source, emoji picker, dictation) fights
# with fn as a dictation hotkey. macOS ships with it set to something else.
_FN_USAGE_DO_NOTHING = 0

# AVAuthorizationStatus values
_AV_RESTRICTED = 1
_AV_DENIED = 2
_AV_AUTHORIZED = 3


def responsible_binary() -> str:
    """Path of the app or executable macOS attributes Wisper's permissions to.

    Launched through Wisper.app, the native launcher (launcher.c) spawns
    Python as a child and exports WISPER_APP_BUNDLE; macOS then attributes
    permissions to Wisper.app. Without it (an install still using the old
    shell-script launcher, which ``exec``s Python), the interpreter binary
    itself — e.g. ``python3.11`` — is what shows up in System Settings.
    Either way, this is the name users look for in the lists and the file
    they'd drag in to add it manually.
    """
    bundle = os.environ.get("WISPER_APP_BUNDLE")
    if bundle and os.path.isdir(bundle):
        return bundle
    return os.path.realpath(sys.executable)


def responsible_name() -> str:
    name = os.path.basename(responsible_binary())
    return name.removesuffix(".app")


def open_settings(pane: str) -> None:
    """Open System Settings → Privacy & Security → ``pane`` (e.g. "Microphone")."""
    subprocess.run(["open", _SETTINGS_URL.format(pane)])


def open_sound_settings() -> None:
    """Open System Settings → Sound → Input, to pick the right mic or raise its level."""
    subprocess.run(["open", _SOUND_INPUT_URL])


def can_reset() -> bool:
    """True when running as Wisper.app, so ``tccutil`` can address our permission entries."""
    return bool(os.environ.get("WISPER_APP_BUNDLE"))


def reset_permission(service: str) -> bool:
    """Forget Wisper's entry for ``service`` ("Accessibility", "Microphone", …).

    Fixes the classic "the switch is on but it doesn't work" state: every
    rebuild of Wisper.app changes its code signature, and macOS can keep a
    stale entry for the old one. After a reset, requesting again adds a
    fresh entry. Only touches Wisper's own entry.
    """
    try:
        r = subprocess.run(["tccutil", "reset", service, BUNDLE_ID], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def settings_window_bounds() -> tuple[float, float, float, float] | None:
    """(x, y, width, height) of the frontmost System Settings window, or None.

    Quartz screen coordinates: origin at the top-left of the primary display.
    Window owner names and bounds don't need Screen Recording permission.
    """
    try:
        import Quartz  # type: ignore  # macOS-only
    except ImportError:
        return None
    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    for info in windows or []:
        if info.get("kCGWindowOwnerName") not in _SETTINGS_APPS:
            continue
        if info.get("kCGWindowLayer", 0) != 0:
            continue
        b = info.get("kCGWindowBounds") or {}
        if b.get("Width", 0) < 300:  # skip toolbars, sheets' shadows, etc.
            continue
        return (b["X"], b["Y"], b["Width"], b["Height"])
    return None


# ---------------------------------------------------------------- microphone


def microphone_status() -> Status:
    try:
        import AVFoundation  # type: ignore  # macOS-only
    except ImportError:
        return "missing"
    status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
        AVFoundation.AVMediaTypeAudio
    )
    if status == _AV_AUTHORIZED:
        return "granted"
    if status in (_AV_DENIED, _AV_RESTRICTED):
        return "denied"
    return "missing"


def request_microphone() -> None:
    """Show the native microphone prompt, or open Settings if it can't be shown.

    macOS only prompts once; after a denial the only way back is the
    Settings pane, so go straight there.
    """
    if microphone_status() == "denied":
        open_settings("Microphone")
        return
    try:
        import AVFoundation  # type: ignore  # macOS-only
    except ImportError:
        open_settings("Microphone")
        return
    # The result is picked up by the checklist's status polling.
    AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
        AVFoundation.AVMediaTypeAudio, lambda _granted: None
    )


# ------------------------------------------------------------- accessibility


def accessibility_status() -> Status:
    try:
        import ApplicationServices  # type: ignore  # macOS-only
    except ImportError:
        return "missing"
    return "granted" if ApplicationServices.AXIsProcessTrusted() else "missing"


def request_accessibility() -> None:
    """Add Wisper to the Accessibility list and open it so the user can flip the toggle.

    AXIsProcessTrustedWithOptions with the prompt option is what inserts the
    (switched-off) row into System Settings; a plain AXIsProcessTrusted()
    check never does.
    """
    try:
        import ApplicationServices  # type: ignore  # macOS-only

        ApplicationServices.AXIsProcessTrustedWithOptions(
            {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
        )
    except ImportError:
        pass
    open_settings("Accessibility")


# ----------------------------------------------------------------- globe key


def fn_key_conflict() -> bool:
    """True if pressing Globe/fn alone triggers a macOS action (emoji, dictation…).

    That action fires alongside Wisper whenever fn is the hotkey, so the setup
    guide asks the user to set "Press 🌐 key to" → "Do Nothing". An unset key
    means the macOS default, which is never "Do Nothing".
    """
    try:
        r = subprocess.run(
            ["defaults", "read", "com.apple.HIToolbox", "AppleFnUsageType"],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False  # can't tell (not macOS) — don't nag
    if r.returncode != 0:
        return True
    try:
        return int(r.stdout.strip()) != _FN_USAGE_DO_NOTHING
    except ValueError:
        return True


def open_keyboard_settings() -> None:
    """Open System Settings → Keyboard, where the Globe key setting lives."""
    subprocess.run(["open", _KEYBOARD_SETTINGS_URL])


def current_statuses() -> dict[str, Status]:
    """Status of every permission Wisper needs, keyed "mic" / "ax"."""
    return {"mic": microphone_status(), "ax": accessibility_status()}


def all_granted(statuses: dict[str, Status] | None = None) -> bool:
    """True if every permission is granted (checks live status if none given)."""
    if statuses is None:
        statuses = current_statuses()
    return bool(statuses) and all(s == "granted" for s in statuses.values())
