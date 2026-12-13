"""Local openWakeWord inference and bounded post-activation recording."""
from collections import deque
from math import gcd
from pathlib import Path
from queue import Empty, Full, Queue
import threading
from time import monotonic

import numpy as np
import sounddevice as sd

from .audio import encode_wav
from .config import MODEL_DIR
from .command import command_text

RATE = 16000
BLOCK = 1280  # openWakeWord's 80 ms inference frame
def load_model(model_path):
    from openwakeword.model import Model

    model_path = Path(model_path)
    if not model_path.is_file() or model_path.suffix.lower() != ".onnx":
        raise ValueError("SILAS wake model must be a local ONNX file.")
    return Model(wakeword_models=[str(model_path)], inference_framework="onnx",
                 melspec_model_path=str(MODEL_DIR / "melspectrogram.onnx"),
                 embedding_model_path=str(MODEL_DIR / "embedding_model.onnx"))


class WakeCapture:
    """Keep the phrase and immediate continuation available to transcription."""

    def __init__(self, settings, followup=False):
        self.settings = settings
        self.followup = followup
        self.frames = deque(maxlen=16)
        self.elapsed = self.quiet = 0
        self.heard_speech = False

    def add(self, frame):
        self.frames.append(frame)

    def activate(self):
        self.frames = list(self.frames)

    def capture(self, frame):
        self.add(frame)
        self.elapsed += BLOCK
        loud = np.linalg.norm(frame.astype(np.float32)) / np.sqrt(BLOCK)
        # A brief guard avoids treating the tail of the wake phrase as a follow-up.
        if loud >= self.settings.wake_level:
            self.quiet = 0
            if self.followup or self.elapsed >= RATE * .32:
                self.heard_speech = True
        else:
            self.quiet += BLOCK
        if self.heard_speech:
            grace_elapsed = self.followup or self.elapsed >= RATE * min(2.4, self.settings.wake_wait)
            trailing_silence = self.quiet >= RATE * self.settings.wake_silence
            return (grace_elapsed and trailing_silence) or self.elapsed >= 30 * RATE
        quick_wake_only = not self.followup and self.elapsed >= RATE * 1.4 and self.quiet >= RATE * self.settings.wake_silence
        return quick_wake_only or self.elapsed >= RATE * (self.settings.followup_wait if self.followup else self.settings.wake_wait)

    def wav(self):
        # Even without a post-wake speech frame the pre-roll may contain the command.
        return encode_wav(np.concatenate(self.frames), RATE)


def detector_frame(frame, rate, resample):
    if rate != RATE:
        divisor = gcd(rate, RATE)
        converted = resample(frame.astype(np.float32), RATE // divisor, rate // divisor)
        frame = np.clip(converted, -32768, 32767).astype(np.int16)
    if len(frame) < BLOCK:
        frame = np.pad(frame, (0, BLOCK - len(frame)))
    return frame[:BLOCK]


class WakeListener:
    def __init__(self, settings, emit):
        self.settings = settings
        self.emit = emit
        self.frames = Queue(maxsize=24)
        self.closed = threading.Event()
        self.stream = None
        self.session = None
        self.thread = threading.Thread(target=self.run, daemon=True, name="silas-wake")
        self.thread.start()

    def start(self, followup=False):
        if self.stream is not None:
            return
        device = self.settings.input_device
        rate = int(sd.query_devices(device, "input")["default_samplerate"])
        session = object()
        overflow = threading.Event()

        def receive(data, frames, time_info, status):
            if status:
                overflow.set()
            try:
                self.frames.put_nowait((session, rate, data[:, 0].copy(), overflow, followup, monotonic()))
            except Full:
                overflow.set()

        self.session = session
        try:
            self.stream = sd.InputStream(device=device, samplerate=rate, channels=1,
                                         blocksize=round(rate * BLOCK / RATE),
                                         dtype="int16", callback=receive)
            self.stream.start()
        except Exception:
            self.pause()
            raise

    def pause(self):
        self.session = None
        stream, self.stream = self.stream, None
        if stream is not None:
            stream.close()

    def close(self):
        self.closed.set()
        self.pause()

    def run(self):
        try:
            from scipy.signal import resample_poly
        except ImportError:
            self.emit("wake_error", (None, "Wake and follow-up capture require the SILAS audio dependencies."))
            return
        model = None
        if self.settings.wake_model:
            try:
                model = load_model(self.settings.wake_model)
            except Exception:
                self.emit("wake_error", (None, "Wake word unavailable. Check the SILAS model and wake dependencies."))
            else:
                self.emit("wake_ready", None)
        session = None
        while not self.closed.is_set():
            try:
                token, rate, frame, overflow, followup, captured = self.frames.get(timeout=.2)
            except Empty:
                continue
            if token is not self.session:
                continue
            try:
                if token is not session:
                    session = token
                    capture = WakeCapture(self.settings, followup=followup)
                    active, finished = followup, False
                    if followup:
                        capture.activate()
                    elif model is not None:
                        model.reset()
                if finished:
                    continue
                if overflow.is_set():
                    finished = True
                    self.emit("wake_error", (token, "Wake microphone lost audio. Check the device and restart SILAS."))
                    continue
                frame = detector_frame(frame, rate, resample_poly)
                if active:
                    if capture.capture(frame):
                        finished = True
                        audio = None if followup and not capture.heard_speech else capture.wav()
                        self.emit("wake_audio", (token, audio, captured, capture.quiet / RATE))
                elif model is not None:
                    capture.add(frame)
                    started = monotonic()
                    if max(model.predict(frame).values(), default=0) >= self.settings.wake_threshold:
                        capture.activate()
                        active = True
                        self.emit("wake_detected", (token, captured, started, monotonic()))
            except Exception:
                finished = True
                self.emit("wake_error", (token, "Local wake detection failed. Check the model and audio configuration."))
