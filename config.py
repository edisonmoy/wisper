import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).parent.resolve()
APP_DIR = Path.home() / ".wisper"
CONFIG_FILE = APP_DIR / "config.json"

MODELS = ["tiny.en", "base.en", "small.en", "medium.en", "distil-large-v3"]
CLEANUP_MODES = ["none", "regex", "ai"]


@dataclass
class Config:
    model: str = "base.en"
    history_limit: int = 20
    cleanup_mode: str = "regex"
    hotkey_vk: int = 63  # macOS virtual key code; 63 = built-in Fn/Globe key
    hotkey_key: str = ""  # pynput Key name (e.g. "alt_r"); if set, overrides hotkey_vk
    mic_name: str = ""  # sounddevice device name; empty = system default
    dictionary: list[str] = field(default_factory=list)  # custom words/phrases to bias STT
    # Finished the first-run setup guide? None = config predates the guide (decided on launch).
    onboarded: bool | None = None

    def __post_init__(self):
        if self.model not in MODELS:
            self.model = "base.en"
        if self.cleanup_mode not in CLEANUP_MODES:
            self.cleanup_mode = "regex"
        if not isinstance(self.history_limit, int) or not (1 <= self.history_limit <= 100):
            self.history_limit = 20
        if not isinstance(self.hotkey_vk, int) or self.hotkey_vk < 0:
            self.hotkey_vk = 63
        if not isinstance(self.hotkey_key, str):
            self.hotkey_key = ""
        if not isinstance(self.mic_name, str):
            self.mic_name = ""
        if not isinstance(self.onboarded, bool):
            self.onboarded = None
        if not isinstance(self.dictionary, list) or not all(
            isinstance(w, str) for w in self.dictionary
        ):
            self.dictionary = []
        else:
            self.dictionary = [w.strip() for w in self.dictionary if w.strip()]

    @classmethod
    def load(cls) -> "Config":
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE) as f:
                    data = json.load(f)
                known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
                return cls(**known)
            except Exception:
                pass
        return cls()

    def save(self):
        APP_DIR.mkdir(exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(asdict(self), f, indent=2)
