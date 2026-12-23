"""
Local wake-word detection for POWER ("Hello Power").

Design goals:
  • ZERO cost when the feature is off — vosk is imported ONLY inside start(),
    never at module load.
  • ZERO latency on the audio path — the microphone callback only ever does a
    cheap, non-blocking queue push (feed()); inference runs in this module's
    own background thread.
  • Exact custom phrase — uses Vosk's constrained grammar mode
    ``["hello power", "[unk]"]`` so it runs 100% offline on CPU with very low
    false positives and without needing a custom-trained neural wake model.
"""
from __future__ import annotations

import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

# User-facing wake phrase.
WAKE_PHRASE = "Hello Power"
WAKE_GRAMMAR = '["hello power", "[unk]"]'
_WAKE_RE = re.compile(r"\bhello\s+power\b", re.IGNORECASE)

# Small offline English Vosk model (~40 MB zip, ~68 MB extracted).
MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MODEL_DIR = Path.home() / ".cache" / "power_vosk" / MODEL_NAME

# Mic frames arrive at 16 kHz int16 mono.
SAMPLE_RATE = 16000
# Prevent one utterance from triggering twice in a row.
COOLDOWN_SEC = 2.5


def matches_wake_phrase(text: str) -> bool:
    """Return True when transcript text contains the exact wake phrase."""
    if not text:
        return False
    return _WAKE_RE.search(text.strip()) is not None


def is_installed() -> bool:
    """True if the vosk package is importable (no model check)."""
    try:
        import importlib.util
        return importlib.util.find_spec("vosk") is not None
    except Exception:
        return False


def is_ready() -> bool:
    """True if vosk is installed AND the local English model is present on disk.

    Cheap, deterministic file check — never constructs a Model or hits the network.
    """
    if not is_installed():
        return False
    try:
        return (MODEL_DIR / "am" / "final.mdl").is_file() or (MODEL_DIR / "conf" / "model.conf").is_file()
    except Exception:
        return False


def install_and_download(
    logger: Callable[[str], None] = print,
    notify: Callable[[str], None] | None = None,
) -> tuple[bool, str]:
    """One-click setup: install vosk if missing and download the small model.

    Returns ``(ok, message)``. Never raises.
    """
    _tell = notify or (lambda _msg: None)
    try:
        if not is_installed():
            logger("Wake word: installing vosk (one-time)…")
            _tell("Wake word: installing vosk (one-time)…")
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "vosk"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install failed: {tail[0][:160]}"

        if not ((MODEL_DIR / "am" / "final.mdl").is_file() or (MODEL_DIR / "conf" / "model.conf").is_file()):
            logger(f"Wake word: downloading {MODEL_NAME} (~40 MB)…")
            _tell(f"Wake word: downloading {MODEL_NAME} (~40 MB)…")
            cache_root = MODEL_DIR.parent
            cache_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=str(cache_root)) as tmp_dir:
                zip_path = Path(tmp_dir) / f"{MODEL_NAME}.zip"
                urllib.request.urlretrieve(MODEL_URL, zip_path)
                logger("Wake word: extracting model…")
                _tell("Wake word: extracting model…")
                with zipfile.ZipFile(zip_path, "r") as zf:
                    zf.extractall(tmp_dir)
                extracted = Path(tmp_dir) / MODEL_NAME
                if not extracted.is_dir():
                    return False, "downloaded archive did not contain the expected model folder."
                if MODEL_DIR.exists():
                    shutil.rmtree(MODEL_DIR, ignore_errors=True)
                shutil.move(str(extracted), str(MODEL_DIR))

        if not is_ready():
            return False, "installed, but the wake model could not be verified."
        logger(f"Wake word: ready — say '{WAKE_PHRASE}'.")
        return True, f"Wake word ready — say '{WAKE_PHRASE}'."
    except Exception as e:
        return False, f"setup error: {e}"


class WakeWordDetector:
    """Offline keyword detector listening for 'Hello Power' in a background thread.

    The mic callback calls ``feed(frame_int16)`` with 16 kHz mono int16 frames;
    detections invoke ``on_detect()`` on this detector's worker thread.
    """

    def __init__(
        self,
        on_detect: Callable[[], None],
        threshold: float = 0.5,  # kept for backwards compatibility with callers
        logger: Callable[[str], None] = print,
        notify: Callable[[str], None] | None = None,
    ) -> None:
        self._on_detect = on_detect
        self._threshold = threshold
        self._logger = logger
        self._notify = notify or (lambda _msg: None)
        self._queue: queue.Queue = queue.Queue(maxsize=64)
        self._thread: threading.Thread | None = None
        self._running = False
        self._model = None
        self._rec = None
        self._ready = False
        self._reset_pending = False
        self._last_fire = 0.0

    def start(self) -> bool:
        """Load the Vosk model and spawn the listener thread. Never raises."""
        if self._running:
            return True
        if not is_ready():
            self._logger("Wake word: vosk model not ready yet.")
            return False
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel

            try:
                SetLogLevel(-1)
            except Exception:
                pass
            self._model = Model(str(MODEL_DIR))
            self._rec = KaldiRecognizer(self._model, SAMPLE_RATE, WAKE_GRAMMAR)
        except Exception as e:
            self._logger(f"Wake word: could not load model — {e}")
            self._notify("Wake word unavailable — use the WAKE NOW button.")
            self._model = None
            self._rec = None
            return False

        self._running = True
        self._ready = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WakeWordThread")
        self._thread.start()
        self._logger(f"Wake word: listening for '{WAKE_PHRASE}'.")
        return True

    def stop(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        self._rec = None
        self._model = None
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    def reset(self) -> None:
        """Clear recognizer state on the detector's own thread."""
        self._reset_pending = True

    def _reset_recognizer(self) -> None:
        try:
            if self._rec is not None:
                self._rec.Reset()
        except Exception:
            pass

    def feed(self, frame_int16) -> None:
        """Cheap non-blocking push from the real-time microphone callback."""
        if not self._running:
            return
        try:
            import numpy as np

            arr = frame_int16[:, 0] if getattr(frame_int16, "ndim", 1) > 1 else frame_int16
            data = np.asarray(arr, dtype=np.int16).tobytes()
            self._queue.put_nowait(data)
        except queue.Full:
            pass
        except Exception:
            pass

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass

    def _check_text(self, text: str) -> bool:
        if not matches_wake_phrase(text):
            return False
        now = time.monotonic()
        if now - self._last_fire < COOLDOWN_SEC:
            return False
        self._last_fire = now
        return True

    def _loop(self) -> None:
        while self._running:
            try:
                chunk = self._queue.get()
                if chunk is None or not self._running:
                    break
                if self._reset_pending:
                    self._reset_pending = False
                    self._reset_recognizer()
                rec = self._rec
                if rec is None:
                    break

                matched = False
                if rec.AcceptWaveform(chunk):
                    res = json.loads(rec.Result() or "{}")
                    matched = self._check_text(res.get("text", ""))
                else:
                    pres = json.loads(rec.PartialResult() or "{}")
                    matched = self._check_text(pres.get("partial", ""))

                if matched:
                    self._drain()
                    self._reset_recognizer()
                    try:
                        self._on_detect()
                    except Exception as e:
                        self._logger(f"Wake word: on_detect error — {e}")
            except Exception as e:
                self._logger(f"Wake word: inference error — {e}")
