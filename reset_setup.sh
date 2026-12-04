#!/usr/bin/env bash
# Put Wisper back to a first-run state so you can walk through the setup guide
# again — handy for testing the permission flow.
#
#   bash reset_setup.sh                 # forget permissions + replay the guide
#   bash reset_setup.sh --guide-only    # replay the guide, keep permissions
#   bash reset_setup.sh --permissions-only
#
# Only Wisper's own entries are touched (bundle id com.wisper.app). History,
# dictionary and other settings are kept.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$HOME/.wisper/config.json"
BUNDLE_ID="com.wisper.app"
LABEL="com.wisper.app"

reset_permissions=1
reset_guide=1
case "${1:-}" in
    --guide-only) reset_permissions=0 ;;
    --permissions-only) reset_guide=0 ;;
    "") ;;
    *) echo "usage: bash reset_setup.sh [--guide-only | --permissions-only]" >&2; exit 2 ;;
esac

echo "Stopping Wisper…"
launchctl stop "$LABEL" 2>/dev/null || true
pkill -f "$SCRIPT_DIR/app.py" 2>/dev/null || true

if (( reset_permissions )); then
    for service in Microphone Accessibility; do
        if tccutil reset "$service" "$BUNDLE_ID" >/dev/null 2>&1; then
            echo "  ✓ Forgot $service permission"
        else
            echo "  • Couldn't reset $service automatically — remove Wisper from"
            echo "    System Settings → Privacy & Security → $service (select it, click −)."
        fi
    done
fi

if (( reset_guide )) && [[ -f "$CONFIG" ]]; then
    python="$SCRIPT_DIR/.venv/bin/python3"
    [[ -x "$python" ]] || python="python3"
    "$python" - "$CONFIG" <<'PY'
import json, sys
path = sys.argv[1]
with open(path) as f:
    cfg = json.load(f)
cfg["onboarded"] = False
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
PY
    echo "  ✓ Setup guide will show again"
fi

echo "Starting Wisper…"
if ! launchctl kickstart -k "gui/$(id -u)/$LABEL" 2>/dev/null; then
    open "$SCRIPT_DIR/Wisper.app"
fi
echo "Done — the setup guide should open in a moment."
