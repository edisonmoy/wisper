# Wisper

> macOS menu bar app for instant voice-to-text — hold a hotkey, speak, release, and your transcription is pasted wherever your cursor is.

Inspired by and UI-compatible with [WisperFlow](https://wisprflow.ai/). If you've used WisperFlow, Wisper will feel immediately familiar: same hotkey-to-paste workflow, same menu bar experience.

---

## Features

- **One key to dictate** — hold `fn`, speak, release. Text appears at your cursor instantly.
- **Fully offline** — transcription runs on-device via [OpenAI Whisper](https://github.com/openai/whisper). No audio or text ever leaves your machine.
- **Multiple models** — switch between tiny/base/small/medium/distil-large from the menu bar.
- **Text cleanup** — automatically remove filler words and polish transcriptions (see below).
- **Custom dictionary** — teach Wisper names, acronyms, and jargon it should recognize (see below).
- **Clipboard-safe** — your clipboard is fully restored after every paste, including images.
- **History** — recent transcriptions with model and latency, click any to re-copy.

---

## Install

Open **Terminal** and paste:

```bash
curl -fsSL https://raw.githubusercontent.com/edisonmoy/wisper/main/install.sh | bash
```

That's it. In a couple of minutes Wisper is running in your menu bar and a short setup guide
opens. Nothing else to download or configure first; the installer takes care of:

- **Apple's command line tools.** If they're missing, macOS shows an *Install* dialog. Click it
  and the installer picks up where it left off.
- **Python.** It uses a compatible Python if you have one. If not, it fetches a private copy
  into `~/.wisper` that doesn't touch the rest of your system.
- **Starting at login,** so Wisper is always ready.

Run the same command again any time to repair or update an install. All installer output is
logged to `~/.wisper/install.log`.

<details>
<summary>Prefer to clone it yourself?</summary>

```bash
git clone https://github.com/edisonmoy/wisper.git
cd wisper
bash install.sh
```

</details>

### First run

A four-step guide walks you through everything. Each step turns green the moment it's done,
with no restarts:

1. **Welcome.** What Wisper does, in one screen.
2. **Permissions.** Two switches, one at a time. The next one to do is highlighted.
   - **Microphone:** click **Allow** in the macOS prompt. The guide then listens for a moment
     and confirms it can actually hear you ("Working — heard you on MacBook Pro Microphone").
     If it hears only silence, it points you to Sound settings to pick the right mic.
   - **Accessibility:** click **Open Settings**. A small card docks right beside System
     Settings that says *Find Wisper ← Switch it on*, with the Wisper icon to drag into the
     list if it isn't there. When the switch flips, the card says **Wisper is on ✓** and brings
     you back.
   - If you switched Accessibility on but nothing happens (macOS sometimes keeps an old entry
     after an update), the guide offers **Reset & Retry**.
3. **Your hotkey.** Shows the key to hold (`fn` by default). If your Globe key is set to open
   emoji or dictation, the guide opens Keyboard settings at the one option to change and turns
   green once it's fixed.
4. **Give it a try.** Hold the key, say something, and watch your words appear right in the
   guide. If the speech model is still downloading for the first time, the guide tells you.

Reopen it any time from the menu bar: **Setup Guide…** (or **Permissions…** to jump straight to
that step).

> **Upgrading from an older version?** Earlier builds started Python from a shell script, so
> macOS listed the permissions under `python3.11` (or similar). Wisper now ships a native
> launcher, so it appears as **Wisper**. Grant the two permissions once more, then remove the
> old `python3.x` entries from the Microphone and Accessibility lists if you like.

### fn key conflict

The setup guide checks this for you. If the Globe/fn key still opens the emoji picker instead
of recording:

> System Settings → Keyboard → "Press Globe key to" → set to **Do Nothing**

---

## Usage

Hold `fn` to record, release to transcribe. Text is pasted at your cursor instantly.

Access history, model selection, and text cleanup from the menu bar icon.

---

## Models

| Model | Size | Speed |
|---|---|---|
| `tiny.en` | 75 MB | ~0.3 s |
| `base.en` | 145 MB | ~0.8 s (default) |
| `small.en` | 465 MB | ~2 s |
| `medium.en` | 1.5 GB | ~5 s |
| `distil-large-v3` | 1.5 GB | ~4 s (best accuracy/speed) |

Models download on first use and are cached at `~/.cache/huggingface/`. Switch anytime from the menu bar.

---

## Text Cleanup

Choose a cleanup mode from **Text Cleanup** in the menu bar:

| Mode | What it does | Latency |
|---|---|---|
| **None** | Raw Whisper output | 0 ms |
| **Basic** | Removes um/uh, stutters, "you know", "I mean", "right?"; detects first/second/third lists | ~0 ms |
| **AI** | Everything Basic does, plus context-aware rewriting and run-on sentence fixes | ~400–550 ms |

### AI Cleanup — how it works

The AI mode runs a small language model **entirely on your device** — no internet connection, no cloud API. It uses Apple's [MLX](https://github.com/ml-explore/mlx) framework to run [Qwen 2.5 0.5B](https://huggingface.co/mlx-community/Qwen2.5-0.5B-Instruct-4bit) (~400 MB) on Apple Silicon's Neural Engine and GPU.

**Apple Silicon only (M1 and later).** On Intel Macs, AI mode silently falls back to Basic. The model downloads automatically on first use and is cached at `~/.cache/huggingface/`.

---

## Dictionary

Add names, acronyms, or technical jargon that Whisper tends to mishear from **Dictionary** in the menu bar. Entries bias transcription toward the correct spelling (via faster-whisper's `hotwords`) without forcing them to appear when they weren't actually said.

Click **Add Word…** to add an entry. To remove one, hover over it and choose **Remove**. Entries are stored in `~/.wisper/config.json`.

---

## Privacy & Security

**Your audio never leaves your device.** Transcription runs entirely on your CPU using a local Whisper model. AI cleanup runs on-device via MLX. No data is sent to any server.

The only network connections Wisper makes:

| When | What |
|---|---|
| Install | Downloads Wisper from GitHub; only if no compatible Python is found, also uv and a Python build from astral.sh / GitHub |
| First launch | Downloads the Whisper model from Hugging Face (~75 MB – 1.5 GB depending on model) |
| AI mode, first use | Downloads the Qwen 2.5 0.5B cleanup model from Hugging Face (~400 MB) |
| Startup (optional) | Hugging Face makes a lightweight metadata version-check — no audio involved |
| Background | Checks GitHub for app updates via `git fetch` |

To disable the Hugging Face version-check after models are downloaded:

```bash
echo 'export HF_HUB_OFFLINE=1' >> ~/.zshrc
```

### Transcription history

Recent transcriptions are stored in plaintext at `~/.wisper/history.db` (SQLite). This file is local only and never uploaded. Use **Clear History** in the menu bar to wipe it, or delete the file manually:

```bash
rm ~/.wisper/history.db
```

### Update integrity

Updates are fetched via `git fetch` from the configured GitHub remote. Wisper verifies the remote URL before applying any update. Only updates from the expected origin are accepted.

---

## Updating

Click the menu bar icon and select **Check for Updates**. Wisper will download and restart automatically.

---

## Uninstall

```bash
bash ~/.wisper/app/uninstall.sh      # or: bash uninstall.sh from your clone
```

It stops Wisper, removes the login item and the app, and asks before deleting your history,
settings, or downloaded models.

Or manually:

```bash
launchctl unload ~/Library/LaunchAgents/com.wisper.app.plist
rm ~/Library/LaunchAgents/com.wisper.app.plist
```

To also remove app data:

```bash
rm -rf ~/.wisper/
```

To also remove cached models (~75 MB – 2 GB):

```bash
rm -rf ~/.cache/huggingface/
```

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture, project structure, running tests, and local dev setup.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).
