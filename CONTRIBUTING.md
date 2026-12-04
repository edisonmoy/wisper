# Contributing to Wisper

## Architecture

```
fn key pressed
     │
     ▼
HotkeyManager         pynput listener; debounced press/release
     │ on_start / on_stop
     ▼
AudioRecorder         sounddevice InputStream; accumulates float32 chunks
     │ numpy array
     ▼
Transcriber           faster-whisper (CTranslate2); lazy-loads WhisperModel
     │ raw text
     ▼
PostProcessor         regex filler removal → optional MLX rewrite (AI mode)
     │ cleaned text
     ▼
WisperApp._paste()    snapshots clipboard → pbpaste/type text → restores clipboard
     │
     ▼
cursor                text appears wherever focus is
```

Supporting components:
- **RecordingOverlay** — floating waveform panel, tracks the cursor's screen
- **HistoryDB** — SQLite store for recent transcriptions (`~/.wisper/history.db`)
- **Config** — JSON config at `~/.wisper/config.json`; validated on load
- **Updater** — background `git fetch` + `git pull` with remote URL verification
- **Logging** — rotating log at `~/.wisper/wisper.log` (5 MB × 3 backups)

## Project structure

```
app.py            WisperApp — menu bar UI, hotkey callbacks, paste logic
config.py         Config dataclass; JSON persistence; validation
history.py        HistoryDB — SQLite CRUD for transcription history
hotkey.py         HotkeyManager — fn key press/release detection
overlay.py        RecordingOverlay — floating waveform panel
permissions.py    macOS permission status checks and requests
launcher.c        Native Wisper.app launcher (spawns Python so permissions show as "Wisper")
build_app.sh      Compiles launcher.c and builds/signs Wisper.app
setup_window.py   First-run setup guide (welcome, permissions, hotkey, try it)
settings_guide.py Floating "turn on Wisper" card docked beside System Settings
mic_check.py      Live mic level check used by the setup guide's permissions step
postprocessor.py  PostProcessor — regex + optional MLX text cleanup
recorder.py       AudioRecorder — sounddevice microphone capture
transcriber.py    Transcriber — faster-whisper inference wrapper
updater.py        check_for_updates / install_update — git-based auto-update
utils.py          format_age — human-readable time formatting

tests/            pytest suite (100% branch coverage)
install.sh        One-line installer (curl | bash, or run from a clone)
uninstall.sh      One-command uninstaller
reset_setup.sh    Reset Wisper's permissions + setup guide to test the first-run flow
```

## Running tests

```bash
# Install dev dependencies
pip install -r requirements-dev.txt

# Full test suite (100% branch coverage)
pytest tests/ -k "not TestPostProcessorAI and not benchmark_ai and not benchmark_report" \
    --cov=. --cov-branch --cov-report=term-missing -q

# Including AI/benchmark tests (requires Apple Silicon + MLX)
pytest tests/ --cov=. --cov-branch --cov-report=term-missing -q
```

## Testing the first-run setup flow

To walk through the setup guide again on your Mac, as a new user would:

```bash
bash reset_setup.sh                    # forget Wisper's Microphone + Accessibility permissions, replay the guide
bash reset_setup.sh --guide-only       # replay the guide, keep permissions
bash reset_setup.sh --permissions-only # forget permissions only
```

It only touches Wisper's own entries (`com.wisper.app`) and keeps your history, dictionary and
other settings. You can also open the guide any time from the menu bar: **Setup Guide…**.

### End-to-end on a simulated Mac

`tests/test_setup_e2e.py` runs the real app and setup guide through a new user's whole first
run (welcome → mic prompt → live mic check → Accessibility via the Settings card → Globe key →
practice dictation → finish). It also covers the stale-entry reset, a previously denied mic and a
silent mic. It runs against `tests/fake_mac.py`, which simulates macOS's privacy database,
prompts, System Settings, the Globe key setting and a microphone. To see the screens:

```bash
WISPER_SNAPSHOT_DIR=/tmp/wisper-screens pytest tests/test_setup_e2e.py
python tests/render_setup_screens.py /tmp/wisper-screens   # PNG per step + layout checks
```

The renderer flags text that overflows its frame and windows that cover each other. It's a
wireframe, not a screenshot: check the real look on a Mac with `bash reset_setup.sh`.

## Lint

```bash
ruff check .
ruff format --check .
```

## CI

GitHub Actions runs the full test suite (minus Apple Silicon tests) on every push and pull request to `main`. Coverage is enforced at 100% branch coverage. See `.github/workflows/ci.yml`.

## Debugging

Run the app directly in your terminal to see live logs:

```bash
./Wisper.app/Contents/MacOS/Wisper
```

Logs are also written to `~/.wisper/wisper.log` with rotation (5 MB × 3 backups).
