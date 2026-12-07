# Changelog

All notable changes to Wisper are documented here.

## [Unreleased]

### Added
- One-line installer: `curl -fsSL …/install.sh | bash`. It installs Apple's command line tools
  if needed, finds a compatible Python or fetches a private one with uv, shows step-by-step
  progress, logs to `~/.wisper/install.log`, and is safe to re-run to update or repair.
- First-run setup guide (Welcome → Permissions → Hotkey → Try it) replaces the permission
  checklist. It detects the Globe-key emoji/dictation conflict and includes a practice box
  that shows your first dictation live, with speech-model download status.
- **Setup Guide…** menu item.
- Permissions step: a floating card docks beside System Settings with exactly what to click
  (and Wisper's icon to drag into the list), then confirms "Wisper is on ✓". A live mic check
  confirms Wisper can actually hear you and flags a silent or missing mic. A **Reset & Retry**
  fix appears if the Accessibility switch is on but not taking effect.
- `reset_setup.sh` puts Wisper back to first-run state (permissions and/or guide) for testing.

### Fixed
- Dictation pasted twice when two copies of Wisper were running. The login agent starts Wisper
  in a way macOS doesn't track, so opening Wisper.app again started a second copy, and both
  pasted every dictation. A second copy now exits right away, and on startup Wisper stops any
  copies left running from older builds (which don't know to step aside).
- The installer now removes other copies of Wisper before starting it: an old Homebrew install
  (`brew uninstall wisper`), login items from older installs, and copies still running.
- Dictation sometimes pasted twice. The clipboard was restored on the next 0.3 s UI tick, which
  could run before a slow app had read the ⌘V, and a second dictation before that restore saved
  the first one as "your clipboard" and pasted it again later. Two transcriptions finishing
  together could also both paste the second. Pastes now run one at a time, the restore waits 1 s,
  and the restore is skipped if something else was copied in between.
- Installer no longer picks macOS's built-in Python 3.9, which Wisper can't run on.
- `uninstall.sh` prompts crashed on macOS's built-in bash 3.2.
- Centered labels in the setup window were right-aligned.

## [1.0.0] — 2026-05-29

Initial production release.

### Features
- Hold `fn` to record, release to transcribe and paste
- Five Whisper model sizes: tiny.en, base.en, small.en, medium.en, distil-large-v3
- Three text cleanup modes: None, Basic (regex), AI (MLX on Apple Silicon)
- Clipboard-safe paste: snapshots and restores clipboard contents including images
- Transcription history with model name and latency; click any entry to re-copy
- Floating waveform overlay follows the cursor across multiple screens
- Auto-update via `git fetch` with remote URL verification
- Structured rotating log at `~/.wisper/wisper.log`

### Security
- Remote URL verification before applying git updates
- Clipboard error handling with notification on restore failure
- Runtime Accessibility and Microphone permission checks on launch
- `install.sh` uses `set -euo pipefail` and XML-escapes paths in plist
- Config fields validated on load (model, cleanup_mode, history_limit)

### Testing
- 100% branch coverage across all modules
- 276 tests covering unit, integration, and benchmark cases
- CI runs on Linux (all tests) with coverage enforcement
