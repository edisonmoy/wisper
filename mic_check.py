"""Live microphone check for the setup guide.

Being *allowed* to use the mic isn't the same as it *working*: the wrong
input may be selected, it may be muted, or a Bluetooth headset may be
asleep. While the permissions step is on screen, this opens a short-lived
input stream and reports a level for a meter, plus whether a voice-level
signal was heard. Nothing is recorded or kept.
"""

import logging
import time

import numpy as np

logger = logging.getLogger(__name__)

HEARD_RMS = 0.015  # roughly normal speech a foot from a laptop mic
SILENCE_HINT_S = 7.0  # after this long without hearing anything, suggest a fix
_METER_GAIN = 12.0  # maps speech RMS (~0.02–0.08) onto a 0–1 meter
_DECAY = 0.8  # meter falls back smoothly between blocks


class MicLevelMonitor:
    def __init__(self):
        self.device: str | None = None  # None = system default input
        self._stream = None
        self._level = 0.0
        self._started_at: float | None = None
        self.heard = False
        self.error: str | None = None

    @property
    def running(self) -> bool:
        return self._stream is not None

    @property
    def level(self) -> float:
        """Current input level, 0–1, for a meter."""
        return min(1.0, self._level * _METER_GAIN)

    @property
    def silent_too_long(self) -> bool:
        return (
            self._started_at is not None
            and not self.heard
            and time.monotonic() - self._started_at > SILENCE_HINT_S
        )

    def start(self) -> None:
        if self._stream is not None:
            return
        import sounddevice as sd

        self._level = 0.0
        self.heard = False
        self.error = None
        kwargs = dict(
            samplerate=16_000,
            channels=1,
            dtype="float32",
            blocksize=512,
            callback=self._callback,
        )
        for device in dict.fromkeys([self.device, None]):  # chosen mic, then default
            try:
                stream = sd.InputStream(device=device, **kwargs)
                stream.start()
            except Exception as exc:
                logger.warning("Mic check: cannot open %r: %s", device or "default", exc)
                self.error = str(exc)
                continue
            self._stream = stream
            self.error = None
            self._started_at = time.monotonic()
            return

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        self._started_at = None
        self._level = 0.0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:
                logger.warning("Mic check: error closing stream: %s", exc)

    def device_name(self) -> str:
        """Name of the input being checked, e.g. "MacBook Pro Microphone"."""
        try:
            import sounddevice as sd

            if self.device:
                return sd.query_devices(self.device)["name"]
            return sd.query_devices(kind="input")["name"]
        except Exception:
            return "your microphone"

    def _callback(self, indata, _frames, _time_info, _status):
        rms = float(np.sqrt(np.mean(indata**2)))
        self._level = max(rms, self._level * _DECAY)
        if rms >= HEARD_RMS:
            self.heard = True
