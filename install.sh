#!/usr/bin/env bash
# Wisper installer.
#
#   curl -fsSL https://raw.githubusercontent.com/edisonmoy/wisper/main/install.sh | bash
#
# or, from a clone:  bash install.sh
#
# Safe to re-run: it updates an existing install in place. Everything it needs
# (Apple's command line tools, a compatible Python) is fetched automatically;
# all the noisy output goes to ~/.wisper/install.log.

# shellcheck disable=SC2059  # printf formats only embed constant color codes

# Everything lives in main() so a partially downloaded script never runs.
main() {
set -euo pipefail

local REPO_URL="${WISPER_REPO_URL:-https://github.com/edisonmoy/wisper.git}"
local DATA_DIR="$HOME/.wisper"
local DEFAULT_DIR="$DATA_DIR/app"
local LOG="$DATA_DIR/install.log"
local PLIST="$HOME/Library/LaunchAgents/com.wisper.app.plist"
local LABEL="com.wisper.app"
local PY_MIN=10 PY_MAX=13 PY_FETCH="3.12"   # supported python3.x range

mkdir -p "$DATA_DIR"
: > "$LOG"

# --------------------------------------------------------------------- UI
local BOLD="" DIM="" GREEN="" RED="" YELLOW="" RESET=""
if [[ -t 1 ]]; then
    BOLD=$'\033[1m' DIM=$'\033[2m' GREEN=$'\033[32m' RED=$'\033[31m'
    YELLOW=$'\033[33m' RESET=$'\033[0m'
fi

ok()   { printf "  ${GREEN}✓${RESET} %s\n" "$1"; }
note() { printf "    ${DIM}%s${RESET}\n" "$1"; }
fail() {
    printf "\n  ${RED}✗ %s${RESET}\n" "$1"
    shift
    local line
    for line in "$@"; do printf "    %s\n" "$line"; done
    printf "\n    Full log: %s\n" "$LOG"
    printf "    Need help? https://github.com/edisonmoy/wisper/issues\n\n"
    exit 1
}

# run "Message" cmd args… — runs cmd with output in the log, a spinner on screen.
run() {
    local msg="$1"; shift
    printf "\n\$ %s\n" "$*" >> "$LOG"
    "$@" < /dev/null >> "$LOG" 2>&1 &
    local pid=$! i=0
    local frames=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏)
    if [[ -t 1 ]]; then
        while kill -0 "$pid" 2>/dev/null; do
            printf "\r  ${DIM}%s${RESET} %s" "${frames[i++ % ${#frames[@]}]}" "$msg"
            sleep 0.1
        done
        printf "\r\033[K"
    fi
    if wait "$pid"; then
        ok "$msg"
    else
        printf "  ${RED}✗${RESET} %s\n" "$msg"
        printf "\n    Last lines of the log:\n"
        tail -n 15 "$LOG" | sed 's/^/      /'
        fail "Installation stopped."
    fi
}

printf "\n  ${BOLD}Wisper${RESET} ${DIM}— speak instead of type${RESET}\n\n"

# ------------------------------------------------------------- 1. This Mac
[[ "$(uname -s)" == "Darwin" ]] || fail "Wisper only runs on macOS."
local macos major
macos="$(sw_vers -productVersion)"
major="${macos%%.*}"
(( major >= 11 )) || fail "Wisper needs macOS 11 (Big Sur) or later — this Mac has $macos."
ok "macOS $macos on $( [[ "$(uname -m)" == arm64 ]] && echo "Apple Silicon" || echo "Intel")"

# ------------------------------------------ 2. Apple's command line tools
# Needed for git (updates) and clang (the small native app launcher).
if ! xcode-select -p >/dev/null 2>&1; then
    printf "  ${YELLOW}•${RESET} Installing Apple's command line tools\n"
    note "A macOS dialog just opened — click Install. This can take a few minutes."
    xcode-select --install >> "$LOG" 2>&1 || true
    local waited=0
    until xcode-select -p >/dev/null 2>&1; do
        sleep 5
        waited=$((waited + 5))
        (( waited < 3600 )) || fail "Timed out waiting for the command line tools." \
            "Install them with:  xcode-select --install   then run this installer again."
    done
fi
ok "Command line tools"

# --------------------------------------------------------- 3. Wisper code
# Run from a clone → install that clone. Piped from curl → keep one managed
# copy; reuse wherever an earlier install already lives so its macOS
# permissions carry over.
local dir="" src="${BASH_SOURCE[0]:-}"
if [[ -n "$src" && -f "$src" ]]; then
    local here
    here="$(cd "$(dirname "$src")" && pwd)"
    [[ -f "$here/app.py" ]] && dir="$here"
fi
if [[ -z "$dir" && -f "$PLIST" ]]; then
    local prev
    prev="$(/usr/libexec/PlistBuddy -c "Print :ProgramArguments:0" "$PLIST" 2>/dev/null || true)"
    prev="${prev%/Wisper.app/Contents/MacOS/Wisper}"
    [[ -n "$prev" && -d "$prev/.git" && -f "$prev/app.py" ]] && dir="$prev"
fi
dir="${dir:-$DEFAULT_DIR}"

if [[ -d "$dir/.git" ]]; then
    if [[ "$dir" != "${here:-}" ]]; then
        run "Updating Wisper" git -C "$dir" pull --ff-only origin main
    else
        ok "Using Wisper source in $dir"
    fi
elif [[ -e "$dir" ]]; then
    fail "$dir exists but isn't a Wisper install." "Move it aside and run the installer again."
else
    run "Downloading Wisper" git clone --quiet "$REPO_URL" "$dir"
fi

# -------------------------------------------------------------- 4. Python
local venv="$dir/.venv"

py_ok() {  # py_ok <python> — is it a python3.x we support?
    "$1" -c "import sys; sys.exit(not ((3, $PY_MIN) <= sys.version_info[:2] <= (3, $PY_MAX)))" \
        >/dev/null 2>&1
}

if [[ -x "$venv/bin/python3" ]] && py_ok "$venv/bin/python3"; then
    ok "Python environment"
else
    rm -rf "$venv"
    local py="" cand v
    for v in 13 12 11 10; do
        for cand in "python3.$v" "/opt/homebrew/bin/python3.$v" "/usr/local/bin/python3.$v" \
            "/Library/Frameworks/Python.framework/Versions/3.$v/bin/python3.$v" python3; do
            if command -v "$cand" >/dev/null 2>&1 && py_ok "$cand"; then
                py="$cand"; break 2
            fi
        done
    done

    if [[ -n "$py" ]]; then
        run "Creating Python environment" "$py" -m venv "$venv"
    else
        # No suitable Python (macOS only ships 3.9) — fetch a private copy with
        # uv. It lives under ~/.wisper and doesn't touch the rest of the system.
        local uv="$DATA_DIR/bin/uv"
        if [[ ! -x "$uv" ]]; then
            run "Fetching Python installer (uv)" sh -c \
                "curl -LsSf https://astral.sh/uv/install.sh \
                 | env UV_UNMANAGED_INSTALL='$DATA_DIR/bin' INSTALLER_NO_MODIFY_PATH=1 sh"
            [[ -x "$uv" ]] || fail "Couldn't download uv." "Check your internet connection," \
                "or install Python 3.12 (python.org or Homebrew) and run this again."
        fi
        run "Installing Python $PY_FETCH" env UV_PYTHON_INSTALL_DIR="$DATA_DIR/python" \
            "$uv" venv --seed --python "$PY_FETCH" "$venv"
    fi
fi

# --------------------------------------------------------- 5. Dependencies
run "Installing speech engine (this is the slow part)" \
    "$venv/bin/python3" -m pip install --disable-pip-version-check -q -r "$dir/requirements.txt"

# ------------------------------------------------------------ 6. The app
if [[ ! -f "$dir/assets/wisper.icns" ]]; then
    run "Drawing the app icon" "$venv/bin/python3" "$dir/make_icon.py"
fi
run "Building Wisper.app" bash "$dir/build_app.sh" --if-changed

# ------------------------------------------------ 7. Only one Wisper
# Every running copy pastes every dictation, so a leftover one (an old
# Homebrew install, an older clone's login item) makes each paste twice.
launchctl unload "$PLIST" >> "$LOG" 2>&1 || true
local line
while IFS= read -r line; do
    case "$line" in
        "") ;;
        WARN:*) printf "  ${YELLOW}•${RESET} %s\n" "${line#WARN: }" ;;
        *) ok "$line" ;;
    esac
done < <(bash "$dir/remove_other_copies.sh" 2>> "$LOG")

# ------------------------------------------- 8. Start now and at every login
local launcher="$dir/Wisper.app/Contents/MacOS/Wisper"
xml_escape() { printf '%s' "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'; }
mkdir -p "$(dirname "$PLIST")"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml_escape "$launcher")</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardErrorPath</key>
  <string>$(xml_escape "$DATA_DIR/wisper.log")</string>
  <key>StandardOutPath</key>
  <string>$(xml_escape "$DATA_DIR/wisper.log")</string>
</dict>
</plist>
EOF
run "Starting Wisper (and at every login)" launchctl load "$PLIST"

# ----------------------------------------------------------------- Done
printf "\n  ${GREEN}${BOLD}Wisper is running.${RESET}\n\n"
printf "  Look for the ${BOLD}▁▃▅▃▁${RESET} icon in your menu bar. A short setup guide is\n"
printf "  opening now — it walks you through permissions and your first dictation.\n\n"
note "Installed in $dir"
note "Uninstall any time:  bash \"$dir/uninstall.sh\""
printf "\n"
}

main "$@"
