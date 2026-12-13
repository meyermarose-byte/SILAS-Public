"""Content-free, per-turn monotonic instrumentation (no provider debug logging)."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import time

_current = ContextVar('silas_timing', default=None)

class TurnTiming:
    def __init__(self, enabled=False, clock=time.monotonic, origin=None):
        self.enabled, self.clock = enabled, clock
        self.origin = clock() if origin is None else origin
        self.points = {}
        self.durations = {}

    def mark(self, name, at=None):
        if self.enabled:
            self.points.setdefault(name, round(((self.clock() if at is None else at) - self.origin) * 1000, 3))

    def playback(self, stream):
        if self.enabled and 'playback_first_submit' not in self.points:
            self.mark('playback_first_submit')
            # PortAudio's latency is an estimate, not proof of physical audibility.
            self.points['playback_audible_estimate'] = round(
                self.points['playback_first_submit'] + float(stream.latency) * 1000, 3)

    @contextmanager
    def stage(self, name):
        start = self.clock()
        try:
            yield
        finally:
            if self.enabled:
                self.durations[name] = round(self.durations.get(name, 0) + (self.clock() - start) * 1000, 3)

    @contextmanager
    def activate(self):
        token = _current.set(self)
        try:
            yield self
        finally:
            _current.reset(token)

    def report(self):
        if self.enabled:
            print('[SILAS timing] ' + json.dumps({'elapsed_ms': self.points,
                                                'duration_ms': self.durations}), flush=True)

def timing():
    return _current.get() or TurnTiming()


def event(name, value, enabled, *, private=False):
    if not enabled:
        return
    import re
    from .research import SECRET

    text = str(value)
    if private or SECRET.search(text) or re.search(
            r"https?://|\b(?:9[0-9]{2}|[0-9]{4})[ -]?[0-9]{4}[ -]?[0-9]{4}\b|"
            r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\d{3}[- .]\d{2,3}[- .]\d{4}|"
            r"\b\d+\s+[\w .'-]+\s+(?:street|road|drive|avenue|lane|court)\b", text, re.I):
        text = "[redacted]"
    print("[SILAS field] " + json.dumps({"event": name, "value": text[:300]}), flush=True)
