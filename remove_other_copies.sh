#!/usr/bin/env bash
# Stop and remove other copies of Wisper so only this install runs.
#
# Every running copy listens for the hotkey and pastes every dictation, so a
# leftover copy — an old Homebrew install, a login item from an older clone,
# a copy started by hand — makes each dictation paste twice.
#
#   bash remove_other_copies.sh
#
# install.sh runs this after unloading its own login item and before starting
# Wisper again. Prints one line per thing it removed (nothing if there was
# nothing); lines starting with "WARN: " need the user's attention.
#
# Only Wisper's own names are matched: a Homebrew package called exactly
# "wisper", and processes/login items running Wisper.app's launcher, the
# "Wisper" process, or a python …wisper…/app.py. Similarly named apps such as
# Wispr Flow are left alone.

# No -u: macOS's bash 3.2 treats an empty "${array[@]}" as unbound.
set -o pipefail

KEEP_PLIST="com.wisper.app.plist"   # install.sh's own login item; it rewrites it
AGENTS="$HOME/Library/LaunchAgents"

# Command lines of Wisper processes (extended regexes, for pgrep -f).
PROC_PATTERNS=(
    'Wisper\.app/Contents/MacOS/Wisper$'   # native launcher
    '^Wisper( |$)'                         # app.py after setproctitle("Wisper")
    '[Pp]ython[0-9.]* .*[Ww]isper.*/app\.py$' # older builds / run from a terminal
    '/Cellar/wisper/'                      # Homebrew installs
)
PLIST_PATTERN='Wisper\.app/Contents/MacOS/Wisper|[Ww]isper[^<]*/app\.py|/Cellar/wisper/'

# --------------------------------------------------------------- Homebrew
if command -v brew >/dev/null 2>&1; then
    for kind in formula cask; do
        brew list "--$kind" -1 2>/dev/null | grep -qx wisper || continue
        # Stops it and removes its login item, if it was run as a service.
        brew services stop wisper >/dev/null 2>&1 || true
        if brew uninstall "--$kind" wisper >/dev/null 2>&1; then
            echo "Removed an old Homebrew copy of Wisper"
        else
            echo "WARN: Couldn't remove the Homebrew copy of Wisper — run: brew uninstall wisper"
        fi
    done
fi

# ------------------------------------------------------------ Login items
for plist in "$AGENTS"/*.plist; do
    [[ -f "$plist" ]] || continue
    [[ "$(basename "$plist")" == "$KEEP_PLIST" ]] && continue
    # Plists can be binary; read them as XML when plutil is around (macOS).
    contents="$(plutil -convert xml1 -o - "$plist" 2>/dev/null || cat "$plist")"
    grep -qE "$PLIST_PATTERN" <<< "$contents" || continue
    launchctl unload "$plist" >/dev/null 2>&1 || true
    rm -f "$plist"
    echo "Removed an old login item that started Wisper ($(basename "$plist"))"
done

# --------------------------------------------------------- Running copies
pids=()
for pattern in "${PROC_PATTERNS[@]}"; do
    while read -r pid; do
        [[ -n "$pid" && "$pid" != "$$" && "$pid" != "$PPID" ]] && pids+=("$pid")
    done < <(pgrep -u "$(id -u)" -f "$pattern" 2>/dev/null || true)
done

if (( ${#pids[@]} )); then
    # Unique, so the count is right when one process matches two patterns.
    # shellcheck disable=SC2207  # PIDs are plain numbers; mapfile isn't in macOS's bash 3.2
    pids=($(printf '%s\n' "${pids[@]}" | sort -un))
    kill -TERM "${pids[@]}" 2>/dev/null || true
    for _ in $(seq 30); do   # up to 3 s to quit cleanly
        alive=0
        for pid in "${pids[@]}"; do kill -0 "$pid" 2>/dev/null && alive=1; done
        (( alive )) || break
        sleep 0.1
    done
    kill -KILL "${pids[@]}" 2>/dev/null || true
    echo "Stopped ${#pids[@]} other running Wisper process(es)"
fi

exit 0
