import threading

import numpy as np


class Transcriber:
    def __init__(self, model_name: str = "base.en"):
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def preload(self):
        """Load model in background so first use isn't slow."""
        threading.Thread(target=self._ensure_loaded, daemon=True).start()

    @property
    def is_loaded(self) -> bool:
        """True once the model is downloaded and in memory (first launch downloads it)."""
        return self._model is not None

    def transcribe(self, audio: np.ndarray, hotwords: str = "") -> str:
        self._ensure_loaded()
        # .en models only understand English; multilingual models auto-detect.
        language = "en" if self.model_name.endswith(".en") else None
        segments, _ = self._model.transcribe(
            audio,
            language=language,
            beam_size=1,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            # Biases recognition toward user-supplied names/jargon without
            # forcing them to appear (unlike initial_prompt, it won't leak
            # placeholder text into output when the audio doesn't match).
            hotwords=hotwords or None,
        )
        # Each segment carries its own leading space (" hello"), and a pause in
        # speech starts a new segment, so joining raw texts with " " doubles
        # the gap. Normalise all whitespace runs to a single space.
        return " ".join(word for seg in segments for word in seg.text.split())

    def set_model(self, model_name: str):
        with self._lock:
            self.model_name = model_name
            self._model = None

    def _ensure_loaded(self):
        with self._lock:
            if self._model is not None:
                return
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.model_name,
                device="cpu",
                compute_type="int8",
            )
