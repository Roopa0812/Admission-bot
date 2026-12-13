"""In-process sliding-window rate limiter and a concurrency gate for LLM generations.

Good for a single server process. When you run several workers, move the counters to Redis
(the interface stays the same).
"""

import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager


class RateLimiter:
    def __init__(self, max_events: int, window_seconds: float = 60.0):
        self.max_events = max_events
        self.window = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, now: float | None = None) -> int | None:
        """Record an event. Returns None if allowed, else seconds until the next slot frees up."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._events[key]
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.max_events:
                return max(1, int(q[0] + self.window - now) + 1)
            q.append(now)
            if len(self._events) > 10_000:  # opportunistic cleanup of idle keys
                for k in [
                    k for k, v in self._events.items() if not v or v[-1] <= now - self.window
                ]:
                    del self._events[k]
            return None


class Busy(Exception):
    pass


class GenerationGate:
    """Limits how many LLM generations run at once (CPU Ollama gets slow under parallel load)."""

    def __init__(self, max_concurrent: int, wait_seconds: float):
        self._sem = threading.BoundedSemaphore(max_concurrent)
        self.wait_seconds = wait_seconds

    @contextmanager
    def slot(self):
        if not self._sem.acquire(timeout=self.wait_seconds):
            raise Busy()
        try:
            yield
        finally:
            self._sem.release()


class Limiters:
    def __init__(self, ip_per_min: int, session_per_min: int, max_concurrent: int, wait: float):
        self.ip = RateLimiter(ip_per_min)
        self.session = RateLimiter(session_per_min)
        self.gate = GenerationGate(max_concurrent, wait)
