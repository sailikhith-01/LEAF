"""A tiny stopwatch so you can see where the time goes in each reply."""
import time


class TurnTimer:
    """lap('name') records the time since the previous lap; set('name', seconds) records a measured value."""

    def __init__(self) -> None:
        self._started = time.monotonic()
        self._last = self._started
        self.laps: dict[str, float] = {}
        self.notes: dict[str, str] = {}

    def lap(self, name: str) -> float:
        now = time.monotonic()
        self.laps[name] = self.laps.get(name, 0.0) + (now - self._last)
        self._last = now
        return self.laps[name]

    def set(self, name: str, seconds: float, note: str = "") -> None:
        self.laps[name] = max(0.0, float(seconds))
        if note:
            self.notes[name] = note

    def total(self) -> float:
        return time.monotonic() - self._started

    def summary(self) -> str:
        parts = []
        for name, seconds in self.laps.items():
            note = f" ({self.notes[name]})" if name in self.notes else ""
            parts.append(f"{name} {seconds:.1f}s{note}")
        parts.append(f"total {self.total():.1f}s")
        return " | ".join(parts)
