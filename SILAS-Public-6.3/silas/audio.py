"""Bounded in-memory recording and WAV playback."""
from io import BytesIO
import sys
import threading
import numpy as np
import sounddevice as sd
import soundfile as sf

class Recorder:
    def __init__(self, device=None):
        self.device = device
        self.stream = None
        self.chunks = []
        self.frames = 0
        self.rate = 16000
        self.problem = None
        self.lock = threading.Lock()

    def start(self):
        self.chunks, self.frames, self.problem = [], 0, None
        # Use the device's native rate to support Windows microphones that reject 16 kHz.
        self.rate = int(sd.query_devices(self.device, "input")["default_samplerate"])
        self.stream = sd.InputStream(samplerate=self.rate, channels=1, dtype="int16",
                                     device=self.device, callback=self._capture)
        try:
            self.stream.start()
        except Exception:
            self.close()
            raise

    def _capture(self, data, frames, time_info, status):
        with self.lock:
            if status:
                self.problem = "Microphone overflow or device error. Please record again."
            remaining = self.rate * 30 - self.frames
            if remaining > 0:
                part = data[:remaining].copy()
                self.chunks.append(part)
                self.frames += len(part)

    def stop(self):
        self.close()
        with self.lock:
            chunks, self.chunks = self.chunks, []
            problem = self.problem
        if problem:
            raise ValueError(problem)
        if not chunks or sum(map(len, chunks)) < self.rate * 0.25:
            raise ValueError("Hold the button for at least a quarter of a second and speak.")
        samples = np.concatenate(chunks)
        if np.max(np.abs(samples.astype(np.int32))) < 100:
            raise ValueError("No speech detected. Check the microphone and input level.")
        return encode_wav(samples, self.rate)

    def close(self):
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None

def encode_wav(samples, rate):
    output = BytesIO()
    sf.write(output, samples, rate, format="WAV", subtype="PCM_16")
    return output.getvalue()


def output_stream(device, **options):
    if sys.platform == "win32":
        info = sd.query_devices(device, "output")
        host = sd.query_hostapis(info["hostapi"])
        if "WASAPI" in host["name"]:
            options["extra_settings"] = sd.WasapiSettings(auto_convert=True)
    return sd.OutputStream(device=device, **options)


def play(wav, cancelled, device=None):
    from .diagnostics import timing
    trace = timing()
    with trace.stage('wav_decode'):
        samples, rate = sf.read(BytesIO(wav), dtype="float32", always_2d=True)
    # OutputStream makes Stop Speech and window shutdown cooperative and prompt.
    with output_stream(device, samplerate=rate, channels=samples.shape[1], dtype="float32") as stream:
        for start in range(0, len(samples), 1024):
            if cancelled.is_set():
                stream.abort()
                break
            trace.playback(stream)
            stream.write(samples[start:start + 1024])
            trace.mark('playback_first_write_complete')


def play_pcm(chunks, cancelled, on_started=None, device=None):
    """Experimental mono signed 16-bit LE PCM at 44.1 kHz; ~93 ms prebuffer.

    A pull stream bounds memory and applies backpressure. Never restart speech
    after a partial stream failure: that would repeat already spoken words.
    """
    from .diagnostics import timing
    trace = timing()
    pending = bytearray()
    started = False
    try:
        # Fetch the prebuffer before starting the device, avoiding an initial
        # underrun while waiting for Fish's first generation chunk.
        for chunk in chunks:
            if cancelled.is_set():
                return
            pending.extend(chunk)
            if len(pending) >= 8192:
                break
        if cancelled.is_set():
            return
        with output_stream(device, samplerate=44100, channels=1, dtype='float32') as stream:
            def write(data):
                nonlocal started
                with trace.stage('pcm_decode_total'):
                    samples = np.frombuffer(data, dtype='<i2').astype(np.float32).reshape(-1, 1) / 32768.0
                if cancelled.is_set():
                    stream.abort()
                    return
                if not started:
                    started = True
                    trace.playback(stream)
                    if on_started:
                        on_started()
                if stream.write(samples):
                    trace.mark('playback_underflow')
                trace.mark('playback_first_write_complete')

            def flush_blocks():
                while len(pending) >= 8192:
                    block = bytes(pending[:8192])
                    del pending[:8192]
                    write(block)
                    if cancelled.is_set():
                        stream.abort()
                        return

            flush_blocks()
            if cancelled.is_set():
                return
            for chunk in chunks:
                if cancelled.is_set():
                    stream.abort()
                    return
                pending.extend(chunk)
                flush_blocks()
                if cancelled.is_set():
                    return
            if cancelled.is_set():
                stream.abort()
                return
            if len(pending) % 2:
                raise ValueError('Incomplete PCM sample from Fish Audio.')
            if pending:
                write(bytes(pending))
    finally:
        chunks.close()
