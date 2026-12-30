"""Progress and runtime estimates for commands Studio agents execute."""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict, deque
from statistics import median

_TIMES = OrderedDict()
_LOCK = threading.Lock()
_TQDM = re.compile(r"\d{1,3}%\|[^\r\n]*?\|\s*(\d{1,12})/(\d{1,12})\s*\[[^<\]\r\n]*(?:<([\d:]{1,14})[,\]])?")
_PYTEST = re.compile(r"\[\s*(\d{1,3})%\]")


class CommandProgress:
    def __init__(self, cwd: str, command: str, activity: str):
        self.key = (cwd, command)
        self.activity = activity
        self.started = time.monotonic()
        self.progress = None
        self.deadline = None
        self.tail = ""
        self.pytest = bool(re.search(r"\bpytest\b", command))
        with _LOCK:
            samples = _TIMES.get(self.key)
            self.expected = median(samples) if samples else None

    def output(self, delta: str) -> None:
        self.tail = (self.tail + delta)[-4096:]
        match = None
        for match in _TQDM.finditer(self.tail):
            pass
        if match:
            count, total = int(match[1]), int(match[2])
            if not 0 <= count <= total or total == 0:
                return
            parts = (match[3] or "").split(":")
            eta = sum(int(part) * 60 ** i for i, part in enumerate(reversed(parts))) if all(
                part.isdecimal() for part in parts) else None
            self._measure(count / total, eta)
            self.tail = self.tail[match.end() if match[3] else match.start():]
        elif self.pytest:
            for match in _PYTEST.finditer(self.tail):
                pass
            if match:
                percent = int(match[1])
                if 0 <= percent <= 100:
                    self._measure(percent / 100, None)
                self.tail = self.tail[match.end():]

    def _measure(self, progress: float, eta: float | None) -> None:
        if self.progress == progress and eta is None:
            return
        now = time.monotonic()
        self.progress = progress
        if eta is None and 0 < progress < 1:
            eta = (now - self.started) * (1 - progress) / progress
        self.deadline = now + eta if eta is not None else None

    def finish(self, success: bool, duration: float | None = None) -> None:
        elapsed = duration if duration is not None else time.monotonic() - self.started
        if not success or elapsed < 1 or not self.key[1]:
            return
        with _LOCK:
            _TIMES.setdefault(self.key, deque(maxlen=5)).append(elapsed)
            _TIMES.move_to_end(self.key)
            if len(_TIMES) > 128:
                _TIMES.popitem(last=False)

    def snapshot(self) -> dict:
        now = time.monotonic()
        return {"activity": self.activity, "elapsed": now - self.started, "progress": self.progress,
                "eta_seconds": max(0, self.deadline - now) if self.deadline is not None else None,
                "estimated_seconds": self.expected if self.progress is None else None}
