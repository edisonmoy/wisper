#!/usr/bin/env bash
# Remove Wisper: stops it, removes the login item, and (if installed with the
# one-line installer) the app itself. Asks before deleting your history,
# settings, or downloaded speech models.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$HOME/.wisper"
PLIST="$HOME/Library/LaunchAgents/com.wisper.app.plist"

# ask "Question?" — default No; reads the terminal even when stdin is a pipe.
ask() {
    local reply=""
    { read -r -p "$1 [y/N] " reply < /dev/tty; } 2>/dev/null || true
    [[ "$reply" == [yY] || "$reply" == [yY][eE][sS] ]]
}

echo "Stopping Wisper…"
launchctl unload "$PLIST" 2>/dev/null || true
pkill -f "$SCRIPT_DIR/app.py" 2>/dev/null || true
rm -f "$PLIST"

# The one-line installer keeps the app (and any Python it fetched) under
# ~/.wisper — that's ours to remove. A clone you made yourself is left alone.
if [[ "$SCRIPT_DIR" == "$DATA_DIR/app" ]]; then
    echo "Removing the app…"
    rm -rf "${DATA_DIR:?}/app" "${DATA_DIR:?}/bin" "${DATA_DIR:?}/python"
fi

if ask "Remove your history and settings (~/.wisper/)?"; then
    rm -rf "$DATA_DIR"
    echo "Removed ~/.wisper/"
fi

if ask "Remove downloaded speech models (~/.cache/huggingface/, 75 MB – 2 GB)?"; then
    rm -rf "$HOME/.cache/huggingface/"
    echo "Removed ~/.cache/huggingface/"
fi

echo ""
echo "Wisper uninstalled."
if [[ "$SCRIPT_DIR" != "$DATA_DIR/app" ]]; then
    echo ""
    echo "The source folder is still at: $SCRIPT_DIR"
    echo "To remove it too: rm -rf \"$SCRIPT_DIR\""
fi
echo ""
echo "You can also remove Wisper from System Settings → Privacy & Security →"
echo "Microphone and Accessibility."
